"""Endpoints de Series (el «Artistas» de VASS): favoritos y metadatos TMDB.

La navegación pura (series → temporadas → episodios) vive en el router de
Plex; aquí va lo que no depende del proveedor: el corazón de favoritos y la
ficha enriquecida de TMDB (sinopsis de temporadas, stills de episodios y
series relacionadas).
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import metadata
from .. import watch
from .. import warmup
from ..auth import require_user
from ..db import Favorite, Library, User, engine, get_session, kv_put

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


# --- ¿está esto en mis librerías? (badge de recomendaciones TMDB) ---

def _plex_section_index(db: Session, base: str, tok: str,
                        section_key: str, ck: str) -> dict:
    """{tmdb_id: {ratingKey, title, year}} de una sección de Plex, cacheado
    15 min: es un /all con includeGuids (pesado, pero un tiro por sección)."""
    from ..db import KV
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            if v.get("fresh", 0) > time.time() - 900:
                return v["data"]
        except ValueError:
            pass
    from ..routers.plex import client_id
    r = httpx.get(f"{base}/library/sections/{section_key}/all",
                  params={"includeGuids": 1},
                  headers={"X-Plex-Token": tok, "X-Plex-Client-Identifier": client_id(),
                           "Accept": "application/json"}, timeout=120)
    r.raise_for_status()
    out: dict = {}
    for md in (r.json().get("MediaContainer") or {}).get("Metadata") or []:
        tid = next((g["id"][7:] for g in (md.get("Guid") or [])
                    if g.get("id", "").startswith("tmdb://")), "")
        if tid and tid not in out:
            out[tid] = {"ratingKey": str(md.get("ratingKey")),
                        "title": md.get("title") or "",
                        "year": md.get("year"),
                        # childCount de un show = temporadas locales: basta
                        # para saber si la ficha TMDB está completa o a medias
                        "seasons": md.get("childCount")}
    v = json.dumps({"fresh": time.time(), "data": out})
    kv_put(db, ck, v)
    return out


def _plex_tmdb_index(db: Session, lib: Library) -> dict:
    from ..routers.plex import _lib_conn
    base, tok = _lib_conn(lib)
    return _plex_section_index(db, base, tok, lib.source_key,
                               f"inlib:plex:{lib.id}")


def _fs_tmdb_index(db: Session, lib: Library) -> dict:
    from ..db import KV
    ck = f"inlib:fs:{lib.id}"
    fresh = 900
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            # índice medio vacío = la librería aún se está resolviendo (las
            # tarjetas pillan su TMDB de fondo): caducar pronto en vez de
            # dejar los badges en blanco 15 minutos
            if len(v.get("data") or {}) < 5:
                fresh = 60
            if v.get("fresh", 0) > time.time() - fresh:
                return v["data"]
        except ValueError:
            pass
    from .. import fslib
    data = fslib.tmdb_index(lib.id)
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": data}))
    return data


def _inlibrary_added(db: Session, want: dict, all_: bool) -> dict:
    """Coincidencias dentro de las librerías ya dadas de alta en VASS."""
    out: dict = {}
    for lib in db.exec(select(Library)).all():
        kind = "tv" if lib.kind == "show" else "movie"
        if kind not in want and not all_:
            continue
        from .. import darrvod, fslib
        if darrvod.is_darr(db, lib):
            continue
        try:
            idx = (fslib.tmdb_index(lib.id) if fslib.is_fs(db, lib)
                   else _plex_tmdb_index(db, lib))
        except Exception:
            continue
        for tid in (want.get(kind) or idx.keys()):
            k = f"{kind}:{tid}"
            if k not in out and tid in idx:
                out[k] = {"library_id": lib.id, **idx[tid]}
    return out


async def _unadded_sections(db: Session) -> list[dict]:
    """Secciones de Plex (pelis/series) NO dadas de alta en VASS: la verdad
    sobre «¿la tengo?» llega más allá de las paredes de VASS. Cacheado 5 min:
    enumerarlas cuesta un viaje a plex.tv."""
    from ..db import KV
    ck = "inlib:plexsections"
    hit = db.get(KV, ck)
    if hit:
        try:
            v = json.loads(hit.value)
            if v.get("fresh", 0) > time.time() - 300:
                return v["data"]
        except ValueError:
            pass
    from .plex import _live_libraries
    try:
        live = await _live_libraries(db)
    except Exception:
        return []
    out = [{k: r[k] for k in ("account_id", "machine_id", "server", "key",
                              "title", "kind", "base", "access_token")}
           for r in live if not r["added"]]
    kv_put(db, ck, json.dumps({"fresh": time.time(), "data": out}))
    return out


@router.get("/inlibrary")
async def in_library(tv: str = "", movie: str = "", all: bool = False,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Dónde están (si están) estos tmdb_id en mis librerías. `tv`/`movie`
    son listas separadas por comas; con `all=1` se responde con el índice
    entero (la rejilla entera de golpe, sin una consulta por tarjeta).
    Respuesta: {"tv:123": {library_id, ratingKey, title, year}} — la primera
    copia que aparezca. Si el título vive en una sección de Plex no dada de
    alta en VASS se responde library_id: null con not_added: true y la sección:
    la tienes, pero para reproducirla hay que añadir esa librería (la UI
    ofrece el clic)."""
    want: dict[str, set] = {}
    for kind, csv in (("tv", tv), ("movie", movie)):
        ids = {x.strip() for x in csv.split(",") if x.strip().isdigit()}
        if ids:
            want[kind] = ids
    if not want and not all:
        return {}
    out = await run_in_threadpool(_inlibrary_added, db, want, all)
    if want:   # la rejilla entera (all=1) no necesita el resto del servidor
        for sec in await _unadded_sections(db):
            kind = "tv" if sec["kind"] == "show" else "movie"
            if kind not in want:
                continue
            try:
                idx = await run_in_threadpool(
                    _plex_section_index, db, sec["base"], sec["access_token"],
                    sec["key"], f"inlib:plex:{sec['machine_id']}:{sec['key']}")
            except Exception:
                continue
            for tid in want[kind]:
                k = f"{kind}:{tid}"
                if k not in out and tid in idx:
                    out[k] = {"library_id": None, "not_added": True,
                              "ref": (f"{sec['account_id']}:{sec['machine_id']}"
                                      f":{sec['key']}"),
                              "section": sec["title"], "server": sec["server"],
                              **idx[tid]}
    return out


@router.get("/libstate")
async def lib_state(tv: str = "",
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    """Estado de posesión de varias series de golpe, para los marcos de la
    rejilla. `tv` es una lista `tmdb_id:temporales_locales` separada por
    comas (el nº local viene de /api/inlibrary). Cruza con la ficha TMDB
    (total de temporadas y estado) y responde por id:

      {state, complete, total, have}

    `state` es el pulso de la serie (TMDB distingue «Ended» de «Canceled») y
    `complete` si tienes todas las temporadas; la UI pinta cinco colores con
    la pareja:

    · airing + completa   → azul: al día, esperando temporada nueva.
    · airing + a medias   → lila: en emisión y te faltan temporadas.
    · ended + completa    → verde: finalizada y entera, el mejor caso.
    · ended + a medias    → lila: las temporadas existen, sólo faltan.
    · canceled + completa → naranja: cancelada y aun así la tienes entera.
    · canceled + a medias → rojo: lo que falta quizá no salga nunca
                            (p. ej. The Recruit, 1 de 2 y cancelada).

    La ficha TMDB viaja cacheada en KV, así que sólo la primera rejilla paga
    la red; las siguientes son lecturas locales. Las fichas sin cachar se
    resuelven en paralelo (un viaje, no uno por tarjeta)."""
    want: list[tuple[str, int]] = []
    for tok in tv.split(","):
        tid, _, have = tok.strip().partition(":")
        if tid.isdigit():
            want.append((tid, int(have) if have.isdigit() else 0))
    if not want:
        return {}

    def one(tid: str, have: int):
        with Session(engine) as s:
            d = metadata.tv_details(s, int(tid), "en")
        if not d:
            return tid, None
        total = int(d.get("n_seasons") or 0)
        if not total:
            return tid, None
        # TMDB escribe «Canceled» (una L); toleramos las dos grafías
        status = str(d.get("status") or "").lower()
        kind = ("canceled" if status in ("canceled", "cancelled")
                else "ended" if status == "ended" else "airing")
        complete = have >= total
        return tid, {"state": kind, "complete": complete,
                     "total": total, "have": have}

    def work():
        out: dict = {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            for tid, r in ex.map(lambda t: one(*t), want):
                if r:
                    out[tid] = r
        return out

    return await run_in_threadpool(work)


# --- precalentado de metadatos ---

@router.post("/warmup")
async def warmup_start(user: User = Depends(require_user)):
    """Lanza el precalentado en un hilo: reconstruye los índices «¿la
    tengo?» y se cachea las fichas TMDB de toda la librería. Progreso en
    GET /api/warmup."""
    if warmup.start():
        raise HTTPException(409, "warmup already running")
    return {"ok": True}


@router.get("/warmup")
async def warmup_status(user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """{running, phase, done, total, current, finished, series, movies,
    errors, error} — lo que la UI pinta en Ajustes."""
    return warmup.status(db)


# --- Seerr: pedir lo que aún no tienes ---

class SeerrReqIn(BaseModel):
    kind: str = "tv"           # tv | movie
    tmdb_id: int
    seasons: list[int] | None = None   # series: pedir solo estas temporadas


@router.get("/seerr/status")
def seerr_status(kind: str = "tv", tmdb_id: int = 0,
                 user: User = Depends(require_user)):
    from .. import seerr
    if not seerr.configured() or not tmdb_id:
        return {"configured": seerr.configured()}
    return {"configured": True, **seerr.check(kind, tmdb_id)}


@router.post("/seerr/request")
def seerr_request(payload: SeerrReqIn, user: User = Depends(require_user)):
    from .. import seerr
    if not seerr.configured():
        raise HTTPException(400, "Seerr sin configurar (Ajustes → Sistema)")
    if payload.kind not in ("tv", "movie") or not payload.tmdb_id:
        raise HTTPException(400, "kind/tmdb_id inválidos")
    try:
        return seerr.request(payload.kind, payload.tmdb_id, payload.seasons)
    except Exception as e:
        raise HTTPException(502, str(e))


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


@router.get("/tmdb/movie/{tmdb_id}")
def tmdb_movie(tmdb_id: int, lang: str = "en",
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.movie_details(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/movie/{tmdb_id}/recommendations")
def tmdb_movie_recs(tmdb_id: int, lang: str = "en",
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    _require_tmdb()
    try:
        return metadata.movie_recommendations(db, tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/enrich")
def tmdb_enrich(imdb: str = "", tmdb: int = 0, kind: str = "", lang: str = "en",
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Todo lo que TMDB puede dar por una ficha de otro origen (plugins): con
    el IMDb del detail() se resuelve el TMDB y traen valoración, reparto con
    fotos, valoraciones externas y relacionadas. Vacío si TMDB no está
    configurado o no casa el id."""
    _require_tmdb()
    try:
        return metadata.enrich(db, imdb=imdb, tmdb_id=tmdb, kind=kind,
                                lang=lang) or {}
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/ratings/{kind}/{tmdb_id}")
def tmdb_ratings(kind: str, tmdb_id: int, lang: str = "en",
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """IMDb y Rotten Tomatoes de una ficha (vía OMDb; vacío si no hay clave).
    La ficha ya trae la valoración de TMDB: esto es el extra."""
    _require_tmdb()
    try:
        if kind == "tv":
            d = metadata.tv_details(db, tmdb_id, lang)
        elif kind == "movie":
            d = metadata.movie_details(db, tmdb_id, lang)
        else:
            raise HTTPException(400, "kind inválido")
        out = metadata.external_ratings(db, (d or {}).get("imdb_id") or "")
        # OMDb solo trae RT para media títulos y nunca su URL: la nota y el
        # enlace que falten se los pregunta a RT directamente (raspado con
        # verificación, cacheado una semana)
        if d:
            rt = metadata.rt_rating(db, kind, tmdb_id,
                                     d.get("title") or "", d.get("year"))
            if rt:
                out["rt"] = {**(out.get("rt") or {}), **rt}
        return out
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")


@router.get("/tmdb/ratings/tv/{tmdb_id}/season/{season}")
def tmdb_ratings_season(tmdb_id: int, season: int, lang: str = "en",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """Tomatometer y Palomimeter de una temporada (raspado de la página RT
    de la serie; vacío si RT no la tiene)."""
    _require_tmdb()
    try:
        d = metadata.tv_details(db, tmdb_id, lang)
        rt = metadata.rt_rating(db, "tv", tmdb_id,
                                 (d or {}).get("title") or "",
                                 (d or {}).get("year"))
        if not rt.get("url"):
            return {}
        return metadata.rt_season(db, tmdb_id, rt["url"], season)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")
