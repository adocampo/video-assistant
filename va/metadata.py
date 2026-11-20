"""Proveedores de metadatos para ficheros (TMDB).

Sin fichero de metadatos junto al vídeo no hay más misterio que el de los
gestores de biblioteca: parsear el nombre (título, año, SxxExx, carpeta
contenedora como pista de serie) y preguntar a TMDB. El resultado se cachea
en KV por ruta — la respuesta no va a cambiar — y con la API key vacía el
lookup devuelve match:null y la UI se apaña con el nombre del fichero.

TMDB en vez de TVDB/IMDB: API abierta y gratuita, buena cobertura de series
y pelis, y las imágenes (póster/fanart/still) se enlazan directas desde su
CDN sin autenticación. IMDB no tiene API pública; TVDB exige cuenta.
"""
import json
import re
import urllib.parse
import urllib.request

from .db import KV
from . import settings

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p"

# basura de nomenclatura de releases: se quita antes de buscar
_JUNK = re.compile(
    r"\b(1080p|2160p|720p|4k|x264|x265|h264|h265|hevc|av1|xvid|divx|"
    r"web[-.]?dl|webrip|web[-.]?rip|bluray|bdrip|brrip|dvdrip|hdtv|hdcam|"
    r"remux|remastered|remaster|extended|directors?.?cut|proper|repack|"
    r"aac\d?(\.\d)?|ac3|eac3|dts(?:[-.]?hd)?|truehd|atmos|ddp?\d?(\.\d)?|"
    r"multi|dual|inglés|espanol|español|lat|castellano)\b[\s._-]*", re.I)
_EP = re.compile(r"\b[sS](\d{1,2})[eE](\d{1,2})\b")
_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
# carpetas que nombran temporada, no serie: al buscar hay que saltárselas
_SEASON_DIR = re.compile(r"(season|staffel|temporada)\s*\d+|^\d{1,2}$", re.I)


def parse_name(path: str) -> dict:
    """De la ruta relativa dentro de la fuente a {title, year, season,
    episode, show_hint}. "The.Office.2005.S02E03.1080p.WEB-DL.mkv" →
    title The Office, year 2005, S2E3.

    En episodios importa saber si el título va ANTES del SxxExx (entonces es
    la serie: "The Office S02E03") o DETRÁS (entonces es el título del
    episodio: "S02E03 - 100 Jahre", y la serie vive en la carpeta)."""
    path = path.replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    s = re.sub(r"\.[a-z0-9]{2,5}$", "", name, flags=re.I)
    season = episode = None
    title_is_show = True
    m = _EP.search(s)
    if m:
        season, episode = int(m.group(1)), int(m.group(2))
        before = s[:m.start()].strip(" ._-")
        title_is_show = bool(before)
        s = (before + " " + s[m.end():]).strip()
    s = s.replace(".", " ").replace("_", " ")
    s = _JUNK.sub(" ", s)
    year = None
    ym = _YEAR.search(s)
    if ym:
        year = int(ym.group(1))
        s = s[:ym.start()] + " " + s[ym.end():]
    title = re.sub(r"\s{2,}", " ", s).strip(" -–—()[]")
    return {"title": title, "year": year, "season": season,
            "episode": episode, "show_hint": parent,
            "title_is_show": title_is_show}


def _tmdb(path: str, params: dict) -> dict:
    key = settings.current().get("tmdbApiKey") or ""
    q = urllib.parse.urlencode({"api_key": key, **params})
    req = urllib.request.Request(f"{TMDB_API}{path}?{q}",
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.load(r)


def _img(p: str, size: str) -> str:
    return f"{TMDB_IMG}/{size}{p}" if p else ""


def _movie_detail(id_: int) -> dict:
    d = _tmdb(f"/movie/{id_}", {})
    return {"type": "movie", "tmdb_id": id_, "title": d.get("title"),
            "year": (d.get("release_date") or "")[:4] or None,
            "genres": [g["name"] for g in (d.get("genres") or [])],
            "overview": d.get("overview") or "",
            "rating": d.get("vote_average"),
            "poster": _img(d.get("poster_path"), "w500"),
            "backdrop": _img(d.get("backdrop_path"), "w1280")}


def _tv_detail(id_: int, season=None, episode=None) -> dict:
    d = _tmdb(f"/tv/{id_}", {})
    out = {"type": "tv", "tmdb_id": id_, "title": d.get("name"),
           "year": (d.get("first_air_date") or "")[:4] or None,
           "genres": [g["name"] for g in (d.get("genres") or [])],
           "overview": d.get("overview") or "",
           "rating": d.get("vote_average"),
           "poster": _img(d.get("poster_path"), "w500"),
           "backdrop": _img(d.get("backdrop_path"), "w1280")}
    if season is not None and episode is not None:
        try:
            e = _tmdb(f"/tv/{id_}/season/{season}/episode/{episode}", {})
            out.update({"type": "episode", "episode_title": e.get("name"),
                        "overview": e.get("overview") or out["overview"],
                        "season": season, "episode": episode,
                        "still": _img(e.get("still_path"), "w780")})
        except Exception:
            out.update({"season": season, "episode": episode})
    return out


def _lookup_fresh(p: dict) -> dict:
    """TMDB en frío: primera pista razonable de la búsqueda."""
    if p["season"] is not None:
        # si el nombre no empieza por SxxExx, lo que hay delante es la serie;
        # si no, la serie está en la carpeta más profunda que no sea
        # «Season 2» (los ficheros suelen llamarse solo SxxExx + título ep.)
        q = p["title"] if p.get("title_is_show") and len(p["title"]) >= 3 else ""
        if not q:
            for seg in reversed((p["show_hint"] or "").split("/")):
                seg = _YEAR.sub(" ", seg.replace("(", " ").replace(")", " "))
                seg = re.sub(r"\s{2,}", " ", seg).strip()
                if seg and len(seg) >= 3 and not _SEASON_DIR.fullmatch(seg):
                    q = seg
                    break
        q = _YEAR.sub(" ", q.replace("(", " ").replace(")", " "))
        q = re.sub(r"\s{2,}", " ", q).strip()
        if not q:
            return {"match": None}
        res = (_tmdb("/search/tv", {"query": q}) or {}).get("results") or []
        if not res:
            return {"match": None}
        return {"match": _tv_detail(res[0]["id"], p["season"], p["episode"])}
    if not p["title"]:
        return {"match": None}
    params = {"query": p["title"]}
    if p["year"]:
        params["year"] = p["year"]
    res = (_tmdb("/search/movie", params) or {}).get("results") or []
    if not res:
        # sin año puede pasar que la primera no sea: reintentar tal cual
        return {"match": None}
    best = res[0]
    return {"match": _movie_detail(best["id"])}


def lookup(db, path: str, key: str = "") -> dict:
    """{match: {...} | None} para la ruta; cacheado por ruta (el parse es
    determinista y TMDB no cambia para el mismo fichero). El negativo también
    se cachea: si manana cae en TMDB otra vez, no lo machacamos. `key` permite
    cualificar la caché (src:4:peli.mkv) cuando la ruta sola es ambigua."""
    if not (settings.current().get("tmdbApiKey") or ""):
        return {"match": None, "configured": False}
    ck = f"tmdb:{key or path}"
    r = db.get(KV, ck)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    try:
        out = _lookup_fresh(parse_name(path))
    except Exception:
        return {"match": None}       # caída de TMDB: no cacheamos el error
    out["parsed"] = parse_name(path)
    db.add(KV(key=ck, value=json.dumps(out)))
    db.commit()
    return out
