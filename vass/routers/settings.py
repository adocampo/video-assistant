"""Ajustes globales: hoy solo el quemado de subtítulos PGS (escondido en
Ajustes → Sistema). Se aplica en caliente: transcode y precalentado leen el
flag en memoria que sincroniza vass/settings.py."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, delete

from .. import settings as settings_mod
from ..auth import require_user
from ..db import KV, User, get_session

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def get_settings(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    d = settings_mod.load(db)
    # los patrones internos de referencia para que la UI los muestre como
    # placeholder cuando el usuario deja el campo vacío
    d["partRegexDefault"] = settings_mod.PART_RX_DEFAULT
    d["cutRegexDefault"] = settings_mod.CUT_RX_DEFAULT
    return d


class SettingsIn(BaseModel):
    pgsSubs: bool | None = None
    groupSync: bool | None = None
    tmdbApiKey: str | None = None
    epgDays: int | None = None
    epgRefreshMins: int | None = None
    movieDetail: str | None = None
    seerrUrl: str | None = None
    seerrApiKey: str | None = None
    omdbApiKey: str | None = None
    haUrl: str | None = None
    haToken: str | None = None
    partRegex: str | None = None
    cutRegex: str | None = None
    junkRegex: str | None = None


@router.put("/settings")
def put_settings(payload: SettingsIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    try:
        return settings_mod.save(db, payload.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/settings/clear_match_cache")
def clear_match_cache(user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Fuera la caché de matches TMDB: las librerías de ficheros vuelven a
    buscarse desde cero con los patrones de ahora. Las coincidencias
    manuales (tmdb:pin:…) no se tocan."""
    r = db.exec(delete(KV).where(KV.key.like("tmdb:v2:%")))
    db.commit()
    return {"cleared": r.rowcount if hasattr(r, "rowcount") else 0}
