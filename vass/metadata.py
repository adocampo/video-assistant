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
import time as _time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from .db import KV, kv_put
from . import settings

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p"

# basura de nomenclatura de releases: se quita antes de buscar
_JUNK = re.compile(
    r"\b(1080p|2160p|720p|480p|360p|4k|x264|x265|h264|h265|hevc|av1|xvid|divx|"
    r"web[-.]?dl\d*|webrip|web[-.]?rip|bluray|bdrip|brrip|dvdrip|hdtv|hdcam|hdrip|"
    r"remux|remastered|remaster|extended|directors?.?cut|proper|repack|"
    r"aac\d?(\.\d)?|ac3|eac3|dts(?:[-.]?hd)?|truehd|atmos|ddp?\d?(\.\d)?|"
    r"multi|dual|inglés|espanol|español|lat|castellano|esp\b|versi[oó]n|"
    # restos que sí vemos en el NAS: calidad suelta, partes, webs de descargas
    r"sdtv|dvds?cr|telesync|telesine|camrip|workprint|unrated|uncut|converted|"
    r"m\d{3,4}p?|brm\d{3,4}|subs?|final[\s.]*alternativo|"
    r"v[\s.]*extendida|extendida|subtitulada?|alternativo|"
    r"www|pct\d*\w*|hdo|mbaro|sadpanda|microhd|latino|org|sample|"
    r"[\w-]+\.(com|net|org|es))\b"
    r"[\s._-]*", re.I)
# manejos de grupos tipo «@cinepalomitas»: fuera siempre
_AT = re.compile(r"@[\w.-]+")
_EP = re.compile(r"\b[sS](\d{1,2})[eE](\d{1,2})\b")
_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
# carpetas que nombran temporada, no serie: al buscar hay que saltárselas
_SEASON_DIR = re.compile(r"(season|staffel|temporada)\s*\d+|^\d{1,2}$", re.I)
# grupos entre corchetes/paréntesis: [FILMN WEB-DL 1080p ...], (2022), [HDO]
_BRACKET = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# restos de temporada sueltos tras limpiar: «Black Snow S01», «Temporada 3»
_SEASON_TOKEN = re.compile(r"\b(?:[sS](?:eason)?\s*\d{1,2}|[tT]emporada\s*\d{1,2})\b")


# años plausibles: «Blade Runner 2049» no es de 2049
_MAX_YEAR = __import__("datetime").date.today().year + 1


def _pick_year(s: str) -> int | None:
    """Año del nombre: si va entre paréntesis es el de estreno casi siempre y
    manda («Wonder Woman 1984 (2020)» es de 2020); si no, el primer año
    plausible (1880..mañana), que descarta los 2049 que llevan algunos
    títulos dentro del nombre."""
    for m in re.finditer(r"\((\d{4})\)", s):
        y = int(m.group(1))
        if 1880 <= y <= _MAX_YEAR:
            return y
    for m in _YEAR.finditer(s):
        y = int(m.group(1))
        if 1880 <= y <= _MAX_YEAR:
            return y
    return None


def _strip_year(s: str) -> str:
    """Fuera el año de cara a la consulta, pero solo si es un año de verdad:
    «Blade Runner 2049» debe conservarse entero."""
    return _YEAR.sub(lambda m: " " if 1880 <= int(m.group(1)) <= _MAX_YEAR
                     else m.group(0), s)


_UJ_CACHE: dict = {}


def _user_junk_rx():
    """Basura extra de Ajustes (grupos de release, calidades…) que cada
    despliegue añade sin tocar código; vacía o rota = nada."""
    pat = (settings.current().get("junkRegex") or "").strip()
    if not pat:
        return None
    rx = _UJ_CACHE.get(pat, False)
    if rx is False:
        try:
            rx = re.compile(pat, re.I)
        except re.error:
            rx = None
        _UJ_CACHE[pat] = rx
    return rx


def _clean(s: str) -> str:
    """Del nombre sucio a la consulta TMDB: fuera año, grupos entre
    paréntesis/corchetes, basura de release y restos de temporada."""
    s = _strip_year(s)
    s = _BRACKET.sub(" ", s)
    s = _AT.sub(" ", s)
    s = _JUNK.sub(" ", s)
    uj = _user_junk_rx()
    if uj:
        s = uj.sub(" ", s)
    s = _SEASON_TOKEN.sub(" ", s)
    # «RedadaAsesina10980»: fuera colas de cifras pegadas a letras y separo
    # camelCase de títulos pegados («Redada Asesina»)
    s = re.sub(r"(?<=[a-z])\d{4,}\b", " ", s, flags=re.I)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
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
    year = _pick_year(s)
    if year is None:
        # muchas carpetas llevan el año aunque el fichero no: «X (2012)/X.mkv»
        year = _pick_year(parent) if parent else None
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
    # TMDB recorta a ráfagas (429) y a veces da un 503 de paso: una ficha
    # externa dispara varias llamadas juntas y la primera visita fallaba
    # dejando la pantalla vacía. Reintentos cortos antes de rendirse.
    last: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
            _time.sleep(0.8 * (attempt + 1))
        except OSError as e:  # timeouts y compañía
            last = e
            _time.sleep(0.8 * (attempt + 1))
    raise last


def _img(p: str, size: str) -> str:
    return f"{TMDB_IMG}/{size}{p}" if p else ""


def _cast(d: dict) -> list:
    """Reparto (los 12 con más pantalla) desde un detalle con credits
    añadido vía append_to_response; con su foto para lucirlo en la ficha."""
    return [{"name": c.get("name"), "role": c.get("character") or "",
             "thumb": _img(c.get("profile_path"), "w185")}
            for c in ((d.get("credits") or {}).get("cast") or [])[:12]]


def _movie_detail(id_: int, lang: str = "en") -> dict:
    d = _tmdb(f"/movie/{id_}", {"append_to_response": "credits"}, lang)
    return {"type": "movie", "tmdb_id": id_, "title": d.get("title"),
            "year": (d.get("release_date") or "")[:4] or None,
            "genres": [g["name"] for g in (d.get("genres") or [])],
            "overview": d.get("overview") or "",
            "rating": d.get("vote_average"),
            "cast": _cast(d),
            "poster": _img(d.get("poster_path"), "w500"),
            "backdrop": _img(d.get("backdrop_path"), "w1280")}


def _tv_detail(id_: int, season=None, episode=None, lang: str = "en") -> dict:
    d = _tmdb(f"/tv/{id_}", {"append_to_response": "credits"}, lang)
    out = {"type": "tv", "tmdb_id": id_, "title": d.get("name"),
           "year": (d.get("first_air_date") or "")[:4] or None,
           "genres": [g["name"] for g in (d.get("genres") or [])],
           "overview": d.get("overview") or "",
           "rating": d.get("vote_average"),
           "cast": _cast(d),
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


_ROMANOS = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
            "vii": "7", "viii": "8", "ix": "9", "x": "10"}


def _norm(s: str) -> str:
    """minúsculas, sin acentos ni símbolos: para comparar títulos. Los
    numerales romanos sueltos pasan a dígitos (en los dos lados de la
    comparación, así que no puede inventar parecidos): «Clerks 2» es «Clerks II»."""
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(_ROMANOS.get(w, w) for w in s.split())


# vacías que no identifican nada: no deben inflalar el parecido
# («Leyendas de Pasión» no es «Leyendas de Hidros» por compartir «de»)
_STOP = {"el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "de",
         "del", "al", "en", "y", "o", "a", "que", "for", "the", "of", "and",
         "in", "on", "at", "le", "les", "des", "du", "der", "den", "das",
         "by", "con", "with"}


def _similar(q: str, t: str) -> float:
    """Qué parte de las palabras de la consulta aparecen en el título
    encontrado — y al revés: «Nadie» no es «La vida de Nadie» por mucho
    que la contenga, así que pedimos parecido en las dos direcciones.
    Compara también sin espacios: «Hog Father» (camelCase partido) es
    «Hogfather» para TMDB."""
    qt = {w for w in _norm(q).split() if w not in _STOP}
    tt = {w for w in _norm(t).split() if w not in _STOP}
    if not qt:
        return 1.0
    inter = len(qt & tt)
    tok = min(inter / len(qt), inter / len(tt) if tt else 1.0)
    # pegadas, exactas: «Hog Father» (camelCase partido) es «Hogfather» para
    # TMDB. Solo igualdad: si admitimos trozos, «Terry» cabría en «Scary Terry»
    joined = 1.0 if qt and \
        _norm(q).replace(" ", "") == _norm(t).replace(" ", "") else 0.0
    return max(tok, joined)


def _score(x: dict, year: int | None) -> int:
    """Papeleta de un resultado de búsqueda: póster y año cercano valen. El
    año clavado vale más que el aproximado: si no, «Los juegos del hambre
    (2012)» pierde contra «Catching Fire (2013)» por popularidad."""
    s = 1 if x.get("poster_path") else 0
    ry = ((x.get("release_date") or x.get("first_air_date") or "")[:4])
    if year and ry:
        if int(ry) == year:
            s += 3
        elif abs(int(ry) - year) <= 1:
            s += 1
    return s


def _convincing(x: dict, p: dict) -> bool:
    """TMDB es difuso y las homónimas cuelan pósters equivocados: no aceptes
    nada que no se parezca a lo preguntado (contra el título de aquí o el
    original, que «London Has Fallen» llega como «Londres ha caído») ni un
    año torcido si el nombre traía uno."""
    sim = max(_similar(p["title"], x.get("title") or ""),
              _similar(p["title"], x.get("original_title") or ""))
    if sim < 0.6:
        return False
    ry = (x.get("release_date") or "")[:4]
    if p["year"] and ry and abs(int(ry) - p["year"]) > 1:
        return False
    return True


def _tv_lookup(p: dict, lang: str) -> dict:
    """Búsqueda directa en la parte de TV (series y miniseries)."""
    tv = (_tmdb("/search/tv", {"query": p["title"]}, lang) or {}).get("results") or []
    good = [x for x in tv
            if max(_similar(p["title"], x.get("name") or ""),
                   _similar(p["title"], x.get("original_name") or "")) >= 0.6]
    if good:
        best = max(good, key=lambda x: (_score(x, p["year"]),
                                        x.get("popularity") or 0.0))
        return {"match": _tv_detail(best["id"], lang=lang)}
    return {"match": None}


def _lookup_fresh(p: dict, lang: str = "en", kind: str | None = None) -> dict:
    """TMDB en frío: primera pista razonable de la búsqueda. `kind` ('movie'
    o 'tv') estrecha el tiro cuando ya sabemos qué es (catálogo VOD)."""
    if p["season"] is not None:
        for q in _tv_candidates(p):
            res = (_tmdb("/search/tv", {"query": q}, lang) or {}).get("results") or []
            if res:
                return {"match": _tv_detail(res[0]["id"], p["season"],
                                             p["episode"], lang)}
        return {"match": None}
    if not p["title"]:
        return {"match": None}
    if kind == "tv":
        return _tv_lookup(p, lang)
    # tandas de consulta: con el año del nombre, sin él (a veces es el de
    # emisión en el país), sin vacías gramaticales («Irreversible by» no lo
    # encuentra ni TMDB) y pegadas por si el camelCase partió un título que
    # TMDB conoce junto («Hog Father» → «Hogfather»)
    tries = [p["title"]]
    sw = " ".join(w for w in p["title"].split()
                  if w.lower() not in _STOP)
    if sw and sw != p["title"]:
        tries.append(sw)
    if " " in p["title"]:
        tries.append(p["title"].replace(" ", ""))
    res: list = []
    for t in tries:
        res = []
        if p["year"]:
            res = (_tmdb("/search/movie", {"query": t, "year": p["year"]},
                         lang) or {}).get("results") or []
        if not res:
            res = (_tmdb("/search/movie", {"query": t}, lang) or {}).get("results") or []
        if not res:
            continue
        # el primero no siempre es el bueno, ni siquiera el primero de la
        # tanda: TMDB responde basura a «Irreversible by» y hay que seguir
        # probando variantes. Cruzamos con el otro idioma (castellano↔inglés)
        # y mezclamos las pistas: un fichero «Leyendas de Pasión» visto en
        # inglés jamás parecerá «Legends of the Fall», «Nadie» solo se parece
        # a «Nobody» en español, y la coreana «A tale of two sisters» solo
        # existe en inglés (su original es «장화, 홍련»). Entre las que
        # convencen puntúan póster, año y — para homónimas — popularidad
        other = "en" if _lang_chain(lang) == "es" else "es"
        extra = []
        if p["year"]:
            extra = (_tmdb("/search/movie", {"query": t, "year": p["year"]},
                           other) or {}).get("results") or []
        if not extra:
            extra = (_tmdb("/search/movie", {"query": t},
                           other) or {}).get("results") or []
        good: dict = {}
        for x in list(res) + extra:
            if _convincing(x, p):
                good[x["id"]] = x
        if good:
            best = max(good.values(),
                       key=lambda x: (_score(x, p["year"]),
                                      x.get("popularity") or 0.0))
            return {"match": _movie_detail(best["id"], lang)}
    # queda basura que la limpieza no conoce: recortar el título por la
    # derecha (palabra a palabra) y exigir parecido para no casar torcido.
    # Nunca hasta dejar una sola palabra: «Terry» casaría con cualquier
    # peli que se llame «Terry»
    toks = p["title"].split()
    for i in range(len(toks) - 1, 1, -1):
        q2 = " ".join(toks[:i])
        if len(q2) < 4:
            break
        res = (_tmdb("/search/movie", {"query": q2}, lang) or {}).get("results") or []
        other = "en" if _lang_chain(lang) == "es" else "es"
        res += (_tmdb("/search/movie", {"query": q2},
                      other) or {}).get("results") or []
        # el parecido se mide también contra el título original: en
        # castellano «The Fantastic Four» sale como «Los 4 Fantásticos»
        # y contra el traducido nunca parecería
        good: dict = {}
        for x in res:
            if _convincing(x, dict(p, title=q2)):
                good[x["id"]] = x
        if good:
            best = max(good.values(),
                       key=lambda x: (_score(x, p["year"]),
                                      x.get("popularity") or 0.0))
            ry = (best.get("release_date") or "")[:4]
            if not (p["year"] and ry and abs(int(ry) - p["year"]) > 2):
                return {"match": _movie_detail(best["id"], lang)}
    # miniseries y especiales viven en la parte de TV (Going Postal…):
    # sin esto se quedan sin póster aunque TMDB los tenga. Si ya sabíamos
    # que era peli, no se intenta: homónimas de TV roban pósters
    if kind == "movie":
        return {"match": None}
    return _tv_lookup(p, lang)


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
    kv_put(db, key, json.dumps(obj))


def tv_details(db, tmdb_id: int, lang: str = "en",
               force: bool = False) -> dict | None:
    """Ficha TMDB de una serie con sus temporadas (póster y sinopsis de cada
    una). Cacheada en KV: es la pantalla que más se repite. `force` se salta
    la caché (la usa el precalentado para pillar cancelaciones y cambios de
    estado de fichas ya guardadas)."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    # tv3: la ficha ganó estado, imdb_id y episodios próximo/anterior; la v3
    # añade el reparto (para que la ficha de la emisión se vea igual que la
    # de las series propias)
    ck = f"tmdb:tv3:{tmdb_id}:{lang}"
    hit = None if force else _cache_get(db, ck)
    if hit is not None:
        return hit
    # imdb_id no viene en la cabecera de la serie: viaja en external_ids
    # (append_to_response); lo necesitamos para IMDb/RT y para el enlace
    d = _tmdb(f"/tv/{tmdb_id}",
              {"append_to_response": "external_ids,credits"}, lang)
    imdb = (d.get("imdb_id")
            or (d.get("external_ids") or {}).get("imdb_id") or "")
    out = {
        "tmdb_id": tmdb_id,
        "title": d.get("name"),
        "year": (d.get("first_air_date") or "")[:4] or None,
        "genres": [g["name"] for g in (d.get("genres") or [])],
        "overview": d.get("overview") or "",
        "rating": d.get("vote_average"),
        "vote_count": d.get("vote_count"),
        "status": d.get("status"),
        "imdb_id": imdb,
        "cast": _cast(d),
        "creators": [c.get("name") for c in (d.get("created_by") or [])
                     if c.get("name")],
        "n_seasons": d.get("number_of_seasons"),
        "n_episodes": d.get("number_of_episodes"),
        "runtime": next(iter(d.get("episode_run_time") or []), None),
        "lang": (d.get("original_language") or "").upper(),
        "country": (d.get("origin_country") or [""])[0],
        # con esto la UI distingue «en emisión» de «esperando temporada»:
        # serie viva sin próxima fecha = renovada pero aún sin estrenar
        "next_ep": _ep_brief(d.get("next_episode_to_air")),
        "last_ep": _ep_brief(d.get("last_episode_to_air")),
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


def _ep_brief(e: dict | None) -> dict | None:
    """Lo justo de un episodio próximo/anterior para el estado de la serie."""
    if not e:
        return None
    return {"season": e.get("season_number"), "episode": e.get("episode_number"),
            "name": e.get("name") or "", "air_date": e.get("air_date") or ""}


def tv_episode(db, tmdb_id: int, season: int, episode: int,
               lang: str = "en") -> dict | None:
    """Episodio TMDB (título, sinopsis, still) cacheado: la ficha de la
    emisión lo pide una vez por episodio y no vuelve a preguntar."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:ep:{tmdb_id}:s{season}e{episode}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    try:
        e = _tmdb(f"/tv/{tmdb_id}/season/{season}/episode/{episode}", {}, lang)
    except Exception:
        return None               # TMDB no lo tiene (o cayó): no se cachea
    out = {"season": season, "episode": episode,
           "title": e.get("name") or "", "overview": e.get("overview") or "",
           "still": _img(e.get("still_path"), "w780"),
           "air_date": e.get("air_date") or "",
           "rating": e.get("vote_average")}
    _cache_put(db, ck, out)
    return out


def movie_details(db, tmdb_id: int, lang: str = "en",
                  force: bool = False) -> dict | None:
    """Ficha TMDB de una peli (la que abre una recomendación que no tienes):
    ficha normal + las películas de su colección si la tiene. `force` igual
    que en tv_details: se salta la caché."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:mov:{tmdb_id}:{lang}"
    hit = None if force else _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/movie/{tmdb_id}", {"append_to_response": "credits"}, lang)
    out = {
        "tmdb_id": tmdb_id,
        "title": d.get("title"),
        "original": d.get("original_title"),
        "year": (d.get("release_date") or "")[:4] or None,
        "genres": [g["name"] for g in (d.get("genres") or [])],
        "overview": d.get("overview") or "",
        "rating": d.get("vote_average"),
        "vote_count": d.get("vote_count"),
        "status": d.get("status"),
        "imdb_id": d.get("imdb_id") or "",
        "runtime": d.get("runtime"),
        "lang": (d.get("original_language") or "").upper(),
        "country": (d.get("production_countries") or [{}])[0].get(
            "production_country_iso_2", "") if d.get("production_countries") else "",
        "director": next((c.get("name") for c in (d.get("credits") or {}).get(
            "director") or [] if c.get("name")), ""),
        "cast": _cast(d),
        "poster": _img(d.get("poster_path"), "w500"),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
        "collection": None,
    }
    coll = d.get("belongs_to_collection") or {}
    if coll.get("id"):
        try:
            c = _tmdb(f"/collection/{coll['id']}", {}, lang)
            out["collection"] = {
                "name": c.get("name") or coll.get("name"),
                "parts": [{"tmdb_id": p["id"], "title": p.get("title"),
                           "year": (p.get("release_date") or "")[:4] or None,
                           "poster": _img(p.get("poster_path"), "w342")}
                          for p in (c.get("parts") or []) if p.get("poster_path")],
            }
        except Exception:
            out["collection"] = {"name": coll.get("name"), "parts": []}
    _cache_put(db, ck, out)
    return out


_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _rt_slug(title: str) -> str:
    """«American Horror Story!» → «american_horror_story»: el formato de
    los slugs de Rotten Tomatoes (minúsculas, sin acentos, no-alfanumérico
    guion bajo)."""
    s = unicodedata.normalize("NFD", title.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def _rt_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _rt_obj(html: str, name: str) -> dict:
    """Saca scorePercent y averageRating del JSON que RT embebe en la
    página ({"criticsScore":{...}} / {"audienceScore":{...}})."""
    m = re.search(r'"%s":\{([^}]*)\}' % name, html)
    if not m:
        return {}
    body = m.group(1)
    out = {}
    sp = re.search(r'"scorePercent":"(\d+)%', body)
    ar = re.search(r'"averageRating":"([0-9.]+)"', body)
    if sp:
        out["score"] = int(sp.group(1))
    if ar:
        out["avg"] = ar.group(1)
    return out


def rt_rating(db, kind: str, tmdb_id: int, title: str, year) -> dict:
    """Ficha Rotten Tomatoes cuando OMDb no la trae (solo la tiene para
    media de títulos). RT no tiene API pública: queda raspar. El slug se
    deduce del título (las pelis llevan el año para desambiguar) y la
    página se verifica por título antes de fiarse. Devuelve Tomatometer
    (`score`), media de las críticas (`avg`, sobre 10), Palomimeter
    (`aud`) y la `url` — de la que cuelgan las temporadas. Cacheado 7
    días; si no hay coincidencia, dict vacío y la ficha sale sin chip."""
    ck = f"rt:{kind}:{tmdb_id}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    out: dict = {}
    base = _rt_slug(title or "")
    cands = ([f"{base}_{year}", base] if kind != "tv" and year
             else [base] if base else [])
    path = "tv" if kind == "tv" else "m"
    want = _rt_norm(title or "")
    for slug in cands:
        url = f"https://www.rottentomatoes.com/{path}/{slug}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                html, url = r.read().decode("utf-8", "replace"), r.geturl()
        except Exception:
            continue
        m = re.search(r"<title>([^<]*)", html)
        if not m or not _rt_norm(m.group(1)).startswith(want):
            continue                       # slug ocupado por otro título
        crit = _rt_obj(html, "criticsScore")
        aud = _rt_obj(html, "audienceScore")
        if crit.get("score"):
            out = {"score": f"{crit['score']}%", "url": url}
            if crit.get("avg"):
                out["avg"] = crit["avg"]
            if aud.get("score"):
                out["aud"] = f"{aud['score']}%"
        break
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def rt_season(db, tmdb_id: int, series_url: str, season: int) -> dict:
    """Tomatometer y Palomimeter de una temporada: cuelgan de la página de
    la serie ({url}/s07). Como lo otro, verificación mínima y caché de una
    semana; si RT no la tiene, vacío."""
    ck = f"rt:tv:{tmdb_id}:s{season}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    out: dict = {}
    try:
        req = urllib.request.Request(f"{series_url}/s{season:02d}",
                                     headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read().decode("utf-8", "replace")
        crit = _rt_obj(html, "criticsScore")
        aud = _rt_obj(html, "audienceScore")
        if crit.get("score"):
            out["tomato"] = crit["score"]
        if crit.get("avg"):
            out["avg"] = crit["avg"]
        if aud.get("score"):
            out["pop"] = aud["score"]
    except Exception:
        pass
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def external_ratings(db, imdb_id: str) -> dict:
    """Valoraciones de IMDb y Rotten Tomatoes vía OMDb (la API pública de
    TMDB no las da). Sin clave de OMDb o sin imdb_id, solo TMDB: la UI se
    apaña con lo que haya. Cacheado 7 días: OMDb es de 1000 llamadas/día."""
    out: dict = {}
    key = (settings.current().get("omdbApiKey") or "").strip()
    if not (key and imdb_id):
        return out
    ck = f"omdb:{imdb_id}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    try:
        import json as _json
        import urllib.request
        url = (f"https://www.omdbapi.com/?i={imdb_id}&apikey={key}")
        with urllib.request.urlopen(url, timeout=10) as r:
            d = _json.loads(r.read().decode())
        if d.get("Response") == "True":
            if d.get("imdbRating") not in (None, "N/A", "not found"):
                out["imdb"] = {"score": d["imdbRating"],
                               "votes": d.get("imdbVotes") or ""}
            for x in d.get("Ratings") or []:
                if x.get("Source") == "Rotten Tomatoes":
                    out["rt"] = {"score": x.get("Value") or ""}
    except Exception:
        pass
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def enrich(db, imdb: str = "", tmdb_id: int = 0, kind: str = "",
           lang: str = "en") -> dict | None:
    """Materia TMDB para una ficha cuyo origen no es TMDB (plugins): a partir
    de un id de IMDb (o de un TMDB ya conocido) resuelve el id TMDB y reúne
    valoración propia, reparto con fotos, valoraciones externas (OMDb) y
    relacionadas. None si no hay forma de casarlo."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    if not tmdb_id:
        if not imdb:
            return None
        d = _tmdb(f"/find/{imdb}", {"external_source": "imdb_id"}, lang)
        mv = next(iter(d.get("movie_results") or []), {})
        tv = next(iter(d.get("tv_results") or []), {})
        if mv.get("id"):
            tmdb_id, kind = mv["id"], "movie"
        elif tv.get("id"):
            tmdb_id, kind = tv["id"], "tv"
        else:
            return None
    kind = kind if kind in ("movie", "tv") else "movie"
    if kind == "tv":
        det = tv_details(db, tmdb_id, lang)
        recs = tv_recommendations(db, tmdb_id, lang)
    else:
        det = movie_details(db, tmdb_id, lang)
        recs = movie_recommendations(db, tmdb_id, lang)
    if not det:
        return None
    imdb = imdb or det.get("imdb_id") or ""
    return {"tmdb_id": tmdb_id, "kind": kind, "imdb_id": imdb,
            "rating": det.get("rating"), "vote_count": det.get("vote_count"),
            "cast": det.get("cast") or [],
            "ratings": external_ratings(db, imdb),
            "recommendations": recs}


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


def movie_recommendations(db, tmdb_id: int, lang: str = "en") -> list:
    """«Películas relacionadas» de la ficha, igual que en las series."""
    if not tmdb_configured():
        return []
    lang = _lang_chain(lang)
    ck = f"tmdb:movie:{tmdb_id}:recs:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/movie/{tmdb_id}/recommendations", {}, lang)
    out = [
        {"tmdb_id": r["id"], "title": r.get("title"),
         "year": (r.get("release_date") or "")[:4] or None,
         "poster": _img(r.get("poster_path"), "w342"),
         "rating": r.get("vote_average")}
        for r in (d.get("results") or []) if r.get("poster_path")
    ][:16]
    _cache_put(db, ck, out)
    return out


def lookup(db, path: str, key: str = "", lang: str = "en",
           kind: str | None = None) -> dict:
    """{match: {...} | None} para la ruta; cacheado por ruta e idioma (la
    ficha en castellano no vale si mañana cambias la interfaz a inglés). El
    negativo también se cachea: si manana cae en TMDB otra vez, no lo
    machacamos. `key` permite cualificar la caché (src:4:peli.mkv) cuando la
    ruta sola es ambigua. `kind` ('movie'|'tv') estrecha la búsqueda cuando
    el catálogo ya dice qué es."""
    if not (settings.current().get("tmdbApiKey") or ""):
        return {"match": None, "configured": False}
    lang = _lang_chain(lang)
    # v2: la limpieza de nombres admitió más basura (SDTV, M1080, pt1…); al
    # subir la versión los negativos viejos se re-buscan con el parser nuevo
    # v3: el reparto ahora viaja con la foto de TMDB — las fichas cacheadas
    # sin fotos se re-buscan perezosamente (una por visita, no todas de golpe)
    ck = f"tmdb:v3:{lang}:{key or path}"
    # asignación manual («corregir match» en la ficha): manda sobre cualquier
    # caché automática y sobre cualquier idioma
    pin = db.get(KV, f"tmdb:pin:{key or path}")
    if pin:
        try:
            return json.loads(pin.value)
        except ValueError:
            pass
    r = db.get(KV, ck)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    try:
        out = _lookup_fresh(parse_name(path), lang, kind)
    except Exception:
        return {"match": None}       # caída de TMDB: no cacheamos el error
    out["parsed"] = parse_name(path)
    kv_put(db, ck, json.dumps(out))
    return out
