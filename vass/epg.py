"""VASS's own EPG: the Dispatcharr grid stored in SQLite.

While we only showed «now/next» it was enough to read the grid live and cache
it for 60 s. For the schedule, the history and the search («when is X on?»)
it has to be stored: a periodic task refreshes each dispatcharr source every
_REFRESH s and also keeps what has already aired (the last _KEEP_DAYS days),
which is what also lets us answer «when did X air».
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

_REFRESH = 1800      # s between grid refreshes (default; see epgRefreshMins)
_KEEP_DAYS = 7       # how long aired stuff survives in the DB
_LAST_KEY = "epg:last:{}"   # KV: each source's last successful refresh


class Airing(SQLModel, table=True):
    """One airing of a channel. `channel_id` is Dispatcharr's id (the one the
    whole frontend already uses); `tvg_id` stores the key the grid matched the
    program with, to debug channels without a guide."""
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
    """Replaces the source's future airings with `grid`.

    The past is not touched: only rows that haven't finished yet are deleted
    (Dispatcharr no longer offers them, but if it did they'd be renewed)."""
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
    # aired stuff expires
    db.exec(delete(Airing).where(Airing.source_id == source_id,
                                 Airing.end < now - _KEEP_DAYS * 86400))
    db.commit()
    return n


# the EPG puts the genres in parentheses at the start of the synopsis and the
# country at the end: «(Ocio y Aficiones,Cocina) Rick Stein prueba… · País: España»
_DESC_GENRES = re.compile(r"^\(([^)]{2,120})\)\s*")
_DESC_COUNTRY = re.compile(r"\s*·\s*Pa[ií]s:\s*([^·]+?)\s*$")


def parse_desc(desc: str) -> tuple[list[str], str, str]:
    """(genres, country, clean synopsis) of the description as the EPG stores
    it; tolerant of ones that carry neither parentheses nor country."""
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
    """Program shape the frontend already consumes (start/end ISO)."""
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
    """{id: channel} of the live source (with token refresh if it expired). {} if
    Dispatcharr doesn't respond: we prefer results without channel name to
    failing the search."""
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
        log.warning("EPG %s: channels without names (%s)", s.name, e)
        return {}


async def search(db: Session, q: str, source_id: int | None = None,
                 days: int = 0, limit: int = 100) -> list[dict]:
    """«When is X on?» over the stored EPG: future + what aired recently.
    `days=0` = what the refresh keeps (epgDays setting). Without `source_id`
    all dispatcharr sources are searched (the global search)."""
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
            # Dispatcharr's grid sometimes brings the same airing repeated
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
    """{kind, tmdb_id} for the program title, or None. lookup caches positive
    and negative by key: the same title repeats dozens of times a week and
    TMDB doesn't deserve us hammering it. With sub_title or season the thing
    is a series episode; otherwise it's tried as a movie first (news and
    magazines won't match: `_convincing` demands similarity)."""
    from starlette.concurrency import run_in_threadpool

    from . import metadata
    title = (a.title or "").strip()
    if not title or not metadata.tmdb_configured():
        return None
    # careful: movies carry sub_title too (year and filler rating), so only
    # season/episode betray a series; otherwise lookup tries as a movie and
    # falls to TV at the end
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
    """What a full-screen airing card needs: the program with its channel, its
    TMDB match and, if the EPG says season and episode, the TMDB card of that
    episode."""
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
    """Refreshes the source with a lock: if the button and the loop coincide,
    one waits for the other instead of doubling Dispatcharr's work."""
    lock = _locks.setdefault(s.id, asyncio.Lock())
    async with lock:
        return await _refresh_source(db, s)


async def _refresh_source(db: Session, s: Source) -> int:
    from . import dispatcharr
    from . import settings as settings_mod
    from .routers.sources import _darr, _darr_refresh   # token helpers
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
    log.info("EPG %s: %d airings stored", s.name, n)
    return n


def last_refresh(db: Session, source_id: int) -> float | None:
    """Epoch of the last successful refresh (None if there never was one)."""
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
    await asyncio.sleep(5)          # let the server start up
    while True:
        try:
            with Session(engine) as db:
                for s in db.exec(select(Source).where(
                        Source.kind == "dispatcharr",
                        Source.enabled == True)).all():  # noqa: E712
                    try:
                        await refresh_source(db, s)
                    except Exception as e:      # noqa: BLE001
                        log.warning("EPG source %s: %s", s.id, e)
        except Exception as e:      # noqa: BLE001
            log.warning("EPG refresh: %s", e)
        mins = int(settings_mod.current().get("epgRefreshMins", 30) or 30)
        await asyncio.sleep(min(1440, max(5, mins)) * 60)
