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

`epgDays`: días de guía que VA almacena por delante (refresco de Dispatcharr).
El techo real lo pone la fuente de cada uno (la de 192.168.1.100 llega al
año entero); 365 son ~100k emisiones y ~40 MB por refresco, así que el
default moderado de 30 sube solo si de verdad se mira lejos.

`movieDetail`: cómo se abre la ficha de una película al pinchar su carátula.
"page" (default) = pantalla completa con el fanart de fondo, como la ficha
de las series; "popup" = la ventana flotante de siempre.
"""
import json

from sqlmodel import Session

from .db import KV
from .transcode import core as tcore

KEY = "setti…obal"
DEFAULTS = {"pgsSubs": False, "groupSync": True, "tmdbApiKey": "",
            "epgDays": 30, "epgRefreshMins": 30, "movieDetail": "page"}
# márgenes de los ajustes numéricos (min, max) al guardar
INT_RANGES = {"epgDays": (1, 365), "epgRefreshMins": (5, 1440)}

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
            # cada ajuste se guarda con el tipo de su default (bool, int, str…)
            default = DEFAULTS[k]
            val = patch[k]
            if isinstance(default, bool):
                cfg[k] = bool(val)
            elif isinstance(default, int):
                try:
                    lo, hi = INT_RANGES.get(k, (1, 10 ** 9))
                    cfg[k] = min(hi, max(lo, int(val)))
                except (TypeError, ValueError):
                    pass
            else:
                cfg[k] = str(val or "")
    if cfg.get("movieDetail") not in ("page", "popup"):
        cfg["movieDetail"] = DEFAULTS["movieDetail"]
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
