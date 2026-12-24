"""Endpoints for file sources (local/NFS/CIFS) and Dispatcharr.

Source = Source(kind=local|nfs|cifs|dispatcharr) with config_json:
  local        {path}
  nfs          {server, export, options}
  cifs         {server, share, username, password, options}
  dispatcharr  {url, username, password, token?}
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlmodel import Session, col, select

from .. import dispatcharr, epg, fsutil
from ..epg import Airing
from ..auth import require_user
from ..config import DATA_DIR
from ..db import Library, Source, User, get_session

router = APIRouter(prefix="/api", tags=["sources"])

FS_KINDS = ("local", "nfs", "cifs")


def _cfg(s: Source) -> dict:
    return json.loads(s.config_json or "{}")


def _json(s: Source) -> dict:
    cfg = _cfg(s)
    if s.kind == "local":
        sub = cfg.get("path", "")
    elif s.kind == "nfs":
        sub = f"{cfg.get('server')}:{cfg.get('export')}"
    elif s.kind == "cifs":
        sub = f"\\\\{cfg.get('server')}\\{cfg.get('share')}"
    elif s.kind == "dispatcharr":
        sub = cfg.get("url", "")
    else:
        sub = ""
    return {"id": s.id, "kind": s.kind, "name": s.name, "sub": sub}


def _get_source(db: Session, source_id: int, kind: str | None = None) -> Source:
    s = db.get(Source, source_id)
    if not s or (kind and s.kind != kind):
        raise HTTPException(404, "source not found")
    return s


def _fs_root(s: Source) -> Path:
    cfg = _cfg(s)
    if s.kind == "local":
        root = Path(cfg["path"])
        if not root.is_dir():
            raise HTTPException(404, "the local path doesn't exist")
        return root
    mp = fsutil.mount_point(s.id)
    if not fsutil.is_mounted(mp):
        # lazy remount attempt
        ok, err = mount_source(s)
        if not ok:
            raise HTTPException(502, f"mount is down: {err}")
    return mp


def mount_source(s: Source) -> tuple[bool, str]:
    cfg = _cfg(s)
    mp = fsutil.mount_point(s.id)
    if s.kind == "nfs":
        return fsutil.mount_nfs(mp, cfg["server"], cfg["export"],
                                cfg.get("options", ""))
    if s.kind == "cifs":
        return fsutil.mount_cifs(mp, cfg["server"], cfg["share"],
                                 cfg.get("username", ""),
                                 cfg.get("password", ""),
                                 cfg.get("options", ""))
    return True, ""


# --- add / remove ---

class LocalIn(BaseModel):
    name: str
    path: str
    preheat: dict | None = None


class NfsIn(BaseModel):
    name: str
    server: str
    export: str
    options: str = ""
    preheat: dict | None = None


class CifsIn(BaseModel):
    name: str
    server: str
    share: str
    username: str = ""
    password: str = ""
    options: str = ""
    preheat: dict | None = None


class DarrIn(BaseModel):
    name: str
    url: str
    username: str
    password: str


def _ph_in(raw: dict | None) -> dict | None:
    """The preheat block of the source add, sanitized (None = don't touch)."""
    from .. import preheat as ph
    return ph.sanitize_cfg(raw) if raw else None


def _add(db: Session, kind: str, name: str, cfg: dict) -> Source:
    s = Source(kind=kind, name=name, config_json=json.dumps(cfg))
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


@router.post("/sources/local")
def add_local(payload: LocalIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    p = Path(payload.path)
    if not p.is_dir():
        raise HTTPException(400, f"path doesn't exist: {payload.path}")
    cfg = {"path": str(p)}
    if (ph := _ph_in(payload.preheat)) is not None:
        cfg["preheat"] = ph
    return _json(_add(db, "local", payload.name, cfg))


@router.post("/sources/nfs")
def add_nfs(payload: NfsIn, user: User = Depends(require_user),
            db: Session = Depends(get_session)):
    cfg = payload.model_dump()
    cfg["preheat"] = _ph_in(cfg.get("preheat"))
    s = _add(db, "nfs", payload.name, cfg)
    ok, err = mount_source(s)
    if not ok:
        db.delete(s)
        db.commit()
        raise HTTPException(400, f"could not mount the NFS: {err}")
    return _json(s)


@router.post("/sources/cifs")
def add_cifs(payload: CifsIn, user: User = Depends(require_user),
             db: Session = Depends(get_session)):
    cfg = payload.model_dump()
    cfg["preheat"] = _ph_in(cfg.get("preheat"))
    s = _add(db, "cifs", payload.name, cfg)
    ok, err = mount_source(s)
    if not ok:
        db.delete(s)
        db.commit()
        raise HTTPException(400, f"could not mount the CIFS: {err}")
    return _json(s)


@router.post("/sources/dispatcharr")
async def add_darr(payload: DarrIn, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    base = payload.url.rstrip("/")
    try:
        tok = await dispatcharr.get_token(base, payload.username, payload.password)
    except httpx.HTTPError as e:
        raise HTTPException(400, f"could not authenticate in Dispatcharr: {e}")
    return _json(_add(db, "dispatcharr", payload.name, {
        "url": base, "username": payload.username,
        "password": payload.password, "token": tok}))


def _status(s: Source) -> str:
    """Status shown on the source's configuration page."""
    cfg = _cfg(s)
    if s.kind == "local":
        return "ok" if Path(cfg.get("path", "")).is_dir() else "missing"
    if s.kind in FS_KINDS:
        return "mounted" if fsutil.is_mounted(fsutil.mount_point(s.id)) else "down"
    return "ok"  # dispatcharr: the token is checked when editing


def _safe_cfg(s: Source) -> dict:
    return {k: v for k, v in _cfg(s).items() if k not in ("password", "token")}


@router.get("/sources/{source_id}")
def get_source(source_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind == "plex":
        raise HTTPException(404, "source not found")
    return {**_json(s), "config": _safe_cfg(s), "status": _status(s)}


class SourceUpdate(BaseModel):
    name: str = ""
    path: str | None = None
    server: str | None = None
    export: str | None = None
    share: str | None = None
    username: str | None = None
    password: str | None = None  # empty = keep the current one
    options: str | None = None
    url: str | None = None
    preheat: dict | None = None  # preheat block (None = don't touch)


@router.put("/sources/{source_id}")
async def upd_source(source_id: int, payload: SourceUpdate,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    from fastapi.concurrency import run_in_threadpool

    s = _get_source(db, source_id)
    if s.kind == "plex":
        raise HTTPException(404, "source not found")
    new = _cfg(s)
    if payload.name.strip():
        s.name = payload.name.strip()
    if payload.preheat is not None:
        new["preheat"] = _ph_in(payload.preheat)

    if s.kind == "local":
        if payload.path is not None:
            new["path"] = payload.path.strip()
        if not Path(new.get("path", "")).is_dir():
            raise HTTPException(400, f"path doesn't exist: {new.get('path')}")
    elif s.kind == "nfs":
        for k in ("server", "export", "options"):
            if getattr(payload, k) is not None:
                new[k] = getattr(payload, k).strip()
    elif s.kind == "cifs":
        for k in ("server", "share", "username", "options"):
            if getattr(payload, k) is not None:
                new[k] = getattr(payload, k).strip()
        if payload.password:  # empty = keep the stored password
            new["password"] = payload.password
    elif s.kind == "dispatcharr":
        if payload.url is not None:
            new["url"] = payload.url.strip().rstrip("/")
        if payload.username is not None:
            new["username"] = payload.username.strip()
        if payload.password:
            new["password"] = payload.password
        try:
            new["token"] = await dispatcharr.get_token(
                new.get("url", ""), new.get("username", ""),
                new.get("password", ""))
        except httpx.HTTPError as e:
            raise HTTPException(400, f"could not authenticate in Dispatcharr: {e}")

    s.config_json = json.dumps(new)
    db.commit()
    db.refresh(s)

    # NFS/CIFS: remount with the new config (if it fails, the source stays
    # stored and it will be retried when browsing; we warn with the warning)
    warning = ""
    if s.kind in FS_KINDS:
        await run_in_threadpool(fsutil.umount, fsutil.mount_point(s.id))
        ok, err = await run_in_threadpool(mount_source, s)
        if not ok:
            warning = err
    return {**_json(s), "config": _safe_cfg(s), "status": _status(s),
            "warning": warning}


@router.get("/sources")
def list_sources(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    kinds = (*FS_KINDS, "dispatcharr")
    rows = db.exec(select(Source).where(Source.kind.in_(kinds))).all()  # type: ignore
    return [_json(s) for s in rows]


@router.delete("/sources/{source_id}")
def del_source(source_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind in FS_KINDS:
        fsutil.umount(fsutil.mount_point(s.id))
    # child libraries die with the source: if they were left orphaned, their
    # /items would fail and they emptied the catalog's whole grid
    for lib in db.exec(select(Library).where(Library.source_id == source_id)).all():
        db.delete(lib)
    db.delete(s)
    db.commit()
    return {"ok": True}


# --- file browser for adding sources ---

@router.get("/fsdirs")
def fs_dirs(path: str = "", user: User = Depends(require_user)):
    """List of a server path's subdirectories: what the folder browser of
    the «Add source» dialog uses. Directories only, hidden ones skipped;
    no fixed root (whoever adds sources can already read any path through
    the form itself)."""
    import os
    p = os.path.realpath(path.strip() or "/")
    if not os.path.isdir(p):
        raise HTTPException(404, "doesn't exist or isn't a directory")
    try:
        entries = sorted(os.scandir(p), key=lambda e: e.name.lower())
    except PermissionError:
        raise HTTPException(403, "no permission to read the directory")
    dirs = []
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir(follow_symlinks=True):
                dirs.append({"name": e.name, "path": os.path.join(p, e.name)})
        except OSError:
            pass   # broken symlinks, piles that poke…
    parent = os.path.dirname(p) or None
    if p == "/":
        parent = None
    return {"path": p, "parent": parent, "dirs": dirs}


# --- file browsing ---

@router.get("/sources/{source_id}/content-scan")
def source_content_scan(source_id: int, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """What does this file source hold? Series, movies or a mix, with
    examples: enough to know which library to add it as."""
    from .. import contentscan
    s = _get_source(db, source_id)
    if s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(400, "the scan only applies to file sources")
    root = _fs_root(s)
    return contentscan.scan(root)


# --- libraries over file sources ---

class FsLibIn(BaseModel):
    title: str
    path: str = ""          # relative path inside the source
    kind: str = "movie"     # movie | show


def _fslib_json(l: Library, db: Session) -> dict:
    src = db.get(Source, l.source_id) if l.source_id else None
    return {"id": l.id, "title": l.title, "kind": l.kind,
            "path": l.source_key, "source_id": l.source_id,
            "source_kind": (src.kind if src else "other")}


@router.get("/fs/{source_id}/libraries")
def fs_libraries(source_id: int, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "file sources only")
    libs = db.exec(select(Library).where(Library.source_id == source_id)
                   .order_by(col(Library.id))).all()
    return [_fslib_json(l, db) for l in libs]


@router.post("/fs/{source_id}/libraries")
def add_fs_library(source_id: int, payload: FsLibIn,
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "file sources only")
    if payload.kind not in ("movie", "show"):
        raise HTTPException(400, "invalid library kind")
    rel = payload.path.strip().strip("/")
    target = fsutil.safe_join(_fs_root(s), rel)
    if not target.is_dir():
        raise HTTPException(404, "the folder doesn't exist in the source")
    dup = db.exec(select(Library).where(Library.source_id == source_id,
                                        col(Library.source_key) == rel)).first()
    if dup:
        raise HTTPException(409, "there's already a library in that folder")
    lib = Library(source_id=source_id, source_key=rel, kind=payload.kind,
                  title=payload.title.strip() or target.name,
                  # the source's name in config_json: «Libraries» shows it
                  # as a subtitle without an extra query
                  config_json=json.dumps({"server": s.name}))
    db.add(lib)
    db.commit()
    db.refresh(lib)
    from .. import fslib
    fslib.invalidate(lib.id)
    return _fslib_json(lib, db)


@router.get("/fs/{source_id}/ls")
def fs_ls(source_id: int, path: str = "",
          user: User = Depends(require_user),
          db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "not a file source")
    root = _fs_root(s)
    try:
        entries = fsutil.ls(root, path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # we mark the files whose subtitles are already extracted (preheated)
    from ..db import PreheatItem
    done = {r.item_key for r in db.exec(select(PreheatItem).where(
        PreheatItem.scope == f"src:{source_id}",
        PreheatItem.state == "done")).all()}
    base = path.strip("/")
    for e in entries:
        if not e["dir"]:
            rel = f"{base}/{e['name']}" if base else e["name"]
            e["subs"] = rel in done
    parent = "/".join(path.strip("/").split("/")[:-1])
    return {"path": path.strip("/"), "parent": parent, "entries": entries}


@router.get("/fs/{source_id}/tracks")
def fs_tracks(source_id: int, path: str,
              user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Audio and subtitle tracks of a file. Subs carry a synthetic id and
    whether they're extracted in cache; audio carries the relative index
    (`aindex`) with which /files/ selects it."""
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "not a file source")
    try:
        p = fsutil.safe_join(_fs_root(s), path)
    except ValueError:
        raise HTTPException(400, "invalid path")
    if not p.is_file():
        raise HTTPException(404, "file not found")
    from ..preheat import _probe_auds, _probe_subs
    from ..transcode import core as tcore
    try:
        info = _probe_subs(str(p))
    except Exception:
        return {"audio": [], "subs": []}
    subs = []
    for t in info["subs"]:
        d = dict(t)
        d["cached"] = bool(tcore.sub_cached(t))
        subs.append(d)
    try:
        auds = _probe_auds(str(p))
    except Exception:
        auds = []
    return {"audio": auds, "subs": subs}


@router.get("/meta/lookup")
def meta_lookup(src: int, path: str, lang: str = "en",
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Card of a loose file (TMDB by name), in the interface's language
    with English as fallback. Cached; without an API key it returns
    match:null and the UI makes do with the file name."""
    _get_source(db, src)
    from .. import metadata
    return metadata.lookup(db, path, key=f"src{src}:{path}", lang=lang)


# --- Dispatcharr ---

_LOGO_DIR = DATA_DIR / "logocache"


def _sniff_img(b: bytes) -> str:
    """Image type by magic signature: the disk cache stores no headers."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    if b[:1] == b"<":
        return "image/svg+xml"
    return "application/octet-stream"


async def _darr(s: Source) -> tuple[str, str]:
    cfg = _cfg(s)
    return cfg["url"], cfg["token"]


async def _darr_refresh(db: Session, s: Source) -> str:
    """Dispatcharr's JWT expires: ask for a new token with the stored
    credentials and persist it."""
    cfg = _cfg(s)
    tok = await dispatcharr.get_token(cfg["url"], cfg["username"],
                                      cfg["password"])
    cfg["token"] = tok
    s.config_json = json.dumps(cfg)
    db.commit()
    return tok


@router.get("/tv/channels")
async def tv_channels(q: str = "", user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """IPTV channels by name, for voice («pon la 1», «antena 3»).

    One-minute cache per source: list_channels pages against Dispatcharr
    and voice repeats queries within seconds. Tolerant matching: «la 1»
    matches «La 1», «tele5» matches «Telecinco» doesn't — but «telecinco»
    does; the LLM will retry with the list name we return empty."""
    import unicodedata

    def norm(t: str) -> str:
        t = unicodedata.normalize("NFKD", str(t).lower())
        # decomposed accents aren't alnum: without stripping them first,
        # «Películas» came out split as «peli culas» and nothing matched
        t = "".join(c for c in t if not unicodedata.combining(c))
        return " ".join("".join(c if c.isalnum() else " "
                                for c in t).split())

    hits = []
    groups: list[str] = []
    for s in db.exec(select(Source).where(Source.kind == "dispatcharr",
                                          Source.enabled == True)).all():  # noqa: E712
        try:
            chans = _ch_cache.get(s.id, (0, []))[1]
            if time.time() - _ch_cache.get(s.id, (0, []))[0] > 60:
                cfg = json.loads(s.config_json or "{}")
                try:
                    chans = await dispatcharr.list_channels(cfg["url"], cfg["token"])
                except httpx.HTTPStatusError as e:
                    if e.response.status_code != 401:
                        raise
                    # JWT expired: refresh with credentials and persist it,
                    # like _resolve_darr does when playing
                    tok, cfg = await dispatcharr.refresh_token(cfg)
                    s.config_json = json.dumps(cfg)
                    db.commit()
                    chans = await dispatcharr.list_channels(cfg["url"], tok)
                _ch_cache[s.id] = (time.time(), chans)
        except (httpx.HTTPError, KeyError):
            continue
        for ch in chans:
            if not ch.get("uuid"):
                continue
            grp = str(ch.get("group") or "")
            if grp and grp not in groups:
                groups.append(grp)
            name = norm(ch["name"])
            ngrp = norm(grp)
            score = 0
            if q:
                nq = norm(q)
                if nq == name:
                    score = 3
                elif nq in name or name in nq:
                    score = 2
                elif set(nq.split()) and set(nq.split()) <= set(name.split()):
                    score = 1
                elif nq == ngrp:
                    # «los de noticias»: the category counts as much as a channel
                    score = 2
                elif nq in ngrp or ngrp in nq:
                    score = 1
            else:
                score = 1
            if score:
                hits.append({"score": score, "kind": "channel",
                             "title": ch["name"], "number": ch.get("number"),
                             "group": ch.get("group"), "src_id": s.id,
                             "logo_id": ch.get("logo_id"),
                             "channel_id": ch["id"]})
    hits.sort(key=lambda h: (-h["score"], str(h["title"])))
    for h in hits:
        h.pop("score", None)
    return {"query": q, "items": hits, "groups": sorted(groups)}


_ch_cache: dict[int, tuple[float, list]] = {}


@router.get("/tv/match")
async def tv_match(title: str, year: str = "", date: str = "", lang: str = "en",
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    """Guide program → TMDB card for the full-screen program detail. Source-
    agnostic (Dispatcharr or plugin EPG): it receives the EPG text and asks
    TMDB — as a movie and as a series (the guide airs both); the year helps
    and the date pins the episode (air_date match or a «T3/E5» in the
    title). matched:false when nothing matches or TMDB has no key: the card
    then shows with the EPG data alone. Cached 24 h."""
    return await epg.match_program(db, title, year, date, lang)


@router.get("/tv/upcoming")
async def tv_upcoming(title: str, days: int = Query(7, ge=1, le=30),
                      limit: int = Query(24, ge=1, le=100),
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """«Next airings»: future airings of this program title on any Dispatcharr
    channel (the guide card's «when do they show it again?»). Titles are
    compared normalized, so reruns on other channels count too; ordered by
    start, empty list when nothing is coming."""
    return {"items": await epg.upcoming(db, title, days, limit)}


# --- teleonline: the national grid (plugin channels' EPG) ---
# The feed (vass/teleonline.py) covers what RTVE's own guide doesn't: the
# fast channels and episode-level synopses. These endpoints feed the unified
# card and its «Next airings» for plugin channels; a 404 means "no teleonline
# here" and the card falls back to the source's own guide, exactly as before.

def _tele_enabled() -> bool:
    from .. import settings as settings_mod
    return bool(settings_mod.current().get("teleEpgEnabled", True))


@router.get("/tv/tele/now")
async def tv_tele_now(channel: str, ts: float = 0,
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """What one of our channels is airing now and next according to the
    national grid: {now, next} with episode-level synopses. `ts` (epoch s)
    pins the moment — the card passes the start of the program it opened
    with. 404 when the channel has no mapping or no data, or the setting is
    off: never a regression, the card just keeps the source's own EPG."""
    from .. import teleonline
    if not _tele_enabled():
        raise HTTPException(404, "teleonline guide is off")
    d = teleonline.now_next(db, channel, ts or None)
    if not d:
        raise HTTPException(404, "no teleonline guide for that channel")
    return d


@router.get("/tv/tele/upcoming")
async def tv_tele_upcoming(title: str, days: int = Query(7, ge=1, le=30),
                           limit: int = Query(24, ge=1, le=100),
                           user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """«Next airings» for plugin channels: future slots of this title across
    every mapped channel (normalized match, ordered by start, empty list
    when nothing is coming or the setting is off)."""
    from .. import teleonline
    if not _tele_enabled():
        return {"items": []}
    return {"items": teleonline.upcoming(db, title, days, limit)}


@router.post("/tv/tele/refresh")
async def tv_tele_refresh(user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """Manual feed refresh (shares the lock with the 12 h loop). stored is
    null when the download failed: the previous data stays in place."""
    from .. import teleonline
    n = await teleonline.refresh()
    return {"stored": n, "updated": teleonline.last_refresh(db)}


@router.get("/darr/{source_id}/channels")
async def darr_channels(source_id: int, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    s = _get_source(db, source_id, "dispatcharr")
    base, tok = await _darr(s)
    try:
        return await dispatcharr.list_channels(base, tok)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            try:
                return await dispatcharr.list_channels(base,
                                                       await _darr_refresh(db, s))
            except httpx.HTTPError:
                raise HTTPException(401, "Dispatcharr session expired "
                                         "(check username/password)")
        raise HTTPException(502, f"Dispatcharr answered {e.response.status_code}")
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Dispatcharr doesn't respond: {e}")


def _missing(detail: str) -> HTTPException:
    """404 for a logo or guide the channel doesn't have. Cacheable briefly:
    grids ask again on every visit, and it may still show up later."""
    return HTTPException(404, detail,
                         headers={"Cache-Control": "private, max-age=300"})


@router.get("/darr/{source_id}/logo/{logo_id}")
async def darr_logo(source_id: int, logo_id: int,
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    s = _get_source(db, source_id, "dispatcharr")
    # permanent cache in VASS: GitHub picons are slow and Dispatcharr only
    # caches on demand; a transient 404 would be branded into the browser
    # (it marks it broken and never tries again)
    f = _LOGO_DIR / f"{source_id}_{logo_id}.img"
    if f.is_file() and (b := f.read_bytes()):
        return Response(content=b, media_type=_sniff_img(b),
                        headers={"Cache-Control": "public, max-age=86400"})
    base, tok = await _darr(s)
    try:
        r = await dispatcharr.get_logo(base, tok, logo_id)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise _missing("logo not available")
        try:
            r = await dispatcharr.get_logo(base, await _darr_refresh(db, s),
                                           logo_id)
        except httpx.HTTPError:
            raise _missing("logo not available")
    except httpx.HTTPError:
        raise _missing("logo not available")
    if r.content:
        _LOGO_DIR.mkdir(parents=True, exist_ok=True)
        f.write_bytes(r.content)
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "image/png"),
                    headers={"Cache-Control": "public, max-age=86400"})


# --- EPG (program guide) ---
# Dispatcharr's grid is a single request (~300 KB) covering from now to +24 h
# for all channels; it's cached for a minute in memory so we don't hammer
# Dispatcharr every time someone opens the TV list.
# Careful with the matching: the grid's `tvg_id` is the channel's uuid (or
# its text tvg_id on old channels); the ones that don't match are the ones
# Dispatcharr has no guide assigned. Storage and refresh live in
# vass/epg.py (`airings` table); these endpoints now only read the DB, so
# they're instant and answer even with Dispatcharr down (with data up to
# 30 min old).

def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/darr/{source_id}/epg")
async def darr_epg_now(source_id: int, user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    """Each channel's airing and next program, in a single pass."""
    s = _get_source(db, source_id, "dispatcharr")
    now = time.time()
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.end > now,
        Airing.start < now + 86400).order_by(Airing.start)).all()
    out: dict[str, dict] = {}
    for a in rows:
        slot = out.setdefault(str(a.channel_id), {"now": None, "next": None})
        if a.start <= now:
            # there may be overlaps (the EPG readjusts hours): the latest wins
            slot["now"] = epg.slim(a)
        elif slot["now"] is not None and slot["next"] is None:
            slot["next"] = epg.slim(a)
    return {"generated": now, "channels": out}


@router.get("/darr/{source_id}/epg/search")
async def darr_epg_search(source_id: int, q: str,
                          days: int = Query(0, le=365),
                          user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """«When is X on?» — searches what's stored (future + last 7 days).

    `days=0` (the default) = everything the refresh stores (epgDays setting)."""
    s = _get_source(db, source_id, "dispatcharr")
    return {"results": await epg.search(db, q, source_id=s.id, days=days)}

@router.get("/darr/{source_id}/epg/program")
async def darr_epg_program(source_id: int, channel_id: int, start: float,
                           lang: str = "es",
                           user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """Card of an airing (/airing/… route): program + channel + TMDB match
    (+ episode card if the EPG identifies it)."""
    s = _get_source(db, source_id, "dispatcharr")
    d = await epg.program_detail(db, s, channel_id, start, lang)
    if not d:
        raise HTTPException(404, "airing not found in the guide")
    return d

@router.get("/darr/{source_id}/epg/{channel_id}")
async def darr_epg_schedule(source_id: int, channel_id: int,
                            user: User = Depends(require_user),
                            db: Session = Depends(get_session)):
    """The channel's schedule: what's airing (even if it's been for hours)
    + what comes ahead."""
    s = _get_source(db, source_id, "dispatcharr")
    now = time.time()
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.channel_id == channel_id,
        Airing.end > now - 3600).order_by(Airing.start)).all()
    if not rows:
        raise _missing("no guide for that channel")
    ch_name = ""
    try:
        chans = await dispatcharr.list_channels(*await _darr(s))
        ch = next((c for c in chans if c["id"] == channel_id), None)
        ch_name = ch["name"] if ch else ""
    except Exception:
        pass
    return {"channel": {"id": channel_id, "name": ch_name},
            "programs": [epg.slim(a) for a in rows]}


@router.get("/darr/{source_id}/guide")
async def darr_guide(source_id: int, from_: int = Query(0, alias="from"),
                     hours: int = Query(6, le=48),
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Grid: all channels with airings in the requested window.

    `from` is epoch (0 = now). Returns per channel its airings that touch
    the window, mentally trimmed by the frontend."""
    s = _get_source(db, source_id, "dispatcharr")
    t0 = from_ or int(time.time())
    t1 = t0 + hours * 3600
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.end > t0,
        Airing.start < t1).order_by(Airing.channel_id, Airing.start)).all()
    by_ch: dict[int, list] = {}
    for a in rows:
        by_ch.setdefault(a.channel_id, []).append(epg.slim(a))
    # names/logos: we ask directly (the grid is an explicit action, not a
    # 60 s poll like the channel list). The JWT may have expired since the
    # job's last refresh: retry with a new token.
    base, tok = await _darr(s)
    try:
        chans = await dispatcharr.list_channels(base, tok)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
        chans = await dispatcharr.list_channels(base, await _darr_refresh(db, s))
    out = []
    for c in chans:
        progs = by_ch.pop(c["id"], None)
        if progs:
            out.append({"id": c["id"], "number": c.get("number"),
                        "name": c["name"], "logo_id": c.get("logo_id"),
                        "programs": progs})
    return {"from": t0, "to": t1, "channels": out,
            "updated": epg.last_refresh(db, s.id)}


@router.post("/darr/{source_id}/epg/refresh")
async def darr_epg_refresh(source_id: int, user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """Manual EPG refresh (the «right now» button on the grid). Shares the
    lock with the periodic job: if it coincides, it waits and doesn't
    duplicate."""
    s = _get_source(db, source_id, "dispatcharr")
    n = await epg.refresh_source(db, s)
    return {"stored": n, "updated": epg.last_refresh(db, s.id)}




# --- unified root of the explorer ---

@router.get("/browse")
def browse_root(user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Everything navigable: Plex libraries + file sources + Dispatcharr
    + plugin providers that allow browsing (one more source, no special
    treatment: Browse paints them in their own grid)."""
    from ..plugins import registry
    out = []
    for l in db.exec(select(Library)).all():
        server = json.loads(l.config_json or "{}").get("server", "")
        out.append({"kind": "library", "id": l.id, "title": l.title,
                    "sub": server, "icon": "plex", "lib_kind": l.kind})
    for s in db.exec(select(Source).where(
            Source.kind.in_((*FS_KINDS, "dispatcharr")))).all():  # type: ignore
        j = _json(s)
        out.append({"kind": j["kind"], "id": j["id"], "title": j["name"],
                    "sub": j["sub"],
                    "icon": {"local": "harddisk", "nfs": "nas",
                             "cifs": "samba", "dispatcharr": "tv"}[j["kind"]]})
    for b in registry.browsable():
        if not b.get("navigable", True):
            continue   # the plugin declared capabilities.browse: false
        out.append({"kind": "plugin", "id": b["id"], "title": b["title"],
                    "sub": b["plugin"], "icon": "puzzle", "media": b["media"],
                    "plugin_id": b["plugin_id"], "detail": b["detail"]})
    return out
