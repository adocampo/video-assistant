"""Endpoints de visionado: badges del catálogo, reanudación y marcado manual."""
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import fslib, plex
from .. import watch as watch_mod
from ..auth import require_user
from ..db import KV, Library, User, WatchState, get_session

api = APIRouter(prefix="/api", tags=["watch"])


@api.get("/watch")
def list_watch(user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """Todo el historial de visionado del usuario (los badges salen de aquí)."""
    rows = db.exec(select(WatchState)
                   .where(WatchState.user_id == user.id)).all()
    return [{"item_key": w.item_key, "kind": w.kind, "title": w.title,
             "position": w.position_s, "duration": w.duration_s,
             "completed": w.completed,
             "updated": w.updated_at.isoformat()} for w in rows]


class WatchIn(BaseModel):
    item_key: str
    kind: str = ""
    title: str = ""
    position: int = 0
    duration: int = 0
    completed: bool = False


@api.post("/watch")
def post_watch(payload: WatchIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    """Corazón de progreso (SPA Web) o finalización explícita (ended)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=payload.completed or None)
    return {"ok": True}


@api.post("/watch/seen")
def mark_seen(payload: WatchIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Marcar como vista a mano (lo que se vio fuera de VA)."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    watch_mod.touch(db, user.id, payload.item_key, payload.position,
                    payload.duration, payload.title, payload.kind,
                    completed=True)
    return {"ok": True}


@api.delete("/watch")
def clear_watch(item_key: str, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Marcar como no vista: queda un "no vista" expreso (gana sobre el
    viewCount de Plex, y borra el punto de reanudación)."""
    watch_mod.mark_unwatched(db, user.id, item_key)
    return {"ok": True}


class PrefIn(BaseModel):
    item_key: str
    audio: str = ""     # etiqueta de idioma de la pista de audio elegida
    sub: str = ""       # id de la pista de subtítulos ('' = sin subs)


@api.get("/watch/prefs")
def get_prefs(user: User = Depends(require_user), db: Session = Depends(get_session)):
    """Pistas elegidas por ítem (audio/subs): la ficha las precarga al abrir."""
    pref = f"playpref:{user.id}:"
    out = {}
    for r in db.exec(select(KV).where(KV.key.startswith(pref))).all():
        try:
            out[r.key[len(pref):]] = json.loads(r.value)
        except ValueError:
            pass
    return out


@api.put("/watch/prefs")
def put_prefs(payload: PrefIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    """Guardar las pistas con las que se reproduce el ítem, para la próxima."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    key = f"playpref:{user.id}:{payload.item_key}"
    v = json.dumps({"audio": payload.audio or "", "sub": payload.sub or ""})
    r = db.get(KV, key)
    if r:
        r.value = v
    else:
        db.add(KV(key=key, value=v))
    db.commit()
    return {"ok": True}


class BulkIn(BaseModel):
    lib_id: int
    keys: list[str]        # ratingKeys de pelis, series o temporadas
    watched: bool


@api.post("/watch/bulk")
async def bulk_watch(payload: BulkIn, user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """Marcar visto/no visto en lote: una peli, una temporada, una serie o la
    selección de la rejilla. Las series se expanden a todos sus episodios
    (allLeaves), que es como Plex lo entiende."""
    lib = db.get(Library, payload.lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    entries: list[dict] = []
    markers: list[tuple[str, str]] = []   # (item_key, kind) de serie/temporada
    if fslib.is_fs(db, lib):
        for k in payload.keys:
            for e in await run_in_threadpool(fslib.leaves, lib.id, k, "es"):
                fs = e.get("_fs") or {}
                if not fs:
                    continue
                # en ficheros el visionado vive bajo file:{src}:{path}, que es
                # la clave que usan ficha y reproductor (no el ratingKey cifrado)
                entries.append({"item_key": f"file:{fs['src']}:{fs['path']}",
                                "title": e.get("title") or "",
                                "duration": int((e.get("duration") or 0) / 1000),
                                "kind": "episode" if e.get("kind") == "episode" else "movie"})
            if not k.startswith("f"):     # serie o temporada (no peli): marcador
                markers.append((f"plex:{lib.id}:{k}", "show"))
                if k.startswith("d"):     # serie: también sus temporadas
                    for s in await run_in_threadpool(fslib.children, lib.id, k, "es"):
                        markers.append((f"plex:{lib.id}:{s['ratingKey']}", "season"))
    else:
        cfg = json.loads(lib.config_json or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if not base or not tok:
            raise HTTPException(500, "librería sin conexión guardada")
        from .plex import client_id
        try:
            for k in payload.keys:
                head = await plex.get_item(base, tok, client_id(), k)
                # una peli es su propia hoja; una serie se expande con allLeaves
                # (que NO funciona sobre temporadas: devuelve vacío); una
                # temporada se expande con children, que da sus episodios a pelo
                if head.get("kind") == "movie":
                    eps = [head]
                elif head.get("kind") == "season":
                    eps = await plex.get_children(base, tok, client_id(), k)
                else:
                    eps = await plex.get_all_leaves(base, tok, client_id(), k)
                if head.get("kind") in ("show", "season"):
                    markers.append((f"plex:{lib.id}:{k}", head["kind"]))
                if head.get("kind") == "show":
                    # y las temporadas por debajo: si marcamos la serie entera,
                    # los ojos de cada temporada tienen que enterarse (una fila
                    # a cero de una temporada ganaría si no la pisamos también)
                    for s in await plex.get_children(base, tok, client_id(), k):
                        markers.append((f"plex:{lib.id}:{s['ratingKey']}", "season"))
                for e in eps:
                    entries.append({"item_key": f"plex:{lib.id}:{e['ratingKey']}",
                                    "title": e.get("title") or "",
                                    "duration": int((e.get("duration") or 0) / 1000),
                                    "kind": e.get("kind") or "movie"})
        except Exception as e:      # noqa: BLE001
            raise HTTPException(502, f"Plex no respondió: {e}")
    n = watch_mod.bulk_apply(db, user.id, entries, payload.watched)
    # Fila marcadora también para la clave pedida (serie o temporada): la rejilla
    # y los ojitos de temporada leen el estado de VA, que es reactivo; el parte
    # de Plex (viewedLeafCount) no se entera hasta recargar la lista.
    for mk, kind in markers:
        if payload.watched:
            watch_mod.touch(db, user.id, mk, 0, 0, "", kind, completed=True, sync=False)
        else:
            watch_mod.mark_unwatched(db, user.id, mk, kind, "")
    return {"ok": True, "n": n}
