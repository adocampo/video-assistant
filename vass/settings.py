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

`epgDays`: días de guía que VASS almacena por delante (refresco de Dispatcharr).
El techo real lo pone la fuente de cada uno (algunas IPTV llegan al
año entero); 365 son ~100k emisiones y ~40 MB por refresco, así que el
default moderado de 30 sube solo si de verdad se mira lejos.

`movieDetail`: cómo se abre la ficha de una película al pinchar su carátula.
"page" (default) = pantalla completa con el fanart de fondo, como la ficha
de las series; "popup" = la ventana flotante de siempre.

`seerrUrl`/`seerrApiKey`: tu Overseerr/Seerr para el botón «pedir» de las
fichas TMDB (las series/pelis que aún no tienes). Vacíos = sin botón.

`omdbApiKey`: clave de OMDb (gratis en omdbapi.com) para enseñar también la
valoración de IMDb y Rotten Tomatoes en las fichas TMDB. Vacía = solo TMDB.

`haUrl`/`haToken`: URL y PAT de servicio de Home Assistant (el que controla
reproductores; no el PAT personal de cada login). Se rellenan en
Ajustes → Home Assistant y mandan sobre las variables VASS_HA_URL/VASS_HA_TOKEN,
que quedan de respaldo para despliegues antiguos.

`partRegex`/`cutRegex`/`junkRegex`: las tripas del emparejador de títulos,
afinables por despliegue sin tocar código. La primera marca qué marcadores
agrupan varios ficheros en una sola peli (pt1, CD2, Parte 1…); la segunda,
dónde empieza la basura de release al buscar en TMDB («X.CD2.DVDRip…» se
busca como «X»); la tercera añade basura extra a la lista interna. Vacías
cada una, se usa su patrón interno. Se aplican en caliente a las búsquedas
nuevas (Ajustes → Sistema).
"""
import json
import re

from sqlmodel import Session

from .db import KV
from .transcode import core as tcore

KEY = "setti…obal"
# marcadores de parte que agrupan ficheros de una misma peli («parte/part»
# incluida: en «Sinsajo Parte 2» es el título oficial tal cual)
PART_RX_DEFAULT = r"(?<![a-z0-9])(?:pt|cd|part(?:e)?|disco)\s*\.?\s*(\d{1,2})\b"
# corte del nombre de cara a TMDB: de aquí al final solo queda basura de
# release; «parte» NO entra (puede ser título oficial)
CUT_RX_DEFAULT = r"(?<![a-z0-9])(?:pt|cd|disco|disk)\s*\.?\s*\d{1,2}\b.*$"
DEFAULTS = {"pgsSubs": False, "groupSync": True, "tmdbApiKey": "",
            "epgDays": 30, "epgRefreshMins": 30, "movieDetail": "page",
            "seerrUrl": "", "seerrApiKey": "", "omdbApiKey": "",
            "haUrl": "", "haToken": "",
            "partRegex": PART_RX_DEFAULT, "cutRegex": CUT_RX_DEFAULT,
            "junkRegex": ""}
# márgenes de los ajustes numéricos (min, max) al guardar
INT_RANGES = {"epgDays": (1, 365), "epgRefreshMins": (5, 1440)}
# ajustes que deben compilar como expresión regular
REGEX_KEYS = {"partRegex": "marcador de parte", "cutRegex": "corte de basura",
              "junkRegex": "basura extra"}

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
    for k, que in REGEX_KEYS.items():
        if cfg.get(k):
            try:
                re.compile(cfg[k])
            except re.error as e:
                raise ValueError(f"regex de {que} inválida: {e}")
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
