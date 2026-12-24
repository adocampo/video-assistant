"""Watch endpoints: catalog badges, resume and manual marking."""
import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import darrvod, fslib, plex
from .. import watch as watch_mod
from ..auth import require_user
from ..db import KV, Library, Source, User, WatchState, get_session

api = APIRouter(prefix="/api", tags=["watch"])


@api.get("/watch")
def list_watch(user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """The user's whole watch history (the badges come from here)."""
    rows = db.exec(select(WatchState)
                   .where(WatchState.user_id == user.id)).all()
    return [{"item_key": w.item_key, "kind": w.kind, "title": w.title,
             "position": w.position_s, "duration": w.duration_s,
             "completed": w.completed,
             "updated": w.updated_at.isoformat()} for w in rows]


@api.get("/watch/resume")
async def resume_row(lang: str = "es", user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """The resume row in the shape the SPA expects (see resume_items)."""
    return {"items": await resume_items(db, user.id, lang)}


async def resume_items(db: Session, user_id: int, lang: str) -> list[dict]:
    """Discover's «Continue watching» row: everything left half-way, newest
    first. Two sources: what VASS logs on its own (Web player and dumb
    devices) and what Plex has started watching OUTSIDE VASS — otherwise,
    watching something on the TV with the Plex app would never appear
    here—. It works for ANY origin: plex and file resolve cover art and
    secondary line (Dispatcharr VOD is a virtual «plex» library: it
    resolves through its catalog); prefixes that don't exist yet (YouTube,
    whatever comes) come out with the stored title and no cover art — the
    row waits for nobody."""
    rows = db.exec(select(WatchState)
                   .where(WatchState.user_id == user_id,
                          WatchState.completed == False,  # noqa: E712
                          WatchState.position_s >= 30)
                   .order_by(WatchState.updated_at.desc())).all()
    # plugin progress (plugin:{provider}:{ref}) lives in the same table but
    # rides Discover through its own door: the row only appears when the
    # plugin declares the `discover` flag (see discover._plugin_cont). The
    # picker's resume row keeps its shape untouched — without the checkbox,
    # nothing changes out there.
    rows = [w for w in rows
            if not w.item_key.startswith(watch_mod.PLUGIN_PREFIX)]
    # already-nearly-finished doesn't go here (completed is written with a
    # delay): within 2 min of the end, it counts as watched
    rows = [w for w in rows
            if not (w.duration_s and w.position_s >= w.duration_s - 120)]
    entries = list(await asyncio.gather(*(_resume_entry(db, w, lang) for w in rows)))
    entries = await _merge_inprogress(db, user_id, entries, lang)
    # the ones manually «removed from the row» (POST /watch/hide) don't come
    # back until there's progress NEWER than the moment they were removed
    hidden = _hidden_map(db, user_id)
    entries = [e for e in entries
               if _iso_ts(e["updated"]) > hidden.get(e["item_key"], -1)]
    entries.sort(key=lambda e: _iso_ts(e["updated"]), reverse=True)
    return entries


def _iso_ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _hidden_map(db: Session, user_id: int) -> dict[str, int]:
    """item_key → epoch of when it was removed from the row (POST /watch/hide)."""
    r = db.get(KV, f"cwhide:{user_id}")
    try:
        return json.loads(r.value) if r else {}
    except ValueError:
        return {}


def _server_of(db: Session, lib_id: int) -> str:
    """The library's server base ('' if it no longer exists / no connection)."""
    lib = db.get(Library, lib_id)
    return (json.loads((lib.config_json if lib else None) or "{}")
            .get("base") or "")


async def _merge_inprogress(db: Session, user_id: int,
                            entries: list[dict], lang: str) -> list[dict]:
    """Adds the «in progress» that VASS doesn't log on its own (what was
    watched in the TV or phone app…) using Plex's `/library/onDeck`: the
    SAME list Plex's app shows in its «Continue watching» — half-watched
    movies and, per ongoing series, the episode to resume or the next
    unwatched one (The Ark: watched E12 → E13 shows up even if you never
    touched it)—. Before it asked `filter=inprogress=1` section by
    section, but that filter on TV returns almost the whole library (any
    series with unwatched episodes counts as «in progress») and the row
    filled with never-started documentaries and anime. One single call per
    server covers all its sections; sections VASS hasn't added are
    discarded. Local series (local/NFS/CIFS): same semantics with our
    watch_states (file: keys). In all of them, the cover art is the
    SHOW's, not the episode's (ugly captures). If VASS has a row for the
    same copy, the newest signal wins: a new progress from the TV replaces
    ours; a recent «watched» of ours squashes an old viewOffset."""
    from .plex import client_id
    all_rows = db.exec(select(WatchState)
                       .where(WatchState.user_id == user_id)).all()
    # (server, ratingKey) → (when we logged it, our row's item_key)
    vass_ts: dict[tuple[str, str], tuple[float, str]] = {}
    for w in all_rows:
        p = w.item_key.split(":", 2)
        if len(p) == 3 and p[0] == "plex" and p[1].isdigit():
            base = _server_of(db, int(p[1]))
            if base:
                vass_ts[(base, p[2])] = (w.updated_at.timestamp(), w.item_key)
    # one onDeck per server (covers all its sections); section → library
    # to attribute each item and drop the sections VASS hasn't added
    servers: dict[str, tuple[str, dict[str, Library]]] = {}
    for lib in db.exec(select(Library)).all():
        try:
            if fslib.is_fs(db, lib):
                continue
        except Exception:          # noqa: BLE001 — source deleted: next library
            continue
        cfg = json.loads(lib.config_json or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if not (base and tok):
            continue
        servers.setdefault(base, (tok, {}))[1][str(lib.source_key or "")] = lib
    extra: list[dict] = []
    drop: set[str] = set()         # item_keys of replaced VASS rows (they'd be doubles)
    done: set[tuple[str, str]] = set()   # (base, rk) already placed (same copies in 2 libraries)
    for base, (tok, by_key) in servers.items():
        try:
            deck = await plex.on_deck(base, tok, client_id())
        except Exception:          # noqa: BLE001 — server down: the row goes out with VASS's
            continue
        for m in deck:
            lib = by_key.get(str(m.get("librarySectionID") or ""))
            rk = str(m.get("ratingKey") or "")
            ts = int(m.get("lastViewedAt") or 0)
            if not lib or not rk or (base, rk) in done:
                continue           # section not added / no ratingKey / repeated
            done.add((base, rk))
            if (base, rk) in vass_ts and vass_ts[(base, rk)][0] >= ts:
                continue           # VASS logs it just as recent or newer: VASS wins
            if (base, rk) in vass_ts:
                drop.add(vass_ts[(base, rk)][1])
            ep = m.get("kind") == "episode"
            extra.append({
                "item_key": f"plex:{lib.id}:{rk}", "source": "plex", "provider": "plex",
                "kind": "episode" if ep else "movie",
                "title": m.get("title") or "",
                # on episodes, the SHOW's cover art (Plex's thumb is a frame)
                "thumb": (m.get("grandparentThumb") if ep else "") or m.get("thumb") or "",
                "lib_id": lib.id, "rating_key": rk, "src_id": None, "path": "",
                "show": m.get("grandparentTitle") or "",
                "season": m.get("parentIndex"), "ep": m.get("index"),
                "year": str(m.get("year") or "")[:4],
                "position": int(m.get("viewOffset") or 0) // 1000,
                "duration": int(m.get("duration") or 0) // 1000,
                "updated": _epoch_iso(ts),
            })
    try:
        extra += _fs_inprogress(db, all_rows, lang, drop)
    except Exception:              # noqa: BLE001 — NAS unmounted: local this time, nothing
        pass
    keep = [e for e in entries if e["item_key"] not in drop]
    return keep + extra


def _fs_inprogress(db: Session, all_rows: list[WatchState], lang: str,
                   drop: set[str]) -> list[dict]:
    """Plex's «next episode», but with local series libraries
    (local/NFS/CIFS): there the progress lives in our watch_states (file:
    keys). Show cover art from the TMDB cache (no network)."""
    extra = []
    for lib in db.exec(select(Library)).all():
        try:
            if lib.kind != "show" or not fslib.is_fs(db, lib):
                continue
            src = fslib._source(db, lib)
            groups = fslib._shows(fslib._entries(lib.id, fslib._root(src, lib.source_key)))
        except Exception:          # noqa: BLE001 — source down/deleted: next library
            continue
        by_rel = {}
        for w in all_rows:
            p = w.item_key.split(":", 2)
            if len(p) == 3 and p[0] == "file" and p[1] == str(src.id):
                by_rel[p[2]] = w
        for show, eps in groups.items():
            eps = sorted(eps, key=lambda e: (e["season"], e["ep"]))
            mine = [(e, by_rel.get(e["rel"])) for e in eps]
            if not any(w for _, w in mine):
                continue           # series never touched here
            poster = _file_thumb(db, src.id, fslib._show_probe(show, eps), lang)
            show_title = fslib._show_title(show, eps)
            cur = next((w for _, w in mine if w and not w.completed
                        and w.position_s >= 30
                        and not (w.duration_s and w.position_s >= w.duration_s - 120)), None)
            if cur:
                e = next(e for e, w in mine if w is cur)
                it = fslib._ep_item(e, src.id, show_title)
                drop.add(cur.item_key)   # our row brings the episode's poster (or none)
                extra.append({
                    "item_key": cur.item_key, "source": "file", "provider": src.kind,
                    "kind": "episode",
                    "title": it["title"] or cur.title, "thumb": poster,
                    "lib_id": lib.id, "rating_key": "", "src_id": src.id,
                    "path": e["rel"], "show": show_title,
                    "season": e["season"], "ep": e["ep"], "year": "",
                    "position": cur.position_s, "duration": cur.duration_s,
                    "updated": cur.updated_at.isoformat(),
                })
                continue
            watched = sum(1 for _, w in mine if w and w.completed)
            if not watched or watched >= len(eps):
                continue           # neither started nor finished: no next one
            nxt = next((e for e, w in mine
                        if not (w and (w.completed or w.position_s >= 30))), None)
            if not nxt:
                continue
            it = fslib._ep_item(nxt, src.id, show_title)
            extra.append({
                "item_key": f"file:{src.id}:{nxt['rel']}", "source": "file",
                "provider": src.kind, "kind": "episode", "title": it["title"], "thumb": poster,
                "lib_id": lib.id, "rating_key": "", "src_id": src.id,
                "path": nxt["rel"], "show": show_title,
                "season": nxt["season"], "ep": nxt["ep"], "year": "",
                "position": 0, "duration": 0,   # no ffprobe: duration unknown
                "updated": max((w.updated_at.isoformat() for _, w in mine if w),
                               default=""),
            })
    return extra


def _epoch_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else ""


async def _resume_entry(db: Session, w: WatchState, lang: str) -> dict:
    e = {"item_key": w.item_key, "source": "other", "provider": "other",
         "kind": w.kind,
         "title": w.title, "thumb": "", "lib_id": None, "rating_key": "",
         "src_id": None, "path": "", "show": "", "season": None, "ep": None,
         "year": "", "position": w.position_s, "duration": w.duration_s,
         "updated": w.updated_at.isoformat()}
    parts = w.item_key.split(":", 2)
    if parts[0] == "plex" and len(parts) == 3 and parts[1].isdigit():
        e["source"] = "plex"
        e["provider"] = "plex"
        lib_id, rk = int(parts[1]), parts[2]
        e["lib_id"], e["rating_key"] = lib_id, rk
        lib = db.get(Library, lib_id)
        # Dispatcharr VOD virtual library: same card (source «plex»), but
        # the badge must tell the truth of the origin and the cover art
        # comes from the Dispatcharr catalog + TMDB cache, not from a
        # nonexistent Plex
        if darrvod.is_darr(db, lib):
            e["provider"] = "dispatcharr"
            try:
                d = await darrvod.resume_info(db, lib, rk)
                e["title"] = d.get("title") or w.title
                e["thumb"] = d.get("thumb") or ""
                e["show"] = d.get("grandparentTitle") or ""
                e["season"], e["ep"] = d.get("parentIndex"), d.get("index")
                e["year"] = str(d.get("year") or "")[:4]
                if not e["duration"] and d.get("duration"):
                    e["duration"] = int(d["duration"]) // 1000
            except Exception:      # noqa: BLE001 — Dispatcharr down: stored title and next
                pass
            return e
        cfg = json.loads((lib.config_json if lib else None) or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if base and tok:
            try:
                from .plex import client_id
                d = await plex.get_item(base, tok, client_id(), rk)
                e["title"] = d.get("title") or w.title
                e["thumb"] = d.get("thumb") or ""
                e["show"] = d.get("grandparentTitle") or ""
                e["season"], e["ep"] = d.get("parentIndex"), d.get("index")
                e["year"] = str(d.get("year") or "")[:4]
                if not e["duration"] and d.get("duration"):
                    e["duration"] = int(d["duration"]) // 1000
                # on episodes Plex's thumb is a frame capture: we ask for
                # the series' cover art (more dignified, and matches the
                # row — which for Plex series already uses the show's poster)
                if d.get("kind") == "episode" and d.get("grandparentRatingKey"):
                    try:
                        show = await plex.get_item(base, tok, client_id(),
                                                   str(d["grandparentRatingKey"]))
                        e["thumb"] = show.get("thumb") or e["thumb"]
                    except Exception:      # noqa: BLE001 — no show poster, I keep the episode's
                        pass
            except Exception:      # noqa: BLE001 — Plex down: the stored title suffices
                pass
    elif parts[0] == "file" and len(parts) == 3 and parts[1].isdigit():
        e["source"] = "file"
        e["src_id"], e["path"] = int(parts[1]), parts[2]
        src = db.get(Source, e["src_id"])
        # local | nfs | cifs: the badge distinguishes the file's real origin
        e["provider"] = src.kind if src else "file"
        e["thumb"] = _file_thumb(db, e["src_id"], e["path"], lang)
    else:
        # prefixes of providers that don't exist yet: the badge gets ahead
        e["provider"] = {"yt": "youtube", "jelly": "jellyfin",
                         "darr": "dispatcharr"}.get(parts[0], "other")
    return e


def _file_thumb(db: Session, src_id: int, path: str, lang: str) -> str:
    """A file's TMDB cover art, only from the KV cache (no network: the row
    doesn't wait around for TMDB). The cache goes by library and relative
    path to it, and the watch key doesn't say which library each file
    belongs to (Browse's comes relative to the source): we try the
    plausible combinations — they're KV reads, not queries to anyone."""
    from ..metadata import _lang_chain
    langs = dict.fromkeys([_lang_chain(lang),
                           "en" if _lang_chain(lang) == "es" else "es"])
    for lib in db.exec(select(Library).where(Library.source_id == src_id)).all():
        try:
            if not fslib.is_fs(db, lib):
                continue
        except Exception:          # noqa: BLE001 — source deleted: next one
            continue
        rels = [path]
        if lib.source_key:
            if path.startswith(lib.source_key + "/"):
                rels.append(path[len(lib.source_key) + 1:])
            else:
                rels.append(f"{lib.source_key}/{path}")
        for rel in rels:
            for lg in langs:
                # the manual «fix match» rules over the automatic cache (same as on the card)
                for key in (f"tmdb:pin:fs:{lib.id}:{rel}",
                            f"tmdb:v2:{lg}:fs:{lib.id}:{rel}"):
                    r = db.get(KV, key)
                    if not r:
                        continue
                    try:
                        m = json.loads(r.value).get("match") or {}
                    except ValueError:
                        continue
                    if m.get("poster"):
                        return m["poster"]
    return ""


class WatchIn(BaseModel):
    item_key: str
    kind: str = ""
    title: str = ""
    thumb: str = ""
    position: int = 0
    duration: int = 0
    completed: bool = False


@api.post("/watch")
def post_watch(payload: WatchIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """Progress heart (Web SPA) or explicit completion (ended)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key is empty")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=payload.completed or None, thumb=payload.thumb)
    return {"ok": True}


@api.post("/watch/seen")
def mark_seen(payload: WatchIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Mark as watched by hand (what was watched outside VASS)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key is empty")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=True, thumb=payload.thumb)
    return {"ok": True}


@api.delete("/watch")
def clear_watch(item_key: str, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Mark as unwatched: an express "unwatched" stays (it beats Plex's
    viewCount, and erases the resume point)."""
    watch_mod.mark_unwatched(db, user.id, item_key)
    return {"ok": True}


class HideIn(BaseModel):
    item_key: str


@api.post("/watch/hide")
def hide_resume(payload: HideIn, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Remove from «Continue watching» WITHOUT marking watched and without
    touching Plex: the moment of removal is logged and the row ignores the
    item until progress NEWER than that moment appears (on any device:
    Plex moves its lastViewedAt, VASS its watch_states). That's how the row
    gets cleaned of what one won't resume anymore without lying to anyone
    about whether it was watched or not. Whoever removes it and then hits
    play, recovers it from where it left off."""
    if not payload.item_key:
        raise HTTPException(400, "item_key is empty")
    key = f"cwhide:{user.id}"
    now = int(datetime.now(timezone.utc).timestamp())
    hidden = {k: v for k, v in _hidden_map(db, user.id).items()
              if now - v < 90 * 86400}      # old removals prune themselves
    hidden[payload.item_key] = now
    r = db.get(KV, key)
    v = json.dumps(hidden)
    if r:
        r.value = v
    else:
        db.add(KV(key=key, value=v))
    db.commit()
    return {"ok": True}


class PrefIn(BaseModel):
    item_key: str
    audio: str = ""     # language tag of the chosen audio track
    sub: str = ""       # subtitle track id ('' = no subs)
    q: str = ""         # resolution height chosen on the card ('' = plugin's floor)


@api.get("/watch/prefs")
def get_prefs(user: User = Depends(require_user), db: Session = Depends(get_session)):
    """Tracks chosen per item (audio/subs): the card preloads them on open."""
    pref = f"playpref:{user.id}:"
    out = {}
    for r in db.exec(select(KV).where(KV.key.startswith(pref))).all():
        try:
            out[r.key[len(pref):]] = json.loads(r.value)
        except ValueError:
            pass
    return out


@api.put("/watch/prefs")
def put_prefs(payload: PrefIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Store the tracks the item is played with, for next time."""
    if not payload.item_key:
        raise HTTPException(400, "item_key is empty")
    key = f"playpref:{user.id}:{payload.item_key}"
    q = str(payload.q or "").strip()
    v = json.dumps({"audio": payload.audio or "", "sub": payload.sub or "",
                    "q": q if q.isdigit() else ""})
    r = db.get(KV, key)
    if r:
        r.value = v
    else:
        db.add(KV(key=key, value=v))
    db.commit()
    return {"ok": True}


class BulkIn(BaseModel):
    lib_id: int
    keys: list[str]        # ratingKeys of movies, series or seasons
    watched: bool


@api.post("/watch/bulk")
async def bulk_watch(payload: BulkIn, user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Mark watched/unwatched in bulk: a movie, a season, a series or the
    grid selection. Series expand to all their episodes (allLeaves), which
    is how Plex understands it."""
    lib = db.get(Library, payload.lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    entries: list[dict] = []
    markers: list[tuple[str, str]] = []   # (item_key, kind) of series/season
    if fslib.is_fs(db, lib):
        for k in payload.keys:
            for e in await run_in_threadpool(fslib.leaves, lib.id, k, "es"):
                fs = e.get("_fs") or {}
                if not fs:
                    continue
                # in files watching lives under file:{src}:{path}, which is
                # the key card and player use (not the encrypted ratingKey)
                entries.append({"item_key": f"file:{fs['src']}:{fs['path']}",
                                "title": e.get("title") or "",
                                "duration": int((e.get("duration") or 0) / 1000),
                                "kind": "episode" if e.get("kind") == "episode" else "movie"})
            if not k.startswith("f"):     # series or season (not movie): marker
                markers.append((f"plex:{lib.id}:{k}", "show"))
                if k.startswith("d"):     # series: also its seasons
                    for s in await run_in_threadpool(fslib.children, lib.id, k, "es"):
                        markers.append((f"plex:{lib.id}:{s['ratingKey']}", "season"))
    else:
        cfg = json.loads(lib.config_json or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if not base or not tok:
            raise HTTPException(500, "library without a stored connection")
        from .plex import client_id
        try:
            for k in payload.keys:
                head = await plex.get_item(base, tok, client_id(), k)
                # a movie is its own leaf; a series expands with allLeaves
                # (which does NOT work on seasons: it returns empty); a
                # season expands with children, which gives its episodes raw
                if head.get("kind") == "movie":
                    eps = [head]
                elif head.get("kind") == "season":
                    eps = await plex.get_children(base, tok, client_id(), k)
                else:
                    eps = await plex.get_all_leaves(base, tok, client_id(), k)
                if head.get("kind") in ("show", "season"):
                    markers.append((f"plex:{lib.id}:{k}", head["kind"]))
                if head.get("kind") == "show":
                    # and the seasons below: if we mark the whole series,
                    # each season's eyes must learn (a zero row of a season
                    # would win if we don't step on it too)
                    for s in await plex.get_children(base, tok, client_id(), k):
                        markers.append((f"plex:{lib.id}:{s['ratingKey']}", "season"))
                for e in eps:
                    entries.append({"item_key": f"plex:{lib.id}:{e['ratingKey']}",
                                    "title": e.get("title") or "",
                                    "duration": int((e.get("duration") or 0) / 1000),
                                    "kind": e.get("kind") or "movie"})
        except Exception as e:      # noqa: BLE001
            raise HTTPException(502, f"Plex didn't respond: {e}")
    n = watch_mod.bulk_apply(db, user.id, entries, payload.watched)
    # Marker row also for the requested key (series or season): the grid and
    # the season eyes read VASS's state, which is reactive; Plex's report
    # (viewedLeafCount) doesn't learn until the list reloads.
    for mk, kind in markers:
        if payload.watched:
            watch_mod.touch(db, user.id, mk, 0, 0, "", kind, completed=True, sync=False)
        else:
            watch_mod.mark_unwatched(db, user.id, mk, kind, "")
    return {"ok": True, "n": n}
