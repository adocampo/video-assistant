"""Precalentado automático de subtítulos.

Cada fuente de ficheros (Source) y cada librería Plex (Library) puede llevar
un bloque `preheat` en su config_json:

  enabled   → procesar esta fuente
  mode      → "new" (solo novedades) | "all" (novedades + backlog)
  schedule  → "night" (solo en ventana horaria) | "always" (continuo)
  start/end → "HH:MM" de la ventana nocturna (soporta cruzar medianoche)
  lang      → idioma de subtítulos preferido (por defecto "es")
  prio      → prioridad extra de esta fuente (enter, mayor = antes)

El motor (tarea asyncio arrancada desde el lifespan del server) tiene dos
bucles: un escáner (Plex por addedAt / ficheros por mtime, con marca de agua
persistente en KV) y un worker secuencial que extrae con ffmpeg (lectura
completa del fichero, de ahí lo de hacerlo en segundo plano). Controles
manuales: pausa/reanudación global y escaneo inmediato.
"""
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func
from sqlmodel import Session, select

from . import fsutil, plex
from .db import KV, Library, PreheatItem, Source, engine, utcnow
from .transcode import core as tcore

SCAN_EVERY_S = 600     # refresco periódico de cada escáner de fuente
TICK_S = 15            # cadencia del worker
DEFAULTS = {"enabled": False, "mode": "new", "schedule": "night",
            "start": "02:00", "end": "07:00", "lang": "es", "prio": 0}

_paused = False
_current: dict | None = None      # {"title", "scope"} mientras se extrae
_scan_evt: asyncio.Event | None = None
_last_scan = 0.0
_tasks: list = []


# ---------- config y estado compartido ----------

def ph_cfg(cfg_json: str | None) -> dict:
    """Bloque preheat fusionado con los valores por defecto."""
    raw = json.loads(cfg_json or "{}").get("preheat") or {}
    cfg = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in raw:
            cfg[k] = raw[k]
    return cfg


def sanitize_cfg(raw: dict) -> dict:
    """Config de entrada (frontend) saneada para guardar."""
    cfg = dict(DEFAULTS)
    cfg["enabled"] = bool(raw.get("enabled", False))
    cfg["mode"] = "all" if raw.get("mode") == "all" else "new"
    cfg["schedule"] = "always" if raw.get("schedule") == "always" else "night"
    for k in ("start", "end"):
        v = str(raw.get(k) or "")
        h, _, m = v.partition(":")
        cfg[k] = f"{int(h):02d}:{int(m):02d}" if h.isdigit() and m.isdigit() \
            else DEFAULTS[k]
    cfg["lang"] = str(raw.get("lang") or "es")[:3]
    try:
        cfg["prio"] = int(raw.get("prio") or 0)
    except (TypeError, ValueError):
        cfg["prio"] = 0
    return cfg


def scopes(db: Session) -> list[dict]:
    """Todas las fuentes/librerías que admiten precalentado."""
    out = []
    for lib in db.exec(select(Library)).all():
        out.append({"scope": f"lib:{lib.id}", "name": lib.title,
                    "kind": "plex", "cfg": ph_cfg(lib.config_json)})
    for s in db.exec(select(Source).where(
            Source.kind.in_(("local", "nfs", "cifs")))).all():
        out.append({"scope": f"src:{s.id}", "name": s.name,
                    "kind": s.kind, "cfg": ph_cfg(s.config_json)})
    return out


def _cfg_of(scope: str) -> dict | None:
    with Session(engine) as db:
        for sc in scopes(db):
            if sc["scope"] == scope:
                return sc["cfg"]
    return None


def _hm(s, default_min: int) -> int:
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default_min


def in_window(cfg: dict) -> bool:
    """True si ahora mismo la fuente puede trabajar."""
    if cfg["schedule"] != "night":
        return True
    now = datetime.now()
    cur = now.hour * 60 + now.minute
    a, b = _hm(cfg["start"], 120), _hm(cfg["end"], 420)
    return a <= cur < b if a < b else cur >= a or cur < b


# ---------- KV y cola ----------

def _kv(db: Session, key: str, default=""):
    r = db.get(KV, key)
    return r.value if r else default


def _kv_set(db: Session, key: str, value: str):
    r = db.get(KV, key)
    if r:
        r.value = value
    else:
        db.add(KV(key=key, value=value))
    db.commit()


def _enqueue(db: Session, scope: str, key: str, title: str, prio: int) -> bool:
    exists = db.exec(select(PreheatItem).where(
        PreheatItem.scope == scope,
        PreheatItem.item_key == key)).first()
    if exists:
        return False
    db.add(PreheatItem(scope=scope, item_key=key, title=(title or "")[:200],
                       prio=prio))
    db.commit()
    return True


# ---------- escáneres ----------

async def scan_lib(db: Session, lib: Library, cfg: dict) -> int:
    """Encola ítems de Plex nuevos (addedAt > marca) o todos si mode=all.

    En secciones de series se piden los episodios directamente (type=3):
    son los ficheros reales, las series y temporadas no tienen part."""
    from .routers.plex import client_id
    lc = json.loads(lib.config_json or "{}")
    base, tok = lc.get("base"), lc.get("access_token")
    if not base or not tok:
        return 0
    scope = f"lib:{lib.id}"
    wm = float(_kv(db, f"ph:wm:{scope}", "0") or 0)
    first = wm == 0
    new_wm = wm
    n = 0
    prio = int(cfg["prio"]) + (10 if cfg["mode"] == "new" else 0)
    itype = "3" if lib.kind == "show" else None
    start = 0
    while True:
        page = await plex.list_items(base, tok, client_id(), lib.source_key,
                                     start=start, size=300,
                                     sort="addedAt:desc", item_type=itype)
        items = page["items"]
        if not items:
            break
        stop = False
        for it in items:
            added = it.get("addedAt") or 0
            new_wm = max(new_wm, added)
            # primera vez con mode=new: solo fijar la marca, no vaciar el catálogo
            if cfg["mode"] == "new" and (first or added <= wm):
                stop = True
                break
            if _enqueue(db, scope, str(it["ratingKey"]), it.get("title"), prio):
                n += 1
        if stop:
            break
        start += len(items)
        if start >= page["total"]:
            break
    if new_wm > wm or first:
        _kv_set(db, f"ph:wm:{scope}",
                str(new_wm or datetime.now().timestamp()))
    return n


def scan_src_sync(s: Source, cfg: dict) -> int:
    """Camina el árbol de una fuente local/NFS/CIFS y encola vídeos.

    Novedad = mtime > marca de agua; con mode=all se encola todo lo que no
    esté ya en la cola. Corre en threadpool: un walk de 20k ficheros por
    NFS tarda lo suyo y no podemos bloquear el event loop."""
    c = json.loads(s.config_json or "{}")
    if s.kind == "local":
        root = c.get("path", "")
    else:
        mp = fsutil.mount_point(s.id)
        if not fsutil.is_mounted(mp):
            return 0
        root = str(mp)
    if not root or not os.path.isdir(root):
        return 0
    scope = f"src:{s.id}"
    with Session(engine) as db:
        wm = float(_kv(db, f"ph:wm:{scope}", "0") or 0)
    first = wm == 0
    new_wm = wm
    todo = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith((".", "@", "$", "lost+found"))]
        for f in files:
            ext = f.rsplit(".", 1)[-1].lower() if "." in f else ""
            if ext not in fsutil.VIDEO_EXT:
                continue
            p = os.path.join(dirpath, f)
            try:
                mt = os.stat(p).st_mtime
            except OSError:
                continue
            new_wm = max(new_wm, mt)
            # primera vez con mode=new: solo fijar la marca (ver scan_lib)
            if cfg["mode"] == "new" and (first or mt <= wm):
                continue
            todo.append((os.path.relpath(p, root), mt))
    prio = int(cfg["prio"]) + (10 if cfg["mode"] == "new" else 0)
    n = 0
    with Session(engine) as db:
        for rel, _mt in todo:
            if _enqueue(db, scope, rel, os.path.basename(rel), prio):
                n += 1
        if new_wm > wm or first:
            _kv_set(db, f"ph:wm:{scope}",
                    str(new_wm or datetime.now().timestamp()))
    return n


# ---------- extracción ----------

def _subs_for(streams, lang: str) -> list:
    """Candidatas de TEXTO en el idioma pedido (las no-forzadas primero).

    Las PGS se excluyen a propósito: no hace falta extraerlas (se queman
    in-stream desde el fichero con sus PTS originales)."""
    cands = [s for s in streams
             if s.get("codec") in tcore.TEXT_SUBS
             and tcore.lang_ok(s, lang)]
    return [s for s in cands if not tcore.sub_forced(s)] or cands


def _has_pgs(streams, lang: str) -> bool:
    """¿Hay PGS en el idioma? Con el ajuste global activo eso ya da servicio
    de subtítulos sin extracción alguna."""
    return bool(tcore.PGS["enabled"]) and any(
        (s.get("codec") or "") in tcore.PGS_CODECS and tcore.lang_ok(s, lang)
        and not tcore.sub_forced(s) for s in streams)


def _extract_cands(cands, src, min_cues, total_s):
    """Extrae candidatas en serie hasta que alguna quede en caché completa.

    Devuelve (ok, mejores_cues): ok=False con cues>0 significa que las pistas
    existen pero son parciales (créditos, solo señales): reintentar no ayuda."""
    best = 0
    for s in cands:
        h = tcore.sub_cached(s)
        if h:
            cues = tcore.sub_cue_count(h)
            best = max(best, cues)
            if cues >= min_cues:
                return True, cues
            continue
        cues = tcore.extract_bg(s, src, None, total_s)
        best = max(best, cues)
        if cues >= min_cues:
            return True, cues
    return False, best


async def process_lib(it: PreheatItem, cfg: dict) -> tuple[str, str]:
    from .routers.plex import client_id
    lib_id = int(it.scope.split(":", 1)[1])
    with Session(engine) as db:
        lib = db.get(Library, lib_id)
        if not lib:
            return "skipped", "librería eliminada"
        lc = json.loads(lib.config_json or "{}")
    base, tok = lc.get("base"), lc.get("access_token")
    if not base or not tok:
        return "error", "librería sin conexión"
    d = await plex.get_item(base, tok, client_id(), it.item_key)
    media = (d.get("media") or [{}])[0]
    part = (media.get("parts") or [{}])[0]
    if not part:
        return "skipped", "sin part reproducible"
    cands = _subs_for(part.get("subtitle_streams") or [], cfg["lang"])
    if not cands:
        if _has_pgs(part.get("subtitle_streams") or [], cfg["lang"]):
            return "done", "PGS: quema directa, sin extracción"
        return "skipped", f"sin subtítulos en {cfg['lang']}"
    dur_s = (d.get("duration") or 0) / 1000
    # "completo" ≈ un cue cada 2 min de metraje; en clips cortos basta con 2
    min_cues = max(2, int(dur_s) // 120)
    pkey = part.get("key") or \
        f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
    local = part.get("file")
    src = local if (local and os.path.exists(local)) \
        else f"{base}{pkey}?X-Plex-Token={tok}"
    ok, cues = await run_in_threadpool(_extract_cands, cands, src, min_cues,
                                       dur_s)
    if ok:
        return "done", ""
    if cues:
        return "skipped", f"pista incompleta ({cues} cues)"
    return "error", "extracción fallida"


def _probe_streams(path: str) -> dict:
    """ffprobe en crudo → {duration, streams, format} parseado en JSON."""
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json",
                        "-show_streams", "-show_format", path],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("ffprobe falló")
    d = json.loads(r.stdout or "{}")
    return {"duration": float((d.get("format") or {}).get("duration") or 0),
            "streams": d.get("streams") or [],
            "format": d.get("format") or {}}


def _auds_of(d: dict) -> list:
    out = []
    rel = 0
    for s in d["streams"]:
        if s.get("codec_type") != "audio":
            continue
        tag = ((s.get("tags") or {}).get("language") or "")[:3]
        out.append({"aindex": rel, "index": int(s.get("index", -1)),
                    "codec": s.get("codec_name"),
                    "languageTag": tag, "languageCode": tag,
                    "channels": s.get("channels") or 0,
                    "title": ((s.get("tags") or {}).get("title")
                              or (s.get("tags") or {}).get("handler_name") or ""),
                    "default": (s.get("disposition") or {}).get("default", 0)})
        rel += 1
    return out


def _subs_of(path: str, d: dict) -> list:
    subs = []
    for s in d["streams"]:
        if s.get("codec_type") != "subtitle":
            continue
        if not tcore.sub_codec_ok(s.get("codec_name") or ""):
            continue
        idx = int(s.get("index", -1))
        tag = ((s.get("tags") or {}).get("language") or "und")[:3]
        subs.append({"id": "f" + hashlib.sha1(
                         f"{path}:{idx}".encode()).hexdigest()[:16],
                     "index": idx, "languageTag": tag,
                     "languageCode": tag,
                     "codec": s.get("codec_name"),
                     "forced": (s.get("disposition") or {}).get("forced", 0)})
    return subs


def probe_all(path: str) -> tuple[list, list, dict]:
    """Un solo ffprobe → (audio, subtítulos, info del media) para la ficha
    de ficheros locales: códec de vídeo, resolución, tamaño, bitrate…"""
    d = _probe_streams(path)
    f = d.get("format") or {}
    v = next((s for s in d["streams"] if s.get("codec_type") == "video"), {})
    num = lambda x: int(x) if str(x or "").isdigit() else None
    br = num(f.get("bit_rate"))
    media = {
        "videoCodec": v.get("codec_name"),
        "width": v.get("width"), "height": v.get("height"),
        "bitDepth": v.get("bit_depth"),
        "hdr": 1 if (v.get("transfer_characteristics") or "").lower() in ("pq", "smpte2084") else 0,
        "bitrate": br // 1000 if br else None,      # kbps, como Plex
        "size": num(f.get("size")),
        "container": ((f.get("format_name") or "").split(",") or [""])[0],
    }
    return _auds_of(d), _subs_of(path, d), media


def _probe_auds(path: str) -> list:
    """Pistas de audio de un fichero: `aindex` es el índice RELATIVO entre las
    de audio (el que entiende `-map 0:a:N`), `index` el absoluto de ffprobe."""
    return _auds_of(_probe_streams(path))


def _probe_subs(path: str) -> dict:
    """ffprobe → duración + pistas de subtítulo de texto con id sintético.

    El id sintético ("f"+sha1 de ruta:índice) es lo que usa la caché de subs
    para ficheros que no tienen id de Plex; es estable mientras la ruta lo sea."""
    d = _probe_streams(path)
    return {"duration": d["duration"], "subs": _subs_of(path, d)}


def _src_root(s: Source) -> str | None:
    c = json.loads(s.config_json or "{}")
    if s.kind == "local":
        p = c.get("path", "")
        return p if os.path.isdir(p) else None
    mp = fsutil.mount_point(s.id)
    return str(mp) if fsutil.is_mounted(mp) else None


async def process_src(it: PreheatItem, cfg: dict) -> tuple[str, str]:
    src_id = int(it.scope.split(":", 1)[1])
    with Session(engine) as db:
        s = db.get(Source, src_id)
        root = _src_root(s) if s else None
    if not s or not root:
        return "error", "fuente caída o eliminada"
    path = os.path.join(root, it.item_key)
    if not os.path.isfile(path):
        return "skipped", "el fichero ya no está"

    def _work():
        info = _probe_subs(path)
        cands = _subs_for(info["subs"], cfg["lang"])
        if not cands:
            if _has_pgs(info["subs"], cfg["lang"]):
                return "done", "PGS: quema directa, sin extracción"
            return "skipped", f"sin subtítulos en {cfg['lang']}"
        min_cues = max(2, int(info["duration"]) // 120)
        ok, cues = _extract_cands(cands, path, min_cues, info["duration"])
        if ok:
            return "done", ""
        if cues:
            return "skipped", f"pista incompleta ({cues} cues)"
        return "error", "extracción fallida"

    return await run_in_threadpool(_work)


async def process_item(it: PreheatItem, cfg: dict) -> tuple[str, str]:
    if it.scope.startswith("lib:"):
        return await process_lib(it, cfg)
    return await process_src(it, cfg)


# ---------- bucles ----------

def _next_pending():
    """Próximo pendiente cuyo scope está habilitado y en ventana."""
    with Session(engine) as db:
        cfgs = {sc["scope"]: sc["cfg"] for sc in scopes(db)}
        rows = db.exec(select(PreheatItem).where(
            PreheatItem.state == "pending")
            .order_by(PreheatItem.prio.desc(), PreheatItem.id)
            .limit(30)).all()
        for it in rows:
            cfg = cfgs.get(it.scope)
            if cfg and cfg["enabled"] and in_window(cfg):
                return it, cfg
    return None, None


async def _worker():
    global _current
    while True:
        if _paused:
            await asyncio.sleep(3)
            continue
        try:
            it, cfg = await run_in_threadpool(_next_pending)
        except Exception as e:                       # noqa: BLE001
            sys.stderr.write(f"preheat worker: {e}\n")
            await asyncio.sleep(TICK_S)
            continue
        if it is None:
            await asyncio.sleep(TICK_S)
            continue
        _current = {"title": it.title or it.item_key, "scope": it.scope}
        try:
            state, detail = await process_item(it, cfg)
        except Exception as e:                       # noqa: BLE001
            state, detail = "error", str(e)[:200]
        with Session(engine) as db:
            row = db.get(PreheatItem, it.id)
            if row:
                row.detail = detail[:200]
                if state == "error":
                    # reintentos acotados para que un fichero malo no pare la cola
                    row.tries += 1
                    if row.tries >= 3:
                        row.state = "error"
                        row.done_at = utcnow()
                    else:
                        row.state = "pending"
                else:
                    row.state = state
                    row.done_at = utcnow()
                db.commit()
        _current = None


async def _scanner():
    global _last_scan
    while True:
        if not _paused and (_scan_evt.is_set()
                            or time.time() - _last_scan > SCAN_EVERY_S):
            _scan_evt.clear()
            _last_scan = time.time()
            with Session(engine) as db:
                for sc in scopes(db):
                    if not sc["cfg"]["enabled"]:
                        continue
                    try:
                        if sc["scope"].startswith("lib:"):
                            lib = db.get(Library, int(sc["scope"][4:]))
                            if lib:
                                await scan_lib(db, lib, sc["cfg"])
                        else:
                            s = db.get(Source, int(sc["scope"][4:]))
                            if s:
                                await run_in_threadpool(scan_src_sync, s,
                                                         sc["cfg"])
                    except Exception as e:          # noqa: BLE001
                        sys.stderr.write(f"preheat scan {sc['scope']}: {e}\n")
        await asyncio.sleep(5)


# ---------- API del motor ----------

async def start():
    global _paused, _scan_evt
    _scan_evt = asyncio.Event()
    with Session(engine) as db:
        _paused = _kv(db, "ph:paused") == "1"
    _tasks.append(asyncio.create_task(_worker()))
    _tasks.append(asyncio.create_task(_scanner()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


def set_paused(v: bool):
    global _paused
    _paused = v
    with Session(engine) as db:
        _kv_set(db, "ph:paused", "1" if v else "0")


def scan_now():
    if _scan_evt:
        _scan_evt.set()


def status(db: Session) -> dict:
    counts = {"pending": 0, "done": 0, "skipped": 0, "error": 0}
    for state, n in db.exec(select(PreheatItem.state, func.count())
                            .group_by(PreheatItem.state)).all():
        counts[state] = n
    out_scopes = []
    for sc in scopes(db):
        cfg = sc["cfg"]
        pend = db.exec(select(func.count()).select_from(PreheatItem).where(
            PreheatItem.scope == sc["scope"],
            PreheatItem.state == "pending")).one()
        dn = db.exec(select(func.count()).select_from(PreheatItem).where(
            PreheatItem.scope == sc["scope"],
            PreheatItem.state == "done")).one()
        out_scopes.append({
            "scope": sc["scope"], "name": sc["name"], "kind": sc["kind"],
            "enabled": cfg["enabled"], "mode": cfg["mode"],
            "schedule": cfg["schedule"], "start": cfg["start"],
            "end": cfg["end"], "lang": cfg["lang"], "prio": cfg["prio"],
            "inWindow": in_window(cfg), "pending": pend, "done": dn,
        })
    return {"paused": _paused, "current": _current, "counts": counts,
            "scopes": out_scopes}
