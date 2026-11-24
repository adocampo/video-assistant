"""Endpoints de visionado: badges del catálogo, reanudación y marcado manual."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import watch as watch_mod
from ..auth import require_user
from ..db import User, WatchState, get_session

api = APIRouter(prefix="/api", tags=["watch"])


@api.get("/watch")
def list_watch(user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """Todo el historial de visionado del usuario (los badges salen de aquí)."""
    rows = db.exec(select(WatchState)
                   .where(WatchState.user_id == user.id)).all()
    return [{"item_key": w.item_key, "kind": w.kind, "title": w.title,
             "position": w.position_s, "duration": w.duration_s,
             "completed": w.completed,
             "updated": w.updated_at.isoformat()} for w in rows]


class WatchIn(BaseModel):
    item_key: str
    kind: str = ""
    title: str = ""
    position: int = 0
    duration: int = 0
    completed: bool = False


@api.post("/watch")
def post_watch(payload: WatchIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """Corazón de progreso (SPA Web) o finalización explícita (ended)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=payload.completed or None)
    return {"ok": True}


@api.post("/watch/seen")
def mark_seen(payload: WatchIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Marcar como vista a mano (lo que se vio fuera de VA)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=True)
    return {"ok": True}


@api.delete("/watch")
def clear_watch(item_key: str, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Marcar como no vista: queda un "no vista" expreso (gana sobre el
    viewCount de Plex, y borra el punto de reanudación)."""
    watch_mod.mark_unwatched(db, user.id, item_key)
    return {"ok": True}
