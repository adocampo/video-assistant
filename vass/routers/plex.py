"""Endpoints F1 — Fuentes Plex.

Cuenta Plex = Source(kind="plex") con su token de cuenta (pin flow).
Librería añadida a VASS = Library(source_id=cuenta) con config_json
{machine_id, base, access_token}.
"""
import json
import secrets

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from .. import config, darrvod, epg, fslib, plex
from ..auth import require_user
from ..db import Library, Source, User, get_session

router = APIRouter(prefix="/api", tags=["plex"])

CLIENT_ID_FILE = config.DATA_DIR / "plex_client_id"


def client_id() -> str:
    """Identificador estable de esta instalación para MyPlex."""
    if CLIENT_ID_FILE.exists():
        return CLIENT_ID_FILE.read_text().strip()
    cid = secrets.token_hex(16)
    CLIENT_ID_FILE.parent.mkdir(parents=True, exist_ok=True)
    CLIENT_ID_FILE.write_text(cid)
    return cid


def _account_json(s: Source) -> dict:
    cfg = json.loads(s.config_json)
    return {"id": s.id, "name": s.name, "email": cfg.get("email"),
            "username": cfg.get("username")}


def _lib_json(lib: Library, db: Session) -> dict:
    from .. import preheat as ph
    cfg = json.loads(lib.config_json or "{}")
    src = db.get(Source, lib.source_id) if lib.source_id else None
    return {"id": lib.id, "source_id": lib.source_id, "title": lib.title,
            "kind": lib.kind, "section_key": lib.source_key,
            "server": cfg.get("server"), "machine_id": cfg.get("machine_id"),
            # plex | jellyfin | local | nfs | cifs…: los badges de proveedor
            # de la SPA (rejillas, Discover) salen de aquí
            "source_kind": (src.kind if src else "other"),
            "preheat": ph.ph_cfg(lib.config_json)}


def _lib_conn(lib: Library) -> tuple[str, str]:
    cfg = json.loads(lib.config_json or "{}")
    if not cfg.get("base") or not cfg.get("access_token"):
        raise HTTPException(500, "librería sin conexión guardada")
    return cfg["base"], cfg["access_token"]


# --- cuenta: pin flow ---

@router.get("/plex/accounts")
def list_accounts(user: User = Depends(require_user),
                  db: Session = Depends(get_session)):
    srcs = db.exec(select(Source).where(Source.kind == "plex")).all()
    return [_account_json(s) for s in srcs]


@router.post("/plex/pin")
async def pin_start(user: User = Depends(require_user)):
    try:
        return await plex.start_pin(client_id())
    except httpx.HTTPError as e:
        raise HTTPException(502, f"no se pudo crear el pin en Plex: {e}")


@router.get("/plex/pin/{pin_id}")
async def pin_poll(pin_id: str, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    res = await plex.poll_pin(client_id(), pin_id)
    if res["status"] != "claimed":
        return res
    tok = res.pop("token")
    label = res.get("username") or res.get("email") or "Plex"
    existing = db.exec(select(Source).where(Source.kind == "plex")).all()
    for s in existing:
        if json.loads(s.config_json).get("auth_token") == tok:
            res["account"] = _account_json(s)
            return res
    acct = Source(kind="plex", name=f"Plex ({label})",
                  config_json=json.dumps({
                      "auth_token": tok, "email": res.get("email"),
                      "username": res.get("username")}))
    db.add(acct)
    db.commit()
    db.refresh(acct)
    res["account"] = _account_json(acct)
    return res


@router.delete("/plex/accounts/{source_id}")
def del_account(source_id: int, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    src = db.get(Source, source_id)
    if not src or src.kind != "plex":
        raise HTTPException(404, "cuenta no encontrada")
    for lib in db.exec(select(Library).where(Library.source_id == source_id)):
        db.delete(lib)
    db.delete(src)
    db.commit()
    return {"ok": True}


# --- librerías ---

async def _live_libraries(db: Session) -> list[dict]:
    """Todas las secciones de todos los servidores de todas las cuentas."""
    out = []
    for src in db.exec(select(Source).where(Source.kind == "plex")):
        cfg = json.loads(src.config_json)
        try:
            servers = await plex.get_servers(cfg["auth_token"], client_id())
        except httpx.HTTPError:
            continue
        for srv in servers:
            try:
                sections = await plex.get_sections(srv["base"],
                                                   srv["access_token"],
                                                   client_id())
            except httpx.HTTPError:
                continue
            for sec in sections:
                out.append({
                    "account_id": src.id,
                    "machine_id": srv["machine_id"],
                    "server": srv["name"],
                    "key": sec["key"],
                    "title": sec["title"],
                    "kind": sec["kind"],
                    "base": srv["base"],
                    "access_token": srv["access_token"],
                })
    added = {(l.source_id, l.source_key): l.id for l in
             db.exec(select(Library)).all()}
    for row in out:
        row["added"] = (row["account_id"], row["key"]) in added
        row["lib_id"] = added.get((row["account_id"], row["key"]))
    return out


@router.get("/plex/libraries")
async def live_libraries(user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    rows = await _live_libraries(db)
    # el token de servidor nunca viaja al navegador
    for r in rows:
        r.pop("access_token")
        r.pop("base")
    return rows


class LibRefsIn(BaseModel):
    refs: list[str]  # "account_id:machine_id:section_key"


@router.post("/plex/libraries")
async def add_libraries(payload: LibRefsIn, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    live = await _live_libraries(db)
    by_ref = {f"{r['account_id']}:{r['machine_id']}:{r['key']}": r for r in live}
    added = []
    for ref in payload.refs:
        row = by_ref.get(ref)
        if not row:
            continue
        exists = db.exec(select(Library).where(
            Library.source_id == row["account_id"],
            Library.source_key == row["key"])).first()
        if exists:
            continue
        lib = Library(
            source_id=row["account_id"], source_key=row["key"],
            title=row["title"], kind=row["kind"], added=True,
            config_json=json.dumps({
                "machine_id": row["machine_id"], "server": row["server"],
                "base": row["base"], "access_token": row["access_token"]}))
        db.add(lib)
        db.commit()
        db.refresh(lib)
        added.append(_lib_json(lib, db))
    return added


@router.get("/libraries")
def my_libraries(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    libs = db.exec(select(Library)).all()
    # librerías de ficheros sin caché: el escaneo arranca ya, de fondo, para
    # que al abrir la rejilla no se pague el paseo frío por el NAS
    for l in libs:
        fslib.prewarm(db, l.id)
    # VOD de Dispatcharr: dos librerías virtuales por fuente (pelis/series).
    # Se re-mira la tabla: si acaban de nacer, esta respuesta ya debe verlas.
    darrvod.ensure_libs(db)
    libs = db.exec(select(Library)).all()
    return [_lib_json(l, db) for l in libs]


@router.delete("/libraries/{lib_id}")
def remove_library(lib_id: int, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    db.delete(lib)
    db.commit()
    return {"ok": True}


# --- navegación ---

@router.get("/libraries/{lib_id}/items")
async def library_items(lib_id: int, start: int = 0, size: int = 60,
                        sort: str = "addedAt:desc", q: str | None = None,
                        genre: str | None = None, lang: str = "es",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.items, lib_id, start, size,
                                       sort, q, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.items(db, lib, start, size, sort, q, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr no respondió: {e}")
    base, tok = _lib_conn(lib)
    try:
        if q:
            items = await plex.search_items(base, tok, client_id(),
                                            lib.source_key, lib.kind, q, size)
            res = {"total": len(items), "start": 0, "items": items}
        else:
            res = await plex.list_items(base, tok, client_id(), lib.source_key,
                                          start=start, size=size, sort=sort,
                                          genre=genre)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    for it in res["items"]:
        it["library_id"] = lib_id
    return res


@router.post("/libraries/{lib_id}/refresh")
async def refresh_library(lib_id: int, user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """El botón «Refresh item list» de verdad: pide a Plex que re-escanee la
    sección (sin esto solo recargábamos nuestro proxy, que devuelve lo mismo
    viejo que ya teníamos). Plex escanea de fondo: el frontend recarga con
    algo de paciencia."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return {"ok": True, "plex": False}   # ficheros: siempre live
    if darrvod.is_darr(db, lib):
        return {"ok": True, "plex": False}   # el refresco del VOD va por Dispatcharr
    base, tok = _lib_conn(lib)
    try:
        await plex.refresh_section(base, tok, client_id(), lib.source_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    return {"ok": True, "plex": True}


@router.get("/libraries/{lib_id}/genres")
async def library_genres(lib_id: int, user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    """Géneros de la sección (para el filtro «Filtrar por género»)."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return []           # géneros solo vía TMDB en la ficha: sin filtro aquí
    if darrvod.is_darr(db, lib):
        return []           # el género del X-Tream llega en cada ítem, no de librería
    base, tok = _lib_conn(lib)
    try:
        return await plex.get_genres(base, tok, client_id(), lib.source_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")


@router.get("/libraries/{lib_id}/leaves/{rating_key}")
async def library_leaves(lib_id: int, rating_key: str, lang: str = "es",
                         user: User = Depends(require_user),
                         db: Session = Depends(get_session)):
    """Todos los episodios de una serie (vista «todos los capítulos»)."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.leaves, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.leaves(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr no respondió: {e}")
    base, tok = _lib_conn(lib)
    try:
        eps = await plex.get_all_leaves(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    for e in eps:
        e["library_id"] = lib_id
    return eps


@router.get("/libraries/{lib_id}/item/{rating_key}")
async def library_item(lib_id: int, rating_key: str, lang: str = "es",
                       user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.detail, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            d = await darrvod.detail(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr no respondió: {e}")
        except ValueError as e:
            raise HTTPException(404, str(e))
        # forma Plex para la ficha del reproductor: reparto en `cast` y el
        # guid tmdb:// para que las chips de valoración sepan de qué hablar
        if d.get("Roles") and not d.get("cast"):
            d["cast"] = [{"name": r.get("tag"), "role": r.get("role")}
                         for r in d["Roles"]]
        if not d.get("guids"):
            m = darrvod.meta_get(db, (d.get("_darr") or {}).get("uuid") or "")
            if m and m.get("tmdb_id"):
                d["guids"] = [f"tmdb://{m['tmdb_id']}"]
        return d
    base, tok = _lib_conn(lib)
    try:
        d = await plex.get_item(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    except ValueError as e:
        raise HTTPException(404, str(e))
    d["library_id"] = lib_id
    return d


@router.get("/tmdb/search")
async def tmdb_search(q: str = "", lang: str = "es",
                      user: User = Depends(require_user)):
    """Búsqueda TMDB para el «corregir match» de la ficha: pelis y series
    con su póster, para asignar el título bueno a ojo."""
    from .. import metadata as meta
    q = q.strip()
    if not q:
        return {"results": []}

    def go():
        out = []
        for kind, tk in (("movie", "title"), ("tv", "name")):
            try:
                res = meta._tmdb(f"/search/{kind}", {"query": q}, lang) or {}
            except Exception:
                res = {}
            for x in (res.get("results") or [])[:8]:
                out.append({"kind": kind, "tmdb_id": x["id"],
                            "title": x.get(tk) or "",
                            "original": x.get("original_title")
                                        or x.get("original_name") or "",
                            "year": ((x.get("release_date")
                                      or x.get("first_air_date") or "")[:4]),
                            "poster": meta._img(x.get("poster_path"), "w154")})
        return out
    return {"results": await run_in_threadpool(go)}


class MatchBody(BaseModel):
    tmdb_id: int | None = None
    kind: str = "movie"
    clear: bool = False
    lang: str = "es"


@router.post("/libraries/{lib_id}/item/{rating_key}/match")
async def fix_match(lib_id: int, rating_key: str, body: MatchBody,
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    """Asignación manual de metadatos TMDB a un fichero (lo que Plex llama
    «fix match»): lo elegido se clava en caché y manda sobre la búsqueda
    automática, en todos los idiomas. clear:true devuelve al auto."""
    from .. import metadata as meta
    from ..db import KV
    lib = db.get(Library, lib_id)
    if not lib or not fslib.is_fs(db, lib):
        raise HTTPException(404, "la corrección manual es solo para librerías de ficheros")
    kind, payload = fslib.dec(rating_key)
    if kind != "f":
        raise HTTPException(400, "la corrección es para ficheros sueltos")
    pk = f"tmdb:pin:fs:{lib_id}:{payload}"
    if body.clear:
        r = db.get(KV, pk)
        if r:
            db.delete(r)
            db.commit()
        return {"ok": True}
    if not body.tmdb_id:
        raise HTTPException(400, "falta tmdb_id")
    lang = meta._lang_chain(body.lang or "es")
    try:
        if body.kind == "tv":
            m = await run_in_threadpool(meta._tv_detail, body.tmdb_id, None, None, lang)
        else:
            m = await run_in_threadpool(meta._movie_detail, body.tmdb_id, lang)
    except Exception as e:
        raise HTTPException(502, f"TMDB no respondió: {e}")
    val = json.dumps({"match": m, "pinned": True})
    r = db.get(KV, pk)
    if r:
        r.value = val
    else:
        db.add(KV(key=pk, value=val))
    db.commit()
    return {"ok": True, "match": m}


@router.get("/libraries/{lib_id}/children/{rating_key}")
async def library_children(lib_id: int, rating_key: str, lang: str = "es",
                           user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    if fslib.is_fs(db, lib):
        return await run_in_threadpool(fslib.children, lib_id, rating_key, lang)
    if darrvod.is_darr(db, lib):
        try:
            return await darrvod.children(db, lib, rating_key, lang)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Dispatcharr no respondió: {e}")
    base, tok = _lib_conn(lib)
    try:
        kids = await plex.get_children(base, tok, client_id(), rating_key)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    for k in kids:
        k["library_id"] = lib_id
    return kids


@router.get("/search")
async def global_search(q: str, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """Búsqueda por título en todas las librerías añadidas. Ojo: el
    /library/search de Plex se ignora alegremente sectionID y types, así que
    cada librería nos devuelve TODO el servidor (pelis en la sección de
    series, episodios sueltos…). Filtramos por el kind de cada librería y
    deduplicamos por (fuente, ratingKey): si no, cada ítem sale tantas veces
    como librerías haya añadidas del mismo servidor."""
    out = []
    seen = set()
    cands: list[tuple[int, int, dict]] = []   # (rango, orden, ítem)
    for li, lib in enumerate(db.exec(select(Library)).all()):
        if fslib.is_fs(db, lib):
            rank = 2
            try:
                d = await run_in_threadpool(fslib.items, lib.id, 0, 25,
                                            "title:sort", q, "es")
                items = d["items"]
            except Exception:
                continue
        elif darrvod.is_darr(db, lib):
            rank = 1
            try:
                items = (await darrvod.items(db, lib, 0, 25, "", q, "es"))["items"]
            except Exception:
                continue
        else:
            rank = 0
            base, tok = _lib_conn(lib)
            try:
                items = await plex.search_items(base, tok, client_id(),
                                                lib.source_key, lib.kind, q)
            except httpx.HTTPError:
                continue
        for it in items:
            if it.get("kind") != lib.kind:
                continue
            key = (lib.source_id, it.get("ratingKey")
                   or f"{it.get('title')}|{it.get('year')}")
            if key in seen:
                continue
            seen.add(key)
            it["library_id"] = lib.id
            it["library_title"] = lib.title
            cands.append((rank, len(cands), it))
    # dedupe entre FUENTES: la misma peli en Plex y en la librería de
    # ficheros salía dos veces en el picker (y en el buscador web). Gana
    # Plex (ficha, póster y visionado completos), luego darr-VOD, luego
    # ficheros. Clave conservadora: tipo + título sin puntuación + año.
    best: dict[tuple, tuple[int, int, dict]] = {}
    for rank, idx, it in cands:
        k = (it.get("kind"),
             "".join(c for c in str(it.get("title") or "").lower() if c.isalnum()),
             str(it.get("year") or "").strip())
        if k not in best or rank < best[k][0]:
            best[k] = (rank, idx, it)
    out.extend(it for _, _, it in sorted(best.values(), key=lambda t: t[1]))
    # emisiones IPTV: la guía almacenada también sale en el buscador (con
    # kind="airing" para que el frontend la dibuje y abra como tal). Si
    # Dispatcharr está caído, la búsqueda de librerías sigue igual.
    try:
        out.extend(await epg.search(db, q, limit=25))
    except Exception:  # noqa: BLE001
        pass
    return {"query": q, "items": out}


# --- proxy de imágenes (el token nunca sale al navegador) ---

@router.get("/plex/image/{lib_id}")
async def image(lib_id: int, path: str,
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    # una URL absoluta es una imagen ya resuelta (TMDB para Dispatcharr,
    # en el futuro Jellyfin o YouTube): se sirve por aquí también, para que
    # el aparato no tenga más puerta a las imágenes que esta
    if path.startswith("http://") or path.startswith("https://"):
        try:
            r = await plex.fetch_image("", "", client_id(), path)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"el servidor de imágenes no respondió: {e}")
        if r.status_code != 200:
            raise HTTPException(404, "imagen no disponible")
        return Response(content=r.content,
                        media_type=r.headers.get("content-type", "image/jpeg"))
    if not path.startswith("/") or "://" in path:
        raise HTTPException(400, "path inválido")
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    base, tok = _lib_conn(lib)
    try:
        r = await plex.fetch_image(base, tok, client_id(), path)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Plex no respondió: {e}")
    if r.status_code != 200:
        raise HTTPException(404, "imagen no disponible")
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "image/jpeg"))
