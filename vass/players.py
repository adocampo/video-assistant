"""Player profiles and registration of the builtins.

The profile describes what the thing can play **without going through the
proxy**: direct codecs, max width… If something doesn't fit (or specific
audio/subs are requested), the URL sent to it already comes from /transcode.
"""
import re

from sqlmodel import Session, select

from .db import Player

# ESPHome add-on implementing the touch picker (techo5-vass repo). The
# device's actions are called via `esphome.<slug>_addon_command` with
# {addon: PICK_ADDON, command: ..., args: <JSON string>}.
PICK_ADDON = "techo5-vass"

# codecs the Show (ESPHome/TECHO5) digests directly — same lists the HA
# integration uses
#
# darr_norm: how a TV channel's TS (Dispatcharr) is normalized for this
# player. vh=0 copies the video as-is; vh=N re-encodes to N px high with a
# bitrate cap (vb nominal, vmr max) — the Show over WiFi doesn't swallow the
# ~5 Mbps of a 1080p DTT broadcast and the audio stumbles. ab: AAC audio
# bitrate. Each player can override this (config_json) from the UI; the
# profile values are just the kind's default.
#
# direct_containers: containers the device can UNPACK as-is. It's not enough
# for the device to decode the codecs: Xvid inside an AVI gives the Show
# «invalid data» even though mpeg4 is on its direct-video list — the thing's
# demuxer only knows MP4/MKV/TS/HLS. Without this check, any weird container
# (avi, wmv, flv, ogm…) passes the codec filter and dies on the device.
# Empty = nothing in direct play (generic and groups).
PROFILES: dict[str, dict] = {
    "techo5": {
        "label": "TECHO5 Show",
        "direct_video": ["h264", "msmpeg4v3", "mpeg4", "mpeg2video"],
        "direct_audio": ["aac", "mp3", "ac3", "eac3"],
        "direct_containers": ["mp4", "mov", "m4v", "mkv", "ts"],
        "max_width": 1920,
        "maxh": 720,          # the proxy scales to this height if needed
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    "generic": {
        "label": "Generic",
        "direct_video": [],   # everything through the proxy
        "direct_audio": [],
        "direct_containers": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    # the SPA itself: native <video> if it fits; if not, the proxy's TS via mpegts.js
    "browser": {
        "label": "Web",
        "direct_video": ["h264", "vp9", "av1"],
        # desktop Chrome decodes ac3/eac3 (tested with DD files)
        "direct_audio": ["aac", "mp3", "opus", "vorbis", "flac", "alac",
                         "ac3", "eac3"],
        # Chrome/Chromium native demuxers (mkv is swallowed with web-native
        # codecs inside; ts is NOT: that one goes through mpegts.js, never raw)
        "direct_containers": ["mp4", "mov", "m4v", "mkv", "webm"],
        "max_width": 3840,
        "maxh": 1080,
        "darr_norm": {"vh": 0, "ab": "160k", "ac": 0},
    },
    # generic HA media_player (discovered): the URL is sent via
    # media_player.play_media. Conservative profile: only h264+aac direct,
    # the rest goes through the proxy (Plex clients and TVs digest it fine).
    "ha": {
        "label": "Home Assistant",
        "direct_video": ["h264"],
        "direct_audio": ["aac", "mp3"],
        "direct_containers": ["mp4", "mov", "m4v", "mkv"],
        "max_width": 1920,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    # screen group: doesn't play by itself, fans out to its members (each one
    # resolves with ITS profile)
    "group": {
        "label": "Group",
        "direct_video": [],
        "direct_audio": [],
        "direct_containers": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "ab": "160k", "ac": 2},
    },
}

# 8-bit 4:2:0 pix_fmts: the only thing any dumb hardware decodes.
# An h264 high10 (10-bit) passes the codec filter and comes out black or stuttering.
SAFE_PIXFMTS = {"yuv420p", "yuvj420p"}


def norm_container(fmt: str) -> str:
    """The canonical container name, whether from ffprobe («matroska,webm»,
    «mov,mp4,m4a,3gp,3g2,mj2», «mpegts») or from Plex («mkv», «mp4», «avi»).
    '' if we don't recognize it: unknown never goes in direct play."""
    f = (fmt or "").strip().lower()
    if not f or f in ("hls", "applehttp"):
        return ""          # empty or «the real container is the one behind»
    if "matroska" in f or f == "mkv":
        return "mkv"
    if f == "webm":
        return "webm"
    if f in ("mov", "m4v"):
        return f
    if f == "mp4" or f.startswith("mov,mp4"):
        return "mp4"
    if f in ("ts", "mpegts", "tsv"):
        return "ts"
    return f               # avi, wmv, flv, m2ts…: as-is, and out of the lists


def container_ok(p: Player, container: str) -> bool:
    """Does the device unpack this container as-is? Unknown = no."""
    prof = profile_of(p)
    allowed = prof.get("direct_containers")
    if allowed is None:      # old profiles without the key: don't block
        return True
    c = norm_container(container)
    return bool(c) and c in allowed

# The Show (TECHO5/ESPHome): ESPHome actions + state sensors
BUILTIN_PLAYERS = [
    # the user's tab: play() returns the URL and the SPA plays it.
    # It's the only true builtin: it doesn't live in HA, nobody can discover it.
    # ESPHome Shows are no longer here — since automatic discovery exists
    # (hadiscover) it's a perfectly normal player: if it's deleted, it gets
    # discovered again (or not, if the user dismisses it).
    {"name": "Web", "kind": "browser", "config": {}},
]


def seed_builtin(db: Session) -> None:
    """Create the builtin players if they don't exist (and refresh their
    profile if we have it out of sync with PROFILES, just in case). In existing
    ones only missing config keys are added: the user's overrides (e.g.
    darr_norm) are never overwritten."""
    import json
    for spec in BUILTIN_PLAYERS:
        prof = json.dumps(PROFILES[spec["kind"]])
        exists = db.exec(select(Player).where(
            Player.name == spec["name"], Player.builtin == True)).first()  # noqa: E712
        if not exists:
            db.add(Player(name=spec["name"], kind=spec["kind"],
                          profile_json=prof,
                          config_json=json.dumps(spec["config"]),
                          builtin=True))
        else:
            changed = exists.profile_json != prof
            if changed:
                exists.profile_json = prof
            cfg = json.loads(exists.config_json or "{}")
            for k, v in spec["config"].items():
                if k not in cfg:
                    cfg[k] = v
                    changed = True
            if changed:
                exists.config_json = json.dumps(cfg)
                db.add(exists)
    # profile_json is just the cache of the kind's profile (the user's
    # overrides live in config_json): if the profile evolves, it syncs to ALL
    # players, builtin or hand-made
    for p in db.exec(select(Player)).all():
        prof = PROFILES.get(p.kind)
        if prof:
            pj = json.dumps(prof)
            if p.profile_json != pj:
                p.profile_json = pj
                db.add(p)
    db.commit()


def profile_of(p: Player) -> dict:
    import json
    return json.loads(p.profile_json or "{}") or PROFILES.get(p.kind, PROFILES["generic"])


def config_of(p: Player) -> dict:
    import json
    return json.loads(p.config_json or "{}")


def darr_norm_of(p: Player) -> dict:
    """TV normalization for this player: the profile default overridden by
    whatever the user has set (config_json survives seed_builtin, which only
    refreshes profile_json)."""
    norm = dict(profile_of(p).get("darr_norm") or {"vh": 540, "ab": "160k"})
    norm.update(config_of(p).get("darr_norm") or {})
    return norm


def clean_darr_norm(raw: dict) -> dict:
    """Validates/sanitizes a darr_norm coming from the UI. Raises ValueError."""
    out = {}
    vh = raw.get("vh")
    if vh not in (None, ""):
        try:
            vh = int(vh)
        except (TypeError, ValueError):
            raise ValueError("vh must be a number (0 = copy video)")
        if not 0 <= vh <= 2160:
            raise ValueError("vh out of range (0–2160)")
        out["vh"] = vh
    for key in ("vb", "vmr", "ab"):
        val = raw.get(key)
        if val not in (None, ""):
            val = str(val).strip().lower()
            if not re.fullmatch(r"\d{1,6}k?", val):
                raise ValueError(f"{key} must be like 2200k")
            out[key] = val
    ac = raw.get("ac")
    if ac not in (None, ""):
        try:
            ac = int(ac)
        except (TypeError, ValueError):
            raise ValueError("ac must be a number")
        if ac not in (0, 1, 2, 6, 8):
            raise ValueError("ac must be 0 (original), 1, 2, 6 or 8")
        out["ac"] = ac
    return out


def can_direct_play(p: Player, media: dict) -> bool:
    """Does the player swallow this Media as-is? (HA-script-style decision,
    plus what the script didn't look at and we got bitten by: container,
    bit-depth and learned mines). A codec on the list is not enough: if the
    device's demuxer doesn't know the container, direct play dies on the
    device with «invalid data»."""
    from . import landmines
    prof = profile_of(p)
    part = (media.get("parts") or [{}])[0]
    container = norm_container(part.get("container") or "")
    allowed = prof.get("direct_containers")
    # without the key in the profile (old cache) we don't block: seed_builtin
    # syncs it at startup; if it's missing, classic behavior
    if allowed is not None and (not container or container not in allowed):
        return False
    vstreams = part.get("video_streams") or []
    if vstreams and (vstreams[0].get("bitDepth") or 8) > 8:
        return False       # 10-bit h264: dumb hardware doesn't swallow it
    if landmines.hit(p.kind, container, media.get("videoCodec") or ""):
        return False
    return (media.get("videoCodec") in prof["direct_video"]
            and media.get("audioCodec") in prof["direct_audio"]
            and (media.get("width") or 0) <= (prof["max_width"] or 0))


def player_json(p: Player, webplayer: dict | None = None) -> dict:
    cfg = config_of(p)
    out = {"id": p.id, "name": p.name, "kind": p.kind,
           "builtin": p.builtin, "profile": profile_of(p).get("label", p.kind),
           "darr_norm": darr_norm_of(p),
           "hidden": bool(cfg.get("hidden")),
           "supports_pause": bool(cfg.get("pause_service")),
           "supports_volume": bool(cfg.get("volume_entity")),
           # seek on externals = stop + relaunch with start= via play_service;
           # the browser handles itself in the SPA
           "supports_seek": p.kind != "browser" and bool(cfg.get("play_service"))}
    # touch picker: the door is the generic action of the techo5-vass add-on
    # (the add-on runs on the ESPHome firmware). The dedicated action
    # `<slug>_show_pick` of the core PR died when the picker became an add-on;
    # whoever calls passes {addon, command: "pick", args: <JSON string>}.
    ps = str(cfg.get("play_service") or "")
    if ps.endswith("_play_video"):
        slug = ps.split(".")[-1][:-len("_play_video")]
        out["pick_service"] = f"esphome.{slug}_addon_command"
        out["pick_addon"] = PICK_ADDON
        out["supports_pick"] = True
    if p.kind == "group":
        out["members"] = cfg.get("members", [])
    # webplayer availability summary (V3 §2): no secrets, no room names. The
    # list endpoint hands in the snapshot computed outside the serialization;
    # everywhere else a config-only summary rides along (lazy import: players
    # must not pull the HA-snapshot machinery at module load).
    if p.kind == "techo5":
        if webplayer is not None:
            out["webplayer"] = webplayer
        else:
            from . import webplayer_status
            out["webplayer"] = webplayer_status.basic(p)
    return out


def clean_members(db: Session, ids) -> list[int]:
    """Validates a group's member list. Raises ValueError."""
    out = []
    for i in ids:
        try:
            p = db.get(Player, int(i))
        except (TypeError, ValueError):
            raise ValueError("invalid member")
        if not p:
            raise ValueError(f"player {i} does not exist")
        if p.kind == "group":
            raise ValueError("a group cannot contain another group")
        out.append(int(i))
    if not out:
        raise ValueError("the group needs at least one member")
    return out
