"""F2 endpoints: players and playback.

The /api/* go with a session. /files and /play/darr go WITHOUT auth (same as
/transcode): the dumb LAN players consume them and can't send cookies or
tokens; the real protection is that it only listens on the LAN.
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
from ..playback import (_plugin_b64u, _plugin_seg_url,  # noqa: F401  (the relay's URL shape lives in the core now)
                        _plugin_unb64u)
from .. import vasspick
from .. import webplayer_status
from ..auth import require_user
from ..db import Library, PlaybackSession, Player, Source, User, engine, get_session
from .. import players as players_mod

log = logging.getLogger("vass.relay")

router = APIRouter(tags=["playback"])
api = APIRouter(prefix="/api", tags=["playback"])


# --- players ---

@api.get("/players")
async def list_players(user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    # V3 §3: one HA snapshot for the whole list, refreshed OUTSIDE the
    # serialization — never one HA request per row. If HA is down the previous
    # snapshot stays in place and each destination carries its own reason, so
    # the players that don't depend on it keep working.
    await webplayer_status.ensure_fresh()
    out = []
    for p in db.exec(select(Player).order_by(Player.id)).all():
        wp = (webplayer_status.availability(db, p)
              if p.kind == "techo5" else None)
        out.append(players_mod.player_json(p, webplayer=wp))
    return out


class PlayerIn(BaseModel):
    name: str
    kind: str = "generic"
    play_service: str = ""   # e.g. "esphome.salon_play_video"
    stop_service: str = ""
    darr_norm: dict = {}     # TV normalization; empty = profile's default
    members: list[int] = []  # only kind=group: ids of member players


class PickIn(BaseModel):
    query: str


@api.post("/players")
def add_player(payload: PlayerIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    if payload.kind not in players_mod.PROFILES:
        raise HTTPException(400, "unknown profile")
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
    # HA→VA sync (one-way, maintainer's request): the integration calls
    # here when the device is renamed in HA. «services» re-derives the
    # esphome services from the new slug (renaming changes the slug:
    # despacho_play_video → salon_play_video) so the player doesn't keep
    # pointing at the old door. No reverse sync: renaming in VA doesn't
    # touch HA.
    name: str | None = None
    services: dict[str, str] | None = None
    # per-destination webplayer opt-in (V3 §1): off by default, techo5 only.
    # It lives in config_json like the rest of the device settings, and
    # discovery never touches it (it is not a _DISC_KEYS key), so an HA
    # rename doesn't erase it.
    webplayer: bool | None = None


# keys of the «services» dict → config_json field; the service ones accept
# the bare name (esphome. gets prefixed) and the entity ones go as-is
_SVC_KEYS = {"play": "play_service", "stop": "stop_service",
             "pause": "pause_service", "resume": "resume_service",
             "volume": "volume_entity", "volume_state": "volume_state",
             "state_sensor": "state_sensor", "title_sensor": "title_sensor",
             "error_sensor": "error_sensor"}


@api.put("/players/{player_id}")
def patch_player(player_id: int, payload: PlayerPatch,
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """Advanced per-player settings (darr_norm; members in groups).
    Works for builtins too: the override lives in config_json, which
    seed_builtin doesn't touch."""
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "player not found")
    cfg = players_mod.config_of(p)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "the name cannot be empty")
        # the name comes from HA: it's recorded as ha_name so the next HA
        # rename keeps syncing (the discovery logic leaves untouched any
        # name that doesn't match the one in HA)
        p.name = name
        cfg["ha_name"] = name
    if payload.services is not None:
        bad = sorted(k for k in payload.services if k not in _SVC_KEYS)
        if bad:
            raise HTTPException(400, f"unknown services: {', '.join(bad)}")
        for k, v in payload.services.items():
            field = _SVC_KEYS[k]
            v = str(v).strip()
            if field.endswith("_service") and v and "." not in v:
                v = f"esphome.{v}"
            if v:
                cfg[field] = v
            else:
                cfg.pop(field, None)     # service retired: out, not empty
    if payload.darr_norm is not None:
        try:
            cfg["darr_norm"] = players_mod.clean_darr_norm(payload.darr_norm)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if payload.webplayer is not None:
        # the option only means something on a Show: setting it anywhere
        # else would be a dead switch pretending to work
        if p.kind != "techo5":
            raise HTTPException(400, "the webplayer option only applies to "
                                    "TECHO5 Show players")
        cfg["webplayer"] = bool(payload.webplayer)
    if payload.members is not None:
        if p.kind != "group":
            raise HTTPException(400, "only groups have members")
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
        raise HTTPException(404, "player not found")
    if p.builtin:
        raise HTTPException(400, "builtin players can't be deleted")
    from .. import hadiscover
    hadiscover.dismiss(db, p)   # if HA discovered it, never resurrect it again
    db.delete(p)
    db.commit()
    return {"ok": True}


@api.post("/players/{player_id}/pick")
async def player_pick(player_id: int, payload: PickIn,
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Touch picker: unfolds the result list on the Show (techo5-vass
    add-on). The voice flow calls it when a search yields several
    candidates; if the device lacks the add-on or it fails, ok:false and
    the voice keeps reading the list over the speaker — it never breaks
    the submission."""
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "player not found")
    q = payload.query.strip()
    if not q:
        raise HTTPException(400, "the query is missing")
    return {"ok": await vasspick.show_pick(p, q)}


@api.post("/players/scan")
async def scan_players(user: User = Depends(require_user),
                       db: Session = Depends(get_session)):
    """Immediate sweep of players in HA (without waiting for the 2-min cycle)."""
    from .. import hadiscover
    try:
        added = await hadiscover.discover(db)
    except Exception as e:                    # HA down: we count it, we don't crash
        raise HTTPException(502, f"HA doesn't respond: {e}")
    return {"ok": True, "added": added}


# --- playback ---

class PlayIn(BaseModel):
    player_id: int
    target: dict            # {kind: plex|file|darr, ...}
    audio: str = ""
    subs: str = ""
    caps: dict = {}         # codecs the browser digests (Web player)
    members: list[int] = []  # ephemeral grouping from the bar: extra
                            # players that must play at the same time
    start: int = 0          # resume from this second (0 = from scratch)
    watch_kind: str = ""    # movie | episode (for the badge)
    request_id: str = ""    # idempotency key of the logical request (§5):
                            # repeating it returns the same webplayer order
                            # instead of doubling it


@api.post("/play")
async def play(payload: PlayIn, request: Request,
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    # what the device is actually being asked for: the track-swap mystery
    # («the popup picks Original but the box keeps the muxed audio») can only
    # be closed seeing whether the relaunch arrives with the new pick
    tgt = payload.target or {}
    log.info("play: player=%s target=%s %r audio=%r subs=%r start=%s",
             payload.player_id, tgt.get("kind") or "?",
             tgt.get("ref") or tgt.get("path") or tgt.get("url") or "",
             payload.audio, payload.subs, payload.start)
    return await playback.play(db, request, user.id, payload.player_id,
                               payload.target, payload.audio, payload.subs,
                               payload.caps or None, payload.members,
                               start=max(0, int(payload.start or 0)),
                               watch_kind=payload.watch_kind,
                               request_id=payload.request_id)


class StopIn(BaseModel):
    player_id: int
    members: list[int] = []   # same: joint command to several at once
    launch_id: str = ""       # stop exactly this webplayer order (W4 §11.1)


@api.post("/debug/webplayer")
async def debug_webplayer(payload: dict, user: User = Depends(require_user)):
    """Beacon for the web player: its watchdog sends incidents here so
    freezes can be diagnosed from the server without asking the user to
    read the browser console."""
    logging.getLogger("vass.webplayer").warning("debug: %s", payload)
    return {"ok": True}


@api.post("/play/stop")
async def stop(payload: StopIn, user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return await playback.stop(db, payload.player_id, payload.members,
                               launch_id=payload.launch_id)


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
    position: int             # seconds from the item's start
    members: list[int] = []   # same
    launch_id: str = ""       # seek exactly this webplayer order (V5): the
                              # command rides to the page, no relaunch


@api.post("/play/seek")
async def seek(payload: SeekIn, request: Request,
               user: User = Depends(require_user),
               db: Session = Depends(get_session)):
    return await playback.seek(db, request, payload.player_id,
                               payload.position, payload.members,
                               launch_id=payload.launch_id)


class TracksIn(BaseModel):
    player_id: int
    audio: str = ""           # index in the announced list or language («es»)
    subs: str = ""            # same; «none» turns the subtitles off
    launch_id: str = ""       # change tracks on exactly this webplayer order


@api.post("/play/tracks")
async def tracks(payload: TracksIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """Hot audio/subtitle change on a webplayer order (V5): the command
    rides to the live page (forced Shaka selection), scoped to the order."""
    return await playback.set_tracks(db, payload.player_id, payload.audio,
                                     payload.subs, launch_id=payload.launch_id)


class VolumeIn(BaseModel):
    player_id: int
    level: float
    members: list[int] = []   # same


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
    """Subtitle preparation for a loose file: extraction is a full read
    (a long minute per network), so the dialog shows progress and waits
    instead of playing dry. Same {ready}/{job}."""
    from .. import fsutil
    from ..preheat import _probe_subs
    from ..transcode import core as tcore
    s = db.get(Source, payload.src)
    if not s or s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "source not found")
    cfg = json.loads(s.config_json or "{}")
    root = Path(cfg["path"]) if s.kind == "local" else fsutil.mount_point(s.id)
    try:
        p = fsutil.safe_join(root, payload.path)
    except ValueError:
        raise HTTPException(400, "invalid path")
    if not p.is_file():
        raise HTTPException(404, "file not found")
    try:
        info = _probe_subs(str(p))
    except Exception:
        return {"ready": True}          # no text tracks: let it play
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
    """Warms the subtitle cache before playing: extraction is a full read
    of the file (slow the first time), so the frontend shows progress and
    waits with this instead of starting without subs.
    Returns {ready} or {ready: false, job} to poll /subs/status/{job}.
    With {src, path} it's a loose file; with {lib_id, rating_key}, a Plex item."""
    from ..transcode import core as tcore
    if payload.src is not None and payload.path:
        return _prepare_file_subs(db, payload)
    if not (payload.lib_id and payload.rating_key):
        raise HTTPException(400, "lib_id+rating_key or src+path")
    lib = db.get(Library, payload.lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "library without a stored connection")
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
    # PGS aren't prepared nor cached: they're burned in-stream while playing
    cands = [s for s in cands if (s.get("codec") or "") not in tcore.PGS_CODECS]
    if not cands:
        return {"ready": True}          # nothing to prepare: let it play
    dur_ms = d.get("duration") or 0
    # "complete" ≈ one cue per 2 min of footage (credit tracks don't pass)
    min_cues = max(2, dur_ms // 120000)
    for s in cands:
        h = tcore.sub_cached(s)
        if h and tcore.sub_cue_count(h) >= min_cues:
            return {"ready": True}      # already cached (and complete)
    if want.isdigit():
        # exact track cached but incomplete (credits/forced): re-extracting
        # the same track won't give more; we flag it as partial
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
    """Progress of a prepare: {state: running|ready|error, pct: 0-100}."""
    from ..transcode import core as tcore
    if not key.isalnum():
        raise HTTPException(400, "invalid key")
    job = tcore.sub_jobs.get(key)
    if not job:
        raise HTTPException(404, "no job")
    return {"state": job["state"], "pct": job.get("pct", 0)}


# what HA's live sensor says → what the history's «Estado» may claim. A
# stored «playing» is a snapshot from launch time: the device may have
# stopped on its own long ago, so the live rows are asked of HA at read time.
# A player that doesn't answer (no sensor, HA down, entity gone) is
# «desconocido»: the list never vouches for what it can't see.
_LIVE_STATES = {"playing": "playing", "buffering": "playing",
                "loading": "playing", "paused": "paused",
                "idle": "stopped", "off": "stopped", "standby": "stopped"}


@api.get("/play/history")
async def history(user: User = Depends(require_user),
                  db: Session = Depends(get_session)):
    """Recent playbacks. Finished rows keep the state we wrote when they
    ended; a stored «playing» is checked against the player's real state in
    HA (one get_states through now_playing) so a device that stopped by
    itself doesn't keep posing as playing. «Vía» shows the source recorded
    at launch (plex, dispatcharr, local, the plugin's name); rows older
    than the column get it derived from the stored target."""
    rows = db.exec(select(PlaybackSession).order_by(
        PlaybackSession.started_at.desc()).limit(30)).all()
    players_by_id = {p.id: p.name for p in db.exec(select(Player)).all()}
    live = {e["id"]: str(e.get("state") or "")
            for e in await playback.now_playing(db)}
    out = []
    for s in rows:
        state = s.state
        if state == "playing":
            state = _LIVE_STATES.get(live.get(s.player_id, ""), "desconocido")
        source = s.source or playback.source_label(
            playback._target_from_ref(s.item_ref) or {})
        out.append({"title": s.title, "player": players_by_id.get(s.player_id, "?"),
                    "player_id": s.player_id,
                    "started_at": s.started_at.isoformat(), "state": state,
                    # what the core wrote at the end (or «playing» still): the
                    # client needs it to know a «desconocido» row is one that
                    # may be lying — and so may be worth a stop
                    "stored_state": s.state,
                    "source": source,
                    "via_proxy": s.via_proxy, "watch_kind": s.watch_kind,
                    "show": s.show, "season": s.season, "ep": s.ep})
    return out


# --- playable URLs for players (no auth, LAN) ---

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


def _range_or_full(p: Path, request: Request):
    """FileResponse doesn't understand Range and the browser's <video>
    need 206 to be able to seek/fast-forward."""
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    size = p.stat().st_size
    m = _RANGE_RE.match(request.headers.get("range", ""))
    if not m or (not m.group(1) and not m.group(2)):
        return FileResponse(p, media_type=ctype, content_disposition_type="inline",
                            headers={"Accept-Ranges": "bytes"})
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:  # suffix: last N bytes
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
    """ffmpeg (no output) to normalize a file: aa = video copied +
    AAC audio (cheap); va = re-encode the video too (HEVC etc.).
    `start` = seek seconds: -ss before -i, index-based cut (mp4/mkv are
    instant; containers without an index decode up to the point).
    `sub_file` burns text subtitles from cache: it forces va (the
    subtitles filter composes: no stream copy fits). `aud` = relative
    index of the audio track to pick (by default all are copied).
    `hdr` = the source is PQ/HLG: it gets tone-mapped to SDR (without
    that the output keeps the HDR tags and on any normal screen it looks
    nearly black)."""
    from ..transcode import core as tcore
    gpu = tcore.GPU.get("nvenc")
    # the height is requested by the player (its profile via ?h=); without
    # it, with GPU at 1080: CPU HDR tone-map only holds direct at low height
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
            # after the scale: the wiki's float pipeline in 4K bleeds even
            # a GPU'd CPU; at the output height it's pocket change
            vf += tcore.TONEMAP_VF
        if sub_file:
            # after -ss on the input the PTS come out overshot at ~0 but the
            # SRT keeps its absolute times: we shift the timeline for the
            # filter and give it back right after (like the Plex proxy)
            if start > 0:
                vf.append(f"setpts=PTS+{start:.3f}/TB")
            vf += ["format=yuv420p", f"subtitles=filename={sub_file}"]
            if start > 0:
                vf.append(f"setpts=PTS-{start:.3f}/TB")
        else:
            # always 8-bit: a 10-bit source (HEVC Main10) would come out as
            # h264 High10 and dumb hardware demuxes it but doesn't paint it:
            # black screen with the player in «playing»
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
    """Runs ffmpeg and pipes its stdout through the response (cmd must end in pipe:1)."""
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
    """kill + wait: without the wait the child stays a zombie and, if they
    were full-CPU ffmpeg, the scheduler keeps counting them until the reaper."""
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
    """The frontend asks here whether the background remux finished yet
    (206 with Range = ready and seekable; 404 = keep the original streaming)."""
    if not key.isalnum():
        raise HTTPException(400, "invalid key")
    p = remuxcache.cached(key)
    if not p:
        raise HTTPException(404, "no cache")
    return _range_or_full(p, request)


def _file_sub_cached(sub_id: str) -> str | None:
    """Subtitle file in cache for a synthetic id ("" if not there).
    The id already carries the extension decided at extraction
    (.srt/.ass): just look what's in the cache under that name."""
    import glob
    for x in glob.glob(os.path.join(config.CACHE_DIR, f"{sub_id}.*")):
        if os.path.getsize(x) > 0:
            return x
    return None


def _file_sub_burn(sub_id: str, p: Path):
    """Prepares the burn of a file track: returns the cached .srt/.ass or
    None if it isn't extracted yet (it launches the extraction in the
    background so the NEXT playback has it — never make the player wait,
    same policy as the Plex proxy)."""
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
    """File from a local/NFS/CIFS source as-is (direct play), with Range,
    or normalized (?stream=aa|va) for browsers lacking the codec in question.
    ?start=N (only with stream) cuts the file at N seconds: that way the
    seek of dumb devices (Show) relaunches the stream already advanced,
    just like /transcode with Plex. Without stream there's no cut: the
    <video> itself handles Range.
    ?fmt=ts serves MPEG-TS instead of fMP4: that's what the Show swallows
    (fragmented with empty moov isn't digested by every dumb player).
    ?sub=id burns the cached text subtitle of that track (forces video
    re-encode: it's a live transcode, no remux cache).
    ?aud=N picks the audio track (relative index) and converts it to AAC."""
    s = db.get(Source, source_id)
    if not s or s.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "source not found")
    cfg = json.loads(s.config_json or "{}")
    root = Path(cfg["path"]) if s.kind == "local" else fsutil.mount_point(s.id)
    if not fsutil.is_mounted(root) and s.kind != "local":
        raise HTTPException(502, "mount down")
    try:
        p = fsutil.safe_join(root, path)
    except ValueError:
        raise HTTPException(400, "invalid path")
    if not p.is_file():
        raise HTTPException(404, "file not found")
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
        # picking audio changes the remux: one cache entry per combination
        key = remuxcache.key_for(f"file:{source_id}:{path}:{stream}:{aud}:{hdr}")
        hit = remuxcache.cached(key)
        a = aud if aud >= 0 else None
        if hit and not start and fmt != "ts":
            return _range_or_full(hit, request)   # remux ready: with seek
        # seek or first start: ffmpeg cuts with -ss; if the remux is already
        # done it's served from it (clean mp4, instant cut). The background
        # caching always starts from zero, let's ignore start there. And in
        # TS nothing is cached: that fMP4 file is never asked for by a dumb
        # device (it's only served with fmt!=ts) and the background ffmpeg
        # re-encoding would eat the CPU/GPU the live stream needs to hold 1x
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
    """Plex remux for the browser: video copied as-is + audio to AAC.
    Cheap (no video re-encode); while it was being remuxed in the
    background there's no seek, and when the file is ready the frontend
    jumps to it and recovers it."""
    lib = db.get(Library, lib_id)
    if not lib:
        raise HTTPException(404, "library not found")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "library without a stored connection")
    from .plex import client_id
    d = await plex.get_item(base, tok, client_id(), rating_key)
    media = (d.get("media") or [{}])[0]
    part = (media.get("parts") or [{}])[0]
    key = part.get("key") or f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
    src = f"{base}{key}?X-Plex-Token={tok}"
    streams = part.get("audio_streams") or []
    chosen = None
    if audio:
        # the card asks by language, the bar's popup by Plex stream id
        chosen = next((s for s in streams
                       if s.get("languageTag") == audio
                       or str(s.get("id")) == audio), None)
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
    """Relay of Dispatcharr's TS (demands Bearer; the player doesn't have it).
    ?aa=1 normalizes the audio to AAC (?ab= bitrate): many channels broadcast
    MP2/AC-3 that the browser doesn't decode and it would be heard mute.
    ?vh=N adds re-encoding the video to N px high with a bitrate cap
    (?vb nominal, ?vmr max): the raw TS of a 1080p channel (~5 Mbps) bleeds
    the Show over WiFi and the audio limps; capped at 540p it goes clean.
    The values come from the player's darr_norm."""
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "source not found")
    cfg = json.loads(s.config_json or "{}")
    url = f"{cfg['url']}/proxy/ts/stream/{channel_uuid}"

    # reads in multiples of 188 (TS packet): if a piece ends mid-packet and
    # pad() injects nulls right there, the browser's demuxer (mpegts.js)
    # loses alignment and dies with "sync_byte != 0x47" forever. With
    # aligned reads the nulls always land between packets.
    TS_CHUNK = 188 * 348  # 65424

    async def open_ts(c: httpx.AsyncClient):
        """Yields the channel's TS. Dispatcharr's JWT expires after 30 min:
        on a 401 it refreshes it (persisting it) and reopens once.
        Shared by both branches: without this, the browser (aa=1) went
        mute as soon as the token expired since the last refresh."""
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

    # MPEG-TS null padding (PID 0x1FFF): there are Dispatcharr channels that
    # take 20 s or more to produce the first byte. If the relay doesn't
    # answer with data until the upstream starts, the Show (which does
    # play_video and waits for the HTTP header) gives up first and never
    # plays. With nulls interleaved the response and the TS start instantly;
    # the Show's tuner ignores the null PID and hooks the program when it
    # arrives.
    NULL_TS = bytes.fromhex("471fff10") + b"\x10" * 184  # 7 packets = 1316 B

    async def pad(inner, max_wait=180.0):
        """Yields `inner`; while it doesn't produce, emits nulls every
        ~150 ms. After `max_wait` s WITHOUT DATA it stops emitting (the
        Show errors instead of waiting forever): the clock restarts with
        each chunk — if it were measured from the session's start, any
        normal gap in Dispatcharr's bursts would kill the stream at
        max_wait. The nulls are only interleaved at TS packet boundaries
        (multiple of 188 of the media already emitted): injected mid-
        packet, mpegts.js loses sync and freezes forever."""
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
        mod = 0   # media bytes emitted modulo 188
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
               # without this ffmpeg probes the input for 5 s (emitting
               # nothing: the browser swallows nulls) and then vomits those
               # 5 s of media in one gulp; mpegts.js chokes on that pattern
               # and freezes right after the dump ends. Short probe =
               # instant start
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

        # flow counters to diagnose freezes: if `in` grows but `out` doesn't,
        # ffmpeg is stuck; if neither grows, Dispatcharr stopped feeding
        flow = {"in": 0, "out": 0}
        lg = logging.getLogger("vass.darr")

        async def flowlog():
            t0 = time.time()
            try:
                while True:
                    await asyncio.sleep(5)
                    lg.warning("stream %s t=%.0fs in=%dKB out=%dKB",
                               channel_uuid[:8], time.time() - t0,
                               flow["in"] // 1024, flow["out"] // 1024)
            except asyncio.CancelledError:
                pass

        async def pump():
            # if the upstream dies midway (the provider cuts, the VPN
            # coughs), reopen a couple of times: the Show endures with
            # nulls meanwhile and the viewer only sees a scratch
            try:
                for attempt in (1, 2, 3):
                    try:
                        async with httpx.AsyncClient(timeout=None) as c:
                            async for chunk in open_ts(c):
                                flow["in"] += len(chunk)
                                await asyncio.to_thread(proc.stdin.write, chunk)
                        lg.warning("stream %s: upstream EOF in=%dKB",
                                   channel_uuid[:8], flow["in"] // 1024)
                        return
                    except (BrokenPipeError, OSError) as e:
                        lg.warning("stream %s: broken pipe (%s) in=%dKB",
                                   channel_uuid[:8], type(e).__name__, flow["in"] // 1024)
                        return   # the client/ffmpeg left: nobody to reopen to
                    except httpx.HTTPError as e:
                        lg.warning("stream %s: upstream down (%s) in=%dKB, "
                                   "reopening (%d/3)", channel_uuid[:8],
                                   type(e).__name__, flow["in"] // 1024, attempt)
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(pump())
        flowtask = asyncio.create_task(flowlog())

        async def gen_aa():
            try:
                while True:
                    # read in a thread: gen_aa is consumed by pad() with
                    # `async for` inside the event loop, and proc.stdout.read
                    # is blocking
                    chunk = await asyncio.to_thread(proc.stdout.read, 1 << 16)
                    if not chunk:
                        lg.warning("stream %s: ffmpeg closed out=%dKB",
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
        # the JWT may have expired while the player was watching: open_ts
        # refreshes and reopens once if that happens
        async with httpx.AsyncClient(timeout=None) as c:
            async for chunk in open_ts(c):
                yield chunk

    return StreamingResponse(pad(pipe()), media_type="video/mp2t")


async def _darrvod_ffmpeg(db: Session, s: Source, url: str, start: int,
                          aindex: int, sindex: int = -1, vh: int = 0,
                          fmp4: int = 0, ac: int = 0, ab: str = "",
                          venc: int = 0):
    """Oven branch of the VOD relay: exact seek (-ss before the -i), chosen
    positional audio track (or the first one) re-encoded to AAC and, if
    asked, subtitle burned with libass — which forces re-encoding the video
    (copied at full resolution if not; scaled to vh if the device is small,
    like in live). TS output: the format the device already digests from
    live. `venc=1` forces re-encoding to h264 even with no subs to burn:
    it's the safe oven for codecs the device doesn't decode (HEVC etc.)."""
    cfg = json.loads(s.config_json or "{}")
    tok = cfg.get("token", "")

    # The preflight is the gate, not a hint: when Dispatcharr's VOD proxy is
    # down (the provider answers 403 and the proxy turns that into a 500)
    # ffmpeg dies at the first open and the player used to get a silent 200
    # with zero bytes — «no VOD plays» with nothing to show or log. A dead
    # upstream must fail loudly, like the direct branch already does.
    async def _upstream_code(token: str):
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                r = await c.get(url, headers={"Authorization": f"Bearer {token}",
                                              "Range": "bytes=0-0"})
                return r.status_code
        except httpx.HTTPError:
            return "unreachable"

    code = await _upstream_code(tok)
    if code == 401:
        # JWT expired mid-life: refresh once and ask again with the new one
        try:
            tok, cfg = await dispatcharr.refresh_token(cfg)
            s.config_json = json.dumps(cfg)
            db.commit()
        except httpx.HTTPError:
            raise HTTPException(502, "couldn't refresh the Dispatcharr token")
        code = await _upstream_code(tok)
    if code not in (200, 206):
        log.warning("darrvod oven: upstream %s answered %s for %s",
                    url, code, s.name)
        raise HTTPException(502, f"Dispatcharr VOD didn't answer ({code})")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           # the MKV's index is at the end: generous probe or it doesn't see it
           "-probesize", "30M", "-analyzeduration", "30M",
           # X-Tream providers cut the HTTP when it suits them (per-connection
           # limits, balancing, micro-cuts): without reconnect the ffmpeg died
           # silently and the device counted it as «video finished»
           "-reconnect", "1", "-reconnect_streamed", "1",
           "-reconnect_delay_max", "10"]
    if start:
        cmd += ["-ss", str(start)]
    cmd += ["-headers", f"Authorization: Bearer {tok}\r\n",
            "-i", url,
            "-map", "0:v:0",
            "-dn",     # X-Tream MKVs drag binary junk nobody needs
            *(["-map", f"0:a:{aindex}"] if aindex >= 0 else ["-map", "0:a:0?"])]
    burn_sub = None
    if sindex >= 0:
        # if the track is already extracted, it burns; if not, the extraction
        # starts in the background and this time it's served without subs (a
        # movie takes ~4 min to demux the track: the device can't wait here,
        # and by the next seek/resume it'll be ready)
        burn_sub = darrvod.sub_cached(Path(url).name, sindex)
        if not burn_sub:
            darrvod.start_extract(s.id, url, Path(url).name, sindex, 0)
    cmd += ["-sn"]
    if burn_sub or venc:
        vf = []
        if burn_sub:
            if start:
                # after an input -ss the PTS start at zero: the ASS cues must
                # be shifted or the subs come out desynchronized
                burn_sub = darrvod.shifted_ass(burn_sub, start)
            vf.append(f"subtitles='{burn_sub}'")
        if vh:
            vf.append(f"scale=-2:'min({vh},ih)'")
        cmd += ["-vf", ",".join([*vf, "format=yuv420p"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    else:
        cmd += ["-c:v", "copy"]
    # audio to AAC: the channel cap (ac) and the bitrate (ab) are decided
    # upstream according to the player's profile; here they're only applied,
    # validated — this route is called by the device without authentication
    cmd += ["-c:a", "aac",
            "-b:a", ab if re.fullmatch(r"\d{1,6}k", ab or "") else "192k"]
    if 0 < ac <= 8:
        cmd += ["-ac", str(ac)]
    if fmp4:
        # for the browser: fragmented fMP4, like /files/'s stream=
        cmd += ["-f", "mp4", "-movflags",
                "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
        mime = "video/mp4"
    else:
        cmd += ["-f", "mpegts", "pipe:1"]
        mime = "video/mp2t"
    # stderr in view: the last time this oven died it died silently
    # (DEVNULL) and it took us half a morning to find the corpse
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
                log.warning("darrvod oven ended by itself (rc=%s): %s",
                            proc.returncode, " | ".join(err[-3:])[:300])

    return StreamingResponse(pipe(), media_type=mime)


@router.get("/play/darrvod/{source_id}/{ctype}/{content_uuid}")
async def serve_darrvod(source_id: int, ctype: str, content_uuid: str,
                        request: Request, start: int = 0, dur: int = 0,
                        aindex: int = -1, sindex: int = -1, vh: int = 0,
                        norm: int = 0, oven: int = 0, fmp4: int = 0,
                        ac: int = 0, ab: str = "", venc: int = 0,
                        db: Session = Depends(get_session)):
    """Relay of Dispatcharr's VOD proxy: the player should only see VASS's
    URL; the JWT (which expires) and the proxy's 302 run on our account.
    With Range it goes straight through (the browser seeks by itself);
    without it, if start, a specific audio track or norm are asked, it goes
    through ffmpeg: exact -ss, audio to AAC and video copied to TS — the
    format the device already digests from live and the browser via
    mpegts.js."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "unknown VOD kind")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "source not found")
    cfg = json.loads(s.config_json or "{}")
    url = f"{cfg['url']}/proxy/vod/{ctype}/{content_uuid}"

    rng = request.headers.get("range") or ""
    # «bytes=0-» isn't a seek: it's a device (Shows included) asking for the
    # movie from the start; if it also brings start/aindex/sindex/norm/oven,
    # the oven rules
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
            raise HTTPException(502, "Dispatcharr didn't respond")
        if upstream.status_code != 401:
            break
        await upstream.aclose()
        await client.aclose()
        upstream = client = None
        if attempt == 2:
            break
        try:   # JWT expired while the player was watching: refresh and retry
            with Session(engine) as d:
                src2 = d.get(Source, source_id)
                new_cfg = json.loads(src2.config_json)
                tok, new_cfg = await dispatcharr.refresh_token(new_cfg)
                src2.config_json = json.dumps(new_cfg)
                d.commit()
            hdrs["Authorization"] = f"Bearer {tok}"
        except Exception:
            raise HTTPException(502, "couldn't refresh the Dispatcharr token")
    if upstream is None:
        raise HTTPException(502, "Dispatcharr didn't respond")
    if upstream.status_code not in (200, 206):
        code = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, f"Dispatcharr responded {code}")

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
    """Which of the copy's sub tracks are already extracted (the card marks
    them with ✓ like with Plex). The probe says how many there are; here we
    only look at disk."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "unknown VOD kind")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "source not found")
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
    """Launches (or resumes) the extraction of a VOD copy's sub track.
    Reading the track requires demuxing the whole movie from the provider
    (~4 min), so it goes in the background and the card polls the progress,
    same as with Plex's subtitles."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "unknown VOD kind")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "source not found")
    url = f"{json.loads(s.config_json or '{}')['url']}/proxy/vod/{ctype}/{content_uuid}"
    key = darrvod.start_extract(source_id, url, content_uuid, sindex, dur)
    return {"job": key, "state": darrvod.sub_status(key)["state"]}


@api.get("/darrvod/subs/status/{key}")
def darrvod_subs_status(key: str, user: User = Depends(require_user)):
    """Progress of a VOD extraction: {state: running|ready|error, pct}."""
    return darrvod.sub_status(key)


@api.get("/darrvod/{source_id}/subs/{ctype}/{content_uuid}/{sindex}/vtt")
async def darrvod_subs_vtt(source_id: int, ctype: str, content_uuid: str,
                           sindex: int, user: User = Depends(require_user),
                           db: Session = Depends(get_session)):
    """The already-extracted WebVTT, for the browser's <track>. 404 if it's
    still being extracted: the card waits for the 'ready' state before
    hanging it."""
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "unknown VOD kind")
    s = db.get(Source, source_id)
    if not s or s.kind != "dispatcharr":
        raise HTTPException(404, "source not found")
    vtt = Path(config.CACHE_DIR) / f"darrvod-{content_uuid}-{sindex}.vtt"
    if not (vtt.exists() and vtt.stat().st_size):
        raise HTTPException(404, "subtitle still being prepared")
    return FileResponse(vtt, media_type="text/vtt")


# --- plugin relay ----------------------------------------------------------------
# A plugin resolves to {url, headers} (UA/Referer no player can set on its
# own). The relay's token IS the credential: the /play/* go without a session
# for the dumb LAN devices. If the origin is HLS the list is rewritten so
# segments and keys also pass through here; the guard (_plugin_host_ok) lets
# through the master's domain plus whatever host the session's own playlists
# named — a CDN split like Pluto's (master on pluto.tv, segments on
# plutotv.net) rides, an unrelated host never does.

def _plugin_host_ok(ent: dict, u: str) -> bool:
    """The relay isn't an open proxy: it only serves resources from the
    domain (or subdomains) of the stream the plugin itself resolved, plus
    the hosts the session's own playlists named. Every playlist the relay
    rewrites registers its URI hosts in ent["hosts"] (see _rewrite_hls):
    Pluto's master is on ipv4.pluto.tv while its segments and AES keys live
    on siloh-ns1.plutotv.net, and the only way that CDN enters the session
    is through the plugin's own playlist — a host no playlist ever mentioned
    stays a 403."""
    try:
        h1 = urlparse(ent["url"]).hostname
        h2 = urlparse(u).hostname
    except ValueError:
        return False
    if not h2:
        return False
    if h2 in ent.get("hosts", ()):
        return True
    return bool(h1 and (h2 == h1 or h2.endswith("." + h1)))


def _hls_hit(line: str, idx: int, sel) -> bool:
    """Is this EXT-X-MEDIA line the requested track? By index in the master's
    order (what the plugin's detail() numbered) or by language."""
    if isinstance(sel, int):
        return sel == idx
    return bool(re.search(rf'\bLANGUAGE="{re.escape(str(sel))}"', line, re.I))


def _rewrite_hls(text: str, base: str, token: str, ent: dict | None = None,
                 full: bool = False) -> str:
    """M3U8 list → list served by us: every URI (segment, sub-list,
    EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA…) points at the seg-relay with its
    absolute URL. If the token carries a chosen track (audio/subs),
    DEFAULT/AUTOSELECT is forced on the chosen one and the rivals are
    removed: dumb players (and hls.js on its first hit) then can only start
    with the requested language — and can't switch back on their own, which
    is what the web's hot swap is for. With muxed vs URI audio the chosen
    kind wins outright: pick a URI rendition and the muxed line disappears
    (so the device can't win it back), pick the muxed one and the renditions
    disappear. `full` keeps every line (the mp4 oven still maps streams by
    their master index, so it needs the full list with DEFAULT forced). A
    subs «none» really turns subtitles off: there are masters (RTVE) with a
    group marked DEFAULT=YES that the player switches on by itself unless
    told otherwise.
    """
    lines = text.splitlines()
    subs_off = bool(ent) and ent.get("subs") == "none"

    def ride(raw: str) -> str:
        """A URI inside this playlist → its seg-relay url. The playlist is
        the plugin's own word (the relay only ever fetches playlists that
        passed the guard), so the hosts its URIs name join the session's
        allow-list: segments and keys may live on another domain than the
        master (Pluto: ipv4.pluto.tv vs siloh-ns1.plutotv.net).

        A data: URI rides untouched: it is self-contained (a Widevine PSSH
        comes inline as `URI="data:text/plain;base64,…"` in Disney+'s HLS),
        and proxying it would hand the player a relay URL the relay itself
        cannot fetch — the key would never resolve and the license never be
        asked (owner capture 28-dic: black screen, no license request)."""
        if raw.startswith("data:"):
            return raw
        absu = urljoin(base, raw)
        if ent is not None:
            try:
                h = urlparse(absu).hostname
            except ValueError:
                h = None
            if h:
                ent.setdefault("hosts", set()).add(h)
        return _plugin_seg_url(token, absu)

    # first pass: does the selection actually exist? if not, we touch nothing
    hits = {"AUDIO": False, "SUBTITLES": False}
    hit_uri = {"AUDIO": False, "SUBTITLES": False}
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
                hit_uri[kind] = "URI=" in line
            counts[kind] += 1

    # plain master when nobody picked a track: RTVE-style masters ship a
    # muxed DEFAULT audio plus a pile of URI renditions (V.O., AD, five
    # subtitle languages). Dumb players (the portal) get lost in the group
    # and play the video silent, and ffmpeg opens every rendition before
    # its first segment — the Shows' 20 s probe window dies on that. With
    # no selection we strip the group and keep the muxed audio: the master
    # comes out shaped like Dispatcharr's, which every device digests.
    # Only safe when a URI-less (muxed) audio line actually exists — a
    # master whose audio lives entirely in renditions must keep them.
    lean = bool(ent) and ent.get("audio") is None and ent.get("subs") is None
    if lean:
        auds = [ln for ln in lines
                if "#EXT-X-MEDIA" in ln and "TYPE=AUDIO" in ln]
        lean = any("URI=" not in ln for ln in auds)
    # the muxed audio won the pick: its renditions leave the list (and the
    # STREAM-INF group reference with them, or dumb players hunt an empty group)
    muxed_win = (bool(ent) and hits["AUDIO"] and not hit_uri["AUDIO"]
                 and not full)

    out = []
    counts = {"AUDIO": 0, "SUBTITLES": 0}
    for line in lines:
        s = line.strip()
        if not s:
            out.append(line)
            continue
        if s.startswith("#"):
            m = re.search(r"#EXT-X-MEDIA\b.*\bTYPE=(AUDIO|SUBTITLES)", line)
            if m:
                kind = m.group(1)
                sel = ent.get("audio" if kind == "AUDIO" else "subs") if ent else None
                hit = sel is not None and _hls_hit(line, counts[kind], sel)
                if lean and (kind == "SUBTITLES" or "URI=" in line):
                    counts[kind] += 1
                    continue        # rendition with its own playlist: gone
                if ent and hits[kind] and not full:
                    if kind == "AUDIO" and hit_uri["AUDIO"] and "URI=" not in line:
                        counts[kind] += 1
                        continue    # the muxed line loses to the chosen rendition
                    if kind == "AUDIO" and not hit_uri["AUDIO"] and "URI=" in line:
                        counts[kind] += 1
                        continue    # the muxed line won: renditions gone
                    if kind == "SUBTITLES" and not hit:
                        counts[kind] += 1
                        continue    # rival subs gone: the device can't switch alone
                if subs_off and kind == "SUBTITLES":
                    # explicit «no subtitles»: we turn off even the DEFAULT=YES
                    # the origin came with (otherwise the player picks them alone)
                    line = re.sub(r"\b(DEFAULT|AUTOSELECT)=YES", r"\1=NO", line)
                if ent and hits[kind]:
                    line = re.sub(
                        r"\b(DEFAULT|AUTOSELECT)=(YES|NO)",
                        lambda a: f"{a.group(1)}={'YES' if hit else 'NO'}", line)
                    # non-default tracks often don't declare DEFAULT: it has to
                    # be written in, or we end up with none as default
                    if hit and "DEFAULT=" not in line:
                        line += ",DEFAULT=YES,AUTOSELECT=YES"
                counts[kind] += 1
            if lean and s.startswith("#EXT-X-STREAM-INF"):
                line = re.sub(r',(?:AUDIO|SUBTITLES)="[^"]*"', "", line)
            elif muxed_win and s.startswith("#EXT-X-STREAM-INF"):
                line = re.sub(r',AUDIO="[^"]*"', "", line)
            out.append(re.sub(r'\bURI="([^"]+)"',
                              lambda mu: 'URI="%s"' % ride(mu.group(1)), line))
        else:
            out.append(ride(s))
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
        raise HTTPException(502, "the plugin's origin didn't respond")
    if up.status_code not in (200, 206):
        code = up.status_code
        await up.aclose()
        await client.aclose()
        raise HTTPException(502, f"the plugin's origin responded {code}")
    # aiter_bytes hands over the DECODED body: if the origin compresses, the
    # content-length (compressed figure) doesn't add up with what we release
    # and uvicorn cuts the response midway — with gzip in play, neither
    # length nor range work.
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
                       ent: dict | None = None, full: bool = False) -> Response:
    """M3U8 list (master or media) fetched and rewritten whole: every URI
    passes through the seg-relay, resolved against the final URL (RTVE
    redirects). When the token carries a start cut, media playlists come
    trimmed to it (the DVR window minus its first `start` seconds) and the
    master carries the same cut as an EXT-X-START hint: the player — hls.js,
    the portal, or the oven's ffmpeg reading our master — starts at the
    requested point of the program without knowing about it."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0),
                                 follow_redirects=True) as client:
        try:
            r = await client.get(url, headers=headers)
        except httpx.HTTPError:
            raise HTTPException(502, "the plugin's origin didn't respond")
        if r.status_code != 200:
            raise HTTPException(502, f"the plugin's origin responded {r.status_code}")
    text = r.text
    if ent and ent.get("start"):
        if "#EXTINF" in text:
            text = playback.trim_media_playlist(text, str(r.url), int(ent["start"]),
                                                ent.setdefault("trim", {}))
        else:
            # a master can't be trimmed, but it can carry the cut: hls.js
            # prioritizes the multivariant EXT-X-START so the main, audio and
            # subtitle controllers all start at the same offset from the edge
            # (each media playlist also carries its own hint once loaded)
            text = playback.with_start_hint(text, int(ent["start"]))
    return Response(_rewrite_hls(text, str(r.url), token, ent, full=full),
                    media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "no-cache"})


def _mpd_inject_base(text: str, base: str) -> str:
    """MPD → the same MPD with a <BaseURL> as the first child of <MPD>: every
    relative reference (SegmentTemplate media/initialization, the BaseURLs
    below) then resolves against the origin's own manifest URL — the final
    one, redirects included. Shaka therefore asks for origin-absolute URLs,
    and the web player's request filter routes them back through our seg
    relay: the browser never talks to the DRM CDN cross-origin, and ours is
    the first BaseURL at the MPD level so the origin's own (if any) loses."""
    base = base.replace("&", "&amp;")   # the only escape a URL needs in XML text
    m = re.search(r"<MPD\b[^>]*?>", text)
    if not m or m.group(0).endswith("/>"):
        return text
    return text[:m.end()] + f"<BaseURL>{base}</BaseURL>" + text[m.end():]


def _mpd_label_tracks(text: str, announced: dict) -> str:
    """Dress a DASH manifest with the plugin's announced track names. Some
    origins are stingy in the manifest (HBO Max, 28-dic: audio AdaptationSets
    carry no <Label> at all, text ones wear raw codes like «es-ES Forced»)
    and Shaka then paints «Audio 1 (es)». Audio sets take the next announced
    name of their language, in announcement order; text sets only trade a
    raw-code Label for the announced name, keeping the Forced/CC hint."""
    queues: dict[str, dict[str, list[str]]] = {}
    for kind in ("audio", "subs"):
        q: dict[str, list[str]] = {}
        for e in announced.get(kind) or []:
            if e.get("name") and e.get("lang"):
                q.setdefault(e["lang"], []).append(str(e["name"]))
        queues[kind] = q
    if not queues["audio"] and not queues["subs"]:
        return text

    def esc(s: str) -> str:
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    edits: list[tuple[int, int, str]] = []
    for m in re.finditer(r"<AdaptationSet\b[^>]*>", text):
        ct = re.search(r'contentType="([^"]+)"', m.group(0))
        lang_m = re.search(r'lang="([^"]+)"', m.group(0))
        kind = {"audio": "audio", "text": "subs"}.get(ct.group(1) if ct else "")
        if not kind or not lang_m:
            continue
        lang = lang_m.group(1)
        end = text.find("</AdaptationSet>", m.end())
        if end < 0:
            continue
        body = text[m.end():end]
        lm = re.search(r"<Label[^>]*>([^<]*)</Label>", body)
        if kind == "audio":
            names = queues["audio"].get(lang)
            if not names or (lm and lm.group(1).strip()):
                continue        # nothing announced, or it already has a name
            ins = m.end()
            cps = list(re.finditer(r"</ContentProtection>", body))
            if cps:             # the schema wants Label after ContentProtection
                ins = m.end() + cps[-1].end()
            edits.append((ins, ins, f"<Label>{esc(names.pop(0))}</Label>"))
        else:
            if not lm:
                continue
            cur = lm.group(1).strip()
            if not re.fullmatch(re.escape(lang) + r"(\s+(Forced|CC))?", cur, re.I):
                continue        # already a human name
            names = queues["subs"].get(lang)
            if not names:
                continue
            suffix = " (forzada)" if re.search(r"\bForced\b", cur, re.I) else \
                     " (CC)" if re.search(r"\bCC\b", cur, re.I) else ""
            edits.append((m.end() + lm.start(1), m.end() + lm.end(1),
                          esc(names[0] + suffix)))
    for start, stop, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[stop:]
    return text


async def _plugin_mpd(url: str, headers: dict, token: str,
                      ent: dict | None = None) -> Response:
    """DASH manifest fetched and served whole: unlike HLS there's nothing to
    rewrite per-URI (the templates carry $Number$ placeholders Shaka expands
    client-side) — the trick is the injected BaseURL above, plus registering
    every host the manifest names in the session's allow-list: a DASH CDN
    split (manifest here, segments there) rides because the manifest itself
    named it, exactly like a playlist's URIs do for HLS."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0),
                                 follow_redirects=True) as client:
        try:
            r = await client.get(url, headers=headers)
        except httpx.HTTPError:
            raise HTTPException(502, "the plugin's origin didn't respond")
        if r.status_code != 200:
            raise HTTPException(502, f"the plugin's origin responded {r.status_code}")
    text = r.text
    if ent and ent.get("announced"):
        text = _mpd_label_tracks(text, ent["announced"])
    if ent is not None:
        # the hosts the stream itself named join the session's allow-list:
        # every absolute URL in the manifest, plus the final URL after
        # redirects — the manifest's host and the serving CDN are often
        # different houses (Movistar: emisiondof6.com → cdn.telefonica.com),
        # and Shaka will ask for segments where the redirect actually landed
        named = [str(r.url)]
        named += [m.group(0) for m in re.finditer(r"https?://[^\s\"'<>]+", text)]
        for raw in named:
            try:
                h = urlparse(raw).hostname
            except ValueError:
                continue
            if h:
                ent.setdefault("hosts", set()).add(h)
    return Response(_mpd_inject_base(text, str(r.url)),
                    media_type="application/dash+xml",
                    headers={"Cache-Control": "no-cache"})


def _stream_ctype(url: str) -> str:
    """MIME by extension for the HEAD probes: Media Assistant and DLNA
    decide with that whether they even bother asking for the URL."""
    ext = urlparse(url).path.lower().rsplit(".", 1)[-1]
    return {"m3u8": "application/vnd.apple.mpegurl", "mp3": "audio/mpeg",
            "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg",
            "mp4": "video/mp4", "mkv": "video/x-matroska",
            "ts": "video/mp2t", "vtt": "text/vtt",
            "mpd": "application/dash+xml", "m4s": "video/mp4",
            "ttml": "application/ttml+xml"}.get(ext, "application/octet-stream")


@router.api_route("/play/plugin/{token}", methods=["GET", "HEAD"])
async def serve_plugin(token: str, request: Request, oven: str = "",
                       start: int = 0):
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "plugin session expired: hit play again")
    url = ent["url"]
    if request.method == "HEAD":
        # Media Assistant and DLNA probe with HEAD before playing anything:
        # with a 405 they never get to ask for the URL (and the log stays
        # clean, which was the mystery of «plugins don't sound outside the
        # browser»)
        return Response(status_code=200, media_type=_stream_ctype(url))
    if urlparse(url).path.lower().endswith(".m3u8"):
        # oven=1: our own mp4 remux asks for the master — it maps streams by
        # their master index, so it gets the full rendition list (DEFAULT
        # forced) instead of the trimmed-to-the-pick one the devices see
        return await _plugin_m3u8(url, ent["headers"], token, ent,
                                  full=bool(oven))
    if urlparse(url).path.lower().endswith(".mpd"):
        # DASH (DRM plugins): served with the origin's BaseURL injected so
        # Shaka's expanded requests come back through our seg relay
        return await _plugin_mpd(url, ent["headers"], token, ent)
    # start= on the relay URL (resume, hot swap, the seek's relaunch): the
    # plugin's own relay cuts there — va-yt's media.mp4 honors it (ffmpeg
    # -ss before -i, verified 2026-12-15), so dumb devices keep their position
    if start > 0:
        url = playback._with_start(url, start)
    return await _plugin_pipe(url, ent["headers"], request)


@router.api_route("/play/plugin/{token}/seg", methods=["GET", "HEAD"])
@router.api_route("/play/plugin/{token}/seg.{ext}", methods=["GET", "HEAD"])
async def serve_plugin_seg(token: str, request: Request, ext: str = "", u: str = ""):
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "plugin session expired: hit play again")
    try:
        target = _plugin_unb64u(u)
    except Exception:
        raise HTTPException(400, "invalid resource")
    if not target.startswith(("http://", "https://")):
        raise HTTPException(403, "resource outside the stream's domain")
    # the plugin's own announced sidecars (VTT subs on a third domain) are
    # trusted: the resolve named them for this very session
    if not _plugin_host_ok(ent, target) and target not in ent.get("sidecars", ()):
        raise HTTPException(403, "resource outside the stream's domain")
    if request.method == "HEAD":
        return Response(status_code=200, media_type=_stream_ctype(target))
    # sub-lists are rewritten too: otherwise their relative segments would
    # resolve against our relay URL and get lost
    if urlparse(target).path.lower().endswith(".m3u8"):
        return await _plugin_m3u8(target, ent["headers"], token, ent)
    # a live DASH refresh (the manifest's own <Location>) rides the same seg
    # relay once the filter has rewritten it: it needs the BaseURL injection
    # too, or its relative references would resolve against our URL
    if urlparse(target).path.lower().endswith(".mpd"):
        return await _plugin_mpd(target, ent["headers"], token, ent)
    return await _plugin_pipe(target, ent["headers"], request)


@router.post("/play/plugin/{token}/license")
async def serve_plugin_license(token: str, request: Request):
    """Widevine license relay (phase-3 DRM): the CDM's binary request rides
    to the plugin's licensor with the resolve's headers (nv-authorizations
    for Movistar, whatever the next plugin declares) — the tokens never
    leave this server and Shaka only ever talks to us, same origin, no CORS.
    The licensor answers licenses as bytes and refusals as JSON with its own
    status: both pass through untouched so the player's error is the
    origin's honest one, not ours dressed up."""
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "plugin session expired: hit play again")
    lic = str(ent.get("license_url") or "")
    if not lic.startswith(("http://", "https://")):
        raise HTTPException(404, "this stream has no license server")
    body = await request.body()
    if len(body) > 1 << 20:      # a license request is a few KB; junk is junk
        raise HTTPException(413, "license request too large")
    h = dict(ent.get("headers") or {})
    h["Content-Type"] = request.headers.get("content-type") or "application/octet-stream"
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0),
                                 follow_redirects=True) as client:
        try:
            r = await client.post(lic, content=body, headers=h)
        except httpx.HTTPError:
            raise HTTPException(502, "the license server didn't respond")
    if r.status_code >= 400:
        # a refused license is the player's worst silent failure: the licensor
        # says why, so the log says it too (owner's rule: failures visible)
        log.warning("license relay: %s… -> %s: %s", lic[:70], r.status_code,
                    r.content[:240])
    return Response(content=r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type")
                    or "application/octet-stream")


@router.api_route("/play/plugin/{token}/mp4", methods=["GET", "HEAD"])
async def serve_plugin_mp4(token: str, request: Request):
    """Progressive stream for dumb devices (Echo Show/techo5): their ffmpeg
    parses the relay's master, asks for the variants and doesn't ask for a
    segment — it doesn't digest HLS. And fMP4 freezes it on the first frame:
    A/B verified 16-12 with the daemon's own play_video over a static httpd
    — the same source as fMP4 with the old oven flags (empty_moov+
    default_base_moof) sat on frame 1 for 40 s with an identical md5 dump,
    the same source as MPEG-TS moved between scenes. TS is what the Show
    digests, the same container the darrvod oven has been serving for years.
    Here ffmpeg reads our own rewritten master (the chosen audio track
    already comes marked DEFAULT, so the card's selection travels on its
    own) and COPIES the streams into TS: no bitstream filter needed — TS
    carries AAC in ADTS natively (aac_adtstoasc was for the mp4 muxer;
    mpegtsenc writes the ADTS header itself, and from a TS source it's a
    pure pass-through). Subtitles are dropped (-sn): the device doesn't
    paint them. A start cut (resume / «from the beginning») needs no -ss
    here: ffmpeg opens our relay's variant playlists, and those already
    come trimmed to the token's start. The route keeps the /mp4 name: the
    device probes the content, not the URL, and live sessions already
    launched carry this path."""
    ent = playback.plugin_relay(token)
    if not ent:
        raise HTTPException(404, "plugin session expired: hit play again")
    if request.method == "HEAD":
        return Response(status_code=200, media_type="video/mp2t")
    # oven=1: the full rendition list (this oven maps by master index); the
    # start cut still reaches ffmpeg through the trimmed variant playlists
    master = f"{str(request.base_url).rstrip('/')}/play/plugin/{token}?fmt=m3u8&oven=1"
    # a single video (the master's first variant — va-yt 0.4.4 orders the
    # master ascending so that's the low 240p the Show's CPU can actually
    # decode, and RTVE recommends first) and the audio chosen on the card —
    # the token's index is the master's order, which is the order of the
    # streams ffmpeg sees. Copying every rendition would download all of
    # them and gift the device an av1 it doesn't know how to decode.
    a = ent.get("audio")
    aidx = a if isinstance(a, int) else 0
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
           "-rw_timeout", "15000000", "-i", master,
           "-map", "0:v:0?", "-map", f"0:a:{aidx}?", "-sn",
           "-c", "copy", "-max_interleave_delta", "0",
           "-f", "mpegts", "pipe:1"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as e:
        raise HTTPException(500, f"ffmpeg is not available: {e}")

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
                log.warning("relay ts remux (rc=%s): %s", proc.returncode,
                            err.decode(errors="replace")[-400:])

    return StreamingResponse(pipe(), media_type="video/mp2t")