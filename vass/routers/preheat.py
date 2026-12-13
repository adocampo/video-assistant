"""Subtitle preheating endpoints: status, manual control and per
source/library config. Saving file-source config lives in the sources PUT
(`preheat` field); here goes the Plex libraries one."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import preheat, plex
from ..auth import require_user
from ..db import Library, PreheatItem, User, get_session
from ..transcode import core as tcore

router = APIRouter(prefix="/api", tags=["preheat"])


@router.get("/preheat/status")
def get_status(user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return preheat.status(db)


@router.post("/preheat/start")
def start_engine(user: User = Depends(require_user)):
    preheat.set_paused(False)
    return {"paused": False}


@router.post("/preheat/stop")
def stop_engine(user: User = Depends(require_user)):
    preheat.set_paused(True)
    return {"paused": True}


@router.post("/preheat/scan")
def scan_now(user: User = Depends(require_user)):
    preheat.scan_now()
    return {"ok": True}


class PreheatCfgIn(BaseModel):
    enabled: bool = False
    mode: Literal["new", "all"] = "new"
    schedule: Literal["night", "always"] = "night"
    start: str = "02:00"
    end: str = "07:00"
    lang: str = "es"
    prio: int = 0


@router.put("/libraries/{lib_id}/preheat")
def set_lib_preheat(lib_id: int, payload: PreheatCfgIn,
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    cfg = json.loads(lib.config_json or "{}")
    cfg["preheat"] = preheat.sanitize_cfg(payload.model_dump())
    lib.config_json = json.dumps(cfg)
    db.commit()
    return {"ok": True, "preheat": cfg["preheat"]}


@router.get("/preheat/queue")
def queue(scope: str = "", state: str = "pending", limit: int = 50,
          user: User = Depends(require_user),
          db: Session = Depends(get_session)):
    """A slice of the queue for debugging (pending/done of a source)."""
    q = select(PreheatItem).where(PreheatItem.state == state)
    if scope:
        q = q.where(PreheatItem.scope == scope)
    rows = db.exec(q.order_by(PreheatItem.prio.desc(), PreheatItem.id)
                   .limit(min(limit, 200))).all()
    return [{"item_key": r.item_key, "title": r.title, "state": r.state,
             "prio": r.prio, "detail": r.detail} for r in rows]


@router.get("/subs/cached/{lib_id}/{rating_key}")
async def subs_cached(lib_id: int, rating_key: str,
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Which of the item's subtitle tracks are already extracted in the cache:
    the card shows them as «ready» so the user knows whether they'll wait."""
    from .plex import client_id
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    from .. import fslib
    if fslib.is_fs(db, lib):
        # files: the subtitles are external tracks next to the video, there's
        # no extraction cache to consult
        return {"cached": [], "partial": []}
    from .. import darrvod
    if darrvod.is_darr(db, lib):
        # Dispatcharr VOD: its VS cache lives in darrvod (by uuid), not here;
        # the card has nothing to mark as «ready»
        return {"cached": [], "partial": []}
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "library without a stored connection")
    d = await plex.get_item(base, tok, client_id(), rating_key)
    subs = [s for m in (d.get("media") or [])
            for p in (m.get("parts") or [])
            for s in (p.get("subtitle_streams") or [])]
    # we distinguish full from partial tracks (credits, signs only):
    # «full» ≈ one cue per 2 min of footage. PGS are not cached: they're
    # burned in-stream, so they count as ready if the global setting is on
    min_cues = max(2, (d.get("duration") or 0) // 120000)
    cached, partial = [], []
    for s in subs:
        if (s.get("codec") or "") in tcore.PGS_CODECS:
            if tcore.PGS["enabled"]:
                cached.append(str(s["id"]))
            continue
        h = tcore.sub_cached(s)
        if not h:
            continue
        dst = cached if tcore.sub_cue_count(h) >= min_cues else partial
        dst.append(str(s["id"]))
    return {"cached": cached, "partial": partial}


@router.delete("/subs/cache/{lib_id}/{rating_key}")
async def subs_evict(lib_id: int, rating_key: str,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Dumps the item's subtitle cache (and requeues the preheating if it had
    processed it): for when an extraction went bad or partial."""
    import os
    from .. import config
    from ..db import PreheatItem
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "library without a stored connection")
    from .plex import client_id
    d = await plex.get_item(base, tok, client_id(), rating_key)
    ids = {str(s["id"]) for m in (d.get("media") or [])
           for p in (m.get("parts") or [])
           for s in (p.get("subtitle_streams") or [])}
    n = 0
    for f in os.listdir(config.CACHE_DIR):
        stem = f.rsplit(".", 1)[0]
        if stem in ids:
            try:
                os.unlink(os.path.join(config.CACHE_DIR, f))
                n += 1
            except OSError:
                pass
    row = db.exec(select(PreheatItem).where(
        PreheatItem.scope == f"lib:{lib_id}",
        PreheatItem.item_key == rating_key)).first()
    if row:
        row.state, row.tries, row.detail = "pending", 0, ""
        row.done_at = None
        db.commit()
    return {"evicted": n, "requeued": bool(row)}
