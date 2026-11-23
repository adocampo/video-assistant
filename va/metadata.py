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
# grupos entre corchetes/paréntesis: [FILMN WEB-DL 1080p ...], (2022), [HDO]
_BRACKET = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# restos de temporada sueltos tras limpiar: «Black Snow S01», «Temporada 3»
_SEASON_TOKEN = re.compile(r"\b(?:[sS](?:eason)?\s*\d{1,2}|[tT]emporada\s*\d{1,2})\b")


def _clean(s: str) -> str:
    """Del nombre sucio a la consulta TMDB: fuera año, grupos entre
    paréntesis/corchetes, basura de release y restos de temporada."""
    s = _YEAR.sub(" ", s)
    s = _BRACKET.sub(" ", s)
    s = _JUNK.sub(" ", s)
    s = _SEASON_TOKEN.sub(" ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -–—()[]")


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
    ym = _YEAR.search(s)
    year = int(ym.group(1)) if ym else None
    return {"title": _clean(s), "year": year, "season": season,
            "episode": episode, "show_hint": parent,
            "title_is_show": title_is_show}


def _lang_chain(lang: str) -> str:
    """TMDB admite cadena de idiomas separados por comas y devuelve el primero
    con datos: castellano si existe, inglés si no. Un código raro o vacío
    siempre acaba en inglés."""
    base = (lang or "").split("-")[0].lower()
    return base if base and base != "en" else "en"


def _tmdb(path: str, params: dict, lang: str = "en") -> dict:
    key = settings.current().get("tmdbApiKey") or ""
    q = urllib.parse.urlencode({"api_key": key, "language": _lang_chain(lang),
                                **params})
    req = urllib.request.Request(f"{TMDB_API}{path}?{q}",
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.load(r)


def _img(p: str, size: str) -> str:
    return f"{TMDB_IMG}/{size}{p}" if p else ""


def _movie_detail(id_: int, lang: str = "en") -> dict:
    d = _tmdb(f"/movie/{id_}", {}, lang)
    return {"type": "movie", "tmdb_id": id_, "title": d.get("title"),
            "year": (d.get("release_date") or "")[:4] or None,
            "genres": [g["name"] for g in (d.get("genres") or [])],
            "overview": d.get("overview") or "",
            "rating": d.get("vote_average"),
            "poster": _img(d.get("poster_path"), "w500"),
            "backdrop": _img(d.get("backdrop_path"), "w1280")}


def _tv_detail(id_: int, season=None, episode=None, lang: str = "en") -> dict:
    d = _tmdb(f"/tv/{id_}", {}, lang)
    out = {"type": "tv", "tmdb_id": id_, "title": d.get("name"),
           "year": (d.get("first_air_date") or "")[:4] or None,
           "genres": [g["name"] for g in (d.get("genres") or [])],
           "overview": d.get("overview") or "",
           "rating": d.get("vote_average"),
           "poster": _img(d.get("poster_path"), "w500"),
           "backdrop": _img(d.get("backdrop_path"), "w1280")}
    if season is not None and episode is not None:
        try:
            e = _tmdb(f"/tv/{id_}/season/{season}/episode/{episode}", {}, lang)
            out.update({"type": "episode", "episode_title": e.get("name"),
                        "overview": e.get("overview") or out["overview"],
                        "season": season, "episode": episode,
                        "still": _img(e.get("still_path"), "w780")})
        except Exception:
            out.update({"season": season, "episode": episode})
    return out


def _tv_candidates(p: dict) -> list:
    """De qué candilejas sacar el nombre de la serie, en orden: el título del
    fichero si abre por él ("Black Snow S01E01"), y si no o no cuaja, las
    carpetas de dentro afuera descartando las que son temporada."""
    cands = []
    if p.get("title_is_show") and len(p["title"]) >= 3:
        cands.append(p["title"])
    for seg in reversed((p["show_hint"] or "").split("/")):
        seg = _clean(seg)
        if len(seg) >= 3 and not _SEASON_DIR.fullmatch(seg):
            cands.append(seg)
    return cands


def _lookup_fresh(p: dict, lang: str = "en") -> dict:
    """TMDB en frío: primera pista razonable de la búsqueda."""
    if p["season"] is not None:
        for q in _tv_candidates(p):
            res = (_tmdb("/search/tv", {"query": q}, lang) or {}).get("results") or []
            if res:
                return {"match": _tv_detail(res[0]["id"], p["season"],
                                             p["episode"], lang)}
        return {"match": None}
    if not p["title"]:
        return {"match": None}
    params = {"query": p["title"]}
    if p["year"]:
        params["year"] = p["year"]
    res = (_tmdb("/search/movie", params, lang) or {}).get("results") or []
    if not res and p["year"]:
        # el año del nombre a veces es el de emisión en el país y TMDB lo
        # desconoce: reintentar sin él antes de rendirse
        res = (_tmdb("/search/movie", {"query": p["title"]}, lang) or {}).get("results") or []
    if not res:
        return {"match": None}
    best = res[0]
    return {"match": _movie_detail(best["id"], lang)}


def tmdb_configured() -> bool:
    return bool((settings.current().get("tmdbApiKey") or ""))


def _cache_get(db, key: str):
    r = db.get(KV, key)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    return None


def _cache_put(db, key: str, obj) -> None:
    db.add(KV(key=key, value=json.dumps(obj)))
    db.commit()


def tv_details(db, tmdb_id: int, lang: str = "en") -> dict | None:
    """Ficha TMDB de una serie con sus temporadas (póster y sinopsis de cada
    una). Cacheada en KV: es la pantalla que más se repite."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:tv:{tmdb_id}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/tv/{tmdb_id}", {}, lang)
    out = {
        "tmdb_id": tmdb_id,
        "title": d.get("name"),
        "year": (d.get("first_air_date") or "")[:4] or None,
        "genres": [g["name"] for g in (d.get("genres") or [])],
        "overview": d.get("overview") or "",
        "rating": d.get("vote_average"),
        "status": d.get("status"),
        "creators": [c.get("name") for c in (d.get("created_by") or [])
                     if c.get("name")],
        "poster": _img(d.get("poster_path"), "w500"),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
        "seasons": [
            {"season": s.get("season_number"), "title": s.get("name"),
             "overview": s.get("overview") or "",
             "poster": _img(s.get("poster_path"), "w300"),
             "air_date": s.get("air_date"),
             "episode_count": s.get("episode_count")}
            for s in (d.get("seasons") or [])
        ],
    }
    _cache_put(db, ck, out)
    return out


def tv_season(db, tmdb_id: int, season: int, lang: str = "en") -> dict | None:
    """Temporada TMDB con sinopsis, póster y episodios (still + sinopsis)."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:tv:{tmdb_id}:s{season}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/tv/{tmdb_id}/season/{season}", {}, lang)
    out = {
        "season": season,
        "title": d.get("name"),
        "overview": d.get("overview") or "",
        "poster": _img(d.get("poster_path"), "w300"),
        "air_date": d.get("air_date"),
        "episodes": [
            {"episode": e.get("episode_number"), "title": e.get("name"),
             "overview": e.get("overview") or "",
             # tamaños válidos de still en TMDB: w300, w780, original
             "still": _img(e.get("still_path"), "w780"),
             "air_date": e.get("air_date"),
             "runtime": e.get("runtime"),
             "rating": e.get("vote_average")}
            for e in (d.get("episodes") or [])
        ],
    }
    _cache_put(db, ck, out)
    return out


def tv_recommendations(db, tmdb_id: int, lang: str = "en") -> list:
    """«Series relacionadas» de la ficha, al estilo de Similares de MA."""
    if not tmdb_configured():
        return []
    lang = _lang_chain(lang)
    ck = f"tmdb:tv:{tmdb_id}:recs:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/tv/{tmdb_id}/recommendations", {}, lang)
    out = [
        {"tmdb_id": r["id"], "title": r.get("name"),
         "year": (r.get("first_air_date") or "")[:4] or None,
         "poster": _img(r.get("poster_path"), "w342"),
         "rating": r.get("vote_average")}
        for r in (d.get("results") or []) if r.get("poster_path")
    ][:16]
    _cache_put(db, ck, out)
    return out


def lookup(db, path: str, key: str = "", lang: str = "en") -> dict:
    """{match: {...} | None} para la ruta; cacheado por ruta e idioma (la
    ficha en castellano no vale si mañana cambias la interfaz a inglés). El
    negativo también se cachea: si manana cae en TMDB otra vez, no lo
    machacamos. `key` permite cualificar la caché (src:4:peli.mkv) cuando la
    ruta sola es ambigua."""
    if not (settings.current().get("tmdbApiKey") or ""):
        return {"match": None, "configured": False}
    lang = _lang_chain(lang)
    ck = f"tmdb:{lang}:{key or path}"
    r = db.get(KV, ck)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    try:
        out = _lookup_fresh(parse_name(path), lang)
    except Exception:
        return {"match": None}       # caída de TMDB: no cacheamos el error
    out["parsed"] = parse_name(path)
    db.add(KV(key=ck, value=json.dumps(out)))
    db.commit()
    return out
