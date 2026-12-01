"""Librerías de ficheros: contenido local/NFS/SMB como librerías de verdad.

Una librería `fs` es una fila de `libraries` cuyo `source_key` es una ruta
relativa dentro de la fuente y cuyo `source_id` apunta a una fuente local,
NFS o CIFS. Para que el frontend no necesite dos mundos, las respuestas
imitan la forma de los items de Plex (ratingKey, leafCount, guids tmdb://…)
con un campo extra `_fs: {src, path}` que delata el fichero real: la UI lo
usa para reproducir vía el reproductor de ficheros en vez del de Plex.

El ratingKey es un código opaco: prefijo de tipo + base64url sin relleno.
  f → fichero (ruta relativa)          d → carpeta-serie
  s → temporada, payload «carpeta|n»
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException
from sqlmodel import Session

from . import fsutil, settings
from .contentscan import _EP_RE, _SEASON_DIR_RE, _movie_title
from .db import KV, Library, Source, engine
from .metadata import lookup as meta_lookup
from .metadata import parse_name

FS_KINDS = ("local", "nfs", "cifs")

# recorrido de directorios por librería: (marca, entradas) — los montajes de
# red son lentos y el catálogo no cambia cada segundo
_walk_cache: dict[int, tuple[float, list]] = {}
_walk_busy: set[int] = set()          # librerías con re-escaneo en curso
WALK_TTL = 60.0
WALK_MAX_ENTRIES = 30000
WALK_MAX_DEPTH = 8
WALK_BUDGET = 20.0                    # frío: el cliente espera, poco
WALK_BUDGET_BG = 300.0                # fondo: nadie espera, escaneamos a tope


# --- claves opacas ---

def enc(kind: str, payload: str) -> str:
    return kind + base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def dec(key: str) -> tuple[str, str]:
    body = key[1:] + "=" * ((4 - (len(key) - 1) % 4) % 4)
    try:
        return key[0], base64.urlsafe_b64decode(body).decode()
    except Exception:
        raise HTTPException(404, "clave de librería no válida")


# --- acceso a la fuente ---

def is_fs(db: Session, lib: Library) -> bool:
    if not lib.source_id:
        return False
    s = db.get(Source, lib.source_id)
    return bool(s and s.kind in FS_KINDS)


def _source(db: Session, lib: Library) -> Source:
    s = db.get(Source, lib.source_id) if lib.source_id else None
    if not s:
        raise HTTPException(404, "la fuente de esta librería ya no existe")
    return s


def _root(src: Source, rel: str = "") -> Path:
    from .routers.sources import _fs_root   # perezoso: evita ciclos
    root = _fs_root(src)
    return fsutil.safe_join(root, rel.strip("/")) if rel else root


def _entries(lib_id: int, root: Path) -> list[tuple[str, float, int]]:
    """[(ruta_relativa, mtime, tamaño)] de los vídeos bajo `root` (TTL corto).

    Con topes de profundidad, entradas y tiempo: en montajes hay árboles
    patológicos (backups con `proc/self/.../cwd` que apuntan a sí mismos)
    que recursan al infinito si dejas que el CIFS se los invente como
    carpetas reales."""
    now = time.time()
    hit = _walk_cache.get(lib_id)
    if hit and now - hit[0] < WALK_TTL:
        return hit[1]
    if hit:
        # caché caducada: servimos la lista vieja tal cual (la página responde
        # al instante y la paginación no se atasca) y re-escanecemos de fondo
        # con presupuesto amplio; la siguiente petición ya verá el fresco
        _refresh_bg(lib_id, root)
        return hit[1]
    out = _walk(root, WALK_BUDGET)
    _walk_cache[lib_id] = (time.time(), out)
    return out


def prewarm(db: Session, lib_id: int) -> None:
    """Arranca el escaneo de fondo de una librería de ficheros sin caché,
    normalmente al listar las librerías: cuando el usuario abre la rejilla el
    catálogo ya estará (o estará de camino) en vez de pagar el paseo frío."""
    if _walk_cache.get(lib_id) or lib_id in _walk_busy:
        return
    lib = db.get(Library, lib_id)
    if not lib or not is_fs(db, lib):
        return
    try:
        src = _source(db, lib)
        root = _root(src, lib.source_key)
    except HTTPException:
        return
    _refresh_bg(lib_id, root)


def _refresh_bg(lib_id: int, root: Path) -> None:
    if lib_id in _walk_busy:
        return
    _walk_busy.add(lib_id)

    def run():
        try:
            out = _walk(root, WALK_BUDGET_BG)
            old = _walk_cache.get(lib_id)
            # un corte del montaje o un presupuesto justo no deben borrar una
            # lista buena: si el escaneo nuevo sale vacío y había entradas,
            # conservamos las viejas (el siguiente ciclo lo reintentará)
            if not out and old and old[1]:
                return
            _walk_cache[lib_id] = (time.time(), out)
        finally:
            _walk_busy.discard(lib_id)
    threading.Thread(target=run, daemon=True).start()


def _walk(root: Path, budget: float) -> list[tuple[str, float, int]]:
    out: list[tuple[str, float, int]] = []
    t0 = time.time()
    stack = [("", root, 0)]
    seen: set[tuple[int, int]] = set()   # (dev, ino) de carpetas ya visitadas
    n = 0
    stop = False
    while stack and not stop:
        rel, d, depth = stack.pop()
        try:
            for e in os.scandir(d):
                n += 1
                if n > WALK_MAX_ENTRIES or time.time() - t0 > budget:
                    stop = True
                    break
                erel = f"{rel}/{e.name}" if rel else e.name
                try:
                    if e.is_dir(follow_symlinks=False):
                        if depth >= WALK_MAX_DEPTH:
                            continue
                        st = e.stat(follow_symlinks=False)
                        if st.st_ino:     # CIFS a veces reporta ino 0: nada
                            key = (st.st_dev, st.st_ino)
                            if key in seen:
                                continue    # bucle: ya estuvimos aquí
                            seen.add(key)
                        stack.append((erel, Path(e.path), depth + 1))
                    elif "." in e.name and \
                            e.name.rsplit(".", 1)[1].lower() in fsutil.VIDEO_EXT:
                        st = e.stat()
                        out.append((erel, st.st_mtime, st.st_size))
                except OSError:
                    continue
        except OSError:
            continue
    return out


def invalidate(lib_id: int) -> None:
    _walk_cache.pop(lib_id, None)


# --- agrupación de series ---

def _season_num(dirname: str) -> int:
    m = re.search(r"(\d+)", dirname)
    return int(m.group(1)) if m else 1


def _shows(entries: list) -> dict[str, list[dict]]:
    """carpeta-serie → episodios [{rel, mtime, season, ep}] agrupados."""
    groups: dict[str, list[dict]] = {}
    for rel, mt, sz in sorted(entries):
        parts = rel.split("/")
        p = parse_name(rel)
        parent = parts[-2] if len(parts) >= 2 else ""
        if _SEASON_DIR_RE.match(parent or ""):
            show = "/".join(parts[:-2])
            season = p["season"] or _season_num(parent)
        elif p["season"] is not None:
            show = "/".join(parts[:-1])
            season = p["season"]
        elif len(parts) >= 2:
            show = "/".join(parts[:-1])
            season = 1
        else:
            show = ""
            season = 1
        if not show:
            # fichero suelto en la raíz: agrupa por título parseado si lo hay
            show = ("@t:" + p["title"]) if p["title"] else ("@f:" + rel)
        groups.setdefault(show, []).append(
            {"rel": rel, "mtime": mt, "season": season, "ep": p["episode"]})
    for eps in groups.values():
        eps.sort(key=lambda e: (e["season"], e["ep"] or 0, e["rel"]))
        auto = 0
        for e in eps:
            if e["ep"] is None:
                auto += 1
                e["ep"] = auto
    return groups


def _show_title(show: str, eps: list) -> str:
    if show.startswith("@t:"):
        return show[3:]
    if show.startswith("@f:"):
        return _movie_title(eps[0]["rel"].rsplit("/", 1)[-1])
    return show.rsplit("/", 1)[-1]


def _show_probe(show: str, eps: list) -> str:
    """Ruta que se manda a TMDB para identificar la serie."""
    return eps[0]["rel"]


def _probe_for(show: str, e: dict) -> str:
    """Ruta sintética que parse_name entiende: dentro de carpetas «Season N»
    el fichero no siempre lleva SxxExx (o solo «2x01»), y entonces TMDB se
    busca a ciegas. Fabricamos «Serie SxxEyy.mkv» con lo que ya sabemos."""
    title = _show_title(show, [e])
    return f"{title} S{e['season']:02d}E{e['ep']:02d}.mkv"


# --- enriquecimiento TMDB (cacheado en KV) ---

def _enrich(lib_id: int, recs: list[dict], lang: str) -> None:
    todo = [r for r in recs if r.get("_rel")]
    if not todo:
        return

    def one(r):
        try:
            with Session(engine) as db:
                m = meta_lookup(db, r.get("_probe") or r.get("_matchpath")
                                or r["_rel"],
                                key=f"fs:{lib_id}:{r['_rel']}", lang=lang)
            r["_m"] = m.get("match") or {}
        except Exception:
            r["_m"] = {}

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(one, todo))


def _match_cached(lib_id: int, rel: str, lang: str, probe: str = "") -> dict:
    try:
        with Session(engine) as db:
            return meta_lookup(db, probe or rel, key=f"fs:{lib_id}:{rel}",
                               lang=lang).get("match") or {}
    except Exception:
        return {}


def _cached_tmdb(lib_id: int, rel: str, lang: str) -> str:
    """El tmdb_id si la caché KV ya tiene match para este fichero — sin
    red: solo se usa para deduplicar multicopias de pelis ya resueltas."""
    from .metadata import _lang_chain
    ck = f"tmdb:v2:{_lang_chain(lang)}:fs:{lib_id}:{rel}"
    try:
        with Session(engine) as db:
            r = db.get(KV, ck)
        if not r:
            return ""
        m = json.loads(r.value).get("match") or {}
        return str(m.get("tmdb_id") or "")
    except Exception:
        return ""


# --- construcción de items (forma estilo Plex) ---

def _movie_item(rel, mt, src_id, m):
    p = parse_name(rel)
    return {
        "ratingKey": enc("f", rel), "kind": "movie", "leaf": 1,
        "title": m.get("title") or p["title"] or Path(rel).stem,
        "year": m.get("year") or (str(p["year"]) if p["year"] else None),
        "addedAt": int(mt), "lastViewedAt": None, "viewCount": 0,
        "duration": None, "contentRating": None,
        "summary": m.get("overview") or "",
        "thumb": m.get("poster") or "", "art": m.get("backdrop") or "",
        "genre": m.get("genres") or [],
        "guids": [f"tmdb://{m['tmdb_id']}"] if m.get("tmdb_id") else [],
        "index": None, "parentIndex": None, "originallyAvailableAt": None,
        "leafCount": 1, "childCount": None,
        "_fs": {"src": src_id, "path": rel},
    }


def _show_item(show, eps, src_id, m):
    seasons = {e["season"] for e in eps}
    return {
        "ratingKey": enc("d", show), "kind": "show", "leaf": 0,
        "title": m.get("title") or _show_title(show, eps),
        "year": m.get("year"),
        "addedAt": int(max(e["mtime"] for e in eps)),
        "lastViewedAt": None, "viewCount": 0,
        "duration": None, "contentRating": None,
        "summary": m.get("overview") or "",
        "thumb": m.get("poster") or "", "art": m.get("backdrop") or "",
        "genre": m.get("genres") or [],
        "guids": [f"tmdb://{m['tmdb_id']}"] if m.get("tmdb_id") else [],
        "index": None, "parentIndex": None, "originallyAvailableAt": None,
        "leafCount": len(eps), "childCount": len(seasons),
        "_fs": {"src": src_id, "path": _show_probe(show, eps)},
    }


def _season_item(show, n, eps, thumb=""):
    return {
        "ratingKey": enc("s", f"{show}|{n}"), "kind": "season", "leaf": 0,
        "title": f"Season {n}", "index": n, "parentIndex": n,
        "addedAt": int(max(e["mtime"] for e in eps)),
        "lastViewedAt": None, "viewCount": 0, "duration": None,
        "year": None, "summary": "", "thumb": thumb, "art": "",
        "genre": [], "guids": [],
        "leafCount": len(eps), "childCount": len(eps),
        "_fs": None,
    }


def _ep_item(e, src_id, show_title):
    p = parse_name(e["rel"])
    label = f"E{e['ep']:02d}" if e["ep"] else ""
    name = p["title"] if not p["title_is_show"] else ""
    title = " · ".join(x for x in (label, name) if x) or Path(e["rel"]).stem
    return {
        "ratingKey": enc("f", e["rel"]), "kind": "episode", "leaf": 1,
        "title": title, "index": e["ep"], "parentIndex": e["season"],
        "grandparentTitle": show_title, "parentTitle": show_title,
        "addedAt": int(e["mtime"]), "lastViewedAt": None, "viewCount": 0,
        "duration": None, "year": None, "summary": "",
        "thumb": "", "art": "", "genre": [], "guids": [],
        "leafCount": 1, "childCount": None,
        "_fs": {"src": src_id, "path": e["rel"]},
    }


# --- API que consumen los endpoints ---

def _sort(recs: list[dict], sort: str) -> None:
    key, _, dirn = sort.partition(":")
    desc = dirn == "desc"
    if key in ("title", "viewCount"):        # sin historial de reproducción:
        recs.sort(key=lambda r: r["_t"], reverse=desc)      # ordena por título
    elif key in ("lastViewedAt",):
        recs.sort(key=lambda r: r["_mt"], reverse=True)     # sin vistas: mtime
    else:                                    # addedAt y compañía
        recs.sort(key=lambda r: r["_mt"], reverse=desc)


# --- multicopias y películas partidas -----------------------------------------
# «X pt1.avi» + «X pt2.avi» (o CD1/CD2, Parte 1/2…) son una peli, no dos:
# en el árbol viven en el mismo carpeta y al limpiar el título coinciden.
# Agrupamos y mostramos una sola tarjeta que reproduce la primera parte;
# las demás quedan en `_fs.parts` para poder elegirlas en la ficha.
# Marcadores de parte: los que agrupan ficheros de una misma peli y los que
# cortan el nombre de cara a TMDB. Editables en Ajustes → Sistema
# (partRegex/cutRegex); vacío o roto, se usa el patrón interno de aquí abajo.
_RX_CACHE: dict = {}


def _rx(setting: str, default: str, flags: int) -> re.Pattern:
    pat = (settings.current().get(setting) or "").strip() or default
    key = (setting, pat)
    rx = _RX_CACHE.get(key)
    if rx is None:
        try:
            rx = re.compile(pat, flags)
        except re.error:
            rx = re.compile(default, flags)
        _RX_CACHE[key] = rx
    return rx


def _part_rx() -> re.Pattern:
    return _rx("partRegex", settings.PART_RX_DEFAULT, re.I)


def _cut_rx() -> re.Pattern:
    return _rx("cutRegex", settings.CUT_RX_DEFAULT, re.I | re.S)


def _is_sample(rel: str) -> bool:
    """«Sample/sample-jeff…mkv» y compañía: restos de descargas que TMDB
    encuentra igual que la peli y salen como tarjetas clónicas."""
    return any(p.lower().startswith("sample") for p in Path(rel).parts)


def _movierec(rel: str, mt: float, parts: list | None = None) -> dict:
    from .metadata import _clean
    p = parse_name(rel)
    r = {"_rel": rel, "_mt": mt,
         "_t": (p["title"] or Path(rel).stem).lower()}
    # para el lookup cortamos el nombre por el marcador de parte de edición:
    # «X pt1.avi» debe buscarse como «X», y de «Movie.CD2.DVDRip.XviD-PoD»
    # solo «Movie» (el marcador no siempre es basura: «Sinsajo Parte 2» es
    # el título oficial tal cual, así que «parte/part» no se toca)
    stem = Path(rel).stem
    cut = _cut_rx().sub("", stem).strip(" ._-")
    if len(cut) >= 3:
        r["_matchpath"] = str(Path(rel).parent / cut)
    if parts:
        r["_parts"] = parts
    return r


def _group_key(rel: str) -> tuple:
    """(carpeta, título limpio sin marcador de parte): dos ficheros con la
    misma clave son la misma peli (partes o multicopias de una carpeta)."""
    from .metadata import _clean
    prx = _part_rx()
    m = prx.search(Path(rel).stem)
    stem = prx.sub(" ", Path(rel).stem) if m else Path(rel).stem
    title = _clean(stem) or Path(rel).stem.lower()
    return (str(Path(rel).parent), title.lower())


def _group_sort(rel: str, sz: int) -> tuple:
    m = _part_rx().search(Path(rel).stem)
    # el número de parte es el primer grupo capturado; si la regex del
    # usuario no trae grupos, todas cuentan como parte 0
    return (int(m.group(1)) if m and m.lastindex else 0, -sz, rel)


def _parts_of(entries, rel: str) -> list:
    """Todas las partes/copias del grupo de `rel`, primera parte delante."""
    key = _group_key(rel)
    out = [( _group_sort(r2, sz), r2)
           for r2, _mt, sz in entries
           if _group_key(r2) == key and not _is_sample(r2)]
    return [r for _, r in sorted(out)]


def _group_movies(entries) -> list[dict]:
    """Una tarjeta por película: agrupa por (carpeta, título limpio) y, si el
    fichero trae marcador de parte, también por número de parte."""
    groups: dict[tuple, list] = {}
    order: list[tuple] = []
    for rel, mt, sz in entries:
        if _is_sample(rel):
            continue
        key = _group_key(rel)
        if key not in groups:
            order.append(key)
            groups[key] = []
        groups[key].append((sz, rel, mt))
    recs = []
    for key in order:
        parts = sorted(groups[key], key=lambda x: _group_sort(x[1], x[0]))
        if len(parts) == 1:
            recs.append(_movierec(parts[0][1], parts[0][2]))
        else:
            # representante: la parte de número menor (o la más grande si no
            # van numeradas); el resto se elige en la ficha
            recs.append(_movierec(parts[0][1], parts[0][2],
                                  parts=[p[1] for p in parts]))
    return recs


def tmdb_index(lib_id: int) -> dict:
    """{tmdb_id: {ratingKey, title, year}} de las tarjetas de esta librería
    de ficheros, sin tocar la red: solo vale lo que la caché TMDB ya resuelve
    (los pines manuales incluidos, que viven en la misma caché)."""
    with Session(engine) as db:
        lib = db.get(Library, lib_id)
        if not lib:
            return {}
        src = _source(db, lib)
        entries = _entries(lib_id, _root(src, lib.source_key))
    # el match cacheado es por idioma: probamos los dos (el pin manual se
    # guarda igual en ambos, pero el auto-match no)
    langs = ("es", "en")

    def tid_of(rel: str) -> str:
        for lg in langs:
            tid = _cached_tmdb(lib_id, rel, lg)
            if tid:
                return tid
        return ""

    out: dict = {}
    if lib.kind == "show":
        for show, eps in _shows(entries).items():
            tid = tid_of(_show_probe(show, eps))
            if tid and tid not in out:
                out[tid] = {"ratingKey": enc("d", show),
                            "title": _show_title(show, eps), "year": None,
                            # temporadas con episodios reales: el «¿está
                            # completa?» de los badges de la UI
                            "seasons": len({e["season"] for e in eps
                                            if e.get("season") is not None})}
    else:
        for r in _group_movies(entries):
            tid = tid_of(r["_rel"])
            if tid and tid not in out:
                out[tid] = {"ratingKey": enc("f", r["_rel"]),
                            "title": r.get("_t") or Path(r["_rel"]).stem,
                            "year": None}
    return out


def items(lib_id: int, start: int, size: int, sort: str,
          q: str | None, lang: str) -> dict:
    with Session(engine) as db:
        lib = db.get(Library, lib_id)
        if not lib:
            raise HTTPException(404, "librería no encontrada")
        src = _source(db, lib)
        entries = _entries(lib_id, _root(src, lib.source_key))
    src_id = src.id
    recs: list[dict] = []
    if lib.kind == "show":
        for show, eps in _shows(entries).items():
            recs.append({"_show": show, "_eps": eps,
                         "_rel": _show_probe(show, eps),
                         "_probe": _probe_for(show, eps[0]),
                         "_t": _show_title(show, eps).lower(),
                         "_mt": max(e["mtime"] for e in eps)})
    else:
        recs = _group_movies(entries)
        # multicopias de una misma peli repartidas en carpetas (el mkv en
        # inglés + los avi partidos en español…): si la caché ya sabe que
        # comparten TMDB, nos quedamos con la primera
        seen: set[str] = set()
        uniq = []
        for r in recs:
            tid = _cached_tmdb(lib_id, r["_rel"], lang)
            if tid:
                if tid in seen:
                    continue
                seen.add(tid)
            uniq.append(r)
        recs = uniq
    if q:
        needle = q.lower()
        recs = [r for r in recs if needle in r["_t"]]
    _sort(recs, sort)
    total = len(recs)
    page = recs[start:start + size]
    _enrich(lib_id, page, lang)
    out = []
    for r in page:
        m = r.get("_m") or {}
        if "_show" in r:
            out.append(_show_item(r["_show"], r["_eps"], src_id, m))
        else:
            out.append(_movie_item(r["_rel"], r["_mt"], src_id, m))
        it = out[-1]
        it["library_id"] = lib_id
        if r.get("_parts"):
            it["_fs"]["parts"] = [{"path": p, "label": Path(p).stem}
                                  for p in r["_parts"]]
        # el título TMDB puede diferir del de fichero: reordena la página tal
        # cual se pidió (estable, solo afecta a la página visible)
    if sort.startswith("title") and out:
        rev = sort.endswith("desc")
        out.sort(key=lambda i: (i["title"] or "").lower(), reverse=rev)
    return {"total": total, "start": start, "items": out}


def _seasons_of(lib_id: int, show: str, lang: str):
    with Session(engine) as db:
        lib = db.get(Library, lib_id)
        src = _source(db, lib)
        entries = _entries(lib_id, _root(src, lib.source_key))
    groups = _shows(entries)
    if show not in groups:
        raise HTTPException(404, "serie no encontrada")
    eps = groups[show]
    m = _match_cached(lib_id, _show_probe(show, eps), lang,
                      _probe_for(show, eps[0]))
    title = m.get("title") or _show_title(show, eps)
    by_season: dict[int, list] = {}
    for e in eps:
        by_season.setdefault(e["season"], []).append(e)
    return title, m, by_season


def children(lib_id: int, key: str, lang: str) -> list[dict]:
    kind, payload = dec(key)
    if kind == "d":
        title, m, by_season = _seasons_of(lib_id, payload, lang)
        out = [_season_item(payload, n, by_season[n], m.get("poster") or "")
               for n in sorted(by_season)]
    elif kind == "s":
        show, _, n = payload.rpartition("|")
        title, _m, by_season = _seasons_of(lib_id, show, lang)
        eps = by_season.get(int(n), [])
        with Session(engine) as db:
            src = _source(db, db.get(Library, lib_id))
        out = [_ep_item(e, src.id, title) for e in eps]
    else:
        out = []
    for it in out:
        it["library_id"] = lib_id
    return out


def leaves(lib_id: int, key: str, lang: str) -> list[dict]:
    kind, payload = dec(key)
    if kind == "f":
        with Session(engine) as db:
            lib = db.get(Library, lib_id)
            src = _source(db, lib)
        e = {"rel": payload, "mtime": 0, "season": 1, "ep": 1}
        return [_ep_item(e, src.id, "")]
    if kind == "s":
        show, _, n = payload.rpartition("|")
        return children(lib_id, enc("s", f"{show}|{n}"), lang)
    title, _m, by_season = _seasons_of(lib_id, payload, lang)
    with Session(engine) as db:
        src = _source(db, db.get(Library, lib_id))
    out = []
    for n in sorted(by_season):
        out.extend(_ep_item(e, src.id, title) for e in by_season[n])
    for it in out:
        it["library_id"] = lib_id
    return out


# --- ffprobe para la ficha (importamos preheat in situ: se tira de él
#     perezosamente y así evitamos el ciclo preheat↔fslib) ---

_probe_cache: dict[str, tuple[float, list, list, dict]] = {}


def _media_for(root, rel: str) -> list:
    """Pistas de audio/subtítulo e info del media (códec, resolución, tamaño,
    bitrate) en formato Plex, para que la ficha las liste y se puedan elegir
    al reproducir. Caché por (ruta, mtime): abrir la ficha no debe re-sondear
    el NAS cada vez."""
    try:
        real = Path(root) / rel
        mt = real.stat().st_mtime
    except OSError:
        return []
    key = str(real)
    hit = _probe_cache.get(key)
    if hit and hit[0] == mt:
        auds, subs, minfo = hit[1], hit[2], hit[3]
    else:
        try:
            from .preheat import probe_all
            auds, subs, minfo = probe_all(key)
        except Exception:
            return []
        if len(_probe_cache) > 500:
            _probe_cache.clear()
        _probe_cache[key] = (mt, auds, subs, minfo)
    return [{**minfo,
             "parts": [{"file": key, "size": minfo.get("size"),
                        "container": minfo.get("container"),
                        "audio_streams": auds, "subtitle_streams": subs}]}]


def detail(lib_id: int, key: str, lang: str) -> dict:
    kind, payload = dec(key)
    with Session(engine) as db:
        lib = db.get(Library, lib_id)
        if not lib:
            raise HTTPException(404, "librería no encontrada")
        src = _source(db, lib)
        root = _root(src, lib.source_key)
        entries = _entries(lib_id, root)
    src_id = src.id
    if kind == "d":
        title, m, by_season = _seasons_of(lib_id, payload, lang)
        eps = [e for n in sorted(by_season) for e in by_season[n]]
        d = _show_item(payload, eps, src_id, m)
    elif kind == "s":
        show, _, n = payload.rpartition("|")
        title, m, by_season = _seasons_of(lib_id, show, lang)
        eps = by_season.get(int(n), [])
        d = _season_item(show, int(n), eps, m.get("poster") or "")
        d["title"] = f"Season {n}"
    else:
        if lib.kind == "show":
            e_rec = show_key = None
            for show, eps in _shows(entries).items():
                for e in eps:
                    if e["rel"] == payload:
                        show_key, e_rec = show, e
                        break
                if e_rec:
                    break
            probe = _probe_for(show_key, e_rec) if e_rec else ""
            m = _match_cached(lib_id, payload, lang, probe)
            p = parse_name(payload)
            show_title = m.get("title") or (
                _show_title(show_key, [e_rec]) if e_rec
                else _movie_title(payload.rsplit("/", 1)[-1]))
            d = {
                "ratingKey": key, "kind": "episode", "leaf": 1,
                "title": m.get("episode_title")
                         or (p["title"] if not p["title_is_show"] else "")
                         or Path(payload).stem,
                "showTitle": show_title,
                "grandparentTitle": show_title, "parentTitle": show_title,
                "index": m.get("episode") or (e_rec["ep"] if e_rec else p["episode"]),
                "parentIndex": m.get("season") or (e_rec["season"] if e_rec else p["season"]) or 1,
                "year": m.get("year"), "addedAt": 0, "lastViewedAt": None,
                "viewCount": 0, "duration": None,
                "summary": m.get("overview") or "",
                "thumb": m.get("still") or m.get("poster") or "",
                "art": m.get("backdrop") or "",
                "genre": [], "guids": [],
                "leafCount": 1, "childCount": None,
                "_fs": {"src": src_id, "path": payload},
            }
        else:
            parts = _parts_of(entries, payload)
            # buscar cortando por el marcador de edición («X pt1» → «X»,
            # «X.CD2.DVDRip…» → «X»); «parte/part» no se toca (título oficial)
            stem = Path(payload).stem
            cut = _cut_rx().sub("", stem).strip(" ._-")
            probe = (str(Path(payload).parent / cut)
                     if len(cut) >= 3 else payload)
            m = _match_cached(lib_id, payload, lang, probe)
            mt = next((t for r, t, _ in entries if r == payload), 0)
            d = _movie_item(payload, mt, src_id, m)
            with Session(engine) as db:
                d["pinned"] = db.get(KV, f"tmdb:pin:fs:{lib_id}:{payload}") is not None
            if len(parts) > 1:
                d["_fs"]["parts"] = [{"path": pth, "label": Path(pth).stem}
                                     for pth in parts]
    d["library_id"] = lib_id
    # fichero (película o episodio): sondeamos las pistas reales para que la
    # ficha las liste y se puedan elegir al reproducir; las carpetas
    # (serie/temporada) no tienen pistas
    d["media"] = _media_for(root, payload) if kind == "f" else []
    return d
