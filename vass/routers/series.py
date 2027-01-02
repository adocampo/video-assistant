"""Series endpoints (VASS's «Artists»): favorites and TMDB metadata.

Pure navigation (series → seasons → episodes) lives in the Plex router;
here goes what doesn't depend on the provider: the favorites heart and the
enriched TMDB card (season synopses, episode stills and related series).
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import metadata
from .. import watch
from .. import warmup
from ..auth import require_user
from ..db import Favorite, KV, Library, User, engine, get_session, kv_put
from ..plugins import registry

router = APIRouter(prefix="/api", tags=["series"])


# --- favorites (the MA-style heart) ---

class FavoriteIn(BaseModel):
    item_key: str          # "plex:{libId}:{ratingKey}"
    kind: str = "show"
    title: str = ""
    year: int | None = None
    thumb: str = ""


def _fav_json(f: Favorite) -> dict:
    return {"item_key": f.item_key, "kind": f.kind, "title": f.title,
            "year": f.year, "thumb": f.thumb}


@router.get("/favorites")
def list_favorites(user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    rows = db.exec(select(Favorite).where(Favorite.user_id == user.id)
                   ).all()
    return [_fav_json(f) for f in rows]


@router.post("/favorites")
def add_favorite(payload: FavoriteIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    existing = db.exec(select(Favorite).where(
        Favorite.user_id == user.id,
        Favorite.item_key == payload.item_key)).first()
    if not existing:
        db.add(Favorite(user_id=user.id, **payload.model_dump()))
        db.commit()
    # favorite here = watchlist in Plex (fire-and-forget; TODO Jellyfin)
    watch.plex_watchlist(db, payload.item_key, payload.kind, True)
    return {"ok": True}


@router.delete("/favorites")
def del_favorite(item_key: str, kind: str = "", user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    rows = db.exec(select(Favorite).where(
        Favorite.user_id == user.id,
        Favorite.item_key == item_key)).all()
    for f in rows:
        kind = kind or f.kind
        db.delete(f)
    db.commit()
    if rows:
        watch.plex_watchlist(db, item_key, kind, False)
    return {"ok": True}


# --- is this in my libraries? (TMDB recommendations badge) ---

def _plex_section_index(db: Session, base: str, tok: str,
                        section_key: str, ck: str) -> dict:
    """{tmdb_id: {ratingKey, title, year}} of a Plex section, cached
    15 min: it's an /all with includeGuids (heavy, but one shot per section)."""
    from ..db import KV
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            if v.get("fresh", 0) > time.time() - 900:
                return v["data"]
        except ValueError:
            pass
    from ..routers.plex import client_id
    r = httpx.get(f"{base}/library/sections/{section_key}/all",
                  params={"includeGuids": 1},
                  headers={"X-Plex-Token": tok, "X-Plex-Client-Identifier": client_id(),
                           "Accept": "application/json"}, timeout=120)
    r.raise_for_status()
    out: dict = {}
    for md in (r.json().get("MediaContainer") or {}).get("Metadata") or []:
        tid = next((g["id"][7:] for g in (md.get("Guid") or [])
                    if g.get("id", "").startswith("tmdb://")), "")
        if tid and tid not in out:
            out[tid] = {"ratingKey": str(md.get("ratingKey")),
                        "title": md.get("title") or "",
                        "year": md.get("year"),
                        # a show's childCount = local seasons: enough to know
                        # whether the TMDB card is complete or half
                        "seasons": md.get("childCount")}
    v = json.dumps({"fresh": time.time(), "data": out})
    kv_put(db, ck, v)
    return out


def _plex_tmdb_index(db: Session, lib: Library) -> dict:
    from ..routers.plex import _lib_conn
    base, tok = _lib_conn(lib)
    return _plex_section_index(db, base, tok, lib.source_key,
                               f"inlib:plex:{lib.id}")


def _fs_tmdb_index(db: Session, lib: Library) -> dict:
    from ..db import KV
    ck = f"inlib:fs:{lib.id}"
    fresh = 900
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            # half-empty index = the library is still being resolved (the
            # cards grab their TMDB in the background): expire early instead
            # of leaving the badges blank for 15 minutes
            if len(v.get("data") or {}) < 5:
                fresh = 60
            if v.get("fresh", 0) > time.time() - fresh:
                return v["data"]
        except ValueError:
            pass
    from .. import fslib
    data = fslib.tmdb_index(lib.id)
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": data}))
    return data


def _inlibrary_added(db: Session, want: dict, all_: bool) -> dict:
    """Matches inside the libraries already added to VASS."""
    out: dict = {}
    for lib in db.exec(select(Library)).all():
        kind = "tv" if lib.kind == "show" else "movie"
        if kind not in want and not all_:
            continue
        from .. import darrvod, fslib
        if darrvod.is_darr(db, lib):
            continue
        try:
            idx = (fslib.tmdb_index(lib.id) if fslib.is_fs(db, lib)
                   else _plex_tmdb_index(db, lib))
        except Exception:
            continue
        for tid in (want.get(kind) or idx.keys()):
            k = f"{kind}:{tid}"
            if k not in out and tid in idx:
                out[k] = {"library_id": lib.id, **idx[tid]}
    return out


async def _unadded_sections(db: Session) -> list[dict]:
    """Plex sections (movies/series) NOT added to VASS: the truth about
    «do I have it?» reaches beyond VASS's walls. Cached 5 min: enumerating
    them costs a trip to plex.tv."""
    from ..db import KV
    ck = "inlib:plexsections"
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            if v.get("fresh", 0) > time.time() - 300:
                return v["data"]
        except ValueError:
            pass
    from .plex import _live_libraries
    try:
        live = await _live_libraries(db)
    except Exception:
        return []
    out = [{k: r[k] for k in ("account_id", "machine_id", "server", "key",
                              "title", "kind", "base", "access_token")}
           for r in live if not r["added"]]
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": out}))
    return out


@router.get("/inlibrary")
async def in_library(tv: str = "", movie: str = "", all: bool = False,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Where these tmdb_ids are (if they are) in my libraries. `tv`/`movie`
    are comma-separated lists; with `all=1` it answers with the whole index
    (the whole grid at once, without a query per card).
    Response: {"tv:123": {library_id, ratingKey, title, year}} — the first
    copy that shows up. If the title lives in a Plex section not added to
    VASS it answers library_id: null with not_added: true and the section:
    you have it, but to play it you must add that library (the UI offers
    the click)."""
    want: dict[str, set] = {}
    for kind, csv in (("tv", tv), ("movie", movie)):
        ids = {x.strip() for x in csv.split(",") if x.strip().isdigit()}
        if ids:
            want[kind] = ids
    if not want and not all:
        return {}
    out = await run_in_threadpool(_inlibrary_added, db, want, all)
    # the dispatcharr VOD copies: the filmography already merges them, and
    # the grids and the TMDB ficha must see the same truth (Die My Love,
    # 29-dic: owned on VOD yet «no está en tus bibliotecas» everywhere else)
    from .. import darrvod
    vod = await run_in_threadpool(darrvod.inlib_index, db)
    if vod is None:
        darrvod.kick_inlib_build()   # async context: the rebuild heals the next visit
    else:
        for tid, e in vod.items():
            kind = e.get("kind") or "movie"   # old caches predate the kind
            if want and tid not in want.get(kind, set()):
                continue
            k = f"{kind}:{tid}"
            if k not in out:
                out[k] = {"library_id": e.get("library_id"),
                          "ratingKey": str(e.get("rating_key") or ""),
                          "title": e.get("title") or "",
                          "year": e.get("year") or ""}
    if want:   # the whole grid (all=1) doesn't need the rest of the server
        for sec in await _unadded_sections(db):
            kind = "tv" if sec["kind"] == "show" else "movie"
            if kind not in want:
                continue
            try:
                idx = await run_in_threadpool(
                    _plex_section_index, db, sec["base"], sec["access_token"],
                    sec["key"], f"inlib:plex:{sec['machine_id']}:{sec['key']}")
            except Exception:
                continue
            for tid in want[kind]:
                k = f"{kind}:{tid}"
                if k not in out and tid in idx:
                    out[k] = {"library_id": None, "not_added": True,
                              "ref": (f"{sec['account_id']}:{sec['machine_id']}"
                                      f":{sec['key']}"),
                              "section": sec["title"], "server": sec["server"],
                              **idx[tid]}
    return out


@router.get("/libstate")
async def lib_state(tv: str = "",
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    """Possession state of several series at once, for the grid frames.
    `tv` is a `tmdb_id:local_seasons` list separated by commas (the local
    count comes from /api/inlibrary). It crosses with the TMDB card (total
    seasons and status) and answers per id:

      {state, complete, total, have}

    `state` is the series' pulse (TMDB distinguishes «Ended» from
    «Canceled») and `complete` whether you have all the seasons; the UI
    paints five colors with the pair:

    · airing + complete    → blue: up to date, waiting for a new season.
    · airing + half        → lilac: airing and you're missing seasons.
    · ended + complete     → green: finished and whole, the best case.
    · ended + half         → lilac: the seasons exist, only some are missing.
    · canceled + complete  → orange: canceled and you have it whole anyway.
    · canceled + half      → red: what's missing may never come out
                            (e.g. The Recruit, 1 of 2 and canceled).

    The TMDB card travels cached in KV, so only the first grid pays the
    network; the following ones are local reads. Cards without cache are
    resolved in parallel (one trip, not one per card)."""
    want: list[tuple[str, int]] = []
    for tok in tv.split(","):
        tid, _, have = tok.strip().partition(":")
        if tid.isdigit():
            want.append((tid, int(have) if have.isdigit() else 0))
    if not want:
        return {}

    def one(tid: str, have: int):
        with Session(engine) as s:
            d = metadata.tv_details(s, int(tid), "en")
        if not d:
            return tid, None
        total = int(d.get("n_seasons") or 0)
        if not total:
            return tid, None
        # TMDB writes «Canceled» (one L); we tolerate both spellings
        status = str(d.get("status") or "").lower()
        kind = ("canceled" if status in ("canceled", "cancelled")
                else "ended" if status == "ended" else "airing")
        complete = have >= total
        return tid, {"state": kind, "complete": complete,
                     "total": total, "have": have}

    def work():
        out: dict = {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            for tid, r in ex.map(lambda t: one(*t), want):
                if r:
                    out[tid] = r
        return out

    return await run_in_threadpool(work)


# --- metadata warmup ---

@router.post("/warmup")
async def warmup_start(user: User = Depends(require_user)):
    """Launches the warmup in a thread: it rebuilds the «do I have it?»
    indexes and caches the TMDB cards of the whole library. Progress at
    GET /api/warmup."""
    if warmup.start():
        raise HTTPException(409, "warmup already running")
    return {"ok": True}


@router.get("/warmup")
async def warmup_status(user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """{running, phase, done, total, current, finished, series, movies,
    errors, error} — what the UI paints in Settings."""
    return warmup.status(db)


# --- Seerr: request what you don't have yet ---

class SeerrReqIn(BaseModel):
    kind: str = "tv"           # tv | movie
    tmdb_id: int
    seasons: list[int] | None = None   # series: request only these seasons
    # series: request single episodes, [{season, episode}]
    episodes: list[dict] | None = None


@router.get("/seerr/status")
def seerr_status(kind: str = "tv", tmdb_id: int = 0,
                 user: User = Depends(require_user)):
    from .. import seerr
    if not seerr.configured() or not tmdb_id:
        return {"configured": seerr.configured()}
    return {"configured": True, **seerr.check(kind, tmdb_id)}


@router.post("/seerr/request")
def seerr_request(payload: SeerrReqIn, user: User = Depends(require_user)):
    from .. import seerr
    if not seerr.configured():
        raise HTTPException(400, "Seerr not configured (Settings → System)")
    if payload.kind not in ("tv", "movie") or not payload.tmdb_id:
        raise HTTPException(400, "invalid kind/tmdb_id")
    try:
        return seerr.request(payload.kind, payload.tmdb_id,
                             payload.seasons, payload.episodes)
    except Exception as e:
        raise HTTPException(502, str(e))


# --- TMDB: enriched series card ---

def _require_tmdb() -> None:
    if not metadata.tmdb_configured():
        raise HTTPException(404, "TMDB not configured (Settings → System)")


@router.get("/tmdb/tv/{tmdb_id}")
def tmdb_tv(tmdb_id: int, lang: str = "en",
            user: User = Depends(require_user),
            db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_details(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/tv/{tmdb_id}/season/{season}")
def tmdb_tv_season(tmdb_id: int, season: int, lang: str = "en",
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_season(db, tmdb_id, season, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/tv/{tmdb_id}/recommendations")
def tmdb_tv_recs(tmdb_id: int, lang: str = "en",
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_recommendations(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/movie/{tmdb_id}")
def tmdb_movie(tmdb_id: int, lang: str = "en",
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.movie_details(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/movie/{tmdb_id}/recommendations")
def tmdb_movie_recs(tmdb_id: int, lang: str = "en",
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.movie_recommendations(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/{kind}/{tmdb_id}/trailer")
def tmdb_trailer_ep(kind: str, tmdb_id: int, lang: str = "en",
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    """The title's trailer on YouTube ({yt, name} or {}), chosen for the
    interface language (lang: the SPA sends its locale): official Trailer in
    that language → English → any language, official first inside each step,
    Teaser after — and each candidate is PROBED on YouTube's watch page: an
    age-restricted trailer is the «restricción de edad» wall, so the first
    candidate anyone can play wins and a card with only walls has no trailer
    at all (no broken button). The candidates and the probed answer are
    cached once, not per language: asking the same card twice is one TMDB
    call and one probe per key."""
    _require_tmdb()
    if kind not in ("movie", "tv"):
        raise HTTPException(400, "invalid kind")
    try:
        return metadata.tmdb_trailer(db, kind, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/{kind}/{tmdb_id}/theme")
def tmdb_theme_ep(kind: str, tmdb_id: int, lang: str = "en",
                  user: User = Depends(require_user),
                  db: Session = Depends(get_session)):
    """The title's theme song on iTunes ({url, title, artist} or {}): the
    hero's music mode asks for it next to the trailer. The title and year
    come from the TMDB card (cached), so the probe matches what the card
    shows; the answer is cached in KV, negative included (see
    metadata.theme_song — the public API has no tvThemeSong, so the match
    is the guarded music search). {} is an ordinary answer, not an error."""
    _require_tmdb()
    if kind not in ("movie", "tv"):
        raise HTTPException(400, "invalid kind")
    try:
        det = (metadata.tv_details(db, tmdb_id, lang) if kind == "tv"
               else metadata.movie_details(db, tmdb_id, lang)) or {}
        return metadata.theme_song(db, det.get("title") or "",
                                   det.get("year"), kind) or {}
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/enrich")
def tmdb_enrich(imdb: str = "", tmdb: int = 0, kind: str = "", lang: str = "en",
                title: str = "", year: str = "",
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Everything TMDB can give for a card of another origin (plugins):
    from the detail()'s IMDb the TMDB is resolved and it brings rating,
    cast with photos, external ratings, backdrop and related. A card that
    ships no external id at all (va-pluto's detail, say) is resolved by
    title + year with the palette's similarity rules — the core dresses
    every card, the plugin never has to know. Empty if TMDB isn't
    configured or nothing matches."""
    _require_tmdb()
    try:
        return metadata.enrich(db, imdb=imdb, tmdb_id=tmdb, kind=kind,
                                lang=lang, title=title, year=year) or {}
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


# --- where to watch: TMDB's watch/providers, married to the VA plugins ------

_PERSON_MARK_TTL = 600.0     # the marked person card, ten honest minutes

class WhereBatchIn(BaseModel):
    items: list[dict]          # [{"kind": "movie", "tmdb_id": 123}, …]


_WHERE_BATCH_MAX = 40          # a grid page, not a whole library
_WHERE_POOL = 4                # TMDB is fine with four, the rate-limit less so


def _where_country() -> str:
    from .. import settings as settings_mod
    return (settings_mod.current().get("whereCountry") or "ES")


@router.get("/tmdb/where/{kind}/{tmdb_id}")
def tmdb_where(kind: str, tmdb_id: int,
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """«Otras formas de ver»: where a card streams in the configured country
    (Settings → System), straight from TMDB's watch/providers — the same
    shelf Seerr reads, but reading every package: subscriptions AND the free
    ones (rtve, Pluto, Runtime), which is where Seerr goes blind. Each service
    carries `va`: the live plugins that declare that TMDB provider id, so the
    card can offer a one-click jump into the plugin instead of a shrug."""
    _require_tmdb()
    if kind not in ("movie", "tv"):
        raise HTTPException(400, "invalid kind")
    country = _where_country()
    try:
        services = metadata.where_to_watch(db, kind, tmdb_id, country)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")
    wmap = registry.where_map(kind)
    for s in services:
        s["va"] = wmap.get(s["provider_id"]) or []
    return {"country": country, "services": services}


@router.post("/tmdb/where/batch")
def tmdb_where_batch(body: WhereBatchIn,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """The grid's frames: of these cards, which stream in a service that has
    a VA plugin (the cyan frame: «está en un servicio tuyo»). Cache-first —
    the warm answer is free; the cold ones are fetched with a small pool
    (the grid paints first and frames later: this call never blocks a
    screen). Only services with a plugin answer: the frame says «tuyo»,
    not «the world has it»."""
    _require_tmdb()
    country = _where_country()
    items = [i for i in (body.items or [])[:_WHERE_BATCH_MAX]
             if isinstance(i, dict) and i.get("kind") in ("movie", "tv")
             and str(i.get("tmdb_id") or "").isdigit()]

    def one(item):
        kind, tid = item["kind"], int(item["tmdb_id"])
        try:
            # a session of its own per thread (the house pattern, see
            # _mark_filmography): the request's session is not thread-safe
            with Session(engine) as s:
                services = metadata.where_to_watch(s, kind, tid, country)
                wmap = registry.where_map(kind)
                return kind, tid, [x for x in services
                                   if wmap.get(x["provider_id"])]
        except Exception:
            return kind, tid, []

    out: dict[str, list[dict]] = {}
    if items:
        with ThreadPoolExecutor(max_workers=_WHERE_POOL) as ex:
            for kind, tid, mine in ex.map(one, items):
                if mine:
                    out[f"{kind}:{tid}"] = mine
    return {"country": country, "where": out}


_OPENREF_TTL = 7 * 86400     # a title's place in a service's catalog ages slowly


def _openref_key(kind: str, tmdb_id: int, provider_id: int) -> str:
    return f"tmdb:openref:{kind}:{tmdb_id}:{provider_id}"


@router.get("/tmdb/where/{kind}/{tmdb_id}/open")
async def tmdb_where_open(kind: str, tmdb_id: int, provider_id: int,
                          title: str = "", year: str = "",
                          user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """One click from the «where» band into the plugin's ficha — direct, not
    through the search tab (the owner, 27-dic). The first click resolves:
    search the title in the plugin that fronts this TMDB provider and match
    it (the palette's similarity rules and a year that agrees); the answer is
    then remembered under the TMDB id (`tmdb:openref:…`, a week), so the
    card keeps its own map of where each of its titles lives in the house
    and every later click lands on the ref without searching at all. When
    the card's language isn't the catalog's, TMDB's original title is the
    second arrow. Nothing matched — the plugin's catalog and TMDB do drift —
    answers the search query instead: the honest stop, never a wrong play."""
    _require_tmdb()
    va = registry.where_map(kind).get(provider_id) or []
    if not va:
        raise HTTPException(404, "no VA plugin fronts that provider")
    if not title.strip():
        raise HTTPException(400, "the card must lend its title to search with")
    y = str(year or "").strip()[:4]
    live = {t["provider"] for t in va}

    # the ficha remembers: this title already resolved into this service
    hit = db.get(KV, _openref_key(kind, tmdb_id, provider_id))
    if hit:
        try:
            rec = json.loads(hit.value)
            found = rec.get("found")
        except ValueError:
            rec, found = {}, None
        if (found and found.get("provider") in live
                and time.time() - float(rec.get("ts", 0)) < _OPENREF_TTL):
            return {"found": found}

    async def try_query(q: str):
        # an empty query is no query: the plugins answer their catalog's head
        # to it and the similarity gate is 1.0 by design (see _original_title
        # — the Sissi affair, 2-ene). Never sent.
        if not q.strip():
            return None
        # a service may be fronted by several providers (rtve has a movie shelf
        # and a series one and declares no media): walk them, first match wins
        for target in va:
            try:
                items = await registry.search_in(target["provider"], q, 10)
            except Exception:
                continue
            print("DBG try_query q=%r provider=%s items=%s" % (q,
                  target["provider"],
                  [(str(i.get("title"))[:40], i.get("year")) for i in (items or [])][:10]), flush=True)
            for it in items or []:
                if not isinstance(it, dict) or not it.get("ref"):
                    continue
                sim = max(metadata._similar(q, str(it.get("title") or "")), 0.0)
                if sim < 0.6:
                    continue
                iy = str(it.get("year") or "").strip()[:4]
                if y.isdigit() and iy.isdigit():
                    if abs(int(iy) - int(y)) > 1:
                        continue
                elif sim < 0.8:
                    # a search result without a year can't prove which entry
                    # of a saga it is: alone, the title must be nearly the
                    # same (MI: Fallout matched the 1996 original at 0.67)
                    continue
                return {"plugin_id": target["plugin_id"],
                        "provider": target["provider"],
                        "ref": str(it["ref"]),
                        "title": str(it.get("title") or q),
                        "poster": str(it.get("poster") or "")}
        return None

    found = await try_query(title)
    if found is None:
        orig = await run_in_threadpool(_original_title, db, kind, tmdb_id)
        if orig.strip().lower() != title.strip().lower():
            found = await try_query(orig)
    if found:
        kv_put(db, _openref_key(kind, tmdb_id, provider_id),
               json.dumps({"ts": time.time(), "found": found}))
        return {"found": found}
    return {"found": None, "search": title}


def _original_title(db, kind: str, tmdb_id: int) -> str:
    """TMDB's original title of a card (the cached details answer: free when
    the card was already read). The where-open's second query.
    (2-ene, the Sissi affair: this read `original_title` — a key the details
    answer never carries (it says `original`) — so it always came back empty,
    and the empty query sailed through the similarity gate (`_similar("", x)`
    is 1.0 by design) into whatever the plugin's catalog answers to nothing:
    Jumanji landed on Sissi.)"""
    try:
        d = (metadata.tv_details(db, tmdb_id, "en") if kind == "tv"
             else metadata.movie_details(db, tmdb_id, "en"))
        return str((d or {}).get("original") or "")
    except Exception:
        return ""


@router.get("/tmdb/ratings/{kind}/{tmdb_id}")
def tmdb_ratings(kind: str, tmdb_id: int, lang: str = "en",
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """IMDb and Rotten Tomatoes of a card (via OMDb; empty if there's no
    key). The card already brings TMDB's rating: this is the extra."""
    _require_tmdb()
    try:
        if kind == "tv":
            d = metadata.tv_details(db, tmdb_id, lang)
        elif kind == "movie":
            d = metadata.movie_details(db, tmdb_id, lang)
        else:
            raise HTTPException(400, "invalid kind")
        out = metadata.external_ratings(db, (d or {}).get("imdb_id") or "")
        # OMDb only brings RT for title media and never its URL: the missing
        # score and link are asked from RT directly (scraped with
        # verification, cached a week)
        if d:
            rt = metadata.rt_rating(db, kind, tmdb_id,
                                     d.get("title") or "", d.get("year"))
            if rt:
                out["rt"] = {**(out.get("rt") or {}), **rt}
        return out
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


@router.get("/tmdb/ratings/tv/{tmdb_id}/season/{season}")
def tmdb_ratings_season(tmdb_id: int, season: int, lang: str = "en",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """Tomatometer and Palomimeter of a season (scraped from the series' RT
    page; empty if RT doesn't have it)."""
    _require_tmdb()
    try:
        d = metadata.tv_details(db, tmdb_id, lang)
        rt = metadata.rt_rating(db, "tv", tmdb_id,
                                 (d or {}).get("title") or "",
                                 (d or {}).get("year"))
        if not rt.get("url"):
            return {}
        return metadata.rt_season(db, tmdb_id, rt["url"], season)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")


# --- person: the cast faces open a card of their own ---

def _source_of(db: Session, library_id) -> str:
    """The badge a library copy wears: plex | vod | local."""
    from .. import darrvod, fslib
    lib = db.get(Library, library_id) if library_id else None
    if lib is None:
        return "plex"
    if darrvod.is_darr(db, lib):
        return "vod"
    if fslib.is_fs(db, lib):
        return "local"
    return "plex"


def _own_state(db: Session, tmdb_id: int, have) -> str:
    """How a series you own sits on the shelves, in one word: canceled (red:
    what's missing may never come out), partial (purple: seasons you're
    missing), waiting (orange: whole today, waiting for the next season) or
    have (green: finished and complete). What can't be computed isn't
    invented: no TMDB card or no local season count leaves the honest green
    of "it's in your library"."""
    try:
        d = metadata.tv_details(db, tmdb_id, "en")
    except Exception:  # noqa: BLE001 — a TMDB hiccup doesn't take the card down
        return "have"
    if not d:
        return "have"
    status = str(d.get("status") or "").lower()
    if status in ("canceled", "cancelled"):
        return "canceled"
    total = int(d.get("n_seasons") or 0)
    if total and have is not None:
        if int(have) < total:
            return "partial"
        return "have" if status == "ended" else "waiting"
    return "have"


def _mark_filmography(db: Session, film: list, vod: dict) -> None:
    """Marks each filmography title against the libraries: in_library, the
    source badge and the state word. Everything reads local indexes (the
    «do I have it?» one and the VOD catalog's), never Plex live; the TMDB
    cards the states need ride the KV cache, resolved in parallel when cold."""
    want = {"movie": set(), "tv": set()}
    for f in film:
        want[f["kind"]].add(str(f["tmdb_id"]))
    own = _inlibrary_added(db, want, False) if any(want.values()) else {}
    todo = []
    for f in film:
        hit = own.get(f"{f['kind']}:{f['tmdb_id']}")
        src, have = None, None
        if hit:
            src = _source_of(db, hit.get("library_id"))
            have = hit.get("seasons")
        else:
            v = vod.get(str(f["tmdb_id"]))
            if v:
                hit, src = v, "vod"
        if not hit:
            f.update({"in_library": False, "source": None, "library_id": None,
                      "rating_key": None, "state": None})
            continue
        f.update({"in_library": True, "source": src,
                  "library_id": hit.get("library_id"),
                  "rating_key": str(hit.get("rating_key")
                                    or hit.get("ratingKey") or "")})
        if f["kind"] != "tv":
            f["state"] = "have"
        else:
            todo.append((f, have))
    if not todo:
        return

    def one(arg):
        f, have = arg
        with Session(engine) as s:
            f["state"] = _own_state(s, f["tmdb_id"], have)

    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, todo))


@router.get("/person/{tmdb_id}")
async def person_card(tmdb_id: int, lang: str = "en",
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Full-screen card of an actor: TMDB's person + combined_credits, with
    every title of the filmography marked against the libraries — green in
    the library (with its source badge), purple half-downloaded, orange
    waiting for the next season, red canceled; what can't be computed isn't
    painted. Titles you have jump to the local card; the rest open the TMDB
    one, with its Seerr button.

    The marked answer is cached ten minutes (the owner, 27-dic: «no mola que
    haya tanto delay»): the marks walk every title against the libraries and
    the Dispatcharr index, and a second visit must not pay that — nor watch
    the grid grow a title at a time. While the VOD index is still being
    built the answer is known-incomplete, so it is only held a minute."""
    _require_tmdb()
    from urllib.error import HTTPError
    ck = f"person:marked:{tmdb_id}:{lang}"
    hit = db.get(KV, ck)
    if hit:
        try:
            cached = json.loads(hit.value)
        except ValueError:
            cached = None
        if cached and time.time() - cached.get("ts", 0) < cached.get("ttl", 0):
            return cached["data"]
    try:
        data = await run_in_threadpool(metadata.person_details, db, tmdb_id, lang)
    except HTTPError as e:
        if e.code == 404:
            raise HTTPException(404, "TMDB doesn't know this person")
        raise HTTPException(502, f"TMDB didn't respond: {e}")
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")
    if data is None:
        raise HTTPException(404, "TMDB doesn't know this person")
    from .. import darrvod
    vod = await run_in_threadpool(darrvod.inlib_index, db)
    incomplete = vod is None
    if incomplete:
        darrvod.kick_inlib_build()    # async context: the rebuild heals the next visit
        vod = {}
    await run_in_threadpool(_mark_filmography, db, data["filmography"], vod)
    kv_put(db, ck, json.dumps(
        {"ts": time.time(), "ttl": 60.0 if incomplete else _PERSON_MARK_TTL,
         "data": data}))
    return data


class PersonResolveIn(BaseModel):
    names: list[str]
    hint: str = ""


@router.post("/person/resolve")
async def person_resolve_ep(body: PersonResolveIn,
                            user: User = Depends(require_user),
                            db: Session = Depends(get_session)):
    """Who these cast names are, for cards without a TMDB match: each name
    answers with a TMDB person id, or null when TMDB doesn't recognize it
    or the homonyms are too close to call — a doubtful name stays a plain
    face, never a door to the wrong actor."""
    names = list(dict.fromkeys(
        n.strip() for n in body.names[:20] if n and n.strip()))

    def work():
        return {n: (metadata.person_resolve(db, n, body.hint) or {}).get("id")
                for n in names}

    return await run_in_threadpool(work)
