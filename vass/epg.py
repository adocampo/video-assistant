"""EPG propia de VASS: la grid de Dispatcharr almacenada en SQLite.

Mientras solo enseñábamos el «ahora/después» bastaba con leer la grid en
vivo y cachearla 60 s. Para la parrilla, el historial y el buscador
(«¿cuándo dan X?») hace falta guardarla: una tarea periódica refresca
cada fuente dispatcharr cada _REFRESH s y conserva además lo ya emitido
(los últimos _KEEP_DAYS días), que es lo que permite responder también a
«cuándo dieron X».
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone

from sqlmodel import Field, Session, SQLModel, col, delete, select

from .db import KV, Source, engine

log = logging.getLogger("vass.epg")

_REFRESH = 1800      # s entre refrescos de la grid (default; ver epgRefreshMins)
_KEEP_DAYS = 7       # cuánto sobrevive lo emitido en la BD
_LAST_KEY = "epg:last:{}"   # KV: último refresco con éxito de cada fuente


class Airing(SQLModel, table=True):
    """Una emisión de un canal. `channel_id` es el id de Dispatcharr (el
    que usa ya todo el frontend); `tvg_id` guarda la clave con que la grid
    emparejó el programa, para depurar canales sin guía."""
    __tablename__ = "airings"

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(index=True)
    channel_id: int
    tvg_id: str = ""
    start: float          # epoch
    end: float            # epoch
    title: str = ""
    sub_title: str = ""
    description: str = ""
    is_live: bool = False
    is_new: bool = False
    is_premiere: bool = False
    is_finale: bool = False
    season: str = ""
    episode: str = ""


def _ts(s) -> float:
    if isinstance(s, (int, float)):
        return float(s)
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def store_grid(db: Session, source_id: int, chans: list[dict],
               grid: list[dict]) -> int:
    """Reemplaza las emisiones futuras de la fuente por `grid`.

    Lo pasado no se toca: solo se borran filas que aún no han terminado
    (Dispatcharr ya no las ofrece, pero si las ofreciera se renuevan)."""
    now = time.time()
    db.exec(delete(Airing).where(Airing.source_id == source_id,
                                 Airing.end > now))
    by_key = {c.get("uuid") or "": c["id"] for c in chans}
    by_tvg = {c.get("tvg") or "": c["id"] for c in chans if c.get("tvg")}
    n = 0
    for p in grid:
        cid = by_key.get(p.get("tvg_id") or "") or by_tvg.get(p.get("tvg_id") or "")
        if cid is None:
            continue
        s, e = _ts(p.get("start_time")), _ts(p.get("end_time"))
        if not s or e <= s:
            continue
        db.add(Airing(
            source_id=source_id, channel_id=cid, tvg_id=p.get("tvg_id") or "",
            start=s, end=e,
            title=str(p.get("title") or "").strip(),
            sub_title=str(p.get("sub_title") or "").strip(),
            description=str(p.get("description") or "").strip(),
            is_live=bool(p.get("is_live")), is_new=bool(p.get("is_new")),
            is_premiere=bool(p.get("is_premiere")),
            is_finale=bool(p.get("is_finale")),
            season=str(p.get("season") or ""), episode=str(p.get("episode") or "")))
        n += 1
    # lo emitido caduca
    db.exec(delete(Airing).where(Airing.source_id == source_id,
                                 Airing.end < now - _KEEP_DAYS * 86400))
    db.commit()
    return n


# la EPG mete los géneros entre paréntesis al principio de la sinopsis y el
# país al final: «(Ocio y Aficiones,Cocina) Rick Stein prueba… · País: España»
_DESC_GENRES = re.compile(r"^\(([^)]{2,120})\)\s*")
_DESC_COUNTRY = re.compile(r"\s*·\s*Pa[ií]s:\s*([^·]+?)\s*$")


def parse_desc(desc: str) -> tuple[list[str], str, str]:
    """(géneros, país, sinopsis limpia) de la description tal cual la guarda
    la EPG; tolerante con quien no traiga ni paréntesis ni país."""
    genres: list[str] = []
    m = _DESC_GENRES.match(desc or "")
    if m:
        genres = [g.strip() for g in m.group(1).split(",") if g.strip()]
        desc = desc[m.end():]
    country = ""
    m = _DESC_COUNTRY.search(desc or "")
    if m:
        country = m.group(1).strip()
        desc = (desc[:m.start()] + desc[m.end():]).strip()
    return genres, country, (desc or "").strip()


def slim(a: Airing) -> dict:
    """Forma de programa que ya consume el frontend (start/end ISO)."""
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    genres, country, desc = parse_desc(a.description)
    return {"title": a.title, "sub_title": a.sub_title,
            "description": desc, "genres": genres, "country": country,
            "is_live": a.is_live,
            "is_new": a.is_new, "is_premiere": a.is_premiere,
            "is_finale": a.is_finale, "season": a.season,
            "episode": a.episode, "start": iso(a.start), "end": iso(a.end)}


async def _chans(db: Session, s: Source) -> dict[int, dict]:
    """{id: canal} de la fuente en vivo (con renueva-token si caducó). {} si
    Dispatcharr no responde: preferimos resultados sin nombre de canal a
    fallar la búsqueda."""
    import httpx

    from . import dispatcharr
    from .routers.sources import _darr, _darr_refresh
    try:
        base, tok = await _darr(s)
        try:
            return {c["id"]: c for c in await dispatcharr.list_channels(base, tok)}
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 401:
                raise
            return {c["id"]: c for c in await dispatcharr.list_channels(
                base, await _darr_refresh(db, s))}
    except Exception as e:      # noqa: BLE001
        log.warning("EPG %s: canales sin nombres (%s)", s.name, e)
        return {}


async def search(db: Session, q: str, source_id: int | None = None,
                 days: int = 0, limit: int = 100) -> list[dict]:
    """«¿Cuándo dan X?» sobre la EPG almacenada: futuro + lo emitido hace
    poco. `days=0` = lo que guarda el refresco (ajuste epgDays). Sin `source_id`
    se buscan todas las fuentes dispatcharr (el buscador global)."""
    from .settings import current as cur_settings

    q = q.strip()
    if len(q) < 2:
        return []
    if days <= 0:
        days = int(cur_settings().get("epgDays", 30))
    like = f"%{q}%"
    now = time.time()
    stmt = select(Source).where(Source.kind == "dispatcharr",
                                Source.enabled == True)  # noqa: E712
    if source_id is not None:
        stmt = stmt.where(Source.id == source_id)
    out = []
    for s in db.exec(stmt).all():
        rows = db.exec(select(Airing).where(
            Airing.source_id == s.id, col(Airing.title).ilike(like),
            Airing.end > now - _KEEP_DAYS * 86400,
            Airing.start < now + days * 86400
        ).order_by(Airing.start).limit(limit)).all()
        if not rows:
            continue
        chans = await _chans(db, s)
        seen = set()
        for a in rows:
            # la grid de Dispatcharr trae veces la misma emisión repetida
            dk = (a.channel_id, a.start, a.end, a.title)
            if dk in seen:
                continue
            seen.add(dk)
            c = chans.get(a.channel_id, {})
            out.append(slim(a) | {"kind": "airing", "src_id": s.id,
                                   "channel_id": a.channel_id,
                                   "channel": c.get("name", ""),
                                   "number": c.get("number"),
                                   "logo_id": c.get("logo_id")})
    return out


async def tmdb_match(db: Session, s: Source, a: Airing,
                     lang: str = "es") -> dict | None:
    """{kind, tmdb_id} para el título del programa, o None. lookup cachea
    positivo y negativo por clave: el mismo título se repite decenas de veces
    en la semana y TMDB no merece que le martilleemos. Con sub_title o
    temporada la cosa es un capítulo de serie; si no, se prueba como peli
    primero (noticiarios y magazines no casarán: `_convincing` exige parecido)."""
    from starlette.concurrency import run_in_threadpool

    from . import metadata
    title = (a.title or "").strip()
    if not title or not metadata.tmdb_configured():
        return None
    # ojo: sub_title también lo traen las pelis (año y rating de relleno),
    # así que solo temporada/episodio delatan una serie; si no, lookup
    # prueba como peli y cae a TV al final
    kind = "tv" if (a.season or a.episode) else None
    r = await run_in_threadpool(
        metadata.lookup, db, title, f"epg:{s.id}:{title}", lang, kind)
    m = r.get("match")
    if not m:
        return None
    return {"kind": "tv" if m.get("type") in ("tv", "episode") else "movie",
            "tmdb_id": m["tmdb_id"]}


async def program_detail(db: Session, s: Source, channel_id: int,
                         start: float, lang: str = "es") -> dict | None:
    """Lo que la ficha a pantalla completa de una emisión necesita: el
    programa con su canal, su match TMDB y, si la EPG dice temporada y
    episodio, la ficha TMDB de ese episodio."""
    from starlette.concurrency import run_in_threadpool

    from . import metadata
    a = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.channel_id == channel_id,
        Airing.start > start - 2, Airing.start < start + 2)).first()
    if not a:
        return None
    c = (await _chans(db, s)).get(channel_id, {})
    program = slim(a) | {"src_id": s.id, "channel_id": channel_id,
                         "channel": c.get("name", ""),
                         "number": c.get("number"),
                         "logo_id": c.get("logo_id")}
    match = await tmdb_match(db, s, a, lang)
    ep = None
    if match and match["kind"] == "tv":
        try:
            sn, en = int(a.season), int(a.episode)
        except (TypeError, ValueError):
            sn = en = None
        if sn and en:
            ep = await run_in_threadpool(metadata.tv_episode, db,
                                         match["tmdb_id"], sn, en, lang)
    return {"program": program, "match": match, "episode": ep}


async def refresh_source(db: Session, s: Source) -> int:
    """Refresca la fuente con lock: si el botón y el loop coinciden, uno
    espera al otro en vez de doblarle el trabajo a Dispatcharr."""
    lock = _locks.setdefault(s.id, asyncio.Lock())
    async with lock:
        return await _refresh_source(db, s)


async def _refresh_source(db: Session, s: Source) -> int:
    from . import dispatcharr
    from . import settings as settings_mod
    from .routers.sources import _darr, _darr_refresh   # helpers de token
    base, tok = await _darr(s)
    days = min(365, max(1, int(settings_mod.current().get("epgDays", 30))))

    async def fetch(token):
        return (await dispatcharr.list_channels(base, token),
                await dispatcharr.get_grid(base, token, days=days))

    import httpx
    try:
        chans, grid = await fetch(tok)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
        chans, grid = await fetch(await _darr_refresh(db, s))
    n = store_grid(db, s.id, chans, grid)
    ts = str(time.time())
    r = db.get(KV, _LAST_KEY.format(s.id))
    if r:
        r.value = ts
    else:
        db.add(KV(key=_LAST_KEY.format(s.id), value=ts))
    db.commit()
    log.info("EPG %s: %d emisiones almacenadas", s.name, n)
    return n


def last_refresh(db: Session, source_id: int) -> float | None:
    """Epoch del último refresco con éxito (None si nunca lo hubo)."""
    r = db.get(KV, _LAST_KEY.format(source_id))
    return float(r.value) if r else None


_locks: dict[int, asyncio.Lock] = {}
_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _loop():
    from . import settings as settings_mod
    await asyncio.sleep(5)          # dejar arrancar al server
    while True:
        try:
            with Session(engine) as db:
                for s in db.exec(select(Source).where(
                        Source.kind == "dispatcharr",
                        Source.enabled == True)).all():  # noqa: E712
                    try:
                        await refresh_source(db, s)
                    except Exception as e:      # noqa: BLE001
                        log.warning("EPG fuente %s: %s", s.id, e)
        except Exception as e:      # noqa: BLE001
            log.warning("refresco EPG: %s", e)
        mins = int(settings_mod.current().get("epgRefreshMins", 30) or 30)
        await asyncio.sleep(min(1440, max(5, mins)) * 60)
