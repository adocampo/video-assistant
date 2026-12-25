"""F1 endpoints — Plex sources.

Plex account = Source(kind="plex") with its account token (pin flow).
Library added to VASS = Library(source_id=account) with config_json
{machine_id, base, access_token}.
"""
import asyncio
import json
import secrets

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from .. import config, darrvod, epg, fslib, plex
from ..auth import require_user
from ..db import Library, Source, User, get_session

router = APIRouter(prefix="/api", tags=["plex"])

CLIENT_ID_FILE = config.DATA_DIR / "plex_client_id"

# how long the search waits for TMDB before answering with local results only
_TMDB_SEARCH_BUDGET = 8.0


def client_id() -> str:
    """Stable identifier of this installation for MyPlex."""
    if CLIENT_ID_FILE.exists():
        return CLIENT_ID_FILE.read_text().strip()
    cid = secrets.token_hex(16)
    CLIENT_ID_FILE.parent.mkdir(parents=True, exist_ok=True)
    CLIENT_ID_FILE.write_text(cid)
    return cid


def _account_json(s: Source) -> dict:
    cfg = json.loads(s.config_json)
    return {"id": s.id, "name": s.name, "email": cfg.get("email"),
            "username": cfg.get("username")}


def _lib_json(lib: Library, db: Session) -> dict:
    from .. import preheat as ph
    cfg = json.loads(lib.config_json or "{}")
    src = db.get(Source, lib.source_id) if lib.source_id else None
    return {"id": lib.id, "source_id": lib.source_id, "title": lib.title,
            "kind": lib.kind, "section_key": lib.source_key,
            "server": cfg.get("server"), "machine_id": cfg.get("machine_id"),
            # plex | jellyfin | local | nfs | cifs…: the SPA's provider
            # badges (grids, Discover) come from here
            "source_kind": (src.kind if src else "other"),
            "preheat": ph.ph_cfg(lib.config_json)}


def _lib_conn(lib: Library) -> tuple[str, str]:
    cfg = json.loads(lib.config_json or "{}")
    if not cfg.get("base") or not cfg.get("access_token"):
        raise HTTPException(400, "library without a stored connection")
    return cfg["base"], cfg["access_token"]


# --- account: pin flow ---

@router.get("/plex/accounts")
def list_accounts(user: User = Depends(require_user),
                  db: Session = Depends(get_session)):
    srcs = db.exec(select(Source).where(Source.kind == "plex")).all()
    return [_account_json(s) for s in srcs]


@router.post("/plex/pin")
async def pin_start(user: User = Depends(require_user)):
    try:
        return await plex.start_pin(client_id())
    except httpx.HTTPError as e:
        raise HTTPException(502, f"could not create the pin at Plex: {e}")


@router.get("/plex/pin/{pin_id}")
async def pin_poll(pin_id: str, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    res = await plex.poll_pin(client_id(), pin_id)
    if res["status"] != "claimed":
        return res
    tok = res.pop("token")
    label = res.get("username") or res.get("email") or "Plex"
    existing = db.exec(select(Source).where(Source.kind == "plex")).all()
    for s in existing:
        if json.loads(s.config_json).get("auth_token") == tok:
            res["account"] = _account_json(s)
            return res
    acct = Source(kind="plex", name=f"Plex ({label})",
                  config_json=json.dumps({
                      "auth_token": tok, "email": res.get("email"),
                      "username": res.get("username")}))
    db.add(acct)
    db.commit()
    db.refresh(acct)
    res["account"] = _account_json(acct)
    return res


@router.delete("/plex/accounts/{source_id}")
def del_account(source_id: int, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    src = db.get(Source, source_id)
    if not src or src.kind != "plex":
        raise HTTPException(404, "account not found")
    for lib in db.exec(select(Library).where(Library.source_id == source_id)):
        db.delete(lib)
    db.delete(src)
    db.commit()
    return {"ok": True}


# --- libraries ---

async def _live_libraries(db: Session) -> list[dict]:
    """All sections of all servers of all accounts."""
    out = []
    for src in db.exec(select(Source).where(Source.kind == "plex")):
        cfg = json.loads(src.config_json)
        try:
            servers = await plex.get_servers(cfg["auth_token"], client_id())
        except httpx.HTTPError:
            continue
        for srv in servers:
            try:
                sections = await plex.get_sections(srv["base"],
                                                   srv["access_token"],
                                                   client_id())
            except httpx.HTTPError:
                continue
            for sec in sections:
                out.append({
                    "account_id": src.id,
                    "machine_id": srv["machine_id"],
                    "server": srv["name"],
                    "key": sec["key"],
                    "title": sec["title"],
                    "kind": sec["kind"],
                    "base": srv["base"],
                    "access_token": srv["access_token"],
                })
    added = {(l.source_id, l.source_key): l.id for l in
             db.exec(select(Library)).all()}
    for row in out:
        row["added"] = (row["account_id"], row["key"]) in added
        row["lib_id"] = added.get((row["account_id"], row["key"]))
    return out


@router.get("/plex/libraries")
async def live_libraries(user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    rows = await _live_libraries(db)
    # the server token never travels to the browser
    for r in rows:
        r.pop("access_token")
        r.pop("base")
    return rows


class LibRefsIn(BaseModel):
    refs: list[str]  # "account_id:machine_id:section_key"


@router.post("/plex/libraries")
async def add_libraries(payload: LibRefsIn, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    live = await _live_libraries(db)
    by_ref = {f"{r['account_id']}:{r['machine_id']}:{r['key']}": r for r in live}
    added = []
    for ref in payload.refs:
        row = by_ref.get(ref)
        if not row:
            continue
        exists = db.exec(select(Library).where(
            Library.source_id == row["account_id"],
            Library.source_key == row["key"])).first()
        if exists:
            continue
        lib = Library(
            source_id=row["account_id"], source_key=row["key"],
            title=row["title"], kind=row["kind"], added=True,
            config_json=json.dumps({
                "machine_id": row["machine_id"], "server": row["server"],
                "base": row["base"], "access_token": row["access_token"]}))
        db.add(lib)
        db.commit()
        db.refresh(lib)
        added.append(_lib_json(lib, db))
    return added


@router.get("/libraries")
def my_libraries(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    libs = db.exec(select(Library)).all()
    # file libraries without cache: the scan starts already, in the
    # background, so opening the grid doesn't pay the cold walk through the NAS
    for l in libs:
        fslib.prewarm(db, l.id)
    # Dispatcharr VOD: two virtual libraries per source (movies/series).
    # We re-check the table: if they just got born, this response must see them.
    darrvod.ensure_libs(db)
    libs = db.exec(select(Library)).all()
    return [_lib_json(l, db) for l in libs]


@router.delete("/libraries/{lib_id}")
def remove_library(lib_id: int, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    db.delete(lib)
    db.commit()
    return {"ok": True}


# --- navigation ---

@router.get("/libraries/{lib_id}/items")
async def library_items(lib_id: int, start: int = 0, size: int = 60,
                        sort: str = "addedAt:desc", q: str | None = None,
                        genre: str | None = None, lang: str = "es",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.items, lib_id, start, size,
                                       sort, q, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.items(db, lib, start, size, sort, q, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr didn't respond: {e}")
    base, tok = _lib_conn(lib)
    try:
        if q:
            items = await plex.search_items(base, tok, client_id(),
                                            lib.source_key, lib.kind, q, size)
            res = {"total": len(items), "start": 0, "items": items}
        else:
            res = await plex.list_items(base, tok, client_id(), lib.source_key,
                                          start=start, size=size, sort=sort,
                                          genre=genre)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    for it in res["items"]:
        it["library_id"] = lib_id
    return res


@router.post("/libraries/{lib_id}/refresh")
async def refresh_library(lib_id: int, user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """The «Refresh item list» button for real: asks Plex to re-scan the
    section (without this we were only reloading our proxy, which returns
    the same old stuff we already had). Plex scans in the background: the
    frontend reloads with some patience."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return {"ok": True, "plex": False}   # files: always live
    if darrvod.is_darr(db, lib):
        return {"ok": True, "plex": False}   # VOD refresh goes through Dispatcharr
    base, tok = _lib_conn(lib)
    try:
        await plex.refresh_section(base, tok, client_id(), lib.source_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    return {"ok": True, "plex": True}


@router.get("/libraries/{lib_id}/genres")
async def library_genres(lib_id: int, user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    """The section's genres (for the «Filter by genre» control)."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return []           # genres only via TMDB on the card: no filter here
    if darrvod.is_darr(db, lib):
        return []           # X-Tream genre arrives per item, not per library
    base, tok = _lib_conn(lib)
    try:
        return await plex.get_genres(base, tok, client_id(), lib.source_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")


@router.get("/libraries/{lib_id}/leaves/{rating_key}")
async def library_leaves(lib_id: int, rating_key: str, lang: str = "es",
                         user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    """All of a series' episodes («all episodes» view)."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.leaves, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.leaves(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr didn't respond: {e}")
    base, tok = _lib_conn(lib)
    try:
        eps = await plex.get_all_leaves(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    for e in eps:
        e["library_id"] = lib_id
    return eps


@router.get("/libraries/{lib_id}/item/{rating_key}")
async def library_item(lib_id: int, rating_key: str, lang: str = "es",
                       user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.detail, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            d = await darrvod.detail(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr didn't respond: {e}")
        except ValueError as e:
            raise HTTPException(404, str(e))
        # Plex shape for the player's card: cast in `cast` and the tmdb://
        # guid so the rating chips know what to talk about
        if d.get("Roles") and not d.get("cast"):
            d["cast"] = [{"name": r.get("tag"), "role": r.get("role")}
                         for r in d["Roles"]]
        if not d.get("guids"):
            m = darrvod.meta_get(db, (d.get("_darr") or {}).get("uuid") or "")
            if m and m.get("tmdb_id"):
                d["guids"] = [f"tmdb://{m['tmdb_id']}"]
        return d
    base, tok = _lib_conn(lib)
    try:
        d = await plex.get_item(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    except ValueError as e:
        raise HTTPException(404, str(e))
    d["library_id"] = lib_id
    await run_in_threadpool(_attach_person_ids, db, d, lang)
    return d


def _attach_person_ids(db, d: dict, lang: str) -> None:
    """A Plex movie or show with a TMDB match knows its cast's TMDB person
    ids: the cached card's credits carry them, so the faces open the
    actor's own card without a name search. A cached read when the card is
    known (the detail asks for it right after anyway); silent otherwise."""
    cast = d.get("cast")
    if not cast:
        return
    tid = next((g[7:] for g in (d.get("guids") or [])
                if str(g).startswith("tmdb://")), "")
    if not tid.isdigit():
        return
    from .. import metadata
    kind = d.get("kind")
    if kind not in ("movie", "show"):
        return
    try:
        det = (metadata.movie_details(db, int(tid), lang) if kind == "movie"
               else metadata.tv_details(db, int(tid), lang))
    except Exception:  # noqa: BLE001 — no ids today: the faces ride the name fallback
        return
    if not det:
        return
    by_name = {metadata._norm(c.get("name") or ""): c.get("tmdb_person_id")
               for c in det.get("cast") or [] if c.get("tmdb_person_id")}
    for c in cast:
        pid = by_name.get(metadata._norm(c.get("name") or ""))
        if pid:
            c["tmdb_person_id"] = pid


@router.get("/tmdb/search")
async def tmdb_search(q: str = "", lang: str = "es",
                      user: User = Depends(require_user)):
    """TMDB search for the card's «fix match»: movies and series with
    their poster, to assign the good title by eye."""
    from .. import metadata as meta
    q = q.strip()
    if not q:
        return {"results": []}

    def go():
        out = []
        for kind, tk in (("movie", "title"), ("tv", "name")):
            try:
                res = meta._tmdb(f"/search/{kind}", {"query": q}, lang) or {}
            except Exception:
                res = {}
            for x in (res.get("results") or [])[:8]:
                out.append({"kind": kind, "tmdb_id": x["id"],
                            "title": x.get(tk) or "",
                            "original": x.get("original_title")
                                        or x.get("original_name") or "",
                            "year": ((x.get("release_date")
                                      or x.get("first_air_date") or "")[:4]),
                            "poster": meta._img(x.get("poster_path"), "w154")})
        return out
    return {"results": await run_in_threadpool(go)}


class MatchBody(BaseModel):
    tmdb_id: int | None = None
    kind: str = "movie"
    clear: bool = False
    lang: str = "es"


@router.post("/libraries/{lib_id}/item/{rating_key}/match")
async def fix_match(lib_id: int, rating_key: str, body: MatchBody,
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    """Manual assignment of TMDB metadata to a file (what Plex calls
    «fix match»): what's chosen is nailed in cache and rules over the
    automatic search, in every language. clear:true goes back to auto."""
    from .. import metadata as meta
    from ..db import KV
    lib = db.get(Library, lib_id)
    if not lib or not fslib.is_fs(db, lib):
        raise HTTPException(404, "the manual fix is only for file libraries")
    kind, payload = fslib.dec(rating_key)
    if kind != "f":
        raise HTTPException(400, "the fix is for loose files")
    pk = f"tmdb:pin:fs:{lib_id}:{payload}"
    if body.clear:
        r = db.get(KV, pk)
        if r:
            db.delete(r)
            db.commit()
        return {"ok": True}
    if not body.tmdb_id:
        raise HTTPException(400, "tmdb_id is missing")
    lang = meta._lang_chain(body.lang or "es")
    try:
        if body.kind == "tv":
            m = await run_in_threadpool(meta._tv_detail, body.tmdb_id, None, None, lang)
        else:
            m = await run_in_threadpool(meta._movie_detail, body.tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB didn't respond: {e}")
    val = json.dumps({"match": m, "pinned": True})
    r = db.get(KV, pk)
    if r:
        r.value = val
    else:
        db.add(KV(key=pk, value=val))
    db.commit()
    return {"ok": True, "match": m}


@router.get("/libraries/{lib_id}/children/{rating_key}")
async def library_children(lib_id: int, rating_key: str, lang: str = "es",
                           user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.children, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.children(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr didn't respond: {e}")
    base, tok = _lib_conn(lib)
    try:
        kids = await plex.get_children(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    for k in kids:
        k["library_id"] = lib_id
    return kids


@router.get("/search")
async def global_search(q: str, lang: str = "es",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_session),
                        plugins: int = 0):
    """Title search across all added libraries. Careful: Plex's
    /library/search cheerfully ignores sectionID and types, so each library
    gives us back the WHOLE server (movies in the series section, loose
    episodes…). We filter by each library's kind and deduplicate by
    (source, ratingKey): otherwise each item comes out as many times as
    libraries from the same server have been added.

    The answer carries two groups: `items` (libraries + guide, everything
    you HAVE) and `tmdb` (what you don't: TMDB movies+series deduped
    against the local hits, each one a card the SPA opens at /tmdb/…)."""
    out = []
    seen = set()
    cands: list[tuple[int, int, dict]] = []   # (rank, order, item)
    for li, lib in enumerate(db.exec(select(Library)).all()):
        if fslib.is_fs(db, lib):
            rank = 2
            try:
                d = await run_in_threadpool(fslib.items, lib.id, 0, 25,
                                            "title:sort", q, "es")
                items = d["items"]
            except Exception:
                continue
        elif darrvod.is_darr(db, lib):
            rank = 1
            try:
                items = (await darrvod.items(db, lib, 0, 25, "", q, "es"))["items"]
            except Exception:
                continue
        else:
            rank = 0
            base, tok = _lib_conn(lib)
            try:
                items = await plex.search_items(base, tok, client_id(),
                                                lib.source_key, lib.kind, q)
            except httpx.HTTPError:
                continue
        for it in items:
            if it.get("kind") != lib.kind:
                continue
            key = (lib.source_id, it.get("ratingKey")
                   or f"{it.get('title')}|{it.get('year')}")
            if key in seen:
                continue
            seen.add(key)
            it["library_id"] = lib.id
            it["library_title"] = lib.title
            if it.get("_darr"):
                # a Dispatcharr copy wears Plex's shape (fake ratingKey) for
                # the card's sake; the play call wants the darrvod door, not
                # the Plex one. Ship the target ready so no client has to
                # know the trick — the picker replays it as-is.
                d = it["_darr"]
                it["target"] = {"kind": "darrvod", "src_id": d.get("src"),
                                "uuid": d.get("uuid"),
                                "ctype": d.get("ctype") or "movie",
                                "title": it.get("title") or ""}
            cands.append((rank, len(cands), it))
    # dedupe across SOURCES: the same movie in Plex and in the file library
    # came out twice in the picker (and in the web search). Plex wins (full
    # card, poster and watch state), then darr-VOD, then files. Conservative
    # key: kind + title without punctuation + year.
    best: dict[tuple, tuple[int, int, dict]] = {}
    for rank, idx, it in cands:
        k = (it.get("kind"),
             "".join(c for c in str(it.get("title") or "").lower() if c.isalnum()),
             str(it.get("year") or "").strip())
        if k not in best or rank < best[k][0]:
            best[k] = (rank, idx, it)
    out.extend(it for _, _, it in sorted(best.values(), key=lambda t: t[1]))
    # Plugin catalogs (Movistar, RTVE…): only when asked (`plugins=1`, the
    # picker). The SPA has its own plugin search view, and a slow portal must
    # never sink the library search — hence the hard ceiling under the whole
    # fan-out, tighter than any single provider's timeout. Each item rides
    # with its `target` ready: clients replay it into /api/play as-is. No
    # dedup against the local hits on purpose: having «La luz» downloaded
    # doesn't mean you don't want the Movistar copy — the row says where it
    # comes from and you choose.
    if plugins:
        try:
            from ..plugins import registry
            groups = await asyncio.wait_for(registry.search_all(q, limit=10),
                                            timeout=6.0)
        except Exception:  # noqa: BLE001 — plugins are a bonus of this search
            groups = []
        n = 0
        for g in sorted(groups, key=lambda g: str(g.get("provider") or "").startswith("youtube")):
            # YouTube is a fire hose: a title search there is music videos,
            # not the movie you named — its rows come after the catalogs'.
            for it in g.get("items") or []:
                ref = str(it.get("ref") or "")
                if not ref or ref.startswith("live:") or not it.get("title"):
                    continue   # live channels have their own list (the TV)
                if n >= 30:
                    break      # the list must stay a list, not a scroll marathon
                n += 1
                out.append({
                    "kind": "plugin",
                    "title": it["title"],
                    "thumb": it.get("poster") or it.get("thumb") or "",
                    "provider_title": g.get("title") or "",
                    "target": {"kind": "plugin", "provider": g.get("provider"),
                               "ref": ref},
                })
    # IPTV airings: the stored guide also shows in the search (with
    # kind="airing" so the frontend draws it and opens it as such). If
    # Dispatcharr is down, the library search still works the same.
    try:
        out.extend(await epg.search(db, q, limit=25))
    except Exception:  # noqa: BLE001
        pass
    # TMDB fan-out: what you DON'T have anywhere (the «No lo tienes» group).
    # Deduped against the local hits BEFORE it leaves the server, so the
    # screen never shows the same movie twice. A slow or dead TMDB is not
    # the search's problem either: the local results answer without it.
    tmdb_items: list[dict] = []
    if q.strip():
        from .. import metadata as meta
        if meta.tmdb_configured():
            try:
                found = await asyncio.wait_for(
                    run_in_threadpool(meta.search_group, q.strip(), lang),
                    _TMDB_SEARCH_BUDGET)
                tmdb_items = meta.dedupe_tmdb(found, out)
            except Exception:  # noqa: BLE001
                tmdb_items = []
    return {"query": q, "items": out, "tmdb": tmdb_items}


# --- image proxy (the token never leaves to the browser) ---

@router.get("/plex/image/{lib_id}")
async def image(lib_id: int, path: str,
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    # an absolute URL is an already-resolved image (TMDB for Dispatcharr,
    # in the future Jellyfin or YouTube): it's served through here too, so
    # the device has no more door to images than this one
    if path.startswith("http://") or path.startswith("https://"):
        try:
            r = await plex.fetch_image("", "", client_id(), path)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"the image server didn't respond: {e}")
        if r.status_code != 200:
            raise HTTPException(404, "image not available")
        return Response(content=r.content,
                        media_type=r.headers.get("content-type", "image/jpeg"))
    if not path.startswith("/") or "://" in path:
        raise HTTPException(400, "invalid path")
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    base, tok = _lib_conn(lib)
    try:
        r = await plex.fetch_image(base, tok, client_id(), path)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex didn't respond: {e}")
    if r.status_code != 200:
        raise HTTPException(404, "image not available")
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "image/jpeg"))
