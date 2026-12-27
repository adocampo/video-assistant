"""Discovery sections for the touch picker's home (GET /api/discover).

The picker composes nothing: it paints the rows it receives here, in the
order they arrive. Each section is built independently and lives on its own
clock — the resume row and the guide for a minute, the recent additions for
ten, the TMDB trends for twelve hours on disk — so a warm answer is a few
SQLite reads and the endpoint replies in well under half a second. A section
that fails, has no source or has nothing to show is simply ABSENT: the home
never waits for a broken source and never paints an empty row.

The item shape (the contract, COORDINATION-discover-sections.md):

    {"id": ..., "title_key": ..., "items": [
        {"title": ..., "subtitle": ..., "poster_url": ..., "action": {...}}]}

`title_key` is the picker's i18n key (cont / plugins / tvnow / recent /
trending — the picker skips a key it has no word for, showing the rows under
no heading until its lane catches up).
`action` is a payload the picker already knows how to launch:

    {"type": "play", "target": {...}, "start": s}
        the target is exactly what POST /api/play accepts (kind plex | file
        | darr | darrvod | plugin); `start` is the resume position in
        seconds, 0 for a fresh pick
    {"type": "search", "query": "..."}
        the ordinary search flow, so a trend lands on whatever the user
        actually has (Dispatcharr, Plex, files). Trending items also carry
        `tmdb_kind`/`tmdb_id`: the web home opens the full TMDB card with
        them (the picker keeps searching — its contract is the four keys
        above, the extras are ignored there)

`poster_url` is either absolute (TMDB's CDN, a plugin's logo: fetched as is)
or a path on this server (the Plex image proxy, a Dispatcharr logo: fetched
with the device's own token). `progress`, when present, is the fraction
already watched, for the row's progress bar.

`source`/`source_name`, when present, name the origin of the card (the web
paints a corner badge from them; the picker ignores them): `source` is a
machine kind (`plex` | `local` | `dispatcharr` | `plugin`) and `source_name`
the display name («Plex», «Dispatcharr», the plugin's name…).

Caching: fresh entries answer from memory; a stale entry answers at once
while a background task refreshes it (stale-while-revalidate), so a slow
source is paid for once, never on the home. A cold failure is remembered as
empty for half a minute instead of being retried on every request.

A caller that must not see yesterday's truth — the web home on a hard load —
asks `?fresh=cont,nowon,...`: those sections are rebuilt SYNCHRONOUSLY,
skipping the stale answer, on a generous budget. A source that doesn't
answer in time is not the page's problem: the answer carries whatever the
cache had and the background refresh finishes healing. The minute poll and
the picker never ask for fresh: they ride the cached path as always.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import quote

import httpx
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from . import darrvod, dispatcharr, fslib, metadata, plex, teleonline
from . import watch as watch_mod
from .db import KV, Library, Source, WatchState, engine, kv_put
from .epg import Airing
from .plugins import registry

log = logging.getLogger("vass.discover")


def _why(e: BaseException) -> str:
    """An exception's name and message in one string. A bare TimeoutError has
    an empty str(), and a warning that prints nothing is exactly how a whole
    section disappeared without a trace once (nowon, 2026-12-14): mute
    exceptions must never be invisible again."""
    return f"{type(e).__name__}: {e}" if str(e) else repr(e)

# section clocks (s): how long each answer is served from cache
_CONT_TTL = 60.0
_PLUGINS_TTL = 1800.0             # plugin shelves age slowly: rebuilds are costly
_NOWON_TTL = 60.0
_RECENT_TTL = 600.0
_TRENDING_TTL = 12 * 3600.0      # trends live on disk (KV), not just memory
_NEG_TTL = 30.0                  # an empty or failed build retries after this

# cold-build budgets (s): a dead source must not hang the home. The picker
# already waits half a minute for the resume row; the rest are LAN calls.
_BUDGET_CONT = 25.0
_BUDGET_PLUGINS = 12.0
_BUDGET_PLUGINS_ALL = 20.0   # the see-all grid waits a little more: it's deep
_BUDGET_SECTION = 10.0
_BUDGET_TRENDING = 15.0
# per-source budgets (s): inside a section every source gets its own clock,
# under the section's. A slow source (a plugin whose portal is crawling) is
# dropped from this build — the section paints with whoever answered — and
# never eats the whole section again. Must stay under _BUDGET_SECTION.
_BUDGET_TV_SOURCE = 8.0
_BUDGET_RECENT_LIB = 8.0
# fresh budget (s): what a synchronous rebuild (`?fresh=`) waits per section.
# Generous against what the sources really cost (Plex onDeck is ~300 ms) and
# bounded so a dead source can never turn a hard page load into a long wait:
# past it the answer carries the cache and the background finishes healing
# on the section's own, larger budget.
_FRESH_BUDGET = 5.0

_NOWON_CAP = 30          # a horizontal row stays a row, not a wall
_PLUGINS_CAP = 30        # same rule for the plugin shelves row
_PLUGINS_PER_SOURCE = 12  # rows each lending provider gets before the mix
_PLUGINS_ALL_CAP = 240   # the «see all» grid: a real browse, not a taste
_PLUGINS_ALL_PER_SOURCE = 30
_PLUGINS_ALL_TTL = 600.0  # the grid ages faster than the row: it's deeper
_RECENT_CAP = 20         # the contract's «top ~20»
_TRENDING_CAP = 40       # four TMDB lists of twenty, deduped

_TRENDING_KEY = "discover:trending:v3"   # KV prefix, one entry per language
_CHANS_KEY = "darrchans:{}"               # KV: each source's last known channels

_mem: dict[str, tuple[float, list[dict]]] = {}    # key -> (valid_until, items)
_refreshing: set[str] = set()                     # keys with a bg refresh on
_darr_locks: dict[int, asyncio.Lock] = {}         # one JWT refresh per source


# --- cache -------------------------------------------------------------------

async def _cached(key: str, ttl: float, budget: float, build, db: Session,
                  fresh: bool = False):
    """Items from the cache, building them the first time.

    `build(db)` is what hits the world outside (Plex, Dispatcharr, TMDB).
    While the entry is fresh the answer is the cache; when it went stale the
    stale answer goes out at once and the refresh happens in the background,
    so the home never pays for a slow source twice. A cold failure (or a
    timeout) is remembered as empty for _NEG_TTL: the section is absent for
    half a minute instead of every request queueing behind a dead host.

    `fresh=True` (a hard page load) skips all of that: the entry is rebuilt
    inline — the stale snapshot is not an answer when the caller asked for
    the truth — on _FRESH_BUDGET. If the build doesn't land in time the
    answer carries whatever the cache had (nothing on a cold miss) and the
    background refresh finishes healing with the section's full budget."""
    hit = _mem.get(key)
    now = time.time()
    if fresh:
        try:
            items = await asyncio.wait_for(build(db), _FRESH_BUDGET)
        except Exception as e:    # noqa: BLE001 — the page waits for no source
            log.warning("discover %s fresh rebuild: %s", key, _why(e))
            if key not in _refreshing:
                _refreshing.add(key)
                asyncio.create_task(_refresh(key, ttl, budget, build, hit))
            return hit[1] if hit else []
        _mem[key] = (now + (ttl if items else _NEG_TTL), items)
        return items
    if hit and now < hit[0]:
        return hit[1]
    if hit is not None:
        if key not in _refreshing:
            _refreshing.add(key)
            asyncio.create_task(_refresh(key, ttl, budget, build, hit))
        return hit[1]
    try:
        items = await asyncio.wait_for(build(db), budget)
    except Exception as e:        # noqa: BLE001 — an absent section beats a hung home
        log.warning("discover %s: %s", key, _why(e))
        items = []
    _mem[key] = (now + (ttl if items else _NEG_TTL), items)
    return items


async def _refresh(key: str, ttl: float, budget: float, build,
                   hit: tuple | None):
    """Background rebuild of a stale entry; the stale answer keeps serving
    when the world is still down (and nothing at all when the entry was
    cold — a fresh rebuild that timed out has no snapshot to fall back on)."""
    try:
        with Session(engine) as db:
            items = await asyncio.wait_for(build(db), budget)
        _mem[key] = (time.time() + (ttl if items else _NEG_TTL), items)
    except Exception as e:        # noqa: BLE001
        log.warning("discover %s refresh: %s", key, _why(e))
        _mem[key] = (time.time() + _NEG_TTL, hit[1] if hit else [])
    finally:
        _refreshing.discard(key)


async def _safe(coro):
    """Last net under the gather: one section dying is never the home's."""
    try:
        return await coro
    except Exception as e:        # noqa: BLE001
        log.warning("discover section failed: %s", _why(e))
        return []


async def _capped(coro, what: str, budget: float) -> list:
    """One source with its own clock, inside a section's build: a source that
    overruns is dropped from this build (the section paints with whoever
    answered) and says who was slow, with the exception's name so a mute
    TimeoutError still names itself in the log."""
    try:
        return await asyncio.wait_for(coro, budget)
    except Exception as e:        # noqa: BLE001 — one slow source is not the section's
        log.warning("discover %s skipped: %s", what, _why(e))
        return []


# --- helpers -------------------------------------------------------------------

def _poster(thumb, lib_id) -> str:
    """poster_url from a provider's thumb: absolute URLs (TMDB, plugin
    logos) travel as they are; Plex paths ride our image proxy, which is the
    only door the device has to the media server's pictures."""
    t = str(thumb or "")
    if t.startswith("http://") or t.startswith("https://"):
        return t
    if t.startswith("/") and lib_id:
        return f"/api/plex/image/{lib_id}?path={quote(t, safe='')}"
    return ""


def _hm(ts: float) -> str:
    """epoch → «21:30» in the server's local time (the picker's household)."""
    return datetime.fromtimestamp(ts).strftime("%H:%M") if ts else ""


def _iso_ts(s) -> float:
    """ISO instant (Z or offset) → epoch; 0.0 when it isn't one."""
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _tv_sources(db: Session) -> list[Source]:
    """Enabled Dispatcharr sources: the TV grids we know without plugins."""
    return db.exec(select(Source).where(Source.kind == "dispatcharr",
                                        Source.enabled == True)).all()  # noqa: E712


def _libraries(db: Session) -> list[Library]:
    return db.exec(select(Library)).all()


# --- cont: the watchlist that already existed ----------------------------------

_CONT_PLUGIN_CAP = 20        # a row stays a row: this many per lending plugin


async def cont_items(db: Session, user_id: int, lang: str) -> list[dict]:
    """«Continue watching» as section items: the very rows /api/watch/resume
    answers (same code path, same data), each with the play target and the
    position to resume from. Entries the device can't play (unknown prefixes,
    Dispatcharr VOD rows without a VOD target) are dropped, exactly as the
    picker drops them today. On top of them ride the plugin rows: every
    opted-in provider lends its VOD ledger (what was played HERE under
    `plugin:{provider}:` — the plugin's `continue_watching` checkbox, on by
    default), and the ones with hub sections lend additionally the apartados
    that declare `discover: true`, coexisting with Plex and whatever the row
    already had; the newest signal first, the plugin's own order for what
    carries no timestamp of its own."""
    from .routers.watch import resume_items
    entries, plugin = await asyncio.gather(resume_items(db, user_id, lang),
                                           _plugin_cont(db, user_id))
    out: list[tuple[float, int, dict]] = []
    for e in entries:
        if e["source"] == "plex" and e.get("lib_id") and e.get("rating_key"):
            target = {"kind": "plex", "lib_id": e["lib_id"],
                      "rating_key": e["rating_key"]}
        elif e["source"] == "file" and e.get("src_id") and e.get("path"):
            target = {"kind": "file", "src_id": e["src_id"], "path": e["path"]}
        else:
            continue
        item = {"title": e["title"], "subtitle": _cont_subtitle(e),
                "poster_url": _poster(e.get("thumb"), e.get("lib_id")),
                "action": {"type": "play", "target": target,
                           "start": int(e.get("position") or 0)}}
        # the web opens every click on a full-screen card (the picker ignores
        # this extra field): the library item page, which plays Plex copies and
        # files alike and asks resume/from-zero on its own
        page = _resume_page(db, e)
        if page:
            item["detail"] = page
        dur = int(e.get("duration") or 0)
        if dur > 0:
            item["progress"] = round(min(1.0, int(e.get("position") or 0) / dur), 3)
        # the web row keeps its per-card actions (mark seen, hide from row):
        # they work on the resume identity, so it travels with the item.
        # The touch picker ignores these extra fields — the contract's four
        # keys are untouched.
        item["item_key"] = e.get("item_key") or ""
        item["kind"] = e.get("kind") or ""
        item["provider"] = e.get("provider") or ""
        item["duration"] = dur
        out.append((_iso_ts(e["updated"]), 0, item))
    # the plugin rows merge by freshness: a YouTube video left half-way two
    # minutes ago rides ahead of last week's Plex movie, and what the plugin
    # lists without any local timestamp keeps the plugin's own order at the
    # foot of the row (stable sort: equal keys keep arrival order)
    out += [(ts, 1, item) for ts, item in plugin]
    out.sort(key=lambda x: (-x[0], x[1]))
    return [item for _, _, item in out]


async def _plugin_cont(db: Session, user_id: int) -> list[tuple[float, dict]]:
    """The plugin rows of «Continue watching». Every opted-in provider lends
    its VOD ledger — what was played HERE under `plugin:{provider}:` — so a
    Movistar or Pluto movie left half-way rides in the row without the
    plugin doing a thing (the plugin opts out with `continue_watching =
    False`, docs/plugins.md). A provider that also declares hub sections is
    asked for the apartados wearing `discover: true` — the plugin's own
    checkbox (va-yt's `continuar-viendo`): with it ON, its «Continuar
    viendo» lends its rows on top, the provider's truth for what was watched
    out there. Live refs (`live:`) never ride: the row is VOD only. Every
    provider runs on its own clock: a crawling portal loses its seat
    in this build, not the row."""
    jobs = [_capped(_plugin_cont_source(db, user_id, p),
                    f"cont plugin «{p['id']}»", _BUDGET_TV_SOURCE)
            for p in registry.cont_sources()]
    out: list[tuple[float, dict]] = []
    for rows in await asyncio.gather(*jobs):
        out += rows
    return out


async def _plugin_cont_source(db: Session, user_id: int,
                              p: dict) -> list[tuple[float, dict]]:
    provider = str(p["id"])
    announced: list[dict] = []
    if p.get("has_sections"):
        # the hub contract is optional: a plain VOD plugin lends its ledger
        # without ever being asked for sections
        try:
            secs = await registry.sections(provider)
        except Exception as e:        # noqa: BLE001 — a quiet plugin this round
            log.debug("discover cont %s: sections failed (%s)", provider, _why(e))
            secs = []
        sids = [str(s["id"]) for s in secs
                if isinstance(s, dict) and s.get("id") and s.get("discover")]
        for sid in sids:
            try:
                announced += await asyncio.wait_for(
                    registry.section(provider, sid, _CONT_PLUGIN_CAP),
                    _BUDGET_TV_SOURCE) or []
            except Exception as e:    # noqa: BLE001 — the ledger below still rides
                log.warning("discover cont %s/%s skipped: %s",
                            provider, sid, _why(e))
    rows = _plugin_cont_rows(db, user_id, p, announced)
    await _fill_posters(db, user_id, provider, rows)
    return rows


def _is_live_ref(ref: str) -> bool:
    """The plugins' shared convention for directos: va-tve and va-pluto key
    their live channels `live:…`. The cont row is VOD only, and the ledger
    can't tell live from VOD on its own (a live watch heartbeats like any
    other playback), so the ref's own prefix is the tell."""
    return ref.startswith("live:")


def _plugin_cont_rows(db: Session, user_id: int, p: dict,
                      announced: list[dict]) -> list[tuple[float, dict]]:
    """One provider's rows in the cont shape: the announced items merged with
    VA's own ledger (the larger of the two wins — the owner's pact), and the
    videos watched HERE that the apartado doesn't list yet riding on their
    own: «visto también aquí» even while the provider hasn't marked a thing.
    A video finished HERE is out of the row (watched is watched), and so is
    everything the user removed from it (POST /watch/hide) until there's
    progress newer than the removal."""
    from .routers.watch import _hidden_map
    provider = str(p["id"])
    name = str(p.get("plugin") or p.get("title") or provider)
    hidden = _hidden_map(db, user_id)
    out: list[tuple[float, dict]] = []
    seen: set[str] = set()
    for it in announced:
        if not isinstance(it, dict) or not it.get("ref"):
            continue
        ref = str(it["ref"])
        if _is_live_ref(ref):
            continue                # VOD only: a direct never rides the row
        key = watch_mod.plugin_key(provider, ref)
        title = str(it.get("title") or "")
        if not title or key in seen:
            continue
        seen.add(key)
        row = db.get(WatchState, (user_id, key))
        if row and row.completed:
            continue            # watched HERE: out, however the provider lists it
        ts = row.updated_at.timestamp() if row else 0.0
        if hidden.get(key, -1) >= ts:
            continue            # removed from the row; nothing newer to answer with
        dur = (int(it.get("duration") or 0)
               or int(it.get("duration_ms") or 0) // 1000)
        # a section that lists its rows without art (va-yt's continue) borrows
        # the ledger's: the poster the player carried once is worth keeping
        poster = str(it.get("poster") or "") or (row.thumb if row else "")
        pct, sec = watch_mod.merged_progress(row, it.get("progress_pct"),
                                             it.get("resume_seconds"), dur)
        item = _plugin_cont_item(p, provider, name, ref, key, title,
                                 str(it.get("channel") or it.get("program") or ""),
                                 poster, dur, pct, sec,
                                 (row.kind if row else "movie"))
        out.append((ts, item))
    for w in db.exec(select(WatchState).where(
            WatchState.user_id == user_id,
            WatchState.item_key.like(f"{watch_mod.PLUGIN_PREFIX}%"))).all():
        parts = watch_mod.plugin_key_parts(w.item_key)
        if not parts or parts[0] != provider or w.item_key in seen:
            continue
        if _is_live_ref(parts[1]):
            continue            # VOD only: the live heartbeats stay out
        if w.completed or w.position_s < 30:
            continue
        if w.duration_s and w.position_s >= w.duration_s - 120:
            continue            # nearly-finished counts as watched (row's rule)
        ts = w.updated_at.timestamp()
        if hidden.get(w.item_key, -1) >= ts:
            continue
        pct, sec = watch_mod.merged_progress(w, 0, 0, w.duration_s)
        item = _plugin_cont_item(p, provider, name, parts[1], w.item_key,
                                 w.title or parts[1], name, w.thumb,
                                 w.duration_s, pct, sec, w.kind)
        out.append((ts, item))
    return out


_CONT_POSTERS = 3          # plugin cards asked per provider per row build
_CONT_POSTER_WAIT = 2.0    # s each card gets on the row's own clock
_poster_asks: set[tuple] = set()    # (user, item_key) with a bg ask running


async def _fill_posters(db: Session, user_id: int, provider: str,
                        rows: list[tuple[float, dict]]) -> None:
    """Ledger rows without cover art ask the plugin's card once for a poster:
    the answer is written back to the ledger row itself, so the ask happens
    once per item ever and the art survives even if the provider forgets it.
    A card that answers within the row's two seconds fills this build; a slow
    one (va-yt's first cold lookup takes seconds) is not cancelled on the
    clock — it finishes in the background and the next rebuild paints it. A
    provider without a card just keeps the row bare."""
    missing = [it for _, it in rows if not it.get("poster_url")][:_CONT_POSTERS]
    for it in missing:
        ref = it["action"]["target"]["ref"]
        try:
            card = await asyncio.wait_for(registry.detail(provider, ref),
                                          _CONT_POSTER_WAIT)
        except asyncio.TimeoutError:
            _ask_poster_bg(user_id, provider, ref, it["item_key"])
            continue
        except Exception:     # noqa: BLE001 — bare row this round, nothing more
            continue
        poster = str((card or {}).get("poster") or "")
        if not poster:
            continue
        it["poster_url"] = poster
        w = db.get(WatchState, (user_id, it["item_key"]))
        if w and not w.thumb:
            w.thumb = poster
            db.add(w)
    db.commit()


def _ask_poster_bg(user_id: int, provider: str, ref: str, item_key: str) -> None:
    """One background card lookup per item: the row's clock already ran out,
    but the provider's answer is worth keeping for the next rebuild."""
    key = (user_id, item_key)
    if key in _poster_asks:
        return
    _poster_asks.add(key)
    asyncio.get_running_loop().create_task(_poster_bg(key, provider, ref))


async def _poster_bg(key: tuple, provider: str, ref: str) -> None:
    user_id, item_key = key
    try:
        card = await registry.detail(provider, ref)
        poster = str((card or {}).get("poster") or "")
        if poster:
            with Session(engine) as db:
                w = db.get(WatchState, (user_id, item_key))
                if w and not w.thumb:
                    w.thumb = poster
                    db.add(w)
                    db.commit()
    except Exception as e:    # noqa: BLE001 — the row simply stays bare
        log.debug("discover cont %s: background poster ask failed (%s)",
                  provider, _why(e))
    finally:
        _poster_asks.discard(key)


def _plugin_cont_item(p: dict, provider: str, name: str, ref: str, key: str,
                      title: str, subtitle: str, poster: str, dur: int,
                      pct: int | None, sec: int | None, kind: str) -> dict:
    """One plugin row in the cont contract's shape: the picker plays it with
    the plain plugin target and its resume start; the web opens the plugin's
    own ficha (extra fields the picker ignores) and badges the card with the
    plugin that streams it."""
    item = {"title": title, "subtitle": subtitle, "poster_url": poster,
            "action": {"type": "play",
                       "target": {"kind": "plugin", "provider": provider,
                                  "ref": ref},
                       "start": int(sec or 0)},
            "detail": {"page": "plugin", "plugin": str(p.get("plugin_id") or ""),
                       "provider": provider, "ref": ref,
                       **({"rs": int(sec)} if sec else {})},
            "source": "plugin", "source_name": name,
            "item_key": key, "kind": kind or "movie", "provider": "plugin",
            "duration": int(dur or 0)}
    if pct:
        item["progress"] = round(min(1.0, pct / 100), 3)
    return item


def _cont_subtitle(e: dict) -> str:
    if e.get("kind") == "episode" and e.get("show"):
        s, ep = e.get("season"), e.get("ep")
        if s is not None and ep is not None:
            return f"{e['show']} · S{s}E{ep}"
        return e["show"]
    return e.get("year") or ""


def _resume_page(db: Session, e: dict) -> dict | None:
    """A resume entry → the full-screen card the web should open. Plex rows
    carry the rating key to open (movie or show: the item page handles both,
    exactly what the old popup did). File rows carry a source and a relative
    path; the file library's rating key is just that path encoded, so the
    same page takes them once we find the library that walks the source.
    Without a page (path unknown to any library) the web keeps its fallback."""
    if e["source"] == "plex" and e.get("rating_key"):
        return {"page": "movie", "lib": e["lib_id"], "key": e["rating_key"]}
    rel = e.get("path") or ""
    if not rel:
        return None
    lib_id = e.get("lib_id")
    if not lib_id:
        for lib in _libraries(db):
            try:
                if fslib.is_fs(db, lib) and \
                        fslib._source(db, lib).id == e.get("src_id"):
                    lib_id = lib.id
                    break
            except Exception:      # noqa: BLE001 — source deleted: next library
                continue
    if not lib_id:
        return None
    return {"page": "movie", "lib": lib_id, "key": fslib.enc("f", rel)}


# --- plugins: the shelves every hub provider lends ---------------------------------

async def _plugin_shelf(p: dict, limit: int = _PLUGINS_PER_SOURCE) -> list[dict]:
    """One provider's showcase for the plugins row: its featured hub apartado
    (the section that marks itself `popular`, else the `main` tab the Plugins
    hub opens first, else the first declared), in the discover item shape. The web opens every click on the plugin's own ficha
    (the same `detail` the cont row's plugin items carry); the picker plays
    the plain plugin target, as it already does for lent cont rows. A
    provider that's slow, off or silent this round simply doesn't contribute.
    The lending section may say `showcase: false` (the owner, 27-dic: «quiero
    que ahí aparezca lo que yo quiero») — a plugin whose main tab is a feed,
    not a showcase, keeps its posters out of the row until its owner says
    otherwise."""
    provider = str(p["id"])
    name = str(p.get("plugin") or p.get("title") or provider)
    try:
        secs = await registry.sections(provider)
    except Exception as e:        # noqa: BLE001 — a quiet provider this round
        log.debug("discover plugins %s: sections failed (%s)", provider, _why(e))
        return []
    # the showcase is the provider's featured shelf: a section may mark
    # itself `popular` — the common name for «what this service wants
    # watched», whatever it's called at origin (Movistar's «Tendencias» is
    # popular here). Without one, the main hub apartado lends its shelf.
    featured = next((s for s in secs
                     if isinstance(s, dict) and s.get("id") and s.get("popular")),
                    None)
    main = next((s for s in secs
                 if isinstance(s, dict) and s.get("id") and s.get("main")), None)
    sec = featured or main or next((s for s in secs
                                    if isinstance(s, dict) and s.get("id")), None)
    if not sec or sec.get("showcase") is False:
        return []
    sid = str(sec["id"])
    try:
        items = await asyncio.wait_for(
            registry.section(provider, sid, limit),
            _BUDGET_TV_SOURCE) or []
    except Exception as e:        # noqa: BLE001 — the row paints without it
        log.warning("discover plugins %s/%s skipped: %s", provider, sid, _why(e))
        return []
    out = []
    for it in items:
        if not isinstance(it, dict) or not it.get("ref"):
            continue
        ref = str(it["ref"])
        if _is_live_ref(ref):
            continue              # the shelf row is VOD: live has its own row
        title = str(it.get("title") or "")
        if not title:
            continue
        out.append({"title": title,
                    "subtitle": name,
                    "poster_url": str(it.get("poster") or ""),
                    "action": {"type": "play",
                               "target": {"kind": "plugin", "provider": provider,
                                          "ref": ref},
                               "start": 0},
                    "detail": {"page": "plugin",
                               "plugin": str(p.get("plugin_id") or ""),
                               "provider": provider, "ref": ref},
                    "source": "plugin", "source_name": name})
    return out


def _plugin_row(db: Session, per_source: int, cap: int):
    """The build behind the streaming row and its «see all» grid: every
    lending provider's showcase interleaved round-robin so one showcase can't
    monopolise the row (the nowon rule). Providers without sections — plain
    search plugins — have no showcase to lend and stay out: the hub
    declaration is the opt-in (and the section's own `showcase: false` the
    opt-out — the owner, 27-dic: «quiero que ahí aparezca lo que yo quiero»)."""
    async def build(_db):
        shelves = await asyncio.gather(*(_capped(_plugin_shelf(p, per_source),
                                                 f"plugins shelf «{p['id']}»",
                                                 _BUDGET_TV_SOURCE)
                                         for p in registry.section_sources()))
        out, i = [], 0
        while True:
            took = False
            for sh in shelves:
                if i < len(sh):
                    out.append(sh[i])
                    took = True
            if not took:
                break
            i += 1
        return out[:cap]
    return build


async def plugins_items(db: Session, lang: str) -> list[dict]:
    """The home's streaming row: a taste of every lending shelf."""
    return await _cached(f"plugins:{lang}", _PLUGINS_TTL, _BUDGET_PLUGINS,
                          _plugin_row(db, _PLUGINS_PER_SOURCE, _PLUGINS_CAP), db)


async def plugins_all(db: Session, lang: str) -> list[dict]:
    """The full grid behind the row's «see all» (the owner, 27-dic): the same
    lending, deeper — every provider lends a whole page and the grid holds
    what a real browse is worth. Its own cache: the row answers from its
    taste, the grid from its depth."""
    return await _cached(f"plugins-all:{lang}", _PLUGINS_ALL_TTL,
                         _BUDGET_PLUGINS_ALL,
                         _plugin_row(db, _PLUGINS_ALL_PER_SOURCE,
                                      _PLUGINS_ALL_CAP), db)


def invalidate() -> None:
    """A plugin or provider just changed state: every cached row may still be
    holding its items, and the owner's rule is that a turned-off provider
    leaves no trace to click. The rebuilds are cheap next to a stale home."""
    _mem.clear()


def _provider_dead(it: dict, live: set[str]) -> bool:
    """True when the item plays through a plugin provider that is no longer
    live (off, disabled, failed): the cached rows get filtered against the
    living at answer time, so the trace dies with the switch, not with the
    cache's age."""
    tgt = (it.get("action") or {}).get("target") or {}
    return (tgt.get("kind") == "plugin"
            and str(tgt.get("provider") or "") not in live)


# --- nowon: what every channel is airing right now ------------------------------

def _nowon_quotas(sizes: list[int], cap: int) -> list[int]:
    """Each source's share of the row: proportional to its channel count with
    a minimum of 1 (the owner: 90+10 channels with a cap of 30 is 27/3 — the
    small source neither takes half the row nor vanishes from it). Rounding
    and the minimums are reconciled after: overshoot comes off the biggest
    quotas (the big sources pay for the small ones' seat), undershoot goes to
    the sources that still have channels to spare."""
    total = sum(sizes)
    quotas = [max(1, cap * n // total) for n in sizes]
    while sum(quotas) > cap:
        j = max(range(len(quotas)), key=lambda j: quotas[j])
        if quotas[j] <= 1:
            break                   # everyone at the minimum: nothing to trim
        quotas[j] -= 1
    while sum(quotas) < cap:
        spare = [j for j in range(len(quotas)) if quotas[j] < sizes[j]]
        if not spare:
            break                   # nobody has more channels to give
        quotas[max(spare, key=lambda j: sizes[j])] += 1
    return quotas


async def nowon_items(db: Session, lang: str) -> list[dict]:
    """One «now» per channel: Dispatcharr's stored guide (a DB read, so the
    section survives Dispatcharr being down as long as the channel names are
    known) plus the live channels plugins provide (teleonline first, the
    plugin's own EPG as fallback). Tap plays the channel live, the same
    target the channel list uses today. Absent when no source brings any
    channel. Each source is sampled at random inside a quota proportional to
    its channel count (minimum 1), so a big IPTV grid neither erases the
    plugin channels nor shares the row with them in halves, and no source
    always shows the same head of the list.

    Every source runs concurrently on its own clock (_BUDGET_TV_SOURCE): a
    slow one is dropped from this build and the row paints with the rest —
    one crawling portal must never take the whole section down again."""
    jobs = [_capped(_darr_nowon(db, s), f"nowon dispatcharr «{s.name}»",
                    _BUDGET_TV_SOURCE) for s in _tv_sources(db)]
    for p in registry.browsable():
        if p.get("media") not in ("", "tv"):
            continue
        jobs.append(_capped(_plugin_nowon(db, p),
                            f"nowon plugin «{p.get('id')}»",
                            _BUDGET_TV_SOURCE))
    groups: list[list[dict]] = []
    for g in await asyncio.gather(*jobs):
        if g:
            groups.append(g)
    # proportional quotas (owner): a 90-channel IPTV grid and a 10-channel
    # plugin must not split the row in halves — each source gets its share
    # of the cap by channel count (90+10 with a cap of 30 → 27/3), with a
    # minimum of 1 so every source is represented. The random rides INSIDE
    # each quota: shuffle the group and take its head — sampling without
    # replacement, stable within one answer (one built list, served from the
    # section's cache) and re-mixed on every section refresh. A channel
    # already in the row doesn't ride again from a second source (same title,
    # one slot) and the skipped slot refills from the same source, so the
    # proportions survive the dedup.
    # TODO(favorites): channels the user favorited will ride first, ahead of
    # the sample — the favorite concept doesn't reach live channels yet.
    quotas = _nowon_quotas([len(g) for g in groups], _NOWON_CAP)
    seen: set[str] = set()
    picks: list[list[dict]] = []
    for g, q in zip(groups, quotas):
        random.shuffle(g)
        take: list[dict] = []
        for item in g:
            if len(take) == q:
                break
            key = (item.get("title") or "").strip().lower()
            if key and key in seen:
                continue            # same program on two sources: one slot
            seen.add(key)
            take.append(item)
        picks.append(take)
    # spread the picks through the row instead of clumping them by source:
    # pick k of a q-pick source rides at relative position k/q (ties broken
    # at random), so the small source sprinkles across the row and the faces
    # still alternate at a glance.
    tagged = [(k / len(take), random.random(), item)
              for take in picks if take
              for k, item in enumerate(take)]
    tagged.sort(key=lambda t: (t[0], t[1]))
    return [item for _, _, item in tagged][:_NOWON_CAP]


async def _darr_nowon(db: Session, s: Source) -> list[dict]:
    """The source's channels with their current airing, by channel id."""
    try:
        chans = {c["id"]: c for c in await _darr_channels(db, s)}
    except Exception as e:        # noqa: BLE001 — names unknown: this source waits
        log.warning("discover nowon %s: no channel names (%s)", s.name, _why(e))
        chans = {}
    now = time.time()
    cur: dict[int, Airing] = {}
    for a in db.exec(select(Airing).where(
            Airing.source_id == s.id, Airing.start <= now,
            Airing.end > now)).all():
        # the grid readjusts hours: on an overlap the latest start wins
        if a.channel_id not in cur or a.start > cur[a.channel_id].start:
            cur[a.channel_id] = a
    out = []
    for cid, a in sorted(cur.items()):
        c = chans.get(cid)
        if not c or not a.title:
            continue              # no name without Dispatcharr: nothing to show
        sub = str(c.get("name") or "")
        if a.end:
            sub = f"{sub} · {_hm(a.end)}".strip(" ·")
        out.append({"title": a.title, "subtitle": sub,
                    "poster_url": (f"/api/darr/{s.id}/logo/{c['logo_id']}"
                                   if c.get("logo_id") else ""),
                    # the web opens the airing's full-screen card (Play on
                    # lives there); the picker taps straight to live as always
                    "detail": {"page": "airing", "src": s.id,
                               "channel": cid, "start": int(a.start)},
                    "action": {"type": "play",
                               "target": {"kind": "darr", "src_id": s.id,
                                          "channel_id": cid}},
                    # the web badges the card with its broadcaster (optional
                    # extra fields: the picker ignores them)
                    "source": "dispatcharr", "source_name": "Dispatcharr"})
    return out


async def _darr_channels(db: Session, s: Source) -> list[dict]:
    """Channel names/numbers/logos of a Dispatcharr source (the JWT may have
    expired: refresh and retry once, like the channel list does).

    The refresh is single-flight per source: the JWT dies every half hour and
    two section builds racing after the same expiry both used to POST
    /accounts/token/ — Dispatcharr answers 429 to the loser and that build
    lost every Dispatcharr channel from its row (seen live 2026-12-14).

    A good answer is remembered in KV: when Dispatcharr is down or still
    rate-limiting the token endpoint, nowon keeps painting its channels from
    the last known names (the guide already lives in the DB) instead of
    dropping the whole source from the row and leaving it to one plugin."""
    try:
        chans = await _darr_channels_live(db, s)
    except Exception as e:        # noqa: BLE001 — stale names beat no names
        stale = db.get(KV, _CHANS_KEY.format(s.id))
        if not stale:
            raise
        log.warning("discover nowon %s: %s — answering with the last known "
                    "channels", s.name, _why(e))
        try:
            return json.loads(stale.value)
        except ValueError:
            raise e
    kv_put(db, _CHANS_KEY.format(s.id), json.dumps(chans))
    return chans


async def _darr_channels_live(db: Session, s: Source) -> list[dict]:
    cfg = json.loads(s.config_json or "{}")
    try:
        return await dispatcharr.list_channels(cfg["url"], cfg["token"])
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
    async with _darr_locks.setdefault(s.id, asyncio.Lock()):
        db.refresh(s)                   # a parallel refresh may have won
        cfg = json.loads(s.config_json or "{}")
        try:
            return await dispatcharr.list_channels(cfg["url"], cfg["token"])
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 401:
                raise
            tok, cfg = await dispatcharr.refresh_token(cfg)
            s.config_json = json.dumps(cfg)
            db.add(s)
            db.commit()
            return await dispatcharr.list_channels(cfg["url"], tok)


async def _plugin_nowon(db: Session, p: dict) -> list[dict]:
    """The «now» of one live provider: teleonline (the national grid, a local
    read with clean titles) wins when it knows the channel; the plugin's own
    EPG (Spanish wire keys: titulo/inicio/fin) is the fallback. A lazy plugin
    just doesn't contribute this round."""
    from .settings import current as cur_settings
    tele_on = bool(cur_settings().get("teleEpgEnabled", True))
    try:
        browsed = await registry.browse(p["id"], None, 100)
    except Exception as e:    # noqa: BLE001 — the plugin is quiet this minute
        log.debug("discover nowon %s: %s", p["id"], _why(e))
        return []
    group = []
    for it in browsed or []:
        if not it.get("live") or not it.get("ref"):
            continue
        name = str(it.get("channel") or it.get("title") or "")
        if not name:
            continue
        title, end = "", 0.0
        if tele_on:
            prog = (teleonline.now_next(db, name) or {}).get("now") or {}
            title = str(prog.get("title") or "")
            end = _iso_ts(prog.get("end"))
        if not title:
            prog = (it.get("epg") or {}).get("now") or {}
            title = str(prog.get("titulo") or "")
            end = _iso_ts(prog.get("fin"))
        if not title:
            continue
        group.append({"title": title,
                      "subtitle": f"{name} · {_hm(end)}" if end else name,
                      "poster_url": str(it.get("poster") or ""),
                      "action": {"type": "play",
                                 "target": {"kind": "plugin",
                                            "provider": p["id"],
                                            "ref": str(it["ref"])}},
                      # the web badges the card with the plugin that streams
                      # the channel (optional extra: the picker ignores it)
                      "source": "plugin",
                      "source_name": str(p.get("plugin") or p.get("title")
                                         or p["id"])})
    return group


# --- recent: the newest additions across every library ---------------------------

async def recent_items(db: Session, lang: str) -> list[dict]:
    """The newest additions of every configured library (Plex, local/NFS/CIFS
    and Dispatcharr VOD all answer /api/libraries/{id}/items semantics; there
    is no other media-server kind yet — when Jellyfin arrives it will feed
    this through its own items adapter). Merged by addition date, top 20; a
    library that doesn't answer is skipped, never fatal. Absent when there
    aren't libraries."""
    darrvod.ensure_libs(db)
    libs = _libraries(db)
    if not libs:
        return []
    # every library on its own clock: a hung Plex paints the row with the
    # libraries that answered instead of losing the section
    pages = await asyncio.gather(
        *(_capped(_recent_page(db, lib, lang), f"recent library {lib.id}",
                  _BUDGET_RECENT_LIB) for lib in libs))
    pool: list[tuple[float, dict]] = []
    for p in pages:
        pool += p
    pool.sort(key=lambda t: -t[0])
    return [it for _, it in pool[:_RECENT_CAP]]


async def _recent_page(db: Session, lib: Library, lang: str) -> list[tuple[float, dict]]:
    """One library's newest items as (added_epoch, item); empty on any
    failure (the library is simply not represented this round)."""
    res: dict = {}
    try:
        if fslib.is_fs(db, lib):
            res = await run_in_threadpool(fslib.items, lib.id, 0,
                                          _RECENT_CAP, "addedAt:desc", None, lang)
        elif darrvod.is_darr(db, lib):
            res = await darrvod.items(db, lib, 0, _RECENT_CAP,
                                      "addedAt:desc", None, lang)
        else:
            cfg = json.loads(lib.config_json or "{}")
            if not cfg.get("base") or not cfg.get("access_token"):
                return []
            from .routers.plex import client_id
            res = await plex.list_items(cfg["base"], cfg["access_token"],
                                        client_id(), lib.source_key,
                                        start=0, size=_RECENT_CAP,
                                        sort="addedAt:desc")
    except Exception as e:        # noqa: BLE001 — one dead library, one less page
        log.debug("discover recent: library %s skipped (%s)", lib.id, _why(e))
        return []
    out = []
    for it in res.get("items") or []:
        item = _recent_item(lib, it)
        if item:
            out.append((_added_ts(it), item))
    return out


def _recent_item(lib: Library, it: dict) -> dict | None:
    """A grid item → a section row. The play target follows the item's real
    origin: files carry `_fs`, Dispatcharr VOD `_darr`, Plex is the rest.
    The same origin travels as `source`/`source_name` so the web can badge
    the card with where the copy really lives (optional extra: the picker
    ignores those fields)."""
    title = str(it.get("title") or "")
    if not title:
        return None
    fs = it.get("_fs")
    darr = it.get("_darr")
    if fs:
        target = {"kind": "file", "src_id": fs["src"], "path": fs["path"]}
        source, source_name = "local", "Local"
    elif darr:
        target = {"kind": "darrvod", "src_id": darr["src"],
                  "ctype": darr.get("ctype") or "movie",
                  "uuid": darr.get("uuid")}
        source, source_name = "dispatcharr", "Dispatcharr"
    elif it.get("ratingKey"):
        target = {"kind": "plex", "lib_id": lib.id,
                  "rating_key": str(it["ratingKey"])}
        source, source_name = "plex", "Plex"
    else:
        return None
    item = {"title": title, "subtitle": str(it.get("year") or "")[:4],
            "poster_url": _poster(it.get("thumb"), lib.id),
            "source": source, "source_name": source_name,
            "action": {"type": "play", "target": target, "start": 0}}
    # the web opens every click on a full-screen card (the picker ignores
    # this extra field): the item's own library page. An episode opens its
    # show (the grandparent's key); a show opens the series page.
    kind = str(it.get("type") or it.get("kind") or "")
    if kind == "episode":
        show_rk = str(it.get("grandparentRatingKey") or "")
        if show_rk:
            item["detail"] = {"page": "series", "lib": lib.id, "key": show_rk}
    elif it.get("ratingKey"):
        item["detail"] = {"page": "series" if kind == "show" else "movie",
                          "lib": lib.id, "key": str(it["ratingKey"])}
    return item


def _added_ts(it: dict) -> float:
    """`addedAt` normalized to epoch seconds: Plex and the file walk store
    seconds, Dispatcharr VOD milliseconds."""
    try:
        v = float(it.get("addedAt") or 0)
    except (TypeError, ValueError):
        return 0.0
    return v / 1000.0 if v > 1e11 else v


# --- trending: TMDB trends and premieres ------------------------------------------

def _trending_fresh(lang: str) -> list[dict]:
    """The four TMDB lists, trends first then premieres, deduped by
    (kind, id). Titles come in the user's language (the metadata client
    handles it) and so does the subtitle: the TMDB date at the precision
    TMDB really has — «16 de marzo de 2027» when the day is known, «marzo
    de 2027» when it stops at the month, «2027» when it never leaves the
    year (the year is what a premiere label is made of; airing series get
    their season label on top, below). The web home opens the TMDB card
    (tmdb_kind/tmdb_id travel for it); the picker still taps the plain
    search, which lands on whatever the user actually has."""
    out: list[dict] = []
    seen: set[tuple] = set()
    for path, kind in (("/trending/movie/week", "movie"),
                       ("/trending/tv/week", "tv"),
                       ("/movie/upcoming", "movie"),
                       ("/tv/on_the_air", "tv")):
        data = metadata._tmdb(path, {}, lang) or {}
        for x in data.get("results") or []:
            tid = x.get("id")
            title = str(x.get("title") or x.get("name") or "")
            if not tid or not title or (kind, tid) in seen:
                continue
            seen.add((kind, tid))
            raw = x.get("release_date") or x.get("first_air_date") or ""
            when = metadata.tmdb_date(raw, lang)
            if not when:
                # no date at all: the kind label at least says what the card is
                kind_label = "Movie" if kind == "movie" else "Series"
                when = f"{str(raw)[:4]} · {kind_label}".strip(" ·")
            out.append({"title": title,
                        "subtitle": when,
                        "poster_url": metadata._img(x.get("poster_path"), "w500"),
                        "tmdb_kind": kind, "tmdb_id": int(tid),
                        "action": {"type": "search", "query": title}})
    out = out[:_TRENDING_CAP]
    _enrich_tv_seasons(out, lang)
    return out


def _tv_season_label(tid: int, lang: str) -> str:
    """«T5 · 2025» for one series: the season of the last episode aired (or
    the season count when nothing has aired yet) and the year of that
    episode. '' when TMDB doesn't tell us anything useful — a premiere with
    nothing aired yet keeps its date subtitle, which is the honest thing
    to say about a show that hasn't started."""
    try:
        d = metadata._tmdb(f"/tv/{tid}", {}, lang) or {}
    except Exception as e:      # noqa: BLE001 — the plain «year · Series» stays
        log.debug("discover trending: tv/%s detail failed (%s)", tid, _why(e))
        return ""
    ep = d.get("last_episode_to_air") or {}
    season = ep.get("season_number") or d.get("number_of_seasons")
    if not season:
        return ""
    year = str(ep.get("air_date") or d.get("first_air_date") or "")[:4]
    return f"T{season} · {year}".strip(" ·")


def _enrich_tv_seasons(items: list[dict], lang: str) -> None:
    """Series say which season they're on: a show that started in 2006 and
    is trending with its premiere date under its poster reads like a
    brand-new release, so every tv item that has episodes aired gets a
    «T5 · 2025» label from its TMDB detail. One call per series, in
    parallel, on a build that lives on a 12 h disk cache — the home never
    pays for it twice. A series whose detail fails (or that hasn't aired
    anything: a premiere) keeps its date subtitle."""
    tv = [it for it in items if it.get("tmdb_kind") == "tv"]
    if not tv:
        return
    with ThreadPoolExecutor(max_workers=6) as ex:
        labels = list(ex.map(lambda it: _tv_season_label(it["tmdb_id"], lang), tv))
    for it, label in zip(tv, labels):
        if label:
            it["subtitle"] = label


async def trending_items(db: Session, lang: str, fresh: bool = False) -> list[dict]:
    """TMDB trends and premieres, cached on disk (KV) for twelve hours per
    language: the list is the same for every device and TMDB doesn't deserve
    more. Without a TMDB key the section doesn't exist; with TMDB down the
    stale cache keeps serving — and with neither, nothing. With `fresh` the
    disk cache is treated as stale: the row is rebuilt now, same budget and
    the same stale fallback if TMDB doesn't answer."""
    if not metadata.tmdb_configured():
        return []
    ck = f"{_TRENDING_KEY}:{metadata._lang_chain(lang)}"
    stale: list[dict] = []
    r = db.get(KV, ck)
    if r:
        try:
            blob = json.loads(r.value)
            stale = blob.get("data") or []
            if not fresh and blob.get("fresh", 0) > time.time() - _TRENDING_TTL:
                return stale
        except ValueError:
            pass
    try:
        items = await asyncio.wait_for(
            run_in_threadpool(_trending_fresh, lang), _BUDGET_TRENDING)
    except Exception as e:        # noqa: BLE001 — the stale cache beats a hung home
        log.warning("discover trending: %s", _why(e))
        return stale
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": items}))
    return items


# --- the assembled home -------------------------------------------------------------

_SECTION_IDS = ("cont", "plugins", "nowon", "recent", "trending")


def parse_fresh(spec: str) -> set[str]:
    """Which sections the caller wants rebuilt now (`?fresh=cont,nowon`).
    `all` takes every section; unknown names are ignored — a typo must never
    turn a hard refresh into a cold build of the whole home."""
    want = {s.strip().lower() for s in spec.split(",") if s.strip()}
    if "all" in want:
        return set(_SECTION_IDS)
    return want & set(_SECTION_IDS)


async def sections(db: Session, user_id: int, lang: str,
                   fresh: frozenset[str] | set[str] = frozenset()) -> list[dict]:
    """The picker home: cont (if not empty) → plugins (if any hub provider
    lends a shelf) → nowon (if there's TV) → recent (if there are libraries) →
    trending (if TMDB answered), in that order. Built concurrently; a section
    that fails or has nothing is absent, so a broken source never blocks the
    home. The sections named in `fresh` are rebuilt synchronously instead of
    answering from the cache (a hard page load); the rest ride the cached
    path."""
    cont, plugins, nowon, recent, trending = await asyncio.gather(
        _safe(_cached(f"cont:{user_id}:{lang}", _CONT_TTL, _BUDGET_CONT,
                      lambda d: cont_items(d, user_id, lang), db,
                      fresh="cont" in fresh)),
        _safe(_cached(f"plugins:{lang}", _PLUGINS_TTL, _BUDGET_PLUGINS,
                      lambda d: plugins_items(d, lang), db,
                      fresh="plugins" in fresh)),
        _safe(_cached(f"nowon:{lang}", _NOWON_TTL, _BUDGET_SECTION,
                      lambda d: nowon_items(d, lang), db,
                      fresh="nowon" in fresh)),
        _safe(_cached(f"recent:{lang}", _RECENT_TTL, _BUDGET_SECTION,
                      lambda d: recent_items(d, lang), db,
                      fresh="recent" in fresh)),
        _safe(trending_items(db, lang, fresh="trending" in fresh)))
    # The owner's rule (27-dic): turn a provider off and every trace of its
    # resources is gone without waiting for a cache to age. The cached rows
    # are filtered against the living at answer time, and a section left
    # empty by the filter is absent as if it had never been built.
    live = registry.live_provider_ids()
    out = []
    for sid, tkey, items in (("cont", "cont", cont),
                             ("plugins", "plugins", plugins),
                             ("nowon", "tvnow", nowon),
                             ("recent", "recent", recent),
                             ("trending", "trending", trending)):
        items = [it for it in items if not _provider_dead(it, live)]
        if items:
            out.append({"id": sid, "title_key": tkey, "items": items})
    return out
