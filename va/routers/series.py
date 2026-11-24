"""Endpoints de Series (el «Artistas» de VA): favoritos y metadatos TMDB.

La navegación pura (series → temporadas → episodios) vive en el router de
Plex; aquí va lo que no depende del proveedor: el corazón de favoritos y la
ficha enriquecida de TMDB (sinopsis de temporadas, stills de episodios y
series relacionadas).
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import metadata
from .. import watch
from ..auth import require_user
from ..db import Favorite, User, get_session

router = APIRouter(prefix="/api", tags=["series"])


# --- favoritos (el corazón estilo MA) ---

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
    # favorito aquí = watchlist en Plex (fire-and-forget; TODO Jellyfin)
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


# --- TMDB: ficha enriquecida de series ---

def _require_tmdb() -> None:
    if not metadata.tmdb_configured():
        raise HTTPException(404, "TMDB sin configurar (Ajustes → Sistema)")


@router.get("/tmdb/tv/{tmdb_id}")
def tmdb_tv(tmdb_id: int, lang: str = "en",
            user: User = Depends(require_user),
            db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_details(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/tv/{tmdb_id}/season/{season}")
def tmdb_tv_season(tmdb_id: int, season: int, lang: str = "en",
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_season(db, tmdb_id, season, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/tv/{tmdb_id}/recommendations")
def tmdb_tv_recs(tmdb_id: int, lang: str = "en",
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.tv_recommendations(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")
