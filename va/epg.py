"""EPG propia de VA: la grid de Dispatcharr almacenada en SQLite.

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
import time
from datetime import datetime, timezone

from sqlmodel import Field, Session, SQLModel, delete, select

from .db import KV, Source, engine

log = logging.getLogger("va.epg")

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


def slim(a: Airing) -> dict:
    """Forma de programa que ya consume el frontend (start/end ISO)."""
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return {"title": a.title, "sub_title": a.sub_title,
            "description": a.description, "is_live": a.is_live,
            "is_new": a.is_new, "is_premiere": a.is_premiere,
            "is_finale": a.is_finale, "season": a.season,
            "episode": a.episode, "start": iso(a.start), "end": iso(a.end)}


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
