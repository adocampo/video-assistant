"""Endpoints de fuentes de ficheros (local/NFS/CIFS) y Dispatcharr.

Fuente = Source(kind=local|nfs|cifs|dispatcharr) con config_json:
  local        {path}
  nfs          {server, export, options}
  cifs         {server, share, username, password, options}
  dispatcharr  {url, username, password, token?}
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlmodel import Session, col, select

from .. import dispatcharr, epg, fsutil
from ..epg import Airing
from ..auth import require_user
from ..config import DATA_DIR
from ..db import Library, Source, User, get_session

router = APIRouter(prefix="/api", tags=["sources"])

FS_KINDS = ("local", "nfs", "cifs")


def _cfg(s: Source) -> dict:
    return json.loads(s.config_json or "{}")


def _json(s: Source) -> dict:
    cfg = _cfg(s)
    if s.kind == "local":
        sub = cfg.get("path", "")
    elif s.kind == "nfs":
        sub = f"{cfg.get('server')}:{cfg.get('export')}"
    elif s.kind == "cifs":
        sub = f"\\\\{cfg.get('server')}\\{cfg.get('share')}"
    elif s.kind == "dispatcharr":
        sub = cfg.get("url", "")
    else:
        sub = ""
    return {"id": s.id, "kind": s.kind, "name": s.name, "sub": sub}


def _get_source(db: Session, source_id: int, kind: str | None = None) -> Source:
    s = db.get(Source, source_id)
    if not s or (kind and s.kind != kind):
        raise HTTPException(404, "fuente no encontrada")
    return s


def _fs_root(s: Source) -> Path:
    cfg = _cfg(s)
    if s.kind == "local":
        root = Path(cfg["path"])
        if not root.is_dir():
            raise HTTPException(404, "la ruta local no existe")
        return root
    mp = fsutil.mount_point(s.id)
    if not fsutil.is_mounted(mp):
        # intento de remontaje perezoso
        ok, err = mount_source(s)
        if not ok:
            raise HTTPException(502, f"montaje caído: {err}")
    return mp


def mount_source(s: Source) -> tuple[bool, str]:
    cfg = _cfg(s)
    mp = fsutil.mount_point(s.id)
    if s.kind == "nfs":
        return fsutil.mount_nfs(mp, cfg["server"], cfg["export"],
                                cfg.get("options", ""))
    if s.kind == "cifs":
        return fsutil.mount_cifs(mp, cfg["server"], cfg["share"],
                                 cfg.get("username", ""),
                                 cfg.get("password", ""),
                                 cfg.get("options", ""))
    return True, ""


# --- alta / baja ---

class LocalIn(BaseModel):
    name: str
    path: str
    preheat: dict | None = None


class NfsIn(BaseModel):
    name: str
    server: str
    export: str
    options: str = ""
    preheat: dict | None = None


class CifsIn(BaseModel):
    name: str
    server: str
    share: str
    username: str = ""
    password: str = ""
    options: str = ""
    preheat: dict | None = None


class DarrIn(BaseModel):
    name: str
    url: str
    username: str
    password: str


def _ph_in(raw: dict | None) -> dict | None:
    """Bloque preheat del alta de fuente, saneado (None = no tocar)."""
    from .. import preheat as ph
    return ph.sanitize_cfg(raw) if raw else None


def _add(db: Session, kind: str, name: str, cfg: dict) -> Source:
    s = Source(kind=kind, name=name, config_json=json.dumps(cfg))
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


@router.post("/sources/local")
def add_local(payload: LocalIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    p = Path(payload.path)
    if not p.is_dir():
        raise HTTPException(400, f"la ruta no existe: {payload.path}")
    cfg = {"path": str(p)}
    if (ph := _ph_in(payload.preheat)) is not None:
        cfg["preheat"] = ph
    return _json(_add(db, "local", payload.name, cfg))


@router.post("/sources/nfs")
def add_nfs(payload: NfsIn, user: User = Depends(require_user),
            db: Session = Depends(get_session)):
    cfg = payload.model_dump()
    cfg["preheat"] = _ph_in(cfg.get("preheat"))
    s = _add(db, "nfs", payload.name, cfg)
    ok, err = mount_source(s)
    if not ok:
        db.delete(s)
        db.commit()
        raise HTTPException(400, f"no se pudo montar el NFS: {err}")
    return _json(s)


@router.post("/sources/cifs")
def add_cifs(payload: CifsIn, user: User = Depends(require_user),
             db: Session = Depends(get_session)):
    cfg = payload.model_dump()
    cfg["preheat"] = _ph_in(cfg.get("preheat"))
    s = _add(db, "cifs", payload.name, cfg)
    ok, err = mount_source(s)
    if not ok:
        db.delete(s)
        db.commit()
        raise HTTPException(400, f"no se pudo montar el CIFS: {err}")
    return _json(s)


@router.post("/sources/dispatcharr")
async def add_darr(payload: DarrIn, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    base = payload.url.rstrip("/")
    try:
        tok = await dispatcharr.get_token(base, payload.username, payload.password)
    except httpx.HTTPError as e:
        raise HTTPException(400, f"no se pudo autenticar en Dispatcharr: {e}")
    return _json(_add(db, "dispatcharr", payload.name, {
        "url": base, "username": payload.username,
        "password": payload.password, "token": tok}))


def _status(s: Source) -> str:
    """Estado visible en la página de configuración de la fuente."""
    cfg = _cfg(s)
    if s.kind == "local":
        return "ok" if Path(cfg.get("path", "")).is_dir() else "missing"
    if s.kind in FS_KINDS:
        return "mounted" if fsutil.is_mounted(fsutil.mount_point(s.id)) else "down"
    return "ok"  # dispatcharr: el token se comprueba al editar


def _safe_cfg(s: Source) -> dict:
    return {k: v for k, v in _cfg(s).items() if k not in ("password", "token")}


@router.get("/sources/{source_id}")
def get_source(source_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind == "plex":
        raise HTTPException(404, "fuente no encontrada")
    return {**_json(s), "config": _safe_cfg(s), "status": _status(s)}


class SourceUpdate(BaseModel):
    name: str = ""
    path: str | None = None
    server: str | None = None
    export: str | None = None
    share: str | None = None
    username: str | None = None
    password: str | None = None  # vacío = mantener la actual
    options: str | None = None
    url: str | None = None
    preheat: dict | None = None  # bloque de precalentado (None = no tocar)


@router.put("/sources/{source_id}")
async def upd_source(source_id: int, payload: SourceUpdate,
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    from fastapi.concurrency import run_in_threadpool

    s = _get_source(db, source_id)
    if s.kind == "plex":
        raise HTTPException(404, "fuente no encontrada")
    new = _cfg(s)
    if payload.name.strip():
        s.name = payload.name.strip()
    if payload.preheat is not None:
        new["preheat"] = _ph_in(payload.preheat)

    if s.kind == "local":
        if payload.path is not None:
            new["path"] = payload.path.strip()
        if not Path(new.get("path", "")).is_dir():
            raise HTTPException(400, f"la ruta no existe: {new.get('path')}")
    elif s.kind == "nfs":
        for k in ("server", "export", "options"):
            if getattr(payload, k) is not None:
                new[k] = getattr(payload, k).strip()
    elif s.kind == "cifs":
        for k in ("server", "share", "username", "options"):
            if getattr(payload, k) is not None:
                new[k] = getattr(payload, k).strip()
        if payload.password:  # vacío = mantener la contraseña guardada
            new["password"] = payload.password
    elif s.kind == "dispatcharr":
        if payload.url is not None:
            new["url"] = payload.url.strip().rstrip("/")
        if payload.username is not None:
            new["username"] = payload.username.strip()
        if payload.password:
            new["password"] = payload.password
        try:
            new["token"] = await dispatcharr.get_token(
                new.get("url", ""), new.get("username", ""),
                new.get("password", ""))
        except httpx.HTTPError as e:
            raise HTTPException(400, f"no se pudo autenticar en Dispatcharr: {e}")

    s.config_json = json.dumps(new)
    db.commit()
    db.refresh(s)

    # NFS/CIFS: remontar con la config nueva (si falla, la fuente queda
    # guardada y se reintentará al navegar; avisamos con el warning)
    warning = ""
    if s.kind in FS_KINDS:
        await run_in_threadpool(fsutil.umount, fsutil.mount_point(s.id))
        ok, err = await run_in_threadpool(mount_source, s)
        if not ok:
            warning = err
    return {**_json(s), "config": _safe_cfg(s), "status": _status(s),
            "warning": warning}


@router.get("/sources")
def list_sources(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    kinds = (*FS_KINDS, "dispatcharr")
    rows = db.exec(select(Source).where(Source.kind.in_(kinds))).all()  # type: ignore
    return [_json(s) for s in rows]


@router.delete("/sources/{source_id}")
def del_source(source_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind in FS_KINDS:
        fsutil.umount(fsutil.mount_point(s.id))
    # las librerías hijas mueren con la fuente: si no quedan huérfanas, sus
    # /items fallan y vaciaban la rejilla entera del catálogo
    for lib in db.exec(select(Library).where(Library.source_id == source_id)).all():
        db.delete(lib)
    db.delete(s)
    db.commit()
    return {"ok": True}


# --- navegador de ficheros para el alta de fuentes ---

@router.get("/fsdirs")
def fs_dirs(path: str = "", user: User = Depends(require_user)):
    """Lista de subdirectorios de una ruta del servidor: lo que usa el
    navegador de carpetas del diálogo «Add source». Solo directorios, se
    saltan ocultos; sin raíz fija (quien añade fuentes ya puede leer
    cualquier ruta por el propio formulario)."""
    import os
    p = os.path.realpath(path.strip() or "/")
    if not os.path.isdir(p):
        raise HTTPException(404, "no existe o no es un directorio")
    try:
        entries = sorted(os.scandir(p), key=lambda e: e.name.lower())
    except PermissionError:
        raise HTTPException(403, "sin permiso para leer el directorio")
    dirs = []
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir(follow_symlinks=True):
                dirs.append({"name": e.name, "path": os.path.join(p, e.name)})
        except OSError:
            pass   # enlaces rotos, montones que pinchan…
    parent = os.path.dirname(p) or None
    if p == "/":
        parent = None
    return {"path": p, "parent": parent, "dirs": dirs}


# --- navegación de ficheros ---

@router.get("/sources/{source_id}/content-scan")
def source_content_scan(source_id: int, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    """¿Qué guarda esta fuente de ficheros? Series, pelis o una mezcla,
    con ejemplos: basta para saber a qué librería conviene añadirla."""
    from .. import contentscan
    s = _get_source(db, source_id)
    if s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(400, "el análisis solo aplica a fuentes de ficheros")
    root = _fs_root(s)
    return contentscan.scan(root)


# --- librerías sobre fuentes de ficheros ---

class FsLibIn(BaseModel):
    title: str
    path: str = ""          # ruta relativa dentro de la fuente
    kind: str = "movie"     # movie | show


def _fslib_json(l: Library, db: Session) -> dict:
    src = db.get(Source, l.source_id) if l.source_id else None
    return {"id": l.id, "title": l.title, "kind": l.kind,
            "path": l.source_key, "source_id": l.source_id,
            "source_kind": (src.kind if src else "other")}


@router.get("/fs/{source_id}/libraries")
def fs_libraries(source_id: int, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "solo fuentes de ficheros")
    libs = db.exec(select(Library).where(Library.source_id == source_id)
                   .order_by(col(Library.id))).all()
    return [_fslib_json(l, db) for l in libs]


@router.post("/fs/{source_id}/libraries")
def add_fs_library(source_id: int, payload: FsLibIn,
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "solo fuentes de ficheros")
    if payload.kind not in ("movie", "show"):
        raise HTTPException(400, "tipo de librería no válido")
    rel = payload.path.strip().strip("/")
    target = fsutil.safe_join(_fs_root(s), rel)
    if not target.is_dir():
        raise HTTPException(404, "la carpeta no existe en la fuente")
    dup = db.exec(select(Library).where(Library.source_id == source_id,
                                        col(Library.source_key) == rel)).first()
    if dup:
        raise HTTPException(409, "ya hay una librería en esa carpeta")
    lib = Library(source_id=source_id, source_key=rel, kind=payload.kind,
                  title=payload.title.strip() or target.name,
                  # el nombre de la fuente en config_json: «Bibliotecas» lo
                  # muestra como subtítulo sin consulta extra
                  config_json=json.dumps({"server": s.name}))
    db.add(lib)
    db.commit()
    db.refresh(lib)
    from .. import fslib
    fslib.invalidate(lib.id)
    return _fslib_json(lib, db)


@router.get("/fs/{source_id}/ls")
def fs_ls(source_id: int, path: str = "",
          user: User = Depends(require_user),
          db: Session = Depends(get_session)):
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "no es una fuente de ficheros")
    root = _fs_root(s)
    try:
        entries = fsutil.ls(root, path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # marcamos los ficheros con los subtítulos ya extraídos (precalentado)
    from ..db import PreheatItem
    done = {r.item_key for r in db.exec(select(PreheatItem).where(
        PreheatItem.scope == f"src:{source_id}",
        PreheatItem.state == "done")).all()}
    base = path.strip("/")
    for e in entries:
        if not e["dir"]:
            rel = f"{base}/{e['name']}" if base else e["name"]
            e["subs"] = rel in done
    parent = "/".join(path.strip("/").split("/")[:-1])
    return {"path": path.strip("/"), "parent": parent, "entries": entries}


@router.get("/fs/{source_id}/tracks")
def fs_tracks(source_id: int, path: str,
              user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Pistas de audio y subtítulo de un fichero. Los subs llevan id
    sintético y si están extraídos en caché; el audio lleva el índice
    relativo (`aindex`) con el que /files/ lo selecciona."""
    s = _get_source(db, source_id)
    if s.kind not in FS_KINDS:
        raise HTTPException(400, "no es una fuente de ficheros")
    try:
        p = fsutil.safe_join(_fs_root(s), path)
    except ValueError:
        raise HTTPException(400, "ruta inválida")
    if not p.is_file():
        raise HTTPException(404, "fichero no encontrado")
    from ..preheat import _probe_auds, _probe_subs
    from ..transcode import core as tcore
    try:
        info = _probe_subs(str(p))
    except Exception:
        return {"audio": [], "subs": []}
    subs = []
    for t in info["subs"]:
        d = dict(t)
        d["cached"] = bool(tcore.sub_cached(t))
        subs.append(d)
    try:
        auds = _probe_auds(str(p))
    except Exception:
        auds = []
    return {"audio": auds, "subs": subs}


@router.get("/meta/lookup")
def meta_lookup(src: int, path: str, lang: str = "en",
                user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Ficha de un fichero suelto (TMDB por nombre), en el idioma de la
    interfaz con inglés de fallback. Cacheado; sin API key devuelve match:null
    y la UI se apaña con el nombre del fichero."""
    _get_source(db, src)
    from .. import metadata
    return metadata.lookup(db, path, key=f"src{src}:{path}", lang=lang)


# --- Dispatcharr ---

_LOGO_DIR = DATA_DIR / "logocache"


def _sniff_img(b: bytes) -> str:
    """Tipo de imagen por firma mágica: la caché en disco no guarda cabeceras."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    if b[:1] == b"<":
        return "image/svg+xml"
    return "application/octet-stream"


async def _darr(s: Source) -> tuple[str, str]:
    cfg = _cfg(s)
    return cfg["url"], cfg["token"]


async def _darr_refresh(db: Session, s: Source) -> str:
    """El JWT de Dispatcharr caduca: pedir token nuevo con las credenciales
    guardadas y persistirlo."""
    cfg = _cfg(s)
    tok = await dispatcharr.get_token(cfg["url"], cfg["username"],
                                      cfg["password"])
    cfg["token"] = tok
    s.config_json = json.dumps(cfg)
    db.commit()
    return tok


@router.get("/tv/channels")
async def tv_channels(q: str = "", user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Canales IPTV por nombre, para la voz («pon la 1», «antena 3»).

    Caché de un minuto por fuente: list_channels pagina contra Dispatcharr
    y la voz repite consultas en segundos. Matching tolerante: «la 1» casa
    con «La 1», «tele5» con «Telecinco» no — pero «telecinco» sí; el LLM
    reintentará con el nombre de la lista que devolvemos vacía."""
    import unicodedata

    def norm(t: str) -> str:
        t = unicodedata.normalize("NFKD", str(t).lower())
        # las tildes descompuestas no son alnum: sin quitarlas antes,
        # «Películas» salía partida en «peli culas» y nada casaba
        t = "".join(c for c in t if not unicodedata.combining(c))
        return " ".join("".join(c if c.isalnum() else " "
                                for c in t).split())

    hits = []
    groups: list[str] = []
    for s in db.exec(select(Source).where(Source.kind == "dispatcharr",
                                          Source.enabled == True)).all():  # noqa: E712
        try:
            chans = _ch_cache.get(s.id, (0, []))[1]
            if time.time() - _ch_cache.get(s.id, (0, []))[0] > 60:
                cfg = json.loads(s.config_json or "{}")
                try:
                    chans = await dispatcharr.list_channels(cfg["url"], cfg["token"])
                except httpx.HTTPStatusError as e:
                    if e.response.status_code != 401:
                        raise
                    # JWT caducado: refrescar con credenciales y persistirlo,
                    # como hace _resolve_darr al reproducir
                    tok, cfg = await dispatcharr.refresh_token(cfg)
                    s.config_json = json.dumps(cfg)
                    db.commit()
                    chans = await dispatcharr.list_channels(cfg["url"], tok)
                _ch_cache[s.id] = (time.time(), chans)
        except (httpx.HTTPError, KeyError):
            continue
        for ch in chans:
            if not ch.get("uuid"):
                continue
            grp = str(ch.get("group") or "")
            if grp and grp not in groups:
                groups.append(grp)
            name = norm(ch["name"])
            ngrp = norm(grp)
            score = 0
            if q:
                nq = norm(q)
                if nq == name:
                    score = 3
                elif nq in name or name in nq:
                    score = 2
                elif set(nq.split()) and set(nq.split()) <= set(name.split()):
                    score = 1
                elif nq == ngrp:
                    # «los de noticias»: la categoría vale tanto como un canal
                    score = 2
                elif nq in ngrp or ngrp in nq:
                    score = 1
            else:
                score = 1
            if score:
                hits.append({"score": score, "kind": "channel",
                             "title": ch["name"], "number": ch.get("number"),
                             "group": ch.get("group"), "src_id": s.id,
                             "logo_id": ch.get("logo_id"),
                             "channel_id": ch["id"]})
    hits.sort(key=lambda h: (-h["score"], str(h["title"])))
    for h in hits:
        h.pop("score", None)
    return {"query": q, "items": hits, "groups": sorted(groups)}


_ch_cache: dict[int, tuple[float, list]] = {}


@router.get("/darr/{source_id}/channels")
async def darr_channels(source_id: int, user: User = Depends(require_user),
                        db: Session = Depends(get_session)):
    s = _get_source(db, source_id, "dispatcharr")
    base, tok = await _darr(s)
    try:
        return await dispatcharr.list_channels(base, tok)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            try:
                return await dispatcharr.list_channels(base,
                                                       await _darr_refresh(db, s))
            except httpx.HTTPError:
                raise HTTPException(401, "sesión de Dispatcharr caducada "
                                         "(revisa usuario/contraseña)")
        raise HTTPException(502, f"Dispatcharr respondió {e.response.status_code}")
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Dispatcharr no responde: {e}")


@router.get("/darr/{source_id}/logo/{logo_id}")
async def darr_logo(source_id: int, logo_id: int,
                    user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    s = _get_source(db, source_id, "dispatcharr")
    # cache permanente en VASS: los picons de GitHub son lentos y Dispatcharr
    # solo cachea bajo demanda; un 404 transitorio quedaría grabado a fuego
    # en el navegador (lo marca como roto y no vuelve a intentarlo)
    f = _LOGO_DIR / f"{source_id}_{logo_id}.img"
    if f.is_file() and (b := f.read_bytes()):
        return Response(content=b, media_type=_sniff_img(b),
                        headers={"Cache-Control": "public, max-age=86400"})
    base, tok = await _darr(s)
    try:
        r = await dispatcharr.get_logo(base, tok, logo_id)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise HTTPException(404, "logo no disponible")
        try:
            r = await dispatcharr.get_logo(base, await _darr_refresh(db, s),
                                           logo_id)
        except httpx.HTTPError:
            raise HTTPException(404, "logo no disponible")
    except httpx.HTTPError:
        raise HTTPException(404, "logo no disponible")
    if r.content:
        _LOGO_DIR.mkdir(parents=True, exist_ok=True)
        f.write_bytes(r.content)
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "image/png"),
                    headers={"Cache-Control": "public, max-age=86400"})


# --- EPG (guía de programación) ---
# El grid de Dispatcharr es una sola petición (~300 KB) que cubre desde ahora
# hasta +24 h para todos los canales; se cachea un minuto en memoria para no
# martillear a Dispatcharr cada vez que alguien abre la lista de TV.
# Ojo al emparejamiento: el `tvg_id` del grid es el uuid del canal (o su
# tvg_id de texto en canales antiguos); los que no casan es que Dispatcharr
# no les tiene guía asignada. El almacenamiento y el refresco viven en
# vass/epg.py (tabla `airings`); estos endpoints ya solo leen la BD, así que
# son instantáneos y responden aunque Dispatcharr esté caído (con datos de
# hasta 30 min).

def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/darr/{source_id}/epg")
async def darr_epg_now(source_id: int, user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    """Programa en emisión y siguiente de cada canal, de una sola pasada."""
    s = _get_source(db, source_id, "dispatcharr")
    now = time.time()
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.end > now,
        Airing.start < now + 86400).order_by(Airing.start)).all()
    out: dict[str, dict] = {}
    for a in rows:
        slot = out.setdefault(str(a.channel_id), {"now": None, "next": None})
        if a.start <= now:
            # puede haber solapados (la EPG reajusta horas): gana el último
            slot["now"] = epg.slim(a)
        elif slot["now"] is not None and slot["next"] is None:
            slot["next"] = epg.slim(a)
    return {"generated": now, "channels": out}


@router.get("/darr/{source_id}/epg/search")
async def darr_epg_search(source_id: int, q: str,
                          days: int = Query(0, le=365),
                          user: User = Depends(require_user),
                          db: Session = Depends(get_session)):
    """«¿Cuándo dan X?» — busca en lo almacenado (futuro + últimos 7 días).

    `days=0` (el default) = todo lo que guarda el refresco (ajuste epgDays)."""
    s = _get_source(db, source_id, "dispatcharr")
    return {"results": await epg.search(db, q, source_id=s.id, days=days)}

@router.get("/darr/{source_id}/epg/program")
async def darr_epg_program(source_id: int, channel_id: int, start: float,
                           lang: str = "es",
                           user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """Ficha de una emisión (ruta /airing/…): programa + canal + match TMDB
    (+ ficha del episodio si la EPG lo identifica)."""
    s = _get_source(db, source_id, "dispatcharr")
    d = await epg.program_detail(db, s, channel_id, start, lang)
    if not d:
        raise HTTPException(404, "emisión no encontrada en la guía")
    return d

@router.get("/darr/{source_id}/epg/{channel_id}")
async def darr_epg_schedule(source_id: int, channel_id: int,
                            user: User = Depends(require_user),
                            db: Session = Depends(get_session)):
    """Programación del canal: lo que se está emitiendo (aunque llevara
    horas) + lo que viene por delante."""
    s = _get_source(db, source_id, "dispatcharr")
    now = time.time()
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.channel_id == channel_id,
        Airing.end > now - 3600).order_by(Airing.start)).all()
    if not rows:
        raise HTTPException(404, "sin guía para ese canal")
    ch_name = ""
    try:
        chans = await dispatcharr.list_channels(*await _darr(s))
        ch = next((c for c in chans if c["id"] == channel_id), None)
        ch_name = ch["name"] if ch else ""
    except Exception:
        pass
    return {"channel": {"id": channel_id, "name": ch_name},
            "programs": [epg.slim(a) for a in rows]}


@router.get("/darr/{source_id}/guide")
async def darr_guide(source_id: int, from_: int = Query(0, alias="from"),
                     hours: int = Query(6, le=48),
                     user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Parrilla: todos los canales con emisiones en la ventana pedida.

    `from` es epoch (0 = ahora). Devuelve por canal sus emisiones que
    tocan la ventana, recortadas mentalmente por el frontend."""
    s = _get_source(db, source_id, "dispatcharr")
    t0 = from_ or int(time.time())
    t1 = t0 + hours * 3600
    rows = db.exec(select(Airing).where(
        Airing.source_id == s.id, Airing.end > t0,
        Airing.start < t1).order_by(Airing.channel_id, Airing.start)).all()
    by_ch: dict[int, list] = {}
    for a in rows:
        by_ch.setdefault(a.channel_id, []).append(epg.slim(a))
    # nombres/logos: la pedimos directa (la parrilla es acción explícita,
    # no un poll each 60 s como la lista de canales). El JWT puede haber
    # caducado desde el último refresco del job: reintentar con token nuevo.
    base, tok = await _darr(s)
    try:
        chans = await dispatcharr.list_channels(base, tok)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
        chans = await dispatcharr.list_channels(base, await _darr_refresh(db, s))
    out = []
    for c in chans:
        progs = by_ch.pop(c["id"], None)
        if progs:
            out.append({"id": c["id"], "number": c.get("number"),
                        "name": c["name"], "logo_id": c.get("logo_id"),
                        "programs": progs})
    return {"from": t0, "to": t1, "channels": out,
            "updated": epg.last_refresh(db, s.id)}


@router.post("/darr/{source_id}/epg/refresh")
async def darr_epg_refresh(source_id: int, user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """Refresco manual de la EPG (el botón de «ahora mismo» en la parrilla).
    Comparte lock con el job periódico: si coincide, espera y no duplica."""
    s = _get_source(db, source_id, "dispatcharr")
    n = await epg.refresh_source(db, s)
    return {"stored": n, "updated": epg.last_refresh(db, s.id)}




# --- raíz unificada del explorador ---

@router.get("/browse")
def browse_root(user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Todo lo navegable: librerías Plex + fuentes de ficheros + Dispatcharr
    + los proveedores de plugins que se dejan navegar (fuente más, sin trato
    especial: Browse los pinta en su propia rejilla)."""
    from ..plugins import registry
    out = []
    for l in db.exec(select(Library)).all():
        server = json.loads(l.config_json or "{}").get("server", "")
        out.append({"kind": "library", "id": l.id, "title": l.title,
                    "sub": server, "icon": "plex", "lib_kind": l.kind})
    for s in db.exec(select(Source).where(
            Source.kind.in_((*FS_KINDS, "dispatcharr")))).all():  # type: ignore
        j = _json(s)
        out.append({"kind": j["kind"], "id": j["id"], "title": j["name"],
                    "sub": j["sub"],
                    "icon": {"local": "harddisk", "nfs": "nas",
                             "cifs": "samba", "dispatcharr": "tv"}[j["kind"]]})
    for b in registry.browsable():
        out.append({"kind": "plugin", "id": b["id"], "title": b["title"],
                    "sub": b["plugin"], "icon": "puzzle", "media": b["media"],
                    "plugin_id": b["plugin_id"], "detail": b["detail"]})
    return out
