"""Endpoints de visionado: badges del catálogo, reanudación y marcado manual."""
import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import darrvod, fslib, plex
from .. import watch as watch_mod
from ..auth import require_user
from ..db import KV, Library, Source, User, WatchState, get_session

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


@api.get("/watch/resume")
async def resume_row(lang: str = "es", user: User = Depends(require_user),
                     db: Session = Depends(get_session)):
    """La fila «Seguir viendo» de Discover: todo lo quedado a medias, lo último
    primero. Dos fuentes: lo que VASS apunta por su cuenta (reproductor Web y
    aparatos tontos) y lo que Plex tiene empezado de ver FUERA de VASS —si no,
    ver algo en la tele con la app de Plex no aparecería aquí jamás—. Vale
    para CUALQUIER origen: plex y file resuelven carátula y línea secundaria
    (el VOD de Dispatcharr es una librería «plex» virtual: resuelve por su
    catálogo); los prefijos que aún no existen (YouTube, lo que venga) salen
    con el título guardado y sin carátula — la fila no espera a nadie."""
    rows = db.exec(select(WatchState)
                   .where(WatchState.user_id == user.id,
                          WatchState.completed == False,  # noqa: E712
                          WatchState.position_s >= 30)
                   .order_by(WatchState.updated_at.desc())).all()
    # lo ya casi terminado no va aquí (completed se escribe con retardo):
    # a menos de 2 min del final, cuenta como visto
    rows = [w for w in rows
            if not (w.duration_s and w.position_s >= w.duration_s - 120)]
    entries = list(await asyncio.gather(*(_resume_entry(db, w, lang) for w in rows)))
    entries = await _merge_inprogress(db, user.id, entries, lang)
    # los «quitados de la fila» a mano (POST /watch/hide) no vuelven hasta que
    # haya progreso MÁS nuevo que el momento de quitarlos
    hidden = _hidden_map(db, user.id)
    entries = [e for e in entries
               if _iso_ts(e["updated"]) > hidden.get(e["item_key"], -1)]
    entries.sort(key=lambda e: _iso_ts(e["updated"]), reverse=True)
    return {"items": entries}


def _iso_ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _hidden_map(db: Session, user_id: int) -> dict[str, int]:
    """item_key → época de cuando se quitó de la fila (POST /watch/hide)."""
    r = db.get(KV, f"cwhide:{user_id}")
    try:
        return json.loads(r.value) if r else {}
    except ValueError:
        return {}


def _server_of(db: Session, lib_id: int) -> str:
    """base del servidor de una librería ('' si ya no existe / sin conexión)."""
    lib = db.get(Library, lib_id)
    return (json.loads((lib.config_json if lib else None) or "{}")
            .get("base") or "")


async def _merge_inprogress(db: Session, user_id: int,
                            entries: list[dict], lang: str) -> list[dict]:
    """Suma lo «en progreso» que VASS no apunta por su cuenta (lo visto en la app
    de la tele, el móvil…) usando el `/library/onDeck` de Plex: la MISMA lista
    que la app de Plex enseña en su «Seguir viendo» —pelis a medias y, por
    serie en curso, el episodio a reanudar o el siguiente sin ver (The Ark:
    visto E12 → sale E13 aunque no lo hayas tocado)—. Antes se preguntaba por
    `filter=inprogress=1` sección a sección, pero ese filtro en TV devuelve
    casi la librería entera (cualquier serie con episodios sin ver cuenta como
    «en progreso») y la fila se llenaba de documentales y anime nunca
    empezados. Una sola llamada por servidor cubre todas sus secciones; las
    secciones que VASS no tiene añadidas se descartan. Series locales
    (local/NFS/CIFS): misma semántica con nuestros watch_states (claves
    file:). En todos, la carátula es la del SHOW, no la del episodio (capturas
    chungas). Si VASS tiene fila de esa misma copia, manda la señal más
    reciente: un progreso nuevo de la tele sustituye al nuestro; un «visto»
    nuestro reciente aplasta un viewOffset viejo."""
    from .plex import client_id
    all_rows = db.exec(select(WatchState)
                       .where(WatchState.user_id == user_id)).all()
    # (servidor, ratingKey) → (cuándo lo apuntamos, item_key de nuestra fila)
    vass_ts: dict[tuple[str, str], tuple[float, str]] = {}
    for w in all_rows:
        p = w.item_key.split(":", 2)
        if len(p) == 3 and p[0] == "plex" and p[1].isdigit():
            base = _server_of(db, int(p[1]))
            if base:
                vass_ts[(base, p[2])] = (w.updated_at.timestamp(), w.item_key)
    # un onDeck por servidor (abarca todas sus secciones); sección → librería
    # para atribuir cada ítem y tirar las secciones que VASS no tiene añadidas
    servers: dict[str, tuple[str, dict[str, Library]]] = {}
    for lib in db.exec(select(Library)).all():
        try:
            if fslib.is_fs(db, lib):
                continue
        except Exception:          # noqa: BLE001 — fuente borrada: a otra librería
            continue
        cfg = json.loads(lib.config_json or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if not (base and tok):
            continue
        servers.setdefault(base, (tok, {}))[1][str(lib.source_key or "")] = lib
    extra: list[dict] = []
    drop: set[str] = set()         # item_keys de filas VASS sustituidas (quedarían dobles)
    done: set[tuple[str, str]] = set()   # (base, rk) ya colocados (mismas copias en 2 librerías)
    for base, (tok, by_key) in servers.items():
        try:
            deck = await plex.on_deck(base, tok, client_id())
        except Exception:          # noqa: BLE001 — servidor caído: la fila sale con lo de VASS
            continue
        for m in deck:
            lib = by_key.get(str(m.get("librarySectionID") or ""))
            rk = str(m.get("ratingKey") or "")
            ts = int(m.get("lastViewedAt") or 0)
            if not lib or not rk or (base, rk) in done:
                continue           # sección no añadida / sin ratingKey / repetida
            done.add((base, rk))
            if (base, rk) in vass_ts and vass_ts[(base, rk)][0] >= ts:
                continue           # VASS lo apunta igual de reciente o más: manda VASS
            if (base, rk) in vass_ts:
                drop.add(vass_ts[(base, rk)][1])
            ep = m.get("kind") == "episode"
            extra.append({
                "item_key": f"plex:{lib.id}:{rk}", "source": "plex", "provider": "plex",
                "kind": "episode" if ep else "movie",
                "title": m.get("title") or "",
                # en episodios, carátula del SHOW (el thumb de Plex es un fotograma)
                "thumb": (m.get("grandparentThumb") if ep else "") or m.get("thumb") or "",
                "lib_id": lib.id, "rating_key": rk, "src_id": None, "path": "",
                "show": m.get("grandparentTitle") or "",
                "season": m.get("parentIndex"), "ep": m.get("index"),
                "year": str(m.get("year") or "")[:4],
                "position": int(m.get("viewOffset") or 0) // 1000,
                "duration": int(m.get("duration") or 0) // 1000,
                "updated": _epoch_iso(ts),
            })
    try:
        extra += _fs_inprogress(db, all_rows, lang, drop)
    except Exception:              # noqa: BLE001 — NAS sin montar: lo local, esta vez, nada
        pass
    keep = [e for e in entries if e["item_key"] not in drop]
    return keep + extra


def _fs_inprogress(db: Session, all_rows: list[WatchState], lang: str,
                   drop: set[str]) -> list[dict]:
    """El «siguiente capítulo» de Plex, pero con librerías de series locales
    (local/NFS/CIFS): allí el progreso vive en nuestros watch_states (claves
    file:). Carátula del show desde la caché TMDB (sin red)."""
    extra = []
    for lib in db.exec(select(Library)).all():
        try:
            if lib.kind != "show" or not fslib.is_fs(db, lib):
                continue
            src = fslib._source(db, lib)
            groups = fslib._shows(fslib._entries(lib.id, fslib._root(src, lib.source_key)))
        except Exception:          # noqa: BLE001 — fuente caída/borrada: siguiente librería
            continue
        by_rel = {}
        for w in all_rows:
            p = w.item_key.split(":", 2)
            if len(p) == 3 and p[0] == "file" and p[1] == str(src.id):
                by_rel[p[2]] = w
        for show, eps in groups.items():
            eps = sorted(eps, key=lambda e: (e["season"], e["ep"]))
            mine = [(e, by_rel.get(e["rel"])) for e in eps]
            if not any(w for _, w in mine):
                continue           # serie nunca tocada por aquí
            poster = _file_thumb(db, src.id, fslib._show_probe(show, eps), lang)
            show_title = fslib._show_title(show, eps)
            cur = next((w for _, w in mine if w and not w.completed
                        and w.position_s >= 30
                        and not (w.duration_s and w.position_s >= w.duration_s - 120)), None)
            if cur:
                e = next(e for e, w in mine if w is cur)
                it = fslib._ep_item(e, src.id, show_title)
                drop.add(cur.item_key)   # nuestra fila trae el póster del episodio (o ninguno)
                extra.append({
                    "item_key": cur.item_key, "source": "file", "provider": src.kind,
                    "kind": "episode",
                    "title": it["title"] or cur.title, "thumb": poster,
                    "lib_id": lib.id, "rating_key": "", "src_id": src.id,
                    "path": e["rel"], "show": show_title,
                    "season": e["season"], "ep": e["ep"], "year": "",
                    "position": cur.position_s, "duration": cur.duration_s,
                    "updated": cur.updated_at.isoformat(),
                })
                continue
            watched = sum(1 for _, w in mine if w and w.completed)
            if not watched or watched >= len(eps):
                continue           # ni empezada o ya terminada: no hay siguiente
            nxt = next((e for e, w in mine
                        if not (w and (w.completed or w.position_s >= 30))), None)
            if not nxt:
                continue
            it = fslib._ep_item(nxt, src.id, show_title)
            extra.append({
                "item_key": f"file:{src.id}:{nxt['rel']}", "source": "file",
                "provider": src.kind, "kind": "episode", "title": it["title"], "thumb": poster,
                "lib_id": lib.id, "rating_key": "", "src_id": src.id,
                "path": nxt["rel"], "show": show_title,
                "season": nxt["season"], "ep": nxt["ep"], "year": "",
                "position": 0, "duration": 0,   # sin ffprobe: duración desconocida
                "updated": max((w.updated_at.isoformat() for _, w in mine if w),
                               default=""),
            })
    return extra


def _epoch_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else ""


async def _resume_entry(db: Session, w: WatchState, lang: str) -> dict:
    e = {"item_key": w.item_key, "source": "other", "provider": "other",
         "kind": w.kind,
         "title": w.title, "thumb": "", "lib_id": None, "rating_key": "",
         "src_id": None, "path": "", "show": "", "season": None, "ep": None,
         "year": "", "position": w.position_s, "duration": w.duration_s,
         "updated": w.updated_at.isoformat()}
    parts = w.item_key.split(":", 2)
    if parts[0] == "plex" and len(parts) == 3 and parts[1].isdigit():
        e["source"] = "plex"
        e["provider"] = "plex"
        lib_id, rk = int(parts[1]), parts[2]
        e["lib_id"], e["rating_key"] = lib_id, rk
        lib = db.get(Library, lib_id)
        # librería virtual de Dispatcharr VOD: misma ficha (fuente «plex»),
        # pero el badge debe decir la verdad del origen y la carátula sale
        # del catálogo de Dispatcharr + la caché TMDB, no de un Plex inexistente
        if darrvod.is_darr(db, lib):
            e["provider"] = "dispatcharr"
            try:
                d = await darrvod.resume_info(db, lib, rk)
                e["title"] = d.get("title") or w.title
                e["thumb"] = d.get("thumb") or ""
                e["show"] = d.get("grandparentTitle") or ""
                e["season"], e["ep"] = d.get("parentIndex"), d.get("index")
                e["year"] = str(d.get("year") or "")[:4]
                if not e["duration"] and d.get("duration"):
                    e["duration"] = int(d["duration"]) // 1000
            except Exception:      # noqa: BLE001 — Dispatcharr caído: título guardado y a otra
                pass
            return e
        cfg = json.loads((lib.config_json if lib else None) or "{}")
        base, tok = cfg.get("base"), cfg.get("access_token")
        if base and tok:
            try:
                from .plex import client_id
                d = await plex.get_item(base, tok, client_id(), rk)
                e["title"] = d.get("title") or w.title
                e["thumb"] = d.get("thumb") or ""
                e["show"] = d.get("grandparentTitle") or ""
                e["season"], e["ep"] = d.get("parentIndex"), d.get("index")
                e["year"] = str(d.get("year") or "")[:4]
                if not e["duration"] and d.get("duration"):
                    e["duration"] = int(d["duration"]) // 1000
                # en episodios el thumb de Plex es una captura del fotograma:
                # pedimos la carátula de la serie (más digna, y casa con la
                # fila — que para series Plex ya usa el póster del show)
                if d.get("kind") == "episode" and d.get("grandparentRatingKey"):
                    try:
                        show = await plex.get_item(base, tok, client_id(),
                                                   str(d["grandparentRatingKey"]))
                        e["thumb"] = show.get("thumb") or e["thumb"]
                    except Exception:      # noqa: BLE001 — sin póster del show, quedo con el del ep
                        pass
            except Exception:      # noqa: BLE001 — Plex caído: basta el título guardado
                pass
    elif parts[0] == "file" and len(parts) == 3 and parts[1].isdigit():
        e["source"] = "file"
        e["src_id"], e["path"] = int(parts[1]), parts[2]
        src = db.get(Source, e["src_id"])
        # local | nfs | cifs: el badge distingue el origen real del fichero
        e["provider"] = src.kind if src else "file"
        e["thumb"] = _file_thumb(db, e["src_id"], e["path"], lang)
    else:
        # prefijos de proveedores que aún no existen: el badge se adelanta
        e["provider"] = {"yt": "youtube", "jelly": "jellyfin",
                         "darr": "dispatcharr"}.get(parts[0], "other")
    return e


def _file_thumb(db: Session, src_id: int, path: str, lang: str) -> str:
    """Carátula TMDB de un fichero, solo desde la caché KV (sin red: la fila
    no se queda esperando a TMDB). La caché va por librería y ruta relativa a
    ella, y la clave de visionado no dice de qué librería es cada fichero (lo
    de Browse además viene relativo a la fuente): probamos las combinaciones
    plausibles — son lecturas KV, no consultas a nadie."""
    from ..metadata import _lang_chain
    langs = dict.fromkeys([_lang_chain(lang),
                           "en" if _lang_chain(lang) == "es" else "es"])
    for lib in db.exec(select(Library).where(Library.source_id == src_id)).all():
        try:
            if not fslib.is_fs(db, lib):
                continue
        except Exception:          # noqa: BLE001 — fuente borrada: a otra
            continue
        rels = [path]
        if lib.source_key:
            if path.startswith(lib.source_key + "/"):
                rels.append(path[len(lib.source_key) + 1:])
            else:
                rels.append(f"{lib.source_key}/{path}")
        for rel in rels:
            for lg in langs:
                # el «fix match» manual manda sobre la caché automática (igual que en la ficha)
                for key in (f"tmdb:pin:fs:{lib.id}:{rel}",
                            f"tmdb:v2:{lg}:fs:{lib.id}:{rel}"):
                    r = db.get(KV, key)
                    if not r:
                        continue
                    try:
                        m = json.loads(r.value).get("match") or {}
                    except ValueError:
                        continue
                    if m.get("poster"):
                        return m["poster"]
    return ""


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
    """Marcar como vista a mano (lo que se vio fuera de VASS)."""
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


class HideIn(BaseModel):
    item_key: str


@api.post("/watch/hide")
def hide_resume(payload: HideIn, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    """Quitar de «Seguir viendo» SIN marcar visto y sin tocar Plex: se apunta
    el momento del quite y la fila ignora el ítem hasta que aparezca progreso
    MÁS nuevo que ese momento (en cualquier aparato: Plex mueve su
    lastViewedAt, VASS sus watch_states). Así se limpia la fila de lo que uno ya
    no va a retomar sin mentirle a nadie sobre si se vio o no. Quien lo quite
    y luego le dé al play, lo recupera de donde lo dejó."""
    if not payload.item_key:
        raise HTTPException(400, "item_key vacío")
    key = f"cwhide:{user.id}"
    now = int(datetime.now(timezone.utc).timestamp())
    hidden = {k: v for k, v in _hidden_map(db, user.id).items()
              if now - v < 90 * 86400}      # los quites viejos se podan solos
    hidden[payload.item_key] = now
    r = db.get(KV, key)
    v = json.dumps(hidden)
    if r:
        r.value = v
    else:
        db.add(KV(key=key, value=v))
    db.commit()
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
    # y los ojitos de temporada leen el estado de VASS, que es reactivo; el parte
    # de Plex (viewedLeafCount) no se entera hasta recargar la lista.
    for mk, kind in markers:
        if payload.watched:
            watch_mod.touch(db, user.id, mk, 0, 0, "", kind, completed=True, sync=False)
        else:
            watch_mod.mark_unwatched(db, user.id, mk, kind, "")
    return {"ok": True, "n": n}
