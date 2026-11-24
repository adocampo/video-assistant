"""Ajustes globales: hoy solo el quemado de subtítulos PGS (escondido en
Ajustes → Sistema). Se aplica en caliente: transcode y precalentado leen el
flag en memoria que sincroniza va/settings.py."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from .. import settings as settings_mod
from ..auth import require_user
from ..db import User, get_session

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def get_settings(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    return settings_mod.load(db)


class SettingsIn(BaseModel):
    pgsSubs: bool | None = None
    groupSync: bool | None = None
    tmdbApiKey: str | None = None
    epgDays: int | None = None
    epgRefreshMins: int | None = None
    movieDetail: str | None = None


@router.put("/settings")
def put_settings(payload: SettingsIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    return settings_mod.save(db, payload.model_dump(exclude_none=True))
