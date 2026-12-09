"""Endpoints F2: reproductores y reproducción.

Los /api/* van con sesión. /files y /play/darr van SIN auth (igual que
/transcode): los consumen los reproductores tontos de la LAN, que no pueden
mandar cookies ni tokens; la protección real es que solo escucha en LAN.
"""
import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import config, darrvod, dispatcharr, fsutil, playback, plex, remuxcache
from .. import vasspick
from ..auth import require_user
from ..db import Library, PlaybackSession, Player, Source, User, engine, get_session
from .. import players as players_mod

log = logging.getLogger("vass.relay")

router = APIRouter(tags=["playback"])
api = APIRouter(prefix="/api", tags=["playback"])


# --- reproductores ---

@api.get("/players")
def list_players(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    return [players_mod.player_json(p)
            for p in db.exec(select(Player).order_by(Player.id)).all()]


class PlayerIn(BaseModel):
    name: str
    kind: str = "generic"
    play_service: str = ""   # p. ej. "esphome.salon_play_video"
    stop_service: str = ""
    darr_norm: dict = {}     # normalización TV; vacío = default del perfil
    members: list[int] = []  # solo kind=group: ids de reproductores miembros


class PickIn(BaseModel):
    query: str


@api.post("/players")
def add_player(payload: PlayerIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    if payload.kind not in players_mod.PROFILES:
        raise HTTPException(400, "perfil desconocido")
    try:
        norm = players_mod.clean_darr_norm(payload.darr_norm)
    except ValueError as e:
        raise HTTPException(400, str(e))
    cfg: dict = {"play_service": payload.play_service,
                 "stop_service": payload.stop_service,
                 "darr_norm": norm}
    if payload.kind == "group":
        try:
            cfg["members"] = players_mod.clean_members(db, payload.members)
        except ValueError as e:
            raise HTTPException(400, str(e))
    p = Player(name=payload.name, kind=payload.kind,
               profile_json=json.dumps(players_mod.PROFILES[payload.kind]),
               config_json=json.dumps(cfg))
    db.add(p)
    db.commit()
    db.refresh(p)
    return players_mod.player_json(p)


class PlayerPatch(BaseModel):
    darr_norm: dict | None = None
    members: list[int] | None = None
    # sync HA→VA (sentido único, pedido del mantenedor): la integración llama
    # aquí al renombrar el aparato en HA. «services» re-deriva los servicios
    # esphome del slug nuevo (renombrar cambia el slug: despacho_play_video →
    # salon_play_video) para que el player no quede apuntando a la puerta vieja.
    # Sin sync inverso: renombrar en VA no toca HA.
    name: str | None = None
    services: dict[str, str] | None = None


# claves del dict «services» → campo de config_json; las de servicio admiten
# el nombre pelado (se prefija esphome.) y las de entidad van tal cual
_SVC_KEYS = {"play": "play_service", "stop": "stop_service",
             "pause": "pause_service", "resume": "resume_service",
             "volume": "volume_entity", "volume_state": "volume_state",
             "state_sensor": "state_sensor", "title_sensor": "title_sensor",
             "error_sensor": "error_sensor"}


@api.put("/players/{player_id}")
def patch_player(player_id: int, payload: PlayerPatch,
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """Ajustes avanzados por reproductor (darr_norm; members en grupos).
    Vale también para los builtin: el override vive en config_json, que
    seed_builtin no toca."""
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "reproductor no encontrado")
    cfg = players_mod.config_of(p)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "el nombre no puede quedar vacío")
        # el nombre llega de HA: se registra como ha_name para que el próximo
        # renombrado de HA siga sincronizando (la lógica de descubrimiento da
        # intocable todo nombre que no coincida con el de HA)
        p.name = name
        cfg["ha_name"] = name
    if payload.services is not None:
        bad = sorted(k for k in payload.services if k not in _SVC_KEYS)
        if bad:
            raise HTTPException(400, f"servicios desconocidos: {', '.join(bad)}")
        for k, v in payload.services.items():
            field = _SVC_KEYS[k]
            v = str(v).strip()
            if field.endswith("_service") and v and "." not in v:
                v = f"esphome.{v}"
            if v:
                cfg[field] = v
            else:
                cfg.pop(field, None)     # servicio retirado: fuera, no vacío
    if payload.darr_norm is not None:
        try:
            cfg["darr_norm"] = players_mod.clean_darr_norm(payload.darr_norm)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if payload.members is not None:
        if p.kind != "group":
            raise HTTPException(400, "solo los grupos tienen miembros")
        try:
            cfg["members"] = players_mod.clean_members(db, payload.members)
        except ValueError as e:
            raise HTTPException(400, str(e))
    p.config_json = json.dumps(cfg)
    db.add(p)
    db.commit()
    return players_mod.player_json(p)


@api.delete("/players/{player_id}")
def del_player(player_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "reproductor no encontrado")
    if p.builtin:
        raise HTTPException(400, "los reproductores builtin no se borran")
    from .. import hadiscover
    hadiscover.dismiss(db, p)   # si lo descubrió HA, no resucitarlo nunca más
    db.delete(p)
    db.commit()
    return {"ok": True}


@api.post("/players/{player_id}/pick")
async def player_pick(player_id: int, payload: PickIn,
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Picker táctil: despliega la lista de resultados en el Show (add-on
    techo5-vass). El flujo de voz la llama cuando una búsqueda da varios
    candidatos; si el aparato no tiene el add-on o falla, ok:false y la voz
    sigue leyendo la lista por altavoz — nunca rompe el envío."""
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "reproductor no encontrado")
    q = payload.query.strip()
    if not q:
        raise HTTPException(400, "falta la consulta")
    return {"ok": await vasspick.show_pick(p, q)}


@api.post("/players/scan")
async def scan_players(user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    """Barrido inmediato de reproductores en HA (sin esperar al ciclo de 2 min)."""
    from .. import hadiscover
    try:
        added = await hadiscover.discover(db)
    except Exception as e:                    # HA caído: lo contamos, no petamos
        raise HTTPException(502, f"HA no responde: {e}")
    return {"ok": True, "added": added}


# --- reproducción ---

class PlayIn(BaseModel):
    player_id: int
    target: dict            # {kind: plex|file|darr, ...}
    audio: str = ""
    subs: str = ""
    caps: dict = {}         # códecs que digiere el navegador (player Web)
    members: list[int] = []  # agrupación efímera de la barra: reproductores
                            # extra que deben reproducir a la vez
    start: int = 0          # reanudar desde este segundo (0 = desde cero)
    watch_kind: str = ""    # movie | episode (para el badge)


@api.post("/play")
async def play(payload: PlayIn, request: Request,
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return await playback.play(db, request, user.id, payload.player_id,
                               payload.target, payload.audio, payload.subs,
                               payload.caps or None, payload.members,
                               start=max(0, int(payload.start or 0)),
                               watch_kind=payload.watch_kind)


class StopIn(BaseModel):
    player_id: int
    members: list[int] = []   # idem: mando conjunto a varios a la vez


@api.post("/debug/webplayer")
async def debug_webplayer(payload: dict, user: User = Depends(require_user)):
    """Baliza del reproductor web: el watchdog manda aquí sus incidencias para
    poder diagnosticar congelados desde el servidor sin pedirle al usuario que
    lea la consola del navegador."""
    logging.getLogger("vass.webplayer").warning("debug: %s", payload)
    return {"ok": True}


@api.post("/play/stop")
async def stop(payload: StopIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return await playback.stop(db, payload.player_id, payload.members)


@api.post("/play/pause")
async def pause(payload: StopIn, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    return await playback.pause(db, payload.player_id, payload.members)


@api.post("/play/resume")
async def resume(payload: StopIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    return await playback.resume(db, payload.player_id, payload.members)


class SeekIn(BaseModel):
    player_id: int
    position: int             # segundos desde el principio del ítem
    members: list[int] = []   # idem


@api.post("/play/seek")
async def seek(payload: SeekIn, request: Request,
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return await playback.seek(db, request, payload.player_id,
                               payload.position, payload.members)


class VolumeIn(BaseModel):
    player_id: int
    level: float
    members: list[int] = []   # idem


@api.post("/play/volume")
async def volume(payload: VolumeIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    return await playback.set_volume(db, payload.player_id, payload.level,
                                     payload.members)


@api.get("/play/now")
async def now(user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    return await playback.now_playing(db)


class SubsPrepareIn(BaseModel):
    lib_id: int | None = None
    rating_key: str | None = None
    src: int | None = None
    path: str | None = None
    subs: str


def _prepare_file_subs(db: Session, payload) -> dict:
    """Preparación de subtítulos de fichero suelto: la extracción es una
    lectura completa (minuto largo por red), así que el diálogo muestra
    progreso y espera en vez de reproducir en seco. Mismos {ready}/{job}."""
    from .. import fsutil
    from ..preheat import _probe_subs
    from ..transcode import core as tcore
    s = db.get(Source, payload.src)
    if not s or s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "fuente no encontrada")
    cfg = json.loads(s.config_json or "{}")
    root = Path(cfg["path"]) if s.kind == "local" else fsutil.mount_point(s.id)
    try:
        p = fsutil.safe_join(root, payload.path)
    except ValueError:
        raise HTTPException(400, "ruta inválida")
    if not p.is_file():
        raise HTTPException(404, "fichero no encontrado")
    try:
        info = _probe_subs(str(p))
    except Exception:
        return {"ready": True}          # sin pistas de texto: a reproducir
    want = payload.subs
    text = [t for t in info["subs"] if t.get("codec") in tcore.TEXT_SUBS]
    tr = next((t for t in text if t["id"] == want), None)
    if not tr:
        lang = [t for t in text if (t.get("languageTag") or "").startswith(want)]
        lang.sort(key=lambda t: bool(t.get("forced")))
        tr = lang[0] if lang else None
    if not tr:
        return {"ready": True}
    min_cues = max(2, int(info["duration"]) // 120)
    h = tcore.sub_cached(tr)
    if h and tcore.sub_cue_count(h) >= min_cues:
        return {"ready": True}
    key = tcore.sub_job_key(f"file:{payload.src}:{payload.path}", want)
    job = tcore.sub_jobs.get(key)
    if not (job and job["state"] == "running"):
        job = tcore.register_sub_job(key)
        threading.Thread(target=tcore.subs_prepare_bg,
                         args=([tr], str(p), min_cues, job, info["duration"]),
                         daemon=True).start()
    return {"ready": False, "job": key}


@api.post("/subs/prepare")
async def subs_prepare(payload: SubsPrepareIn, user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    """Calienta la caché de subtítulos antes de reproducir: la extracción es
    una lectura completa del fichero (lento la primera vez), así que el
    frontend muestra progreso y espera con esto en vez de arrancar sin subs.
    Devuelve {ready} o {ready: false, job} para consultar /subs/status/{job}.
    Con {src, path} es un fichero suelto; con {lib_id, rating_key}, un ítem
    de Plex."""
    from ..transcode import core as tcore
    if payload.src is not None and payload.path:
        return _prepare_file_subs(db, payload)
    if not (payload.lib_id and payload.rating_key):
        raise HTTPException(400, "lib_id+rating_key o src+path")
    lib = db.get(Library, payload.lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "librería sin conexión guardada")
    from .plex import client_id
    d = await plex.get_item(base, tok, client_id(), payload.rating_key)
    media = (d.get("media") or [{}])[0]
    part = (media.get("parts") or [{}])[0]
    want = payload.subs
    subs_list = part.get("subtitle_streams") or []
    if want.isdigit():
        cands = [s for s in subs_list if str(s.get("id")) == want]
    else:
        cands = [s for s in subs_list
                 if (s.get("languageTag") or "").startswith(want)
                 and s.get("codec") in tcore.TEXT_SUBS]
        cands = [s for s in cands if not tcore.sub_forced(s)] or cands
    # las PGS no se preparan ni se cachean: se queman in-stream al reproducir
    cands = [s for s in cands if (s.get("codec") or "") not in tcore.PGS_CODECS]
    if not cands:
        return {"ready": True}          # nada que preparar: a reproducir
    dur_ms = d.get("duration") or 0
    # "completa" ≈ un cue cada 2 min de metraje (pistas de créditos no pasan)
    min_cues = max(2, dur_ms // 120000)
    for s in cands:
        h = tcore.sub_cached(s)
        if h and tcore.sub_cue_count(h) >= min_cues:
            return {"ready": True}      # ya en caché (y completa)
    if want.isdigit():
        # pista exacta cacheada pero incompleta (créditos/forzada): re-extraer
        # la misma pista no va a dar más de sí; avisamos de que es parcial
        for s in cands:
            if tcore.sub_cached(s):
                return {"ready": True, "partial": True}
    key = tcore.sub_job_key(payload.rating_key, want)
    job = tcore.sub_jobs.get(key)
    if not (job and job["state"] == "running"):
        job = tcore.register_sub_job(key)
        pkey = part.get("key") or \
            f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
        src = part.get("file")
        src = src if (src and os.path.exists(src)) else f"{base}{pkey}?X-Plex-Token={tok}"
        threading.Thread(target=tcore.subs_prepare_bg,
                         args=(cands, src, min_cues, job, dur_ms / 1000),
                         daemon=True).start()
    return {"ready": False, "job": key}


@api.get("/subs/status/{key}")
def subs_status(key: str, user: User = Depends(require_user)):
    """Progreso de un prepare: {state: running|ready|error, pct: 0-100}."""
    from ..transcode import core as tcore
    if not key.isalnum():
        raise HTTPException(400, "clave inválida")
    job = tcore.sub_jobs.get(key)
    if not job:
        raise HTTPException(404, "sin trabajo")
    return {"state": job["state"], "pct": job.get("pct", 0)}


@api.get("/play/history")
def history(user: User = Depends(require_user),
            db: Session = Depends(get_session)):
    rows = db.exec(select(PlaybackSession).order_by(
        PlaybackSession.started_at.desc()).limit(30)).all()
    players_by_id = {p.id: p.name for p in db.exec(select(Player)).all()}
    return [{"title": s.title, "player": players_by_id.get(s.player_id, "?"),
             "started_at": s.started_at.isoformat(), "state": s.state,
             "via_proxy": s.via_proxy, "watch_kind": s.watch_kind,
             "show": s.show, "season": s.season, "ep": s.ep} for s in rows]


# --- URLs jugables para reproductores (sin auth, LAN) ---

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


def _range_or_full(p: Path, request: Request):
    """FileResponse no entiende Range y los <video> del navegador necesitan
    206 para poder hacer seek/avance rápido."""
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    size = p.stat().st_size
    m = _RANGE_RE.match(request.headers.get("range", ""))
    if not m or (not m.group(1) and not m.group(2)):
        return FileResponse(p, media_type=ctype, content_disposition_type="inline",
                            headers={"Accept-Ranges": "bytes"})
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:  # sufijo: últimos N bytes
        start = max(0, size - int(m.group(2)))
        end = size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    length = end - start + 1

    def gen():
        with open(p, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    return StreamingResponse(gen(), status_code=206, media_type=ctype,
                             headers={"Content-Range": f"bytes {start}-{end}/{size}",
                                      "Accept-Ranges": "bytes",
                                      "Content-Length": str(length)})


def _norm_cmd_file(p: Path, mode: str, start: float = 0.0,
                   sub_file: str | None = None,
                   aud: int | None = None, hdr: bool = False,
                   h: int = 0) -> list[str]:
    """ffmpeg (sin salida) para normalizar un fichero: aa = vídeo copiado +
    audio AAC (barato); va = re-codificar también el vídeo (HEVC etc.).
    `start` = segundos de seek: -ss antes de -i, corte por índice (mp4/mkv
    van instantáneos; contenedores sin índice decodifican hasta el punto).
    `sub_file` quema subtítulos de texto desde caché: obliga a va (el filtro
    subtitles compone: no cabe stream copy). `aud` = índice relativo de la
    pista de audio a elegir (por defecto se copian todas). `hdr` = la fuente
    es PQ/HLG: se tone-mapea a SDR (sin eso la salida conserva los tags HDR
    y en cualquier pantalla normal se ve casi negra)."""
    from ..transcode import core as tcore
    gpu = tcore.GPU.get("nvenc")
    # la altura la pide el reproductor (su perfil via ?h=); sin eso, con GPU a
    # 1080: el tone-map HDR en CPU solo mantiene el directo bajito de altura
    maxh = h or (1080 if gpu else 720)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if mode == "va" and gpu:
        cmd += ["-hwaccel", "cuda"]
    cmd += ["-i", str(p), "-map", "0:v:0", "-map",
            f"0:a:{aud}" if aud is not None else "0:a?", "-sn"]
    if mode == "va":
        vf = [f"scale=-2:'min({maxh},ih)'"]
        if hdr:
            # después del scale: el pipeline float de la wiki en 4K desangra
            # hasta una CPU con GPU; en la altura de salida es calderilla
            vf += tcore.TONEMAP_VF
        if sub_file:
            # tras -ss en la entrada los PTS salen rebasados a ~0 pero el SRT
            # conserva sus tiempos absolutos: desplazamos la línea de tiempo
            # para el filtro y la devolvemos justo después (como el proxy Plex)
            if start > 0:
                vf.append(f"setpts=PTS+{start:.3f}/TB")
            vf += ["format=yuv420p", f"subtitles=filename={sub_file}"]
            if start > 0:
                vf.append(f"setpts=PTS-{start:.3f}/TB")
        else:
            # siempre a 8 bits: una fuente de 10 (HEVC Main10) saldría en
            # h264 High10 y el hardware tonto lo demuxea pero no lo pinta:
            # pantalla negra con el reproductor en «playing»
            vf.append("format=yuv420p")
        if gpu:
            cmd += ["-vf", ",".join(vf), "-c:v", "h264_nvenc", "-preset", "p4",
                    "-rc", "vbr", "-b:v", config.VB]
        else:
            cmd += ["-vf", ",".join(vf), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    else:
        cmd += ["-c:v", "copy"]
    return cmd + ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]


def _stream_ffmpeg(cmd: list[str], mime: str, headers: dict | None = None):
    """Ejecuta ffmpeg y saca su stdout por el response (cmd debe acabar en pipe:1)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def gen():
        try:
            while True:
                chunk = proc.stdout.read(1 << 16)
                if not chunk:
                    break
                yield chunk
        finally:
            _reap(proc)

    return StreamingResponse(gen(), media_type=mime, headers=headers or {})


def _reap(proc) -> None:
    """kill + wait: sin el wait el hijo se queda como zombi y, si eran ffmpeg
    a plena CPU, el scheduler los sigue contando hasta el reaper."""
    try:
        proc.kill()
        proc.wait(timeout=2)
    except Exception:
        pass


def _frag_cmd(cmd: list[str]) -> list[str]:
    return cmd + ["-f", "mp4",
                  "-movflags", "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]


def _cache_cmd(cmd: list[str]) -> list[str]:
    return cmd + ["-f", "mp4", "-movflags", "+faststart"]


@router.get("/play/cached/{key}")
def serve_cached(key: str, request: Request):
    """El frontend pregunta aquí si el remux en background ya terminó
    (206 con Range = listo y seekable; 404 = sigue el streaming original)."""
    if not key.isalnum():
        raise HTTPException(400, "clave inválida")
    p = remuxcache.cached(key)
    if not p:
        raise HTTPException(404, "sin caché")
    return _range_or_full(p, request)


def _file_sub_cached(sub_id: str) -> str | None:
    """Fichero de subtítulo en caché para un id sintético ("" si no está).
    El id ya lleva la extensión decidida al extraer (.srt/.ass): basta mirar
    qué hay en la caché con ese nombre."""
    import glob
    for x in glob.glob(os.path.join(config.CACHE_DIR, f"{sub_id}.*")):
        if os.path.getsize(x) > 0:
            return x
    return None


def _file_sub_burn(sub_id: str, p: Path):
    """Prepara el quemado de una pista de fichero: devuelve el .srt/.ass de
    caché o None si aún no está extraída (lanza la extracción en background
    para que la próxima reproducción sí la tenga — nunca hacer esperar al
    reproductor, misma política que el proxy de Plex)."""
    hit = _file_sub_cached(sub_id)
    if hit:
        return hit
    from ..preheat import _probe_subs
    from ..transcode import core as tcore
    try:
        info = _probe_subs(str(p))
    except Exception:
        return None
    track = next((t for t in info["subs"] if t["id"] == sub_id), None)
    if track:
        threading.Thread(target=tcore.extract_bg,
                         args=(track, str(p), None, info["duration"]),
                         daemon=True).start()
    return None


@router.get("/files/{source_id}/{path:path}")
def serve_file(source_id: int, path: str, request: Request, stream: str = "",
               start: float = 0, fmt: str = "mp4", sub: str = "",
               aud: int = -1, hdr: int = 0, h: int = 0,
               db: Session = Depends(get_session)):
    """Fichero de una fuente local/NFS/CIFS tal cual (direct play), con Range,
    o normalizado (?stream=aa|va) para navegadores sin el códec de turno.
    ?start=N (solo con stream) corta el fichero en N segundos: así el seek de
    aparatos tontos (Show) re-lanza el stream ya avanzado, igual que /transcode
    con Plex. Sin stream no hay corte: el Range lo maneja el propio <video>.
    ?fmt=ts saca MPEG-TS en vez de fMP4: es lo que traga el Show (los
    fragmentados con moov vacío no los digiere todo reproductor tonto).
    ?sub=id quema el subtítulo de texto cacheado de esa pista (obliga a
    re-codificar vídeo: es un transcodificado vivo, sin caché de remux).
    ?aud=N elige la pista de audio (índice relativo) y la pasa a AAC."""
    s = db.get(Source, source_id)
    if not s or s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "fuente no encontrada")
    cfg = json.loads(s.config_json or "{}")
    root = Path(cfg["path"]) if s.kind == "local" else fsutil.mount_point(s.id)
    if not fsutil.is_mounted(root) and s.kind != "local":
        raise HTTPException(502, "montaje caído")
    try:
        p = fsutil.safe_join(root, path)
    except ValueError:
        raise HTTPException(400, "ruta inválida")
    if not p.is_file():
        raise HTTPException(404, "fichero no encontrado")
    if sub and stream in ("aa", "va"):
        sub_file = _file_sub_burn(sub, p)
        cmd = _norm_cmd_file(p, "va", start, sub_file=sub_file,
                             aud=aud if aud >= 0 else None, hdr=bool(hdr), h=h)
        headers = {} if sub_file else {"X-Subs": "pending"}
        if fmt == "ts":
            return _stream_ffmpeg(cmd + ["-f", "mpegts", "pipe:1"],
                                  "video/mp2t", headers)
        return _stream_ffmpeg(_frag_cmd(cmd), "video/mp4", headers)
    if stream in ("aa", "va"):
        # elegir audio cambia el remux: cada combinación su caché
        key = remuxcache.key_for(f"file:{source_id}:{path}:{stream}:{aud}:{hdr}")
        hit = remuxcache.cached(key)
        a = aud if aud >= 0 else None
        if hit and not start and fmt != "ts":
            return _range_or_full(hit, request)   # remux listo: con seek
        # seek o primer arranque: ffmpeg corta con -ss; si el remux ya está
        # hecho se sirve desde él (mp4 limpio, corte instantáneo). El cacheo
        # en background siempre parte de cero, ignoremos start ahí. Y en TS no
        # se cachea nada: ese fichero fMP4 no lo pide jamás un aparato tonto
        # (solo se sirve con fmt!=ts) y el ffmpeg de fondo re-codificando se
        # comería el CPU/GPU que el stream en vivo necesita para mantener el 1x
        if fmt != "ts":
            remuxcache.start(key, _cache_cmd(_norm_cmd_file(p, stream, aud=a,
                                                            hdr=bool(hdr), h=h)))
        src = hit if hit else p
        cmd = _norm_cmd_file(src, stream, start, aud=a, hdr=bool(hdr), h=h)
        if fmt == "ts":
            return _stream_ffmpeg(cmd + ["-f", "mpegts", "pipe:1"], "video/mp2t")
        return _stream_ffmpeg(_frag_cmd(cmd), "video/mp4")
    return _range_or_full(p, request)


@router.get("/play/plex/{lib_id}/{rating_key}")
async def serve_plex_remux(lib_id: int, rating_key: str, request: Request,
                           audio: str = "",
                           db: Session = Depends(get_session)):
    """Remux de Plex para el navegador: vídeo copiado tal cual + audio a AAC.
    Barato (no re-codifica vídeo); mientras se remuxeaba en background no hay
    seek, y cuando el fichero está listo el frontend salta a él y lo recupera."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "librería sin conexión guardada")
    from .plex import client_id
    d = await plex.get_item(base, tok, client_id(), rating_key)
    media = (d.get("media") or [{}])[0]
    part = (media.get("parts") or [{}])[0]
    key = part.get("key") or f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
    src = f"{base}{key}?X-Plex-Token={tok}"
    streams = part.get("audio_streams") or []
    chosen = None
    if audio:
        chosen = next((s for s in streams if s.get("languageTag") == audio), None)
    if chosen is None:
        chosen = next((s for s in streams if s.get("selected") or s.get("default")),
                      streams[0] if streams else None)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning",
           "-analyzeduration", "20000000", "-probesize", "20000000",
           "-i", src, "-map", "0:v:0"]
    cmd += ["-map", f"0:{chosen['index']}"] if chosen and chosen.get("index") is not None else ["-an"]
    cmd += ["-sn", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    ckey = remuxcache.key_for(f"plex:{lib_id}:{rating_key}:{audio}")
    hit = remuxcache.cached(ckey)
    if hit:
        return _range_or_full(hit, request)
    remuxcache.start(ckey, _cache_cmd(cmd))
    return _stream_ffmpeg(_frag_cmd(cmd), "video/mp4")


@router.get("/play/darr/{source_id}/{channel_uuid}")
async def serve_darr(source_id: int, channel_uuid: str, aa: str = "",
                     vh: str = "", vb: str = "", vmr: str = "", ab: str = "",
                     db: Session = Depends(get_session)):
    """Relay del TS de Dispatcharr (exige Bearer; el reproductor no tiene).
    ?aa=1 normaliza el audio a AAC (?ab= bitrate): muchos canales emiten
    MP2/AC-3 que el navegador no decodifica y se oiría mudo.
    ?vh=N añade además re-codificar el vídeo a N px de alto con tope de
    bitrate (?vb nominal, ?vmr máximo): el TS crudo de un canal 1080p
    (~5 Mbps) desangra al Show por WiFi y el audio renquea; con 540p
    capado va limpio. Los valores vienen del darr_norm del reproductor."""
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "fuente no encontrada")
    cfg = json.loads(s.config_json or "{}")
    url = f"{cfg['url']}/proxy/ts/stream/{channel_uuid}"

    # lecturas en múltiplos de 188 (paquete TS): si un trozo acaba a mitad de
    # paquete y el pad() mete nulos justo ahí, el desmontador del navegador
    # (mpegts.js) pierde la alineación y muere con "sync_byte != 0x47" para
    # siempre. Con lecturas alineadas los nulos siempre caen entre paquetes.
    TS_CHUNK = 188 * 348  # 65424

    async def open_ts(c: httpx.AsyncClient):
        """Yielda el TS del canal. El JWT de Dispatcharr caduca a los 30 min:
        si da 401 lo refresca (persistiéndolo) y reabre una vez.
        Compartida por las dos ramas: sin esto, el navegador (aa=1) se quedaba
        mudo en cuanto el token caducaba desde el último refresco."""
        tok = cfg["token"]
        for attempt in (1, 2):
            async with c.stream("GET", url,
                                headers={"Authorization": f"Bearer {tok}"}) as r:
                if r.status_code == 200:
                    async for chunk in r.aiter_bytes(TS_CHUNK):
                        yield chunk
                    return
                if r.status_code != 401 or attempt == 2:
                    return
            try:
                with Session(engine) as d:
                    src2 = d.get(Source, source_id)
                    new_cfg = json.loads(src2.config_json)
                    tok, new_cfg = await dispatcharr.refresh_token(new_cfg)
                    src2.config_json = json.dumps(new_cfg)
                    d.commit()
            except Exception:
                return

    # Relleno nulo MPEG-TS (PID 0x1FFF): hay canales de Dispatcharr que tardan
    # 20 s o más en producir el primer byte. Si el relay no responde con datos
    # hasta que el upstream arranca, el Show (que hace play_video y espera la
    # cabecera del HTTP) se rinde antes y nunca reproduce. Con nulos intercalados
    # la respuesta y el TS empiezan al instante; el sintonizador del Show ignora
    # el PID nulo y engancha el programa cuando llega.
    NULL_TS = bytes.fromhex("471fff10") + b"\x10" * 184  # 7 packets = 1316 B

    async def pad(inner, max_wait=180.0):
        """Yielda `inner`; mientras no produzca, emite nulos cada ~150 ms.
        Tras `max_wait` s SIN DATOS deja de emitir (el Show da error en vez
        de esperar eternamente): el reloj se reinicia con cada chunk — si se
        midiera desde el inicio de la sesión, cualquier hueco normal de las
        ráfagas de Dispatcharr mataría el stream al cumplir max_wait.
        Los nulos solo se intercalan en frontera de paquete TS (múltiplo de
        188 del medio ya emitido): metidos a mitad de paquete, mpegts.js
        pierde la sincronía y congela para siempre."""
        queue: asyncio.Queue = asyncio.Queue()

        async def feed():
            try:
                async for chunk in inner:
                    queue.put_nowait(chunk)
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(feed())
        loop = asyncio.get_running_loop()
        last_data = loop.time()
        mod = 0   # bytes de medio emitidos módulo 188
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), 0.15)
                except asyncio.TimeoutError:
                    if loop.time() - last_data > max_wait:
                        return
                    if mod == 0:
                        yield NULL_TS
                    continue
                if item is None:
                    return
                last_data = loop.time()
                mod = (mod + len(item)) % 188
                yield item
        finally:
            task.cancel()

    if aa:
        try:
            norm = players_mod.clean_darr_norm({"vh": vh, "vb": vb,
                                                "vmr": vmr, "ab": ab})
        except ValueError as e:
            raise HTTPException(400, str(e))
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
               # sin esto ffmpeg sondea la entrada 5 s (sin emitir nada: el
               # navegador traga nulos) y luego vomita de golpe esos 5 s de
               # medios; mpegts.js se atraganta con ese patrón y congela
               # justo al acabar el volcamiento. Sonda corta = arranque ya
               "-probesize", "1M", "-analyzeduration", "500000",
               "-i", "pipe:0",
               "-map", "0:v:0", "-map", "0:a?", "-sn"]
        if norm.get("vh"):
            vmr_v = norm.get("vmr", "2600k")
            cmd += ["-vf", f"scale=-2:'min({norm['vh']},ih)',format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast",
                    "-b:v", norm.get("vb", "2200k"), "-maxrate", vmr_v,
                    "-bufsize", f"{int(vmr_v.rstrip('k')) * 2}k", "-g", "50"]
        else:
            cmd += ["-c:v", "copy"]
        cmd += ["-c:a", "aac", "-b:a", norm.get("ab", "160k"), "-ac", "2",
                "-af", "aresample=async=1:first_pts=0",
                "-f", "mpegts", "pipe:1"]
        proc = subprocess.Popen(cmd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        # contadores de flujo para diagnosticar congelados: si `in` crece pero
        # `out` no, ffmpeg se atasca; si ninguno crece, Dispatcharr dejó de dar
        flow = {"in": 0, "out": 0}
        lg = logging.getLogger("vass.darr")

        async def flowlog():
            t0 = time.time()
            try:
                while True:
                    await asyncio.sleep(5)
                    lg.warning("flujo %s t=%.0fs in=%dKB out=%dKB",
                               channel_uuid[:8], time.time() - t0,
                               flow["in"] // 1024, flow["out"] // 1024)
            except asyncio.CancelledError:
                pass

        async def pump():
            # si el upstream muere a mitad (el proveedor corta, el VPN tose),
            # reabrir un par de veces: el Show aguanta con nulos mientras y
            # el espectador no ve más que un arañazo
            try:
                for intento in (1, 2, 3):
                    try:
                        async with httpx.AsyncClient(timeout=None) as c:
                            async for chunk in open_ts(c):
                                flow["in"] += len(chunk)
                                await asyncio.to_thread(proc.stdin.write, chunk)
                        lg.warning("flujo %s: upstream EOF in=%dKB",
                                   channel_uuid[:8], flow["in"] // 1024)
                        return
                    except (BrokenPipeError, OSError) as e:
                        lg.warning("flujo %s: tubería rota (%s) in=%dKB",
                                   channel_uuid[:8], type(e).__name__, flow["in"] // 1024)
                        return   # el cliente/ffmpeg se fue: no hay a quién reabrir
                    except httpx.HTTPError as e:
                        lg.warning("flujo %s: upstream caído (%s) in=%dKB, "
                                   "reabriendo (%d/3)", channel_uuid[:8],
                                   type(e).__name__, flow["in"] // 1024, intento)
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(pump())
        flowtask = asyncio.create_task(flowlog())

        async def gen_aa():
            try:
                while True:
                    # lectura en hilo: gen_aa la consume pad() con `async for`
                    # dentro del event loop, y proc.stdout.read es bloqueante
                    chunk = await asyncio.to_thread(proc.stdout.read, 1 << 16)
                    if not chunk:
                        lg.warning("flujo %s: ffmpeg cerró out=%dKB",
                                   channel_uuid[:8], flow["out"] // 1024)
                        break
                    flow["out"] += len(chunk)
                    yield chunk
            finally:
                task.cancel()
                flowtask.cancel()
                _reap(proc)

        return StreamingResponse(pad(gen_aa()), media_type="video/mp2t")

    async def pipe():
        # el JWT puede haber caducado con el reproductor mirando: open_ts
        # refresca y reabre una vez si eso pasa
        async with httpx.AsyncClient(timeout=None) as c:
            async for chunk in open_ts(c):
                yield chunk

    return StreamingResponse(pad(pipe()), media_type="video/mp2t")


async def _darrvod_ffmpeg(db: Session, s: Source, url: str, start: int,
                          aindex: int, sindex: int = -1, vh: int = 0,
                          fmp4: int = 0, ac: int = 0, ab: str = "",
                          venc: int = 0):
    """Rama con horno del relay VOD: seek exacto (-ss antes del -i), pista de
    audio posicional elegida (o la primera) re-codificada a AAC y, si piden
    subtítulo, quemado a libass — lo que obliga a re-codificar el vídeo (copiado
    a tope de resolución si no; escalado a vh si el aparato es pequeño, como en
    el directo). Salida TS: el formato que el aparato ya digiere del directo.
    `venc=1` fuerza la re-codificación a h264 aunque no haya VS que quemar:
    es el horno seguro para códecs que el aparato no decodifica (HEVC etc.)."""
    cfg = json.loads(s.config_json or "{}")
    tok = cfg.get("token", "")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
            r = await c.get(url, headers={"Authorization": f"Bearer {tok}",
                                          "Range": "bytes=0-0"})
        if r.status_code == 401:
            tok, cfg = await dispatcharr.refresh_token(cfg)
            s.config_json = json.dumps(cfg)
            db.commit()
    except httpx.HTTPError:
        pass
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           # el índice del MKV está al final: sondeo generoso o no lo ve
           "-probesize", "30M", "-analyzeduration", "30M",
           # los proveedores X-Tream cortan la HTTP cuando les sale (límites
           # por conexión, balanceo, microcortes): sin reconnect el ffmpeg
           # moría en silencio y el aparato lo contaba como «vídeo terminado»
           "-reconnect", "1", "-reconnect_streamed", "1",
           "-reconnect_delay_max", "10"]
    if start:
        cmd += ["-ss", str(start)]
    cmd += ["-headers", f"Authorization: Bearer {tok}\r\n",
            "-i", url,
            "-map", "0:v:0",
            "-dn",     # los MKV X-Tream arrastran basura binaria que no hace falta
            *(["-map", f"0:a:{aindex}"] if aindex >= 0 else ["-map", "0:a:0?"])]
    burn_sub = None
    if sindex >= 0:
        # si la pista ya está extraída, se quema; si no, se arranca la
        # extracción en segundo plano y esta vez se sirve sin VS (una peli
        # tarda ~4 min en demuxeársele la pista: el aparato no puede esperar
        # aquí, y al siguiente seek/resume ya estará lista)
        burn_sub = darrvod.sub_cached(Path(url).name, sindex)
        if not burn_sub:
            darrvod.start_extract(s.id, url, Path(url).name, sindex, 0)
    cmd += ["-sn"]
    if burn_sub or venc:
        vf = []
        if burn_sub:
            if start:
                # tras un -ss de entrada los PTS arrancan a cero: hay que
                # correr las marcas del ASS o los VS salen desincronizados
                burn_sub = darrvod.shifted_ass(burn_sub, start)
            vf.append(f"subtitles='{burn_sub}'")
        if vh:
            vf.append(f"scale=-2:'min({vh},ih)'")
        cmd += ["-vf", ",".join([*vf, "format=yuv420p"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    else:
        cmd += ["-c:v", "copy"]
    # audio a AAC: el tope de canales (ac) y el bitrate (ab) los decide la
    # resolución según el perfil del reproductor; aquí solo se aplican,
    # validados — esta ruta la llama el aparato sin autenticación
    cmd += ["-c:a", "aac",
            "-b:a", ab if re.fullmatch(r"\d{1,6}k", ab or "") else "192k"]
    if 0 < ac <= 8:
        cmd += ["-ac", str(ac)]
    if fmp4:
        # para el navegador: fMP4 fragmentado, como el stream= de /files/
        cmd += ["-f", "mp4", "-movflags",
                "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
        mime = "video/mp4"
    else:
        cmd += ["-f", "mpegts", "pipe:1"]
        mime = "video/mp2t"
    # el stderr a la vista: la última vez que este horno murió lo hizo en
    # silencio (DEVNULL) y tardamos media mañana en encontrar el cadáver
    err: list[str] = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def drain_err():
        for ln in proc.stderr:
            err.append(ln.decode(errors="replace").rstrip())
            del err[:-8]

    threading.Thread(target=drain_err, daemon=True).start()

    async def pipe():
        try:
            while True:
                chunk = await asyncio.to_thread(proc.stdout.read, 1 << 16)
                if not chunk:
                    return
                yield chunk
        finally:
            died = proc.poll() is not None
            _reap(proc)
            if died:
                log.warning("horno darrvod acabó solo (rc=%s): %s",
                            proc.returncode, " | ".join(err[-3:])[:300])

    return StreamingResponse(pipe(), media_type=mime)


@router.get("/play/darrvod/{source_id}/{ctype}/{content_uuid}")
async def serve_darrvod(source_id: int, ctype: str, content_uuid: str,
                        request: Request, start: int = 0, dur: int = 0,
                        aindex: int = -1, sindex: int = -1, vh: int = 0,
                        norm: int = 0, oven: int = 0, fmp4: int = 0,
                        ac: int = 0, ab: str = "", venc: int = 0,
                        db: Session = Depends(get_session)):
    """Relay del proxy VOD de Dispatcharr: el reproductor solo debe ver la
    URL de VASS; el JWT (que caduca) y el 302 del proxy corren de nuestra
    cuenta. Con Range tal cual va directo (el navegador busca solo); sin él,
    si piden start, pista de audio concreta o norm, pasa por ffmpeg: -ss
    exacto, audio a AAC y vídeo copiado a TS — el formato que el aparato ya
    digiere del directo y el navegador via mpegts.js."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "tipo de VOD desconocido")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "fuente no encontrada")
    cfg = json.loads(s.config_json or "{}")
    url = f"{cfg['url']}/proxy/vod/{ctype}/{content_uuid}"

    rng = request.headers.get("range") or ""
    # «bytes=0-» no es un seek: es un aparato (los Show incluidos) pidiendo la
    # peli desde el principio; si además trae start/aindex/sindex/norm/oven,
    # manda el horno
    seek_rng = rng and not rng.startswith("bytes=0-")
    if not seek_rng and (start or aindex >= 0 or sindex >= 0 or norm or oven):
        return await _darrvod_ffmpeg(db, s, url, start, aindex, sindex,
                                      vh, fmp4, ac, ab, venc)
    hdrs = {"Authorization": f"Bearer {cfg.get('token', '')}"}
    if rng:
        hdrs["Range"] = rng

    upstream = None
    client = None
    for attempt in (1, 2):
        client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, read=None),
                                   follow_redirects=True)
        try:
            upstream = await client.send(
                client.build_request("GET", url, headers=hdrs), stream=True)
        except httpx.HTTPError:
            await client.aclose()
            raise HTTPException(502, "Dispatcharr no respondió")
        if upstream.status_code != 401:
            break
        await upstream.aclose()
        await client.aclose()
        upstream = client = None
        if attempt == 2:
            break
        try:   # JWT caducado con el reproductor mirando: refrescar y reintentar
            with Session(engine) as d:
                src2 = d.get(Source, source_id)
                new_cfg = json.loads(src2.config_json)
                tok, new_cfg = await dispatcharr.refresh_token(new_cfg)
                src2.config_json = json.dumps(new_cfg)
                d.commit()
            hdrs["Authorization"] = f"Bearer {tok}"
        except Exception:
            raise HTTPException(502, "no se pudo refrescar el token de Dispatcharr")
    if upstream is None:
        raise HTTPException(502, "Dispatcharr no respondió")
    if upstream.status_code not in (200, 206):
        code = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, f"Dispatcharr respondió {code}")

    out = {"Accept-Ranges": "bytes",
           "Content-Type": upstream.headers.get("content-type",
                                                "video/x-matroska")}
    for k, v in upstream.headers.items():
        if k.lower() in ("content-length", "content-range"):
            out[k] = v

    async def body():
        try:
            async for chunk in upstream.aiter_bytes(1 << 16):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code,
                             headers=out)


@api.get("/darrvod/{source_id}/subs/{ctype}/{content_uuid}")
async def darrvod_subs_cached(source_id: int, ctype: str, content_uuid: str,
                              user: User = Depends(require_user),
                              db: Session = Depends(get_session)):
    """Qué pistas de VS de la copia están ya extraídas (la ficha las marca
    con ✓ como con Plex). La sonda dice cuántas hay; aquí solo se mira disco."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "tipo de VOD desconocido")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "fuente no encontrada")
    pr = await darrvod.probe(db, s, ctype, content_uuid)
    if not pr:
        return {"cached": [], "partial": []}
    return {"cached": [str(x.get("id")) for i, x in enumerate(pr["subs"])
                       if darrvod.sub_cached(content_uuid, i)],
            "partial": []}


@api.post("/darrvod/{source_id}/subs/{ctype}/{content_uuid}/{sindex}")
async def darrvod_subs_prepare(source_id: int, ctype: str, content_uuid: str,
                               sindex: int, dur: int = 0,
                               user: User = Depends(require_user),
                               db: Session = Depends(get_session)):
    """Arranca (o reanuda) la extracción de una pista de VS de una copia VOD.
    Leer la pista exige demuxear la peli entera desde el proveedor (~4 min),
    así que va en segundo plano y la ficha pregunta por el progreso, igual
    que con los subtítulos de Plex."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "tipo de VOD desconocido")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "fuente no encontrada")
    url = f"{json.loads(s.config_json or '{}')['url']}/proxy/vod/{ctype}/{content_uuid}"
    key = darrvod.start_extract(source_id, url, content_uuid, sindex, dur)
    return {"job": key, "state": darrvod.sub_status(key)["state"]}


@api.get("/darrvod/subs/status/{key}")
def darrvod_subs_status(key: str, user: User = Depends(require_user)):
    """Progreso de una extracción VOD: {state: running|ready|error, pct}."""
    return darrvod.sub_status(key)


@api.get("/darrvod/{source_id}/subs/{ctype}/{content_uuid}/{sindex}/vtt")
async def darrvod_subs_vtt(source_id: int, ctype: str, content_uuid: str,
                           sindex: int, user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """El WebVTT ya extraído, para el <track> del navegador. 404 si aún se
    está extrayendo: la ficha espera al estado 'ready' antes de colgarlo."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "tipo de VOD desconocido")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "fuente no encontrada")
    vtt = Path(config.CACHE_DIR) / f"darrvod-{content_uuid}-{sindex}.vtt"
    if not (vtt.exists() and vtt.stat().st_size):
        raise HTTPException(404, "subtítulo en preparación")
    return FileResponse(vtt, media_type="text/vtt")


# --- relay de plugins ---------------------------------------------------------
# Un plugin resuelve a {url, headers} (UA/Referer que ningún reproductor puede
# poner por su cuenta). El token del relay ES la credencial: los /play/* van
# sin sesión para los aparatos tontos de la LAN. Si el origen es HLS se reescribe
# la lista para que segmentos y claves pasen también por aquí (mismo host).

def _plugin_b64u(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def _plugin_unb64u(s: str) -> str:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


def _plugin_seg_url(token: str, abs_url: str) -> str:
    # ffmpeg (y el add-on techo5 detrás) mira la extensión del path y rechaza
    # segmentos sin ella («not in allowed_segment_extensions»): le ponemos la
    # del recurso original en el path del relay. A hls.js y mpv les da igual.
    ext = urlparse(abs_url).path.lower().rsplit(".", 1)[-1]
    ext = ext if re.fullmatch(r"[a-z0-9]{1,5}", ext) else "bin"
    return f"/play/plugin/{token}/seg.{ext}?u={_plugin_b64u(abs_url)}"


def _plugin_host_ok(ent: dict, u: str) -> bool:
    """El relay no es un proxy abierto: solo sirve recursos del dominio (o
    subdominios) del stream que el propio plugin resolvió."""
    try:
        h1 = urlparse(ent["url"]).hostname
        h2 = urlparse(u).hostname
    except ValueError:
        return False
    return bool(h1 and h2 and (h2 == h1 or h2.endswith("." + h1)))


def _hls_hit(line: str, idx: int, sel) -> bool:
    """¿La línea EXT-X-MEDIA es la pista pedida? Por índice en el orden del
    master (lo mismo que numeró el detail() del plugin) o por idioma."""
    if isinstance(sel, int):
        return sel == idx
    return bool(re.search(rf'\bLANGUAGE="{re.escape(str(sel))}"', line, re.I))


def _rewrite_hls(text: str, base: str, token: str, ent: dict | None = None) -> str:
    """Lista M3U8 → lista servida por nosotros: cada URI (segmento, sub-lista,
    EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA…) apunta al seg-relay con su URL absoluta.
    Si el token lleva pista elegida (audio/subs), se fuerza DEFAULT/AUTOSELECT
    en la elegida y se quita a las demás: así los reproductores tontos (y
    hls.js en su primer golpe) arrancan con el idioma pedido. Un subs «none»
    apaga los subtítulos de verdad: hay masters (RTVE) con un grupo marcado
    DEFAULT=YES que el reproductor enciende solo si no se le dice lo contrario.
    """
    lines = text.splitlines()
    subs_off = bool(ent) and ent.get("subs") == "none"
    # primera pasada: ¿la selección existe de verdad? si no, no tocamos nada
    hits = {"AUDIO": False, "SUBTITLES": False}
    if ent:
        counts = {"AUDIO": 0, "SUBTITLES": 0}
        for line in lines:
            m = re.search(r"#EXT-X-MEDIA\b.*\bTYPE=(AUDIO|SUBTITLES)", line)
            if not m:
                continue
            kind = m.group(1)
            sel = ent.get("audio" if kind == "AUDIO" else "subs")
            if sel is not None and _hls_hit(line, counts[kind], sel):
                hits[kind] = True
            counts[kind] += 1

    out = []
    counts = {"AUDIO": 0, "SUBTITLES": 0}
    for line in lines:
        s = line.strip()
        if not s:
            out.append(line)
            continue
        if s.startswith("#"):
            m = re.search(r"#EXT-X-MEDIA\b.*\bTYPE=(AUDIO|SUBTITLES)", line)
            if m and subs_off and m.group(1) == "SUBTITLES":
                # «sin subtítulos» explícito: apagamos hasta los DEFAULT=YES
                # que el origen traía puestos (si no, el player los elige solo)
                line = re.sub(r"\b(DEFAULT|AUTOSELECT)=YES", r"\1=NO", line)
            if m and ent and hits[m.group(1)]:
                sel = ent.get("audio" if m.group(1) == "AUDIO" else "subs")
                hit = _hls_hit(line, counts[m.group(1)], sel)
                line = re.sub(
                    r"\b(DEFAULT|AUTOSELECT)=(YES|NO)",
                    lambda a: f"{a.group(1)}={'YES' if hit else 'NO'}", line)
                # las pistas no por defecto suelen no declarar DEFAULT: hay que
                # escribírselo, si no nos quedamos sin ninguna por defecto
                if hit and "DEFAULT=" not in line:
                    line += ",DEFAULT=YES,AUTOSELECT=YES"
            if m:
                counts[m.group(1)] += 1
            out.append(re.sub(
                r'\bURI="([^"]+)"',
                lambda mu: 'URI="%s"' % _plugin_seg_url(token, urljoin(base, mu.group(1))),
                line))
        else:
            out.append(_plugin_seg_url(token, urljoin(base, s)))
    return "\n".join(out) + "\n"


async def _plugin_pipe(url: str, headers: dict, request: Request) -> Response:
    rng = request.headers.get("range")
    h = dict(headers)
    if rng:
        h["Range"] = rng
    client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, read=None),
                               follow_redirects=True)
    try:
        up = await client.send(client.build_request("GET", url, headers=h),
                               stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "el origen del plugin no respondió")
    if up.status_code not in (200, 206):
        code = up.status_code
        await up.aclose()
        await client.aclose()
        raise HTTPException(502, f"el origen del plugin respondió {code}")
    # aiter_bytes entrega el cuerpo DECODIFICADO: si el origen comprime, el
    # content-length (cifra comprimida) no cuadra con lo que soltamos y uvicorn
    # corta la respuesta a media — con gzip en juego, ni longitud ni rango.
    gzipped = "content-encoding" in up.headers
    resp_h = {}
    for k, v in up.headers.items():
        kl = k.lower()
        if kl in ("content-type", "accept-ranges") or (
                not gzipped and kl in ("content-length", "content-range")):
            resp_h[k] = v

    async def body():
        try:
            async for chunk in up.aiter_bytes(64 * 1024):
                yield chunk
        finally:
            await up.aclose()
            await client.aclose()

    return StreamingResponse(body(), status_code=up.status_code,
                             headers=resp_h)


async def _plugin_m3u8(url: str, headers: dict, token: str,
                       ent: dict | None = None) -> Response:
    """Lista M3U8 (maestra o de medios) traída y reescrita entera: cada URI
    pasa por el seg-relay, resuelta contra la URL final (RTVE redirige)."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0),
                                 follow_redirects=True) as client:
        try:
            r = await client.get(url, headers=headers)
        except httpx.HTTPError:
            raise HTTPException(502, "el origen del plugin no respondió")
        if r.status_code != 200:
            raise HTTPException(502, f"el origen del plugin respondió {r.status_code}")
    return Response(_rewrite_hls(r.text, str(r.url), token, ent),
                    media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "no-cache"})


def _stream_ctype(url: str) -> str:
    """MIME por extensión para los sondeos HEAD: Media Assistant y los DLNA
    deciden con eso si siquiera se molestan en pedir la URL."""
    ext = urlparse(url).path.lower().rsplit(".", 1)[-1]
    return {"m3u8": "application/vnd.apple.mpegurl", "mp3": "audio/mpeg",
            "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg",
            "mp4": "video/mp4", "mkv": "video/x-matroska",
            "ts": "video/mp2t"}.get(ext, "application/octet-stream")


@router.api_route("/play/plugin/{token}", methods=["GET", "HEAD"])
async def serve_plugin(token: str, request: Request):
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "sesión de plugin caducada: vuelve a darle a play")
    url = ent["url"]
    if request.method == "HEAD":
        # Media Assistant y los DLNA sondan con HEAD antes de jugar nada: con
        # 405 no llegan a pedir la URL (y el log queda limpio, que fue el
        # misterio de «los plugins no suenan fuera del navegador»)
        return Response(status_code=200, media_type=_stream_ctype(url))
    if urlparse(url).path.lower().endswith(".m3u8"):
        return await _plugin_m3u8(url, ent["headers"], token, ent)
    return await _plugin_pipe(url, ent["headers"], request)


@router.api_route("/play/plugin/{token}/seg", methods=["GET", "HEAD"])
@router.api_route("/play/plugin/{token}/seg.{ext}", methods=["GET", "HEAD"])
async def serve_plugin_seg(token: str, request: Request, ext: str = "", u: str = ""):
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "sesión de plugin caducada: vuelve a darle a play")
    try:
        target = _plugin_unb64u(u)
    except Exception:
        raise HTTPException(400, "recurso inválido")
    if not target.startswith(("http://", "https://")) or not _plugin_host_ok(ent, target):
        raise HTTPException(403, "recurso fuera del dominio del stream")
    if request.method == "HEAD":
        return Response(status_code=200, media_type=_stream_ctype(target))
    # las sub-listas también se reescriben: si no, sus segmentos relativos
    # resolverían contra nuestra URL de relay y se perderían
    if urlparse(target).path.lower().endswith(".m3u8"):
        return await _plugin_m3u8(target, ent["headers"], token, ent)
    return await _plugin_pipe(target, ent["headers"], request)


async def _plugin_is_ts(ent: dict) -> bool:
    """¿El HLS del plugin va en TS (directos) o en fMP4 (CMAF de VOD)? Lo
    mira ffmpeg al abrir, pero nosotros lo necesitamos antes de arrancar: el
    MP4 exige el AAC en ASC y el TS lo trae en ADTS — sin el filtro
    aac_adtstoasc el muxer aborta con «Malformed AAC bitstream». El CMAF ya
    trae ASC, y meterle el filtro lo estropearía: hay que saber, no adivinar."""
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
            r = await c.get(ent["url"], headers=ent["headers"])
            var = next((ln.strip() for ln in r.text.splitlines()
                        if ln.strip() and not ln.startswith("#")), "")
            if not var:
                return False
            if ".m3u8" not in var.lower():
                return var.split("?")[0].lower().endswith(".ts")
            r2 = await c.get(urljoin(str(r.url), var), headers=ent["headers"])
            seg = next((ln.strip() for ln in r2.text.splitlines()
                        if ln.strip() and not ln.startswith("#")), "")
            return seg.split("?")[0].lower().endswith(".ts")
    except httpx.HTTPError:
        return False


@router.api_route("/play/plugin/{token}/mp4", methods=["GET", "HEAD"])
async def serve_plugin_mp4(token: str, request: Request):
    """MP4 progresivo para aparatos tontos (Echo Show/techo5): su ffmpeg
    parsea el master del relay, pide las variantes y no pide un segmento —
    no digiere el HLS; el MP4 progresivo en cambio le va de sobra. Aquí
    ffmpeg lee nuestro propio master reescrito (la pista de audio elegida ya
    sale marcada DEFAULT, así que la selección de la ficha viaja sola) y
    copia los streams a un fMP4: el CMAF de RTVE es fMP4 (init+moof+mdat),
    no hay nada que recodificar. Los subtítulos se caen (-sn): el aparato no
    los pinta y wvtt→mp4 solo trae ruidos."""
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "sesión de plugin caducada: vuelve a darle a play")
    if request.method == "HEAD":
        return Response(status_code=200, media_type="video/mp4")
    master = f"{str(request.base_url).rstrip('/')}/play/plugin/{token}?fmt=m3u8"
    # un solo vídeo (la primera variante del master: la que RTVE recomienda,
    # y de sobra para la pantalla del aparato) y el audio elegido en la ficha
    # — el índice del token es el orden del master, que es el orden de los
    # streams que ve ffmpeg. Copiar todos los renditions sería descargarlos
    # todos y regalarle al aparato un av1 que no sabe decodificar.
    a = ent.get("audio")
    aidx = a if isinstance(a, int) else 0
    bsf = ["-bsf:a", "aac_adtstoasc"] if await _plugin_is_ts(ent) else []
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
           "-rw_timeout", "15000000", "-i", master,
           "-map", "0:v:0?", "-map", f"0:a:{aidx}?", "-sn",
           *bsf,
           "-c", "copy", "-max_interleave_delta", "0",
           # fragmentos de 1 s: con frag_keyframe miden lo que el GOP del
           # source (5 s ≈ 750 KB en la peli) y el player del add-on se
           # atraganta; cortando por duración (los cortes caen en no-keyframe,
           # legal en fMP4 para reproducción secuencial) imitamos el ritmo
           # natural de los streams que digiere bien (~150 KB/s)
           "-frag_duration", "1000000",
           "-movflags", "frag_keyframe+empty_moov+default_base_moof",
           "-f", "mp4", "pipe:1"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as e:
        raise HTTPException(500, f"ffmpeg no está disponible: {e}")

    err = bytearray()

    async def drain():
        while chunk := await proc.stderr.read(4096):
            err.extend(chunk)
            if len(err) > 8192:
                del err[:-8192]

    async def pipe():
        task = asyncio.create_task(drain())
        try:
            while chunk := await proc.stdout.read(1 << 16):
                yield chunk
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            await task
            if proc.returncode:
                log.warning("remux mp4 del relay (rc=%s): %s", proc.returncode,
                            err.decode(errors="replace")[-400:])

    return StreamingResponse(pipe(), media_type="video/mp4")
