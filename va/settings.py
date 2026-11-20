"""Ajustes globales (persistidos en KV bajo una sola clave).

`pgsSubs` activa el quemado de subtítulos de imagen (PGS): la caché guarda
el .sup tal cual (stream copy, sin OCR) y el transcodificador lo quema con
el filtro subtitles de ffmpeg (pgssub → bitmaps de libass). Va escondido en
Ajustes → Sistema porque el quemado PGS encarece la reproducción.

`groupSync` (por defecto activo): al reproducir en un grupo, el miembro Web
no arranca hasta que las pantallas externas reportan playing/loading en HA.
El Show tarda más en bufferizar y sin esto la tele va un paso por detrás.

`tmdbApiKey`: clave de TMDB para la ficha de los ficheros sueltos (va en
Ajustes → Sistema; gratis en themoviedb.org). Vacía = sin ficha, la UI se
apaña con el nombre del fichero.
"""
import json

from sqlmodel import Session

from .db import KV
from .transcode import core as tcore

KEY = "setti…obal"
DEFAULTS = {"pgsSubs": False, "groupSync": True, "tmdbApiKey": ""}

_cur = dict(DEFAULTS)


def current() -> dict:
    """Valor en memoria (lo leen transcode/preheat sin tocar la BD)."""
    return dict(_cur)


def _apply(cfg: dict) -> None:
    tcore.PGS["enabled"] = bool(cfg.get("pgsSubs"))


def load(db: Session) -> dict:
    global _cur
    cfg = dict(DEFAULTS)
    r = db.get(KV, KEY)
    if r:
        try:
            cfg.update(json.loads(r.value))
        except ValueError:
            pass
    _cur = cfg
    _apply(cfg)
    return dict(cfg)


def save(db: Session, patch: dict) -> dict:
    global _cur
    cfg = load(db)
    for k in DEFAULTS:
        if k in patch:
            # cada ajuste se guarda con el tipo de su default (bool, str…)
            default = DEFAULTS[k]
            val = patch[k]
            cfg[k] = bool(val) if isinstance(default, bool) else str(val or "")
    v = json.dumps(cfg)
    r = db.get(KV, KEY)
    if r:
        r.value = v
    else:
        db.add(KV(key=KEY, value=v))
    db.commit()
    _cur = cfg
    _apply(cfg)
    return dict(cfg)
