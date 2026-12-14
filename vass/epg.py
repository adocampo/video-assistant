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

from .db import KV, Source, engine, kv_put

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


# a cheap SQL pre-filter for the title: the longest run of plain ASCII letters
# in the request is surely inside any title whose normalized form matches
# («Fútbol» keeps «tbol»… and «directo» stays whole), while accents and
# punctuation only differ between channels' spellings. The real test is the
# _norm equality done in Python over the (much smaller) candidate set.
_UP_WORDS = re.compile(r"[a-z0-9]{4,}")


async def upcoming(db: Session, title: str, days: int = 7,
                   limit: int = 24) -> list[dict]:
    """Future airings of a program on any Dispatcharr channel: the guide
    card's «Next airings» («when do they show it again?»). Titles are compared
    normalized (metadata._norm), so the same strip written slightly
    differently by another channel still counts; for a series that brings
    the upcoming episodes/parts, for a movie the reruns wherever they are.
    Empty list when nothing is coming: never an error."""
    from . import metadata
    want = metadata._norm(title)
    if not want:
        return []
    days = max(1, min(int(days or 7), 30))
    now = time.time()
    runs = _UP_WORDS.findall((title or "").lower())
    like = f"%{max(runs, key=len)}%" if runs else f"%{(title or '').strip()}%"
    out: list[dict] = []
    for s in db.exec(select(Source).where(Source.kind == "dispatcharr",
                                          Source.enabled == True)).all():  # noqa: E712
        rows = db.exec(select(Airing).where(
            Airing.source_id == s.id, Airing.start >= now,
            Airing.start < now + days * 86400,
            col(Airing.title).ilike(like)).order_by(Airing.start)).all()
        if not rows:
            continue
        chans = await _chans(db, s)
        seen = set()
        for a in rows:
            if metadata._norm(a.title) != want:
                continue
            # the grid sometimes stores the same airing twice
            dk = (a.channel_id, a.start, a.end)
            if dk in seen:
                continue
            seen.add(dk)
            c = chans.get(a.channel_id, {})
            out.append(slim(a) | {"src_id": s.id, "channel_id": a.channel_id,
                                   "channel": c.get("name", ""),
                                   "number": c.get("number"),
                                   "logo_id": c.get("logo_id")})
    out.sort(key=lambda x: x["start"])
    return out[:max(1, limit)]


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


# --- guide program → TMDB (the unified full-screen card) -----------------
# The guide card works with any source's EPG (Dispatcharr or a plugin's), so
# it can't lean on the stored Airing rows: it receives title/year/date as
# text and asks TMDB directly. matched:false is a normal answer (news and
# magazines have no TMDB card): the UI then shows the card with EPG data.

_MATCH_TTL = 86400          # s the answer lives in KV (positive and negative)

# episode hints the EPG puts inside the title: «T3/E5», «T3 · E5», «S02E05».
# Episodes go to three digits: the daily serials number them «T1 E968».
_EP_TE = re.compile(r"\b[TS](\d{1,2})\s*[/·.\-]?\s*E(?:P(?:isodio)?)?\s*(\d{1,3})\b",
                    re.I)


def _ep_hint(title: str) -> tuple[int | None, int | None, str]:
    """(season, episode, title without the hint) parsed from the EPG title.
    (None, None, title) when it carries none. The query stops AT the hint:
    what rides after it is the episode's own title («Una casa de locos
    T2 E7 · De armas tomar»), and TMDB searches for the show — leaving the
    episode title in was sinking the match and leaving the card posterless."""
    m = _EP_TE.search(title or "")
    if not m:
        return None, None, (title or "").strip()
    head = re.sub(r"\s{2,}", " ", (title or "")[:m.start()]).strip(" -–—()[]·;,:")
    if not head:                    # hint at the very head: old arithmetic
        head = re.sub(r"\s{2,}", " ", _EP_TE.sub(" ", title)).strip(" -–—()[]")
    return int(m.group(1)), int(m.group(2)), head


def _date_str(s: str) -> str:
    """EPG date (ISO datetime or plain date) normalized to YYYY-MM-DD for
    comparing with TMDB air_dates; '' when it isn't a date at all."""
    s = (s or "").strip()
    if not s:
        return ""
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}$", s) else ""


def _match_out(det: dict, votes=None, episode=None) -> dict:
    """Normalized card the frontend consumes: show-level fields plus the
    episode block when one was pinned."""
    return {"matched": True,
            "type": "movie" if det.get("type") == "movie" else "tv",
            "tmdb_id": det.get("tmdb_id"), "title": det.get("title"),
            "year": det.get("year"), "rating": det.get("rating"),
            "votes": votes, "poster": det.get("poster") or "",
            "backdrop": det.get("backdrop") or "",
            "synopsis": det.get("overview") or "",
            "genres": det.get("genres") or [], "cast": det.get("cast") or [],
            "episode": episode}


def _search_langs(lang: str) -> list[str]:
    """Languages to search TMDB in, in order. The guide's EPG is Spanish, so
    Spanish always gets a turn even with an English UI: «Indiana Jones y el
    reino de la calavera de cristal» only looks like itself to the Spanish
    index (the English one answers «…Kingdom of the Crystal Skull», and the
    similarity guard rightly refuses it)."""
    from . import metadata
    return list(dict.fromkeys([metadata._lang_chain(lang), "es"]))


def _cand_key(q: str, x: dict, y: int | None, kind: str) -> tuple:
    """Ballot for one search hit, movies and series alike. An exact title
    match comes first: popularity lies about Spanish TV («Aquí la Tierra»
    scores 0 while a homonym documentary scores 4, and the movie side would
    happily steal the card). When both sides match exactly the series wins:
    the guide is mostly strips and magazines, and a movie borrowing a
    series' title («It's a Boy Girl Thing» is «Cosas nuestras» in Spanish)
    shouldn't eat the magazine's card. Then the usual year/poster score,
    with similarity and popularity as tie-breaks."""
    from . import metadata
    t = x.get("title") or x.get("name") or ""
    o = x.get("original_title") or x.get("original_name") or ""
    nq = metadata._norm(q)
    exact = bool(nq) and nq in {metadata._norm(t), metadata._norm(o)}
    sim = max(metadata._similar(q, t), metadata._similar(q, o))
    return (exact, kind == "tv", metadata._score(x, y), sim,
            x.get("popularity") or 0.0)


def _convincing_tv(q: str, x: dict) -> bool:
    from . import metadata
    return max(metadata._similar(q, x.get("name") or ""),
               metadata._similar(q, x.get("original_name") or "")) >= 0.6


def _search_kind(kind: str, q: str, y: int | None, langs: list[str]) -> list[dict]:
    """Convincing hits of one kind, trying each language until one answers:
    the UI's language wins when it recognizes the title, so the card shows
    the title and synopsis in the language the user reads."""
    from . import metadata
    for lg in langs:
        params = {"query": q}
        if kind == "movie" and y:
            params["year"] = y
        res = (metadata._tmdb(f"/search/{kind}", params, lg) or {}).get("results") or []
        if not res and kind == "movie" and y:   # the EPG year can be off
            res = (metadata._tmdb("/search/movie", {"query": q}, lg) or {}).get("results") or []
        good = ([x for x in res if metadata._convincing(x, {"title": q, "year": y})]
                if kind == "movie" else [x for x in res if _convincing_tv(q, x)])
        if good:
            return good
    return []


def _ep_from_season(db, tmdb_id: int, season: int, episode: int,
                    lang: str) -> dict | None:
    """{season, episode, title, still, synopsis} of one episode (TMDB cached
    by episode: the same airing repeats all week)."""
    from . import metadata
    e = metadata.tv_episode(db, tmdb_id, season, episode, lang)
    if not e:
        return None
    return {"season": season, "episode": episode, "title": e.get("title") or "",
            "still": e.get("still") or "", "synopsis": e.get("overview") or ""}


def _ep_by_air_date(db, tmdb_id: int, day: str, lang: str) -> dict | None:
    """Episode whose TMDB air_date falls on the EPG date (±1 day: the guide
    date is the broadcast day and timezones blur it). Only the season that
    was on air at that date is fetched — two calls at most, both cached."""
    from datetime import date
    from . import metadata
    det = metadata.tv_details(db, tmdb_id, lang)
    if not det:
        return None
    seasons = [s for s in (det.get("seasons") or [])
               if s.get("season") and s.get("air_date")]
    before = [s for s in seasons if s["air_date"] <= day]
    pick = max(before, key=lambda s: s["air_date"]) if before else \
        (min(seasons, key=lambda s: s["air_date"]) if seasons else None)
    if not pick:
        return None
    sdata = metadata.tv_season(db, tmdb_id, pick["season"], lang)
    if not sdata:
        return None
    d0 = date.fromisoformat(day)
    for e in sdata.get("episodes") or []:
        if not e.get("air_date") or e.get("episode") is None:
            continue
        try:
            delta = abs((date.fromisoformat(e["air_date"]) - d0).days)
        except ValueError:
            continue
        if delta <= 1:
            return {"season": pick["season"], "episode": e["episode"],
                    "title": e.get("title") or "", "still": e.get("still") or "",
                    "synopsis": e.get("overview") or ""}
    return None


def _match_fresh(db, title: str, year: str, day: str, lang: str) -> dict | None:
    """Cold TMDB: movies and series compete in a single ballot — the guide
    airs both, and neither side may win by default (trying one kind first
    let «Aquí la Tierra» be stolen by a homonym movie). A T3/E5 hint still
    tilts the field: series are searched first and ties go to them."""
    from . import metadata
    season, episode, q = _ep_hint(title)
    if not q:
        return None
    y = None
    if year:
        try:
            y = int(year)
        except ValueError:
            y = None
    if y is None:
        y = metadata._pick_year(q)
    # year out of the query («Gladiator (2000)» searches as «Gladiator», and
    # the empty parentheses must not stay behind)
    q = metadata._strip_year(q)
    q = re.sub(r"\(\s*\)|\[\s*\]", " ", q)
    q = re.sub(r"\s{2,}", " ", q).strip(" -–—()[]") or q
    # branded blocks ride in the EPG title («La película de la semana X»):
    # noise for TMDB. Spanish literals: data, not prose.
    q = re.sub(r"^(?:(?:la\s+pel[ií]cula\s+de\s+la\s+semana|cine\s+de\s+barrio"
               r"|pelicul[óo]n|cine\s+de\s+la\s+2|cine\s+clan|gran\s+pel[ií]cula)"
               r"[\s:·—-]+|cine\s+|(?:comedia|drama|thriller|terror|acci[oó]n"
               r"|aventura|western|animaci[oó]n|ciencia\s+ficci[oó]n"
               r"|comedia\s+rom[aá]ntica)\s*[-–—:]\s*)", "", q, flags=re.I).strip() or q
    langs = _search_langs(lang)
    best = None                      # (key, kind, hit)
    for kind in ("tv", "movie") if (season or episode) else ("movie", "tv"):
        for x in _search_kind(kind, q, y, langs):
            k = _cand_key(q, x, y, kind)
            if best is None or k > best[0]:
                best = (k, kind, x)
    if not best:
        return None
    _, kind, x = best
    if kind == "movie":
        return _match_out(metadata._movie_detail(x["id"], lang),
                          x.get("vote_count"))
    det = metadata._tv_detail(x["id"], lang=lang)
    ep = None
    if season and episode:
        ep = _ep_from_season(db, x["id"], season, episode, lang)
    if ep is None and day:
        ep = _ep_by_air_date(db, x["id"], day, lang)
    return _match_out(det, x.get("vote_count"), ep)


async def match_program(db, title: str, year: str = "", date: str = "",
                        lang: str = "es") -> dict:
    """Guide program → TMDB card, whatever source its EPG came from. Cached
    24 h by normalized title+year+date (positives and negatives: the guide
    repeats the same programs all week). Without a TMDB key, without a
    match, or with TMDB down, matched:false — never an error: the card must
    still open with the EPG data."""
    from starlette.concurrency import run_in_threadpool
    from . import metadata
    title = (title or "").strip()
    if not title or not metadata.tmdb_configured():
        return {"matched": False}
    day = _date_str(date)
    from . import metadata as _md
    ck = f"epgmatch:v3:{_md._norm(title)}:{year or ''}:{day}:{_md._lang_chain(lang)}"
    r = db.get(KV, ck)
    if r:
        try:
            hit = json.loads(r.value)
            if hit.get("fresh", 0) > time.time() - _MATCH_TTL:
                return hit["data"]
        except ValueError:
            pass
    try:
        out = await run_in_threadpool(_match_fresh, db, title, year, day, lang)
    except Exception as e:      # noqa: BLE001 — TMDB down: the card degrades
        log.warning("TMDB match %r failed: %s", title, e)
        return {"matched": False}       # the error isn't cached
    out = out or {"matched": False}
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": out}))
    return out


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
