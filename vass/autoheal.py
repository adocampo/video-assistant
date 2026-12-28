"""Auto-remedy: when a device swallows a live stream and spits an error, VASS
relaunches it by itself already normalized — nobody has to go to the web and
hit play again.

The Show (and any device with an error sensor in HA) leaves the rejection
reason in its `error_sensor` («invalid data found when processing input»,
«there is no video in it»…). The watch job calls here every 20 s with the
states already read: if a live session gets a fresh error and the device is
not playing, we re-resolve with `force_proxy` (proxy on Plex, stream=va on
files, oven on VOD), relaunch and note a mine in landmines so next time that
combination is born already normalized and the device never sees the error.

Rules to not make a mess:
- a single repair per session (if the remedy also fails, the error is shown
  and that's it; no loops);
- never repair while the device says playing/buffering/paused/loading;
- the error sensor is sticky and repeats text, so the trigger requires the
  error to be FRESH (its `last_updated` is after the session start) or the
  device to have NEVER entered playback in this session: an old error with
  the device already playing (or one the user sent to stop after playing)
  is not ours and is not touched;
- if relaunching yields the same URL, there is nothing to fix.
"""
import json
import logging
import time
from datetime import datetime

import anyio
from sqlmodel import Session, select

from . import ha, landmines, players, playback
from .db import Library, PlaybackSession, Player, Source, engine

log = logging.getLogger("vass.autoheal")

# sessions already repaired / seen playing at least once
_healed: set[int] = set()
_seen_live: set[int] = set()
_GRACE_S = 12          # margin after play: the device buffers before failing
_LIVE = ("playing", "buffering", "paused", "loading")


async def _signature(db: Session, target: dict) -> tuple[str, str]:
    """(container, video codec) of the target, for the learned mine.
    Best effort: without data nothing is learned, but the remedy is still tried."""
    kind = target.get("kind")
    try:
        if kind == "file":
            from pathlib import Path
            from . import fsutil
            src = db.get(Source, int(target["src_id"]))
            if not src:
                return "", ""
            cfg = json.loads(src.config_json or "{}")
            root = Path(cfg["path"]) if src.kind == "local" \
                else fsutil.mount_point(src.id)
            real = fsutil.safe_join(root, str(target["path"]).strip("/"))
            av = await anyio.to_thread.run_sync(playback.probe_av, real)
            return av.get("container") or "", av.get("video") or ""
        if kind == "plex":
            from . import plex
            from .routers.plex import client_id
            lib = db.get(Library, int(target["lib_id"]))
            if not lib:
                return "", ""
            cfg = json.loads(lib.config_json or "{}")
            d = await plex.get_item(cfg["base"], cfg["access_token"],
                                    client_id(), str(target["rating_key"]))
            media = (d.get("media") or [{}])[0]
            part = (media.get("parts") or [{}])[0]
            return (players.norm_container(part.get("container") or ""),
                    media.get("videoCodec") or "")
        if kind == "darrvod":
            from . import darrvod
            src = db.get(Source, int(target["src_id"]))
            if not src:
                return "", ""
            pr = await darrvod.probe(db, src, target.get("ctype") or "movie",
                                     target["uuid"])
            return "mkv", ((pr or {}).get("video") or {}).get("codec") or ""
    except Exception:          # noqa: BLE001 — learning is optional
        pass
    return "", ""


def _live_playing() -> list[PlaybackSession]:
    """The playing sessions, read in a worker thread: when the pool is
    drained by slow requests, waiting for a connection must never freeze
    the event loop (that freeze is what took the whole site down on 28-dic).
    Plain sync def on purpose: it runs via to_thread.run_sync."""
    with Session(engine) as db:
        return db.exec(select(PlaybackSession).where(
            PlaybackSession.state == "playing")).all()


async def tick(states: dict) -> None:
    """states: entity_id → (state, attributes, last_updated), as watch builds it.
    """
    if not (ha.ha_url() and ha.ha_token()):
        return
    live = await anyio.to_thread.run_sync(_live_playing)
    ids = {s.id for s in live}
    # closed sessions: drop their history (a new session starts clean)
    _healed.intersection_update(ids)
    _seen_live.intersection_update(ids)
    if not live:
        return
    with Session(engine) as db:
        for s in live:
            p = db.get(Player, s.player_id)
            if not p or p.kind == "browser":
                continue
            cfg = players.config_of(p)
            err_ent = cfg.get("error_sensor")
            if not err_ent:
                continue       # device with no way to tell us its sorrows
            state = states.get(cfg.get("state_sensor")
                               or cfg.get("media_player_entity") or "",
                               ("", {}, ""))[0]
            err_state, _attrs, err_when = states.get(err_ent, ("", {}, ""))
            err = err_state or ""
            if state in _LIVE:
                _seen_live.add(s.id)
            if not err or s.id in _healed:
                continue
            if state in _LIVE:
                continue       # it is playing (or re-bufferizing): not a failure
            if (time.time() - s.started_at.timestamp()) < _GRACE_S:
                continue       # give it time to genuinely fail
            # is the error from this session? The sensor is sticky: either it
            # changed after start (fresh), or the device never got to play —
            # if it played and the error is old, someone stopped it and it's
            # not our business
            fresh = False
            try:
                fresh = datetime.fromisoformat(err_when) >= s.started_at
            except (TypeError, ValueError):
                pass
            if not fresh and s.id in _seen_live:
                continue
            target = playback._target_from_ref(s.item_ref or "")
            if not target or target.get("kind") not in ("plex", "file", "darrvod"):
                continue
            # note the mine before relaunching: if the remedy also fails,
            # at least next time is born normalized
            cont, vcodec = await _signature(db, target)
            landmines.learn(p.kind, cont, vcodec)
            try:
                r = await playback.resolve(db, None, target, p, "", "",
                                           None, force_proxy=True)
            except Exception as e:       # noqa: BLE001
                log.warning("autoheal «%s»: could not re-resolve (%s)",
                            s.title, e)
                _healed.add(s.id)
                continue
            if not r.get("url") or r["url"] == s.stream_url:
                _healed.add(s.id)        # it was already normalized: nothing to remedy
                continue
            if s.position_s > 30:
                r["url"] = playback._with_start(r["url"], s.position_s)
            try:
                await playback._launch_on_ha(p, r["url"], s.title,
                                             thumb=s.thumb or "",
                                             duration=s.duration_s or 0)
            except Exception as e:       # noqa: BLE001
                log.warning("autoheal «%s»: relaunch failed (%s)",
                            s.title, e)
                _healed.add(s.id)
                continue
            s.stream_url = r["url"]
            s.via_proxy = True
            db.add(s)
            db.commit()
            _healed.add(s.id)
            if s.position_s > 30:
                playback.prime_pos(p.id, s.title, s.position_s)
            log.info("autoheal: «%s» on %s failed in direct play (%s) → relaunched "
                     "normalized", s.title, p.name, err[:80])
