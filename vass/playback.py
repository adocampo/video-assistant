"""F2: resolve items to a playable URL and launch players via Home Assistant.

Flow: the SPA requests play(player, target) → we resolve whether the player
can direct-play (raw Plex/file/Dispatcharr URL) or whether a proxy is needed
(/transcode or our own relay) → call_service to the player's ESPHome action
with {url, title} → a PlaybackSession is left behind.
"""
import asyncio
import base64
import glob
import json
import logging
import os
import re
import subprocess
import time
import uuid
from urllib.parse import quote, urljoin, urlparse

import httpx
from fastapi import HTTPException
from sqlmodel import Session, select

from . import casthls
from . import config, darrvod, dispatcharr, ha, landmines, players, plex, remuxcache, settings, watch, webplayer
from .db import Library, PlaybackSession, Player, Source, WebLaunch, utcnow

log = logging.getLogger("vass.playback")

# codecs the browser digests natively (desktop Chrome/Chromium)
BROWSER_SAFE_VIDEO = {"h264", "vp8", "vp9", "av1"}
BROWSER_SAFE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac", "alac",
                      "ac3", "eac3"}
# …but inside a raw MKV Chrome's demuxer ignores AC-3/E-AC3 (it digests them
# in MP4/TS): a VOD copy with those tracks in its MKV comes out mute no
# matter how "safe" the codec looks. For VOD direct play this list rules.
MKV_BROWSER_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}


def probe_av(path) -> dict:
    """File's codecs + container + duration with ffprobe:
    {video: str|None, audio: [str], width: int, height: int, duration:
     float, container: str, pix_fmt: str}. If ffprobe fails we return {}
     and assume direct (better than blocking)."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,height,pix_fmt,transfer_characteristics"
             ":format=format_name,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15)
        data = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    from .players import norm_container
    streams = data.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    auds = [s.get("codec_name") for s in streams if s.get("codec_type") == "audio"]
    try:
        dur = float(data.get("format", {}).get("duration", 0) or 0)
    except ValueError:
        dur = 0.0
    return {"video": vstream.get("codec_name"), "audio": [a for a in auds if a],
            "width": vstream.get("width") or 0,
            "height": vstream.get("height") or 0, "duration": dur,
            "container": norm_container(data.get("format", {}).get("format_name") or ""),
            "pix_fmt": vstream.get("pix_fmt") or "",
            "hdr": (vstream.get("transfer_characteristics") or "").lower()
            in ("smpte2084", "arib-std-b67")}


def vass_base(request=None) -> str:
    """Base URL the players see us with (careful: not the browser's if VASS
    is behind another host). VASS_PUBLIC_URL sets it; otherwise the
    request's."""
    if config.PUBLIC_URL:
        return config.PUBLIC_URL
    if request is not None:
        return str(request.base_url).rstrip("/")
    return "http://127.0.0.1:8098"


def stream_base(player, request) -> str:
    """Base for the stream URLs. The browser ALWAYS uses the origin it
    loaded the page with: if we give it another (PUBLIC_URL with another
    host) the stream fetch is cross-origin and the browser blocks it
    (mpegts.js dies with «Failed to fetch»). External players have no
    origin: for them PUBLIC_URL is indeed needed."""
    if player.kind == "browser" and request is not None:
        return str(request.base_url).rstrip("/")
    return vass_base(request)


# --- target resolution ---

def _tracks(audio: list[dict], subs: list[dict]) -> dict | None:
    """The hot-swap menu of a copy, in the shape the plugin relay already
    uses: {audio: [...], subs: [...]}, each entry {index, lang, name,
    default} where `index` is the value /api/play accepts for this kind
    (Plex stream id, file audio index or subtitle id, VOD track index).
    Audio is only announced when there's a real choice (more than one
    track); subs always are — off vs on is a choice too. None when there is
    nothing to switch to: the popup simply doesn't offer the change."""
    a = list(audio or [])
    s = list(subs or [])
    if len(a) < 2 and not s:
        return None
    return {"audio": a if len(a) > 1 else [], "subs": s}


async def _resolve_plex(db: Session, request, target: dict,
                        player: Player, audio: str, subs: str,
                        caps: dict | None = None,
                        force_proxy: bool = False) -> dict:
    lib = db.get(Library, int(target["lib_id"]))
    if not lib:
        raise HTTPException(404, "library not found")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        # a darr/file library answering to a plex target is the client's
        # mistake (the picker used to fall into this): say 400, not 500
        raise HTTPException(400, "library is not a Plex library")
    from .routers.plex import client_id
    d = await plex.get_item(base, tok, client_id(), str(target["rating_key"]))
    if d.get("kind") == "show":
        # «play series X» by voice: the series has no media of its own —
        # resolve to the next unwatched episode (allLeaves' chronological
        # order), and if you've watched it all, the first one
        leaves = await plex.get_all_leaves(base, tok, client_id(),
                                           str(target["rating_key"]))
        if not leaves:
            raise HTTPException(404, "the series has no episodes in Plex")
        ep = next((e for e in leaves if not e["viewCount"]), leaves[0])
        d = await plex.get_item(base, tok, client_id(), str(ep["ratingKey"]))
    medias = d.get("media") or []
    if not medias:
        raise HTTPException(404, "the item has no media")
    # like the HA script: with requested audio/subs always proxy; otherwise
    # direct if the profile allows it, else proxy with the first media.
    # force_proxy is used by seek over an item that was live (the device
    # can't jump inside the file: the proxy makes the jump with start=)
    # the player's global quality cap also proxies: a source TALLER than the
    # cap is downscaled by the transcoder (min() never upscales). vh=0 = none.
    vh = players.darr_norm_of(player).get("vh") or 0
    tall = bool(vh) and (medias[0].get("height") or 0) > vh
    want_proxy = (force_proxy or bool(audio or subs) or tall
                  or not players.can_direct_play(player, medias[0]))
    media = medias[0]
    part = (media.get("parts") or [{}])[0]
    # what the copy carries: the bar's track popup paints from this (the same
    # shape the plugin relay announces; the wire value is the Plex stream id)
    tk = _tracks(
        [{"index": str(s.get("id")),
          "lang": s.get("languageTag") or s.get("languageCode") or "",
          "name": s.get("title") or "",
          "default": bool(s.get("selected") or s.get("default"))}
         for s in part.get("audio_streams") or []],
        [{"index": str(s.get("id")),
          "lang": s.get("languageTag") or s.get("languageCode") or "",
          "name": s.get("title") or "",
          "codec": s.get("codec") or "",
          "default": bool(s.get("default"))}
         for s in part.get("subtitle_streams") or []],
    )
    tkw = {"tracks": tk} if tk else {}
    key = part.get("key") or f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
    src = f"{base}{key}?X-Plex-Token={tok}"
    title = d.get("title") or "??"
    if d.get("year"):
        title += f" ({d['year']})"
    if d.get("kind") == "episode":
        title = f"{d.get('grandparentTitle', '')} {d.get('parentTitle', '')} " \
                f"E{d.get('index')}: {d.get('title')}".strip()
    # card for the HA UI: kind, series, episode and cover art (on episodes
    # the SHOW's rules: Plex's thumb is a lone frame)
    ep = d.get("kind") == "episode"
    meta = {"watch_kind": d.get("kind") or "",
            "show": (d.get("grandparentTitle") or "") if ep else "",
            "season": d.get("parentIndex") if ep else None,
            "ep": d.get("index") if ep else None,
            "thumb": ((d.get("grandparentThumb") if ep else "")
                      or d.get("thumb") or ""),
            "lib_id": lib.id, "rating_key": str(d.get("ratingKey") or "")}
    # browser without burned subs: avoid transcode whenever we can
    if player.kind == "browser" and not subs:
        prof = players.profile_of(player)
        safe_v = set((caps or {}).get("video") or []) or set(prof.get("direct_video", []))
        safe_a = set((caps or {}).get("audio") or []) or set(prof.get("direct_audio", []))
        vcodec = media.get("videoCodec")
        streams = part.get("audio_streams") or []
        chosen = None
        if audio:
            # the card asks by language, the bar's popup by stream id
            chosen = next((s for s in streams
                           if s.get("languageTag") == audio
                           or str(s.get("id")) == audio), None)
        if chosen is None:
            chosen = next((s for s in streams if s.get("selected") or s.get("default")),
                          streams[0] if streams else None)
        acodec = (chosen or {}).get("codec")
        dur = (d.get("duration") or 0) / 1000
        # the container rules too: h264 inside an AVI isn't unpacked by
        # Chrome natively (the remux to fMP4 it does digest)
        cont = players.norm_container(part.get("container") or "")
        cont_ok = players.container_ok(player, cont) and \
            not landmines.hit(player.kind, cont, vcodec or "")
        if cont_ok and vcodec in safe_v and (acodec is None or acodec in safe_a):
            # pure direct: Plex selects the track with audioStreamID
            url = src
            if chosen and chosen.get("id"):
                url += f"&audioStreamID={chosen['id']}"
            return {"url": url, "title": title, "via": "direct", "duration": dur,
                    "meta": meta, **tkw}
        if vcodec in safe_v:
            # the video is fine but the browser doesn't digest the audio:
            # remux (video copied + AAC audio), cheap and without skips
            url = (f"{stream_base(player, request)}/play/plex/{lib.id}/{d.get('ratingKey')}"
                   f"?audio={audio}")
            return {"url": url, "title": title, "via": "remux", "duration": dur,
                    "meta": meta,
                    "cacheKey": remuxcache.key_for(f"plex:{lib.id}:{d.get('ratingKey')}:{audio}"),
                    **tkw}
    if want_proxy:
        prof = players.profile_of(player)
        # the user's quality cap wins when set; otherwise the profile's
        # ceiling (trimmed to 720 without NVENC: pure CPU doesn't keep 1080
        # in real time). The transcoder's min() never upscales a shorter source.
        from .transcode import core as tcore
        if vh:
            maxh = vh
        else:
            maxh = prof.get("maxh", 720)
            if not tcore.GPU.get("nvenc"):
                maxh = min(maxh, 720)
        url = (f"{stream_base(player, request)}/transcode?src={quote(src, safe='')}"
               f"&item={d.get('ratingKey')}&audio={audio}&subs={subs}"
               f"&maxh={maxh}&s={uuid.uuid4().hex[:8]}")
        via = "proxy"
        # warn if the requested subs aren't extracted yet: this playback will
        # go without them (they're being extracted in the background for the
        # next one)
        if subs:
            if subs.isdigit():  # exact track requested by Plex id
                pick = next((s for s in (part.get("subtitle_streams") or [])
                             if str(s.get("id")) == subs), None)
                ready = bool(pick and tcore.sub_cached(pick))
            else:
                cand = [s for s in (part.get("subtitle_streams") or [])
                        if (s.get("languageTag") or "").startswith(subs)
                        and s.get("codec") in tcore.TEXT_SUBS]
                cand = [s for s in cand if not s.get("forced")] or cand
                pick = cand[0] if cand else None
                # like pick_sub: it's enough that some cached candidate
                # looks complete (few cues = signal SRT)
                min_cues = max(10, (d.get("duration") or 0) // 120000)
                ready = any((h := tcore.sub_cached(s)) and
                            tcore.sub_cue_count(h) >= min_cues for s in cand)
            if pick and not ready:
                return {"url": url, "title": title, "via": via,
                        "duration": (d.get("duration") or 0) / 1000,
                        "meta": meta, "subsPending": True, **tkw}
    else:
        url, via = src, "direct"
    return {"url": url, "title": title, "via": via,
            "duration": (d.get("duration") or 0) / 1000, "meta": meta, **tkw}


async def _resolve_file(db: Session, request, target: dict, player: Player,
                        audio: str = "", subs: str = "",
                        caps: dict | None = None,
                        force_norm: bool = False) -> dict:
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "source not found")
    path = str(target["path"]).strip("/")
    if not path:
        raise HTTPException(400, "empty path")
    title = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    url = f"{stream_base(player, request)}/files/{src.id}/{quote(path)}"
    # ffprobe whenever we can: it gives the duration (the Show's bar needs
    # it to exist) and the codecs to decide normalization
    from pathlib import Path
    from . import fsutil
    cfg = json.loads(src.config_json or "{}")
    try:
        root = Path(cfg["path"]) if src.kind == "local" else fsutil.mount_point(src.id)
        real = fsutil.safe_join(root, path)
        av = probe_av(real)
    except (ValueError, OSError):
        real, av = None, {}
    dur = av.get("duration", 0.0)
    # what the file carries: the bar's track popup paints from this (audio
    # travels as the relative audio index, subs as the synthetic id — the
    # same values the card sends). One more ffprobe pass, cheap at home; a
    # file we can't probe simply offers no switching.
    tk = None
    if real:
        from .preheat import _probe_auds as _tk_auds, _probe_subs as _tk_subs
        try:
            _auds = [{"index": str(a["aindex"]),
                      "lang": a.get("languageTag") or "",
                      "name": a.get("title") or "",
                      "default": bool(a.get("default"))}
                     for a in _tk_auds(str(real))]
        except Exception:          # noqa: BLE001 — no probe, nothing to offer
            _auds = []
        try:
            _subs = [{"index": str(t["id"]),
                      "lang": t.get("languageTag") or "",
                      "name": t.get("title") or "",
                      "codec": t.get("codec") or "",
                      "forced": bool(t.get("forced"))}
                     for t in _tk_subs(str(real))["subs"]]
        except Exception:          # noqa: BLE001
            _subs = []
        tk = _tracks(_auds, _subs)
    tkw = {"tracks": tk} if tk else {}
    # --- requested tracks (audio by index/tag, subtitle by id/tag) ---
    # Audio and subs require going through ffmpeg: audio is re-encoded to
    # AAC and the subtitle is burned (the filter composes: no stream copy).
    from .preheat import _probe_auds, _probe_subs
    from .transcode import core as tcore
    sub_id = ""
    aud_idx = None
    if real and (subs or audio):
        try:
            tracks = _probe_subs(str(real))["subs"]
        except Exception:
            tracks = []
        if subs:
            # TEXT tracks only: PGS need the proxy's sub2video
            text = [t for t in tracks if t.get("codec") in tcore.TEXT_SUBS]
            sub_id = next((t["id"] for t in text if t["id"] == subs), "")
            if not sub_id:
                # by language: non-forced first (forced ones are usually
                # just text cards: choosing them looks like "subs that don't go")
                lang = [t for t in text
                        if (t.get("languageTag") or "").startswith(subs)]
                lang.sort(key=lambda t: bool(t.get("forced")))
                sub_id = lang[0]["id"] if lang else ""
        if audio:
            try:
                auds = _probe_auds(str(real))
            except Exception:
                auds = []
            a = next((t for t in auds if str(t["aindex"]) == audio), None)
            if not a:
                lang = [t for t in auds
                        if (t.get("languageTag") or "").startswith(audio)]
                lang.sort(key=lambda t: -bool(t.get("default")))
                a = lang[0] if lang else None
            if a:
                aud_idx = a["aindex"]
    if sub_id or aud_idx is not None:
        mode = "va" if sub_id else "aa"
        if player.kind == "browser" and mode == "aa" and av:
            safe_v = set((caps or {}).get("video") or []) or BROWSER_SAFE_VIDEO
            if av.get("video") and av["video"] not in safe_v:
                mode = "va"          # video the browser doesn't digest
        url += f"?stream={mode}&aud={-1 if aud_idx is None else aud_idx}"
        if mode == "va":
            # the oven scales to the device's profile height (not the generic
            # 1080: CPU HDR tone-map only holds direct down low)
            url += f"&h={players.profile_of(player).get('maxh') or 720}"
            if av.get("hdr"):
                url += "&hdr=1"      # the oven needs to know: without tonemap
                                     # HDR comes out pitch-black on dumb devices
        if sub_id:
            url += f"&sub={sub_id}"
        if player.kind != "browser":
            url += "&fmt=ts"         # the Show doesn't digest fragmented fMP4
        r = {"url": url, "title": title, "via": "file", "duration": dur, **tkw}
        if sub_id and not any(os.path.getsize(x) > 0 for x in glob.glob(
                os.path.join(config.CACHE_DIR, f"{sub_id}.*"))):
            r["subsPending"] = True  # not extracted yet: this time they'll go without
        return r
    # external (Show and company): if the profile doesn't digest the file's
    # codecs, or the container isn't in what the device knows how to unpack,
    # we normalize through /files/ — the same criterion as the proxy with
    # Plex, but without proxy: va re-encodes video to h264, aa only audio.
    # Always in TS: not all dumb hardware swallows fragmented fMP4.
    # Without probe (ffprobe died: NFS coughing, exotic container) direct
    # isn't played: the guaranteed h264+AAC+TS base is the only thing that
    # always goes.
    if player.kind != "browser":
        prof = players.profile_of(player)
        # the player's global quality cap: a source TALLER than the cap gets
        # downscaled through the oven (the scale filter's min() never upscales,
        # so a shorter source is left alone). vh=0 (Original) = no cap.
        vh = players.darr_norm_of(player).get("vh") or 0
        tall = bool(vh) and (av.get("height") or 0) > vh
        if not av:
            mode = "va"
        else:
            cont = av.get("container") or ""
            c_bad = (not players.container_ok(player, cont)
                     or landmines.hit(player.kind, cont, av.get("video") or ""))
            v_bad = bool(av.get("video")) and \
                av["video"] not in (prof.get("direct_video") or [])
            deep = bool(av.get("pix_fmt")) and av["pix_fmt"] not in players.SAFE_PIXFMTS
            a_bad = any(a not in (prof.get("direct_audio") or [])
                        for a in av.get("audio", []))
            wide = bool(prof.get("max_width")) and (av.get("width") or 0) > prof["max_width"]
            if not force_norm and not tall and not (v_bad or deep or c_bad or a_bad or wide):
                return {"url": url, "title": title, "via": "file", "duration": dur, **tkw}
            # va = guaranteed base (h264+AAC+TS); aa suffices if the only
            # thing failing is audio (copied video is already safe for the
            # device). A tall source always needs va: the video itself must
            # be re-encoded down to the cap.
            mode = "aa" if (a_bad and not tall and not (v_bad or deep or c_bad
                                                        or wide or force_norm)) else "va"
        url += f"?stream={mode}&fmt=ts"
        if mode == "va":
            url += f"&h={vh or (prof.get('maxh') or 720)}"
            if av.get("hdr"):
                url += "&hdr=1"      # same: /files' oven tone-maps
        return {"url": url, "title": title, "via": "file", "duration": dur, **tkw}
    # for the browser: if some codec isn't digested (DTS, MP2, HEVC…) or the
    # container isn't among the native demuxers (AVI, FLV…), we ask the
    # endpoint for a normalized stream (video copied or re-encoded)
    if player.kind == "browser" and av:
        safe_v = set((caps or {}).get("video") or []) or BROWSER_SAFE_VIDEO
        safe_a = set((caps or {}).get("audio") or []) or BROWSER_SAFE_AUDIO
        v_bad = bool(av.get("video")) and av["video"] not in safe_v
        a_bad = any(a not in safe_a for a in av.get("audio", []))
        cont = av.get("container") or ""
        c_bad = (not players.container_ok(player, cont)
                 or landmines.hit(player.kind, cont, av.get("video") or ""))
        mode = "va" if (v_bad or force_norm) else ("aa" if (a_bad or c_bad) else "")
        if mode:
            url += f"?stream={mode}"
            return {"url": url, "title": title, "via": "file", "duration": dur,
                    "cacheKey": remuxcache.key_for(f"file:{src.id}:{path}:{mode}:-1"),
                    **tkw}
    return {"url": url, "title": title, "via": "file", "duration": dur, **tkw}


async def _resolve_darr(db: Session, request, target: dict,
                        player: Player) -> dict:
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind != "dispatcharr":
        raise HTTPException(404, "dispatcharr source not found")
    cfg = json.loads(src.config_json or "{}")
    try:
        chans = await dispatcharr.list_channels(cfg["url"], cfg["token"])
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise HTTPException(502, f"Dispatcharr answered {e.response.status_code}")
        # JWT expired: refresh with the credentials and persist it
        tok, cfg = await dispatcharr.refresh_token(cfg)
        src.config_json = json.dumps(cfg)
        db.commit()
        chans = await dispatcharr.list_channels(cfg["url"], tok)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Dispatcharr doesn't respond: {e}")
    ch = next((c for c in chans if str(c["id"]) == str(target["channel_id"])), None)
    if not ch or not ch.get("uuid"):
        raise HTTPException(404, "channel not found")
    # relay through VASS: Dispatcharr's TS demands Bearer and the JWT expires;
    # the player only sees our LAN URL. Audio always goes to AAC
    # (many channels broadcast MP2/AC-3 that Chrome doesn't decode and that
    # limps on the Show in TS), and video is normalized according to the
    # player's darr_norm: the Show doesn't swallow a 1080p TDT's ~5 Mbps over
    # WiFi (audio in skips), the browser copies as-is.
    norm = players.darr_norm_of(player)
    url = (f"{stream_base(player, request)}/play/darr/{src.id}/{ch['uuid']}"
           f"?aa=1&ab={norm.get('ab', '160k')}")
    if norm.get("vh"):
        url += f"&vh={norm['vh']}"
        for k in ("vb", "vmr"):
            if norm.get(k):
                url += f"&{k}={norm[k]}"
    return {"url": url, "title": ch["name"], "via": "darr"}


def _darr_title(db: Session, target: dict) -> str:
    """What the player's header shows for a Dispatcharr copy: the voice's
    own title if it carried one, the stored TMDB card next, and only then
    the bare «VOD» — a player stuck saying VOD reads like a bug even when
    everything else worked."""
    t = str(target.get("title") or "").strip()
    if t:
        return t
    m = darrvod.meta_get(db, str(target.get("uuid") or "")) or {}
    return str(m.get("title") or "").strip() or "VOD"


async def _resolve_darr_vod(db: Session, request, target: dict,
                            player: Player, audio: str = "",
                            subs: str = "", force_norm: bool = False) -> dict:
    """Dispatcharr VOD: relay through VASS (its proxy asks for a JWT that
    expires and the player should only see our LAN URL). Direct play by
    default (the provider's MKV as-is); the relay brings in the ffmpeg oven
    when needed: seek of devices without Range, chosen audio track, or audio
    the browser doesn't decode (E-AC3/DTS)."""
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind != "dispatcharr":
        raise HTTPException(404, "dispatcharr source not found")
    ctype = target.get("ctype") or "movie"
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "unknown VOD kind")
    url = (f"{stream_base(player, request)}/play/darrvod/{src.id}/"
           f"{ctype}/{target['uuid']}")
    pr = None
    if ctype in ("movie", "episode"):
        try:
            pr = await darrvod.probe(db, src, ctype, target["uuid"])
        except Exception:          # noqa: BLE001 — no probe: direct and pray
            pr = None
    q = []
    dur = int(target.get("dur") or 0) or (pr or {}).get("duration_s", 0)
    if dur:
        q.append(f"dur={dur}")
    oven = False
    apos = None
    if audio and pr:
        # the card rules track index (darr) or language (Plex); ffmpeg maps
        # by position. If the chosen track is the default the oven isn't
        # needed: direct already plays that one
        apos = next((i for i, a in enumerate(pr["audio"])
                     if str(a.get("index")) == str(audio)
                     or a.get("languageTag") == audio), None)
        if apos is not None and not pr["audio"][apos].get("default"):
            q.append(f"aindex={apos}")
            oven = True
    if subs and pr and player.kind != "browser":
        # in the browser the subtitle travels on the side (<track> VTT, the
        # card prepares it); the dumb device receives it burned: track
        # position + normalization scale, because burning forces re-encoding
        # the video. The card rules the track id (like in Plex); the
        # language is accepted too just in case
        pos = next((i for i, x in enumerate(pr["subs"])
                    if str(x.get("id")) == str(subs)
                    or x.get("languageTag") == subs), None)
        if pos is not None:
            q.append(f"sindex={pos}")
            q.append(f"vh={players.darr_norm_of(player).get('vh') or 540}")
            oven = True
    # video the device doesn't decode (HEVC on the Show, VP9 on a
    # conservative media_player…) or learned mine: safe oven to h264 with the
    # profile's height. Without probe it isn't decided: direct and pray
    # (autoheal will pick up the body)
    if pr:
        vinfo = pr.get("video") or {}
        vcodec = vinfo.get("codec") or ""
        prof = players.profile_of(player)
        bad_v = bool(vcodec) and vcodec not in (prof.get("direct_video") or [])
        deep = bool(vinfo.get("pix_fmt")) and \
            vinfo["pix_fmt"] not in players.SAFE_PIXFMTS
        mine = bool(vcodec) and landmines.hit(player.kind, "mkv", vcodec)
        # the player's global quality cap: a source TALLER than the cap gets
        # downscaled through the oven (min() never upscales, so a shorter
        # source is left alone). vh=0 (Original) = no cap.
        vh = players.darr_norm_of(player).get("vh") or 0
        tall = bool(vh) and (vinfo.get("height") or 0) > vh
        if bad_v or deep or mine or force_norm or tall:
            oven = True
            q.append("venc=1")
            if not any(x.startswith("vh=") for x in q):
                if vh:
                    q.append(f"vh={vh}")
    # the track that will actually sound: the chosen one, if not the default,
    # and if not the first
    eff = None
    if pr and pr["audio"]:
        eff = pr["audio"][apos] if apos is not None else \
            next((a for a in pr["audio"] if a.get("default")), pr["audio"][0])
    if player.kind == "browser" and eff and eff.get("codec") not in MKV_BROWSER_AUDIO:
        q.append("norm=1")         # E-AC3/DTS (and AC-3 in MKV): oven or silence
        oven = True
    if oven:
        # the oven changes the container: the browser receives fMP4 and looks
        # for it by relaunching with start= (webplayer knows it by this marker)
        q.append("oven=1")
        if player.kind == "browser":
            q.append("fmp4=1")
        # audio channels: each player declares its cap in darr_norm
        # (ac: 0 = as-is). It's only trimmed if the source passes it, and the
        # bitrate scales with the final channels (ab is the stereo base)
        norm = players.darr_norm_of(player)
        cap = int(norm.get("ac") or 0)
        src_ch = int((eff or {}).get("channels") or 0)
        eff_ch = min(cap, src_ch) if cap and src_ch else (src_ch or cap)
        if cap and src_ch and eff_ch < src_ch:
            q.append(f"ac={eff_ch}")
        try:
            base = int(str(norm.get("ab") or "192k").lower().rstrip("k"))
        except ValueError:
            base = 192
        q.append(f"ab={base * max(1, -(-eff_ch // 2))}k")
    if q:
        url += "?" + "&".join(q)
    # the session stores this duration: without it the device's bar doesn't
    # paint the seek slider (and the resume's «remaining» comes out mute)
    #
    # what the VOD copy carries: the bar's popup paints from this. Audio
    # travels as the probe's index, subs as their id (the card's own values);
    # in the browser subs ride as a sidecar VTT (the relay extracts the
    # track), so every subtitle entry carries that sidecar's url with it.
    tk = _tracks(
        [{"index": str(a.get("index")), "lang": a.get("languageTag") or "",
          "name": a.get("title") or "", "default": bool(a.get("default"))}
         for a in (pr or {}).get("audio") or []],
        [{"index": str(x.get("id")), "lang": x.get("languageTag") or "",
          "name": x.get("title") or "", "codec": x.get("codec") or "",
          "default": bool(x.get("default")),
          "vtt": f"/api/darrvod/{src.id}/subs/{ctype}/{target['uuid']}/{pos}/vtt"}
         for pos, x in enumerate((pr or {}).get("subs") or [])],
    )
    return {"url": url, "title": _darr_title(db, target),
            "via": "darrvod", "duration": dur,
            **({"tracks": tk} if tk else {})}


async def resolve(db: Session, request, target: dict, player: Player,
                  audio: str = "", subs: str = "",
                  caps: dict | None = None, force_proxy: bool = False,
                  start: int = 0, playback_id: str = "") -> dict:
    """Playable URL for a target on a player. `force_proxy` is what autoheal
    uses after a live failure: skip direct and resolve already normalized
    (proxy on Plex, stream=va on files, oven on VOD). `start` only means
    something for plugin HLS: the relay cuts the DVR window there.
    `playback_id` (V5/P): plugin targets open through the provider's
    individual-release door when it has one."""
    kind = target.get("kind")
    if kind == "plex":
        return await _resolve_plex(db, request, target, player, audio, subs,
                                   caps, force_proxy)
    if kind == "file":
        return await _resolve_file(db, request, target, player, audio, subs,
                                   caps, force_norm=force_proxy)
    if kind == "darr":
        return await _resolve_darr(db, request, target, player)
    if kind == "darrvod":
        return await _resolve_darr_vod(db, request, target, player, audio,
                                       subs, force_norm=force_proxy)
    if kind == "plugin":
        return await _resolve_plugin(request, target, player, audio, subs,
                                     start, playback_id=playback_id)
    raise HTTPException(400, f"unknown target: {kind}")


# --- plugins: relay with headers --------------------------------------------
# A plugin resolves to {url, headers}: the player (browser or device) can't
# put headers on a stream, so we always go through our relay. The opaque
# token IS the credential (the /play/* go without session, like Dispatcharr's);
# it expires so as not to leave doors open indefinitely.

_PLUGIN_TTL = 12 * 3600          # h until a relay token expires
_PLUGIN_MAX = 200                # live tokens (newest wins)
_plugin_tokens: dict[str, dict] = {}


def _plugin_token(url: str, headers: dict, audio=None, subs=None) -> str:
    import secrets
    import time as _t
    now = _t.monotonic()
    dead = [k for k, v in _plugin_tokens.items() if now - v["ts"] > _PLUGIN_TTL]
    for k in dead:
        _plugin_tokens.pop(k, None)
    while len(_plugin_tokens) >= _PLUGIN_MAX:
        _plugin_tokens.pop(next(iter(_plugin_tokens)))
    tok = secrets.token_urlsafe(16)
    _plugin_tokens[tok] = {"url": url, "headers": headers or {}, "ts": now,
                           "audio": audio, "subs": subs}
    return tok


def plugin_relay(token: str) -> dict | None:
    """A relay token's live entry (None if it expired or never existed)."""
    import time as _t
    ent = _plugin_tokens.get(token)
    if not ent or _t.monotonic() - ent["ts"] > _PLUGIN_TTL:
        return None
    return ent


def relay_token_of(url: str) -> str:
    """The relay token carried by one of our /play/plugin URLs ('' if none)."""
    m = re.search(r"/play/plugin/([^/?#]+)", url or "")
    return m.group(1) if m else ""


def _plugin_b64u(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def _plugin_unb64u(s: str) -> str:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


def _plugin_seg_url(token: str, abs_url: str) -> str:
    # ffmpeg (and the techo5 add-on behind) looks at the path's extension
    # and rejects segments without one («not in allowed_segment
    # extensions»): we give it the original resource's extension in the
    # relay's path. hls.js and mpv don't care.
    ext = urlparse(abs_url).path.lower().rsplit(".", 1)[-1]
    ext = ext if re.fullmatch(r"[a-z0-9]{1,5}", ext) else "bin"
    return f"/play/plugin/{token}/seg.{ext}?u={_plugin_b64u(abs_url)}"


def drm_of(r: dict) -> dict | None:
    """The DRM a plugin's resolve declares (phase-3 contract, docs/plugins.md):
    `license_url` + `keySystem` together mean the stream can't be played
    without a CDM — Widevine in the browser, with the license negotiated
    through our relay (the licensor demands the resolve's headers, which
    never leave this server). Only when both are present and the license is
    a real URL: a half declaration is a plugin bug, not a contract, and we
    won't send a player down the DRM road on a maybe."""
    lic = str(r.get("license_url") or "").strip()
    ks = str(r.get("keySystem") or "").strip()
    if not lic.startswith(("http://", "https://")) or not ks:
        return None
    return {"keySystem": ks, "license_url": lic}


def sidecar_via_relay(token: str, url: str) -> str:
    """An absolute sidecar url the browser must fetch (a plugin's VTT): ride
    it through the relay — same origin as the stream, the plugin's headers
    applied — so a sidecar works whatever CORS its own server does. Core-
    relative urls (the Dispatcharr recipe) ride untouched. The plugin
    announced this url itself at resolve time, so the relay notes it: the
    seg route lets announced urls through even when they sit on another
    domain than the stream (YouTube's timedtext isn't googlevideo)."""
    if not url.startswith(("http://", "https://")):
        return url
    ent = plugin_relay(token)
    if ent is not None:
        ent.setdefault("sidecars", set()).add(url)
    return _plugin_seg_url(token, url)


# --- master parsing: announced tracks and DVR window (generic HLS) ----------
# Everything here is pure text work over the playlist, so it can be tested
# with fixture masters; the relay applies it to whatever plugin streams.

_MEDIA_ATTR_RE = re.compile(r'([A-Z0-9-]+)=(?:"([^"]*)"|([^",]*))')


def _media_attrs(line: str) -> dict:
    """The attributes of an EXT-X-MEDIA line as {NAME: value}, quoted or bare."""
    return {m.group(1): (m.group(2) if m.group(2) is not None else m.group(3))
            for m in _MEDIA_ATTR_RE.finditer(line.partition(":")[2])}


def parse_master_tracks(text: str) -> dict:
    """Master → the audio and subtitle tracks it announces (name, language,
    whether it's the muxed one and its index in the master's order: that
    index is what the card and the web send back as `audio`/`subs`)."""
    auds, subs = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("#EXT-X-MEDIA:"):
            continue
        a = _media_attrs(s)
        kind = a.get("TYPE")
        if kind not in ("AUDIO", "SUBTITLES"):
            continue
        (auds if kind == "AUDIO" else subs).append(
            {"name": a.get("NAME") or "", "lang": a.get("LANGUAGE") or "",
             "default": a.get("DEFAULT") == "YES", "uri": bool(a.get("URI"))})
    for i, x in enumerate(auds):
        x["index"] = i
    for i, x in enumerate(subs):
        x["index"] = i
    return {"audio": auds, "subs": subs}


def playlist_window_seconds(text: str) -> int:
    """Seconds a media playlist covers (sum of EXTINF): on a rolling DVR that
    is the rewind window the stream offers (segments × TARGETDURATION, but
    summing EXTINF is exact and doesn't need the tag)."""
    tot = 0.0
    for line in text.splitlines():
        m = re.match(r"#EXTINF:([\d.]+)", line.strip())
        if m:
            tot += float(m.group(1))
        elif line.startswith("#EXT-X-ENDLIST"):
            break
    return round(tot)


def playlist_is_vod(text: str) -> bool:
    """True when a media playlist announces a finished program: ENDLIST (the
    playlist has an end) or PLAYLIST-TYPE:VOD. Decided on the ORIGIN's own
    text at probe time, never on what our relay serves later: a trimmed DVR
    snapshot is finite too, and judging by the served playlist would hand
    every live direct the VOD treatment. Rolling live windows answer
    without either tag (RTVE's DVR and YouTube's live, verified 16-12)."""
    return ("#EXT-X-ENDLIST" in text
            or "#EXT-X-PLAYLIST-TYPE:VOD" in text)


def with_start_hint(text: str, n: int) -> str:
    """#EXT-X-START:TIME-OFFSET=-n after the MEDIA-SEQUENCE (or the header).
    The spec attribute is TIME-OFFSET — hls.js (1.2+), ExoPlayer and friends
    parse exactly that name and ignore anything else, so the old «OFFSET=-n»
    we used to write was decoration: live players kept syncing to the edge.
    Read at load time only, which is exactly when a trimmed snapshot needs
    it: it tells the player to begin n seconds before the edge — the cut —
    instead of jumping to the live edge."""
    if n <= 0 or "#EXT-X-START" in text:
        return text
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            lines.insert(i + 1, f"#EXT-X-START:TIME-OFFSET=-{n}")
            break
    else:
        for i, ln in enumerate(lines):
            if ln.startswith("#EXTM3U"):
                lines.insert(i + 1, f"#EXT-X-START:TIME-OFFSET=-{n}")
                break
    return "\n".join(lines) + "\n"


_with_start_tag = with_start_hint      # the trim below keeps the old name


# key under which `anchors` remembers the token's first cut, so every
# playlist sharing that sequence space starts at the same absolute segment
_SHARED_ANCHOR = "*"


def trim_media_playlist(text: str, url: str, start: int, anchors: dict) -> str:
    """Rolling DVR playlist → the same playlist starting `start` seconds
    before the live edge — the web's semantics (the card sends
    `now − program_start`, the popup the whole window). The playlist head
    already sits `window` seconds behind the edge, so the cut drops
    `window − start` seconds from its head: the segments that fit entirely
    before the cut are dropped and MEDIA-SEQUENCE is rewritten to the first
    one kept — never empty, the last segment always survives. The cut is
    anchored the first time we see each playlist (as an absolute sequence):
    as the window rolls, fewer segments fall before the anchor, so the
    stream keeps starting at the same point of the program until the origin
    itself forgets it. `anchors` (one dict per token) remembers that point.
    One cut serves the whole token: renditions (audio, subs) share the
    origin's sequence space with the video, so a rendition seen later (or
    whose window sits a segment ahead — RTVE's subs always do) anchors to
    the same absolute segment instead of computing its own. Otherwise its
    head lands a few seconds off the video's and the subtitle clock runs
    ahead of the audio — the lead the owner saw after a hot swap. A
    rendition with its own sequence space (the shared anchor falls outside
    its window) keeps its own arithmetic. A trimmed playlist is still live
    (no ENDLIST) and live players sync to the edge, so every snapshot
    carries `#EXT-X-START:TIME-OFFSET=-N` with N = min(start, window)."""
    if start <= 0 or "#EXTINF" not in text:
        return text
    start = int(start)
    window = playlist_window_seconds(text)
    if window <= 0:
        return text
    drop = max(0, window - start)
    m = re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text)
    seq = int(m.group(1)) if m else 0
    anchor = anchors.get(url)
    if anchor is None:
        nseg = sum(1 for ln in text.splitlines()
                   if re.match(r"#EXTINF:([\d.]+)", ln.strip()))
        shared = anchors.get(_SHARED_ANCHOR)
        if shared is not None and seq <= shared < seq + nseg:
            anchor = shared               # same absolute cut as the video
        else:
            cum, cut, seen = 0.0, 0, 0
            for line in text.splitlines():
                mm = re.match(r"#EXTINF:([\d.]+)", line.strip())
                if not mm:
                    continue
                seen += 1
                if seen >= nseg or cum + float(mm.group(1)) > drop:
                    break                 # this one survives (playlist not empty)
                cum += float(mm.group(1))
                cut += 1
            anchor = seq + cut
            anchors.setdefault(_SHARED_ANCHOR, anchor)
        anchors[url] = anchor
    n = min(start, window)
    if seq >= anchor:
        # nothing left to cut (or the origin already forgot the cut): the
        # snapshot still carries the hint for whoever loads it now
        return _with_start_tag(text, n)
    out, skipping, idx = [], False, -1
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"#EXTINF:([\d.]+)", s):
            idx += 1
            if seq + idx < anchor:
                skipping = True
                continue
        if skipping:
            if s and not s.startswith("#"):
                skipping = False
            continue
        if s.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            out.append(f"#EXT-X-MEDIA-SEQUENCE:{anchor}")
            continue
        out.append(line)
    return _with_start_tag("\n".join(out) + "\n", n)


def _announced_tracks(r: dict) -> dict | None:
    """The tracks a plugin's resolve() announces — `audio`/`subs` lists of
    {name, lang|language, default?, vtt?}, the same shape the popup already
    speaks — normalized to the relay's own form: each kind keeps its index in
    the announced order, and that index is what the web sends back as
    `audio`/`subs`. Nothing announced → None: a stream with nothing to change
    offers no inventions. A `vtt` on a subtitle is a sidecar url: the browser
    mounts it as a text track (the Dispatcharr VOD recipe)."""
    out: dict = {}
    for kind in ("audio", "subs"):
        lst = []
        for x in (r.get(kind) or []):
            if not isinstance(x, dict):
                continue
            e = {"name": str(x.get("name") or ""),
                 "lang": str(x.get("lang") or x.get("language") or ""),
                 "default": bool(x.get("default")), "index": len(lst)}
            if x.get("vtt"):
                e["vtt"] = str(x["vtt"])
            lst.append(e)
        out[kind] = lst
    if not out["audio"] and not out["subs"]:
        return None
    return out


# --- the ficha of a provider without detail(): the resolve's announcement ---
# The plugin lane's contract: a resolve may announce title/thumbnail/duration/
# description/audio/subs (the subs with a `vtt` sidecar). A provider with no
# detail() still deserves a ficha with real metadata, so the core asks the
# resolve and keeps the answer for a while: an extraction per visit would
# bother the origin for something that barely changes.

_card_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_CARD_TTL = 600.0


async def announced_card(provider: str, ref: str) -> dict:
    """Card built from what the plugin's resolve announces. Same shape the
    detail() answers (title/poster/duration_ms/synopsis/audio/subtitles) so
    the ficha can't tell them apart; `language` rides beside `lang` because
    that's the key the ficha's selectors read."""
    import time as _t
    from .plugins import registry
    key = (provider, ref)
    hit = _card_cache.get(key)
    if hit and _t.monotonic() - hit[0] < _CARD_TTL:
        return hit[1]
    r = await registry.resolve(provider, ref)     # LookupError: dead or off
    title, thumb, dur = _announced_meta(r, {}, ref)
    card: dict = {"title": title}
    if thumb:
        card["poster"] = thumb
        card["backdrop"] = thumb
    if dur:
        card["duration_ms"] = dur * 1000
    desc = str(r.get("description") or "").strip()
    if desc:
        card["synopsis"] = desc
    # when the title is from, and what kind: the detail() shape always
    # carried year/genres, the resolve announcement carries them too (the
    # ficha's meta line and genre chips read both sources alike)
    year = str(r.get("year") or "").strip()
    if year:
        card["year"] = year
    genres = [str(g).strip() for g in (r.get("genres") or []) if str(g).strip()]
    if genres:
        card["genres"] = genres
    tk = _announced_tracks(r)
    if tk:
        for kind, key2 in (("audio", "audio"), ("subs", "subtitles")):
            lst = [dict(x, language=x.get("lang") or "") for x in tk[kind]]
            if lst:
                card[key2] = lst
    quals = announced_qualities(r)
    if quals:
        card["qualities"] = quals
    # the channel the video belongs to (contract: channel_ref + channel_name):
    # with a ref the ficha paints the channel's name clickable — its card is
    # one detail() away; without one the name (if any) stays plain text
    chan_ref = str(r.get("channel_ref") or "").strip()
    if chan_ref:
        card["channel_ref"] = chan_ref
        chan_name = str(r.get("channel_name") or r.get("channel") or "").strip()
        if chan_name:
            card["channel_name"] = chan_name
    # the file facts ride the same card: «Detalles del archivo» reads them
    if isinstance(r.get("file"), dict) and r["file"]:
        card["file"] = r["file"]
    # a DRM stream declares itself on the card (phase-3 contract): the ficha
    # and any picker know only the Web player can digest it
    if drm_of(r):
        card["drm"] = drm_of(r)["keySystem"]
    if len(_card_cache) > 256:
        _card_cache.clear()
    _card_cache[key] = (_t.monotonic(), card)
    return card


def announced_qualities(r: dict) -> list[dict]:
    """The resolution ladder a resolve announces (`qualities: [{q, label?}]`,
    docs/plugins.md): sanitized to distinct positive heights ascending — junk
    entries ride off and an honest absence is the empty list. The ficha hangs
    its resolution selector on this and the play rides the choice back to the
    plugin as `?q=<height>` on the master URL."""
    out, seen = [], set()
    for x in (r.get("qualities") or []):
        if not isinstance(x, dict):
            continue
        try:
            h = int(x.get("q"))
        except (TypeError, ValueError):
            continue
        if h <= 0 or h in seen:
            continue
        seen.add(h)
        out.append({"q": h, "label": str(x.get("label") or f"{h}p")})
    out.sort(key=lambda d: d["q"])
    return out


_qual_cache: dict[tuple[str, str], tuple[float, dict]] = {}


async def announced_extra(provider: str, ref: str) -> dict:
    """What a resolve announces beyond the card's own fields: the resolution
    ladder (`qualities`), the channel the video belongs to (`channel_ref`
    + `channel_name`) and the honest facts of the stream about to play
    (`file`) — all per docs/plugins.md. For cards that paint themselves
    (detail()): the announcement lives in the resolve, so the core asks once
    per ref and keeps the answer — a card visit never waits on an extraction
    the card didn't ask for. A resolve that fails, is guarded or announces
    nothing answers empty: no selector beats a lying one, and no link beats
    a dead one."""
    import time as _t
    from .plugins import registry
    key = (provider, ref)
    hit = _qual_cache.get(key)
    if hit and _t.monotonic() - hit[0] < _CARD_TTL:
        return hit[1]
    try:
        # the card already paid its detail(): the extras are a bonus and never
        # get to hold the card hostage — a short budget, and silence on timeout
        r = await asyncio.wait_for(registry.resolve(provider, ref), 8.0)
    except Exception:  # noqa: BLE001 — dead, off, guarded or slow: nothing announced
        return {"qualities": []}
    out: dict = {"qualities": announced_qualities(r)}
    chan_ref = str(r.get("channel_ref") or "").strip()
    if chan_ref:
        out["channel_ref"] = chan_ref
        out["channel_name"] = str(r.get("channel_name") or r.get("channel")
                                  or "").strip()
    if isinstance(r.get("file"), dict) and r["file"]:
        out["file"] = r["file"]
    d = drm_of(r)
    if d:
        out["drm"] = d["keySystem"]
    if len(_qual_cache) > 256:
        _qual_cache.clear()
    _qual_cache[key] = (_t.monotonic(), out)
    return out


async def announced_qualities_for(provider: str, ref: str) -> list[dict]:
    """The ladder a provider's resolve announces, for a card that paints
    itself (detail()): kept for its callers — the answer lives in
    announced_extra, one resolve per ref whatever the card asks for."""
    return (await announced_extra(provider, ref)).get("qualities") or []


def _announced_meta(r: dict, target: dict, ref: str) -> tuple[str, str, int]:
    """(title, thumb, duration) for what a plugin resolves to: the resolve's
    own announcement wins over what the search row carried — the plugin knows
    the item best, and dumb devices (Echo, Panel) show exactly this on their
    card. Fallbacks all the way down to the ref, never empty."""
    title = str(r.get("title") or "").strip() \
        or str(target.get("title") or "").strip() or ref
    thumb = str(r.get("thumbnail") or r.get("thumb") or r.get("poster")
                or target.get("poster") or "")
    dur = 0
    for v in (r.get("duration"), target.get("duration")):
        try:
            dur = int(float(v))
        except (TypeError, ValueError):
            dur = 0
        if dur > 0:
            break
    if dur <= 0:
        try:
            dur = int(float(r.get("duration_ms") or 0)) // 1000
        except (TypeError, ValueError):
            dur = 0
    return title, thumb, max(0, dur)


async def probe_master(url: str, headers: dict) -> dict:
    """Fetch the master at resolve time to learn what the stream announces:
    its tracks, its rewind window (first variant: segments × durations) and
    whether it's a finished VOD (ENDLIST / PLAYLIST-TYPE:VOD on the origin's
    first variant: the whole program is in the playlist, so the relay can
    cut it wherever the user seeks). Best effort — a master that doesn't
    answer announces nothing."""
    empty = {"tracks": None, "dvr": 0, "vod": False}
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as c:
            r = await c.get(url, headers=headers or {})
            if r.status_code != 200:
                return empty
            text = r.text
            if "#EXTINF" in text:       # a media playlist, not a master
                return {"tracks": None, "dvr": playlist_window_seconds(text),
                        "vod": playlist_is_vod(text)}
            var = next((ln.strip() for ln in text.splitlines()
                        if ln.strip() and not ln.startswith("#")), "")
            dvr, vod = 0, False
            if var:
                r2 = await c.get(urljoin(str(r.url), var), headers=headers or {})
                if r2.status_code == 200:
                    dvr = playlist_window_seconds(r2.text)
                    vod = playlist_is_vod(r2.text)
            return {"tracks": parse_master_tracks(text), "dvr": dvr, "vod": vod}
    except httpx.HTTPError:
        return empty


async def _resolve_plugin(request, target: dict, player: Player,
                          audio: str = "", subs: str = "",
                          start: int = 0, playback_id: str = "") -> dict:
    from .plugins import registry
    provider = str(target.get("provider") or "")
    ref = str(target.get("ref") or "")
    if not provider or not ref:
        raise HTTPException(400, "a plugin target needs provider and ref")
    r = None
    if playback_id:
        # V5/P: the webplayer order wants a releasable playback — when the
        # provider has that door, the emission is bound to the playback_id
        # VA generated; a provider without it answers None and the plain
        # resolve below keeps the legacy road intact. Business errors
        # (busy, provider refusal) travel as-is: never degrade a conflict
        # into a resolve that would replace another playback (P3.1).
        try:
            r = await registry.open_playback(provider, ref, playback_id)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        if r is not None:
            # the door was used: stamp the description so the caller knows
            # this exact emission is bound to playback_id and can free it
            r["_playback_bound"] = playback_id
    if r is None:
        try:
            r = await registry.resolve(provider, ref)
        except LookupError as e:
            raise HTTPException(404, str(e))
    url = str(r.get("url") or "")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(502, "the plugin didn't return a playable URL")

    # DRM (phase 3): the resolve declared a licensor → only the Web player
    # can play this (Shaka + Widevine through our license relay). Plex,
    # Dispatcharr and the dumb devices can't negotiate a license: honesty
    # over a dead stream — the message says who can.
    drm = drm_of(r)
    if drm and player.kind != "browser":
        raise HTTPException(
            400, f"this content is DRM ({drm['keySystem']}): only the Web "
                 "player can play it — Plex, Dispatcharr and the devices "
                 "without Widevine can't negotiate a license")

    # the resolution chosen on the card: it rides back to the plugin as
    # ?q=<height> on the master URL (the plugin's contract for lifting the
    # ladder's entry point — see docs/plugins.md). Only when the resolve
    # actually announced qualities: a choice the plugin never offered is
    # never sent to it.
    q = str(target.get("q") or "").strip()
    if q.isdigit() and int(q) > 0 and announced_qualities(r):
        url += ("&" if urlparse(url).query else "?") + f"q={int(q)}"

    # tracks chosen on the card: index in the master's list («0», «1»…)
    # or language code; the relay translates it to DEFAULT= when rewriting
    # the list
    def _pick(v):
        v = str(v or "").strip()
        if not v:
            return None
        if v.lower() == "none":
            return "none"       # explicit «no subtitles» (see _rewrite_hls)
        return int(v) if v.isdigit() else v

    tok = _plugin_token(url, r.get("headers") or {},
                        _pick(audio), _pick(subs))
    ent = _plugin_tokens[tok]
    if drm:
        # the license relay reads these off the session: the licensor's URL
        # and its headers live here, never in the browser
        ent["license_url"] = drm["license_url"]
        ent["key_system"] = drm["keySystem"]
    base = stream_base(player, request)
    is_hls = urlparse(url).path.lower().endswith(".m3u8")
    is_mpd = urlparse(url).path.lower().endswith(".mpd")
    extra: dict = {}
    title, thumb, dur = _announced_meta(r, target, ref)
    announced = _announced_tracks(r)
    if is_hls:
        # what the stream really announces: its tracks (the web paints its
        # selectors with them) and its rewind window (what «from the
        # beginning» can go back to). The relay trims with it too.
        info = await probe_master(url, r.get("headers") or {})
        ent["dvr"] = info["dvr"]
        # a finished program (ENDLIST / PLAYLIST-TYPE:VOD on the origin): the
        # seek can cut it like «from the beginning», just forward. A rolling
        # live window keeps its «no seek on this device»: its rewind is the
        # DVR trim the popup already drives.
        ent["vod"] = bool(info.get("vod"))
        # the master's own announcement wins per kind (that's what the relay
        # can actually switch); what the resolve announced fills the gaps —
        # e.g. sidecar subs the playlist itself doesn't carry
        tracks = info["tracks"]
        if announced:
            tracks = {"audio": (tracks or {}).get("audio") or announced["audio"],
                      "subs": (tracks or {}).get("subs") or announced["subs"]}
        ent["tracks"] = tracks
        if tracks and (tracks["audio"] or tracks["subs"]):
            extra["tracks"] = tracks
        if info["dvr"]:
            if ent["vod"]:
                # a finished program: the window is the whole thing, not a
                # rewind window. Announcing it as dvr_seconds hands the bar a
                # frozen dvr/dvr clock where a real position belongs (the
                # owner's 20:24/20:24) and the popup a useless «from the
                # beginning». It IS the duration: announce it when the
                # plugin didn't, and say nothing about DVR.
                if not dur:
                    dur = info["dvr"]
            else:
                extra["dvr_seconds"] = info["dvr"]
    elif announced and not is_mpd:
        # a VOD file (the plugin's own relay): the resolve's announcement is
        # all we have, and it's enough for the popup — sidecar subs mount in
        # the browser, and a relaunch with the new pick rides back to the
        # plugin's resolve with the choice in the token. Not on DASH: there
        # the manifest itself announces the tracks and Shaka reads them —
        # the relay can't switch renditions, so no selectors to paint
        ent["tracks"] = announced
        extra["tracks"] = announced
    # a sidecar VTT the browser must fetch: ride it through the relay (same
    # origin as the stream, the plugin's headers applied) so CORS never eats
    # the subtitles — the bar mounts whatever url comes back
    for s in ((ent.get("tracks") or {}).get("subs") or []):
        if s.get("vtt"):
            s["vtt"] = sidecar_via_relay(tok, s["vtt"])
    start = int(start or 0)
    if start > 0 and is_hls:
        # «watch from the beginning»: we can't go back further than the DVR
        # window; without DVR the playback simply lands on the live edge
        start = min(start, ent.get("dvr") or 0)
    ent["start"] = start
    if start > 0 and is_hls:
        # the relay cuts the playlists: the stream already starts at the
        # requested point, so players start at zero (no seek on top)
        extra["startTrimmed"] = True
    elif start > 0:
        # a VOD file keeps its start: the web player seeks its <video> there
        # (the echo back is what tells it to); a dumb device starts from zero
        # until the plugin's relay learns to cut (va-yt's lane)
        extra["start"] = start
    ps = str(target.get("program_start") or "")
    if ps.isdigit():
        # epoch seconds of the airing on air (the guide card knows it): the
        # web control offers «from the beginning» with it
        ent["program_start"] = int(ps)
    pe = str(target.get("program_end") or "")
    if pe.isdigit():
        # and its end: with both the bar paints the program's real progress
        # instead of a meaningless 0:00/0:00 on live
        ent["program_end"] = int(pe)
    # the relay URL carries a format track: the SPA chooses hls.js or <video>
    # without having to look inside the relay
    # the official Portal (discovery's portal flag) is an Android: it eats
    # native HLS and doesn't digest the remux's TS; the Show with techo5
    # firmware, the other way around — its ffmpeg parses the relay's HLS
    # master and stops there, and an fMP4 freezes it on the first frame
    # (A/B verified 16-12: same source, fMP4 frozen 40 s with an identical
    # md5, TS moving scenes). MPEG-TS is the container it digests — the same
    # one the darrvod oven serves
    portal = bool(json.loads(getattr(player, "config_json", None) or "{}").get("portal"))
    if is_hls and player.kind == "techo5" and not portal:
        # the techo5 add-on doesn't digest the relay's HLS (it parses the
        # master and stops there); with a progressive TS instead it goes
        # perfectly: we serve it the copy-remuxed stream (see serve_plugin_mp4)
        stream = f"{base}/play/plugin/{tok}/mp4"
    else:
        # the format track tells the SPA which engine to mount without
        # looking inside the relay: hls.js for m3u8, Shaka for mpd (DRM)
        fmt = "m3u8" if is_hls else ("mpd" if is_mpd else "")
        stream = f"{base}/play/plugin/{tok}{f'?fmt={fmt}' if fmt else ''}"
    if drm:
        # what the web player needs to mount Shaka: the key system and the
        # license endpoint — which is OUR relay, never the licensor: the
        # browser must never talk cross-origin with the DRM tokens
        extra["drm"] = {"keySystem": drm["keySystem"],
                        "license": f"{base}/play/plugin/{tok}/license"}
    out = {"url": stream,
           "title": title,
           "via": "plugin",
           "thumb": thumb,
           "duration": dur, **extra}
    if r.get("_playback_bound"):
        # the emission rode the release door: tell the caller which
        # playback_id owns it (the webplayer flow stores it with the order)
        out["_playback_bound"] = str(r["_playback_bound"])
    return out


# --- launch / stop / status ---

def _split_service(dotted: str) -> tuple[str, str]:
    domain, _, service = dotted.partition(".")
    if not service:
        raise HTTPException(500, f"invalid HA action: {dotted}")
    return domain, service


def _raise_unsupported(err, verb: str):
    """HA rejects the order because the device doesn't support it (typical:
    Plex clients whose session didn't start with VASS: HA sees them but
    doesn't command them). Translate to something actionable instead of
    vomiting the validation error."""
    if "does not support" in str(err):
        raise HTTPException(400, f"HA can't {verb}: this device doesn't support that "
                            "command. Third-party sessions (e.g. Plex clients "
                            "playing someone else) are read-only for VASS; if "
                            "it bothers you, delete it from the list with the "
                            "trash icon.")
    raise HTTPException(502, f"HA couldn't {verb}: {err}")


async def _alive_check(label: str, *entities: str) -> None:
    """Are these HA entities alive? HA SILENTLY SWALLOWS a play_media (or a
    pause/volume) on an unavailable entity: without this check the user
    sees «all OK» and the device never learns (it happened to us with the
    Panel: the Music Assistant DLNA entity had been down for days and VASS
    feigned playing). With HA inaccessible we don't block: the real failure
    will come out of the call anyway."""
    ents = [e for e in entities if e]
    if not ents or not (ha.ha_url() and ha.ha_token()):
        return
    try:
        states = {e["entity_id"]: e.get("state", "")
                  for e in await ha.get_states(ha.ha_url(), ha.ha_token())}
    except ha.HAError:
        return
    dead = [e for e in ents if states.get(e) == "unavailable"]
    if dead:
        raise HTTPException(409, f"{label} is down in Home Assistant "
                            f"({', '.join(dead)}): check its integration or "
                            "power the device on before playing.")


async def _play_on_cast(entity: str, url: str, title: str,
                        thumb: str = "") -> None:
    """Google Cast: MPEG-TS goes out repackaged as HLS (see casthls)."""
    await _alive_check(entity, entity)
    extra: dict = {"title": title}
    if thumb:
        extra["thumb"] = thumb
    ctype = "video/mp4"
    if casthls.needs_wrap(url):
        live = casthls.is_live(url)
        url = casthls.wrap(url)
        ctype = "application/vnd.apple.mpegurl"
        extra["stream_type"] = "LIVE" if live else "BUFFERED"
        if not live:
            extra["current_time"] = 0       # not the edge of the playlist
        # without this the receiver assumes another segment type and quits
        extra["media_info"] = {"hlsSegmentFormat": "ts",
                               "hlsVideoSegmentFormat": "mpeg2_ts"}
    await ha.call_service(ha.ha_url(), ha.ha_token(), "media_player",
                          "play_media", {"entity_id": entity,
                                         "media_content_id": url,
                                         "media_content_type": ctype,
                                         "extra": extra})


async def _play_media_on(entity: str, url: str, title: str,
                         thumb: str = "", duration: int = 0) -> None:
    """Android/DLNA path: media_player.play_media, the door of old. Also
    serves as fallback when the device's firmware lost the video component
    (the Panel had it for a while and discovery promoted it to techo5; the
    promotion doesn't undo itself)."""
    await _alive_check(entity, entity)
    # the card of the content rides with it: media_title and the art the
    # renderer paints on its own UI (image_url for DLNA-ish players, the
    # images list for Chromecast-style ones), duration for their progress
    meta: dict = {"title": title}
    if thumb:
        meta["image_url"] = thumb
        meta["images"] = [{"url": thumb}]
    if duration:
        meta["duration"] = duration
    body = {"entity_id": entity,
            "media_content_id": url,
            "media_content_type": "video/mp4",
            "metadata": meta}
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(),
                              "media_player", "play_media", body)
    except ha.HAError as e:
        # Music Assistant doesn't swallow MIMEs («video/mp4» → 500 «data
        # invalid»): ask the generic type «video», which it and generic DLNA
        # understand
        if "invalid" not in str(e).lower():
            raise
        body["media_content_type"] = "video"
        await ha.call_service(ha.ha_url(), ha.ha_token(),
                              "media_player", "play_media", body)


async def _launch_on_ha(m: Player, url: str, title: str,
                        thumb: str = "", duration: int = 0) -> None:
    """Launch playback on an external player via HA.

    Two flavors depending on how it was discovered/created: ESPHome action
    (TECHO5 Shows, they receive url+title — the firmware's play_video takes
    nothing else, so the art and duration stay on our side of the wire) or
    media_player.play_media (generic, which carries the whole card)."""
    cfg = players.config_of(m)
    if cfg.get("cast") and not cfg.get("play_service"):
        await _play_on_cast(cfg["media_player_entity"], url, title, thumb)
        return
    if cfg.get("media_player_entity") and not cfg.get("play_service"):
        await _play_media_on(cfg["media_player_entity"], url, title,
                             thumb, duration)
        return
    await _alive_check(m.name, cfg.get("state_sensor") or "")
    domain, service = _split_service(cfg.get("play_service", ""))
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service,
                              {"url": url, "title": title})
    except ha.HAError as e:
        # old firmware or renamed device: the service we stored in its day
        # no longer exists in HA
        if "not found" in str(e):
            if cfg.get("media_player_entity"):
                # the device had the video component and lost it (discovery
                # promoted it to techo5): fall to the Android layer
                log.info("%s: %s.%s doesn't exist, falling back to media_player",
                         m.name, domain, service)
                await _play_media_on(cfg["media_player_entity"], url, title,
                                     thumb, duration)
                return
            raise HTTPException(400, f"HA doesn't know «{domain}.{service}»: "
                f"{m.name}'s firmware doesn't bring the video component "
                "(the version with video playback is needed, like the one "
                "in the Despacho). Update the device's firmware.")
        raise


def group_members(db: Session, player: Player) -> list[Player]:
    """A player's effective members: itself, or the list if it's a group."""
    if player.kind != "group":
        return [player]
    cfg = players.config_of(player)
    return [p for p in (db.get(Player, i) for i in cfg.get("members", [])) if p]


def targets_of(db: Session, player: Player, extra=None) -> list[Player]:
    """Who a command reaches: the player, the members if it's a group, plus
    the ephemeral members the bar has marked (on-the-fly grouping MA style,
    which creates no entity)."""
    base = group_members(db, player)
    if not extra:
        return base
    have = {b.id for b in base}
    extra = [p for p in (db.get(Player, i) for i in extra)
             if p and p.kind != "group" and p.id not in have]
    return base + extra


async def _play_group(db: Session, request, user_id: int, group: Player,
                      members: list[Player], target: dict, audio: str,
                      subs: str, caps: dict | None,
                      start: int = 0, watch_kind: str = "") -> dict:
    """Play a group (entity or ephemeral): we resolve FOR EACH MEMBER (each
    profile swallows a different URL: copy for the browser, 540p for the
    Show) and launch in parallel — without clock sync (TECHO5 doesn't accept
    offset), the real skew is the calls', ~1 s. The Web member is played by
    the SPA itself if the play came from that tab; from outside it stays
    mute."""
    if not members:
        raise HTTPException(400, "the group has no members")
    ikey = watch.item_key_of(target)
    resolved = []
    for m in members:
        r = await resolve(db, request, target, m, audio, subs, caps, start=start)
        if start > 0 and m.kind != "browser" and target.get("kind") != "plugin":
            # plugin HLS carries its start inside the token (the relay cuts
            # the DVR window): nothing to relaunch here
            r = await _started(db, request, target, m, r, start, audio, subs, caps)
        elif start > 0 and m.kind != "browser" and r.get("start"):
            # plugin VOD file: the plugin's relay cuts the relaunch there
            r = dict(r, url=_with_start(r["url"], int(r["start"])))
        resolved.append((m, r))

    async def launch(m: Player, r: dict):
        await _launch_on_ha(m, r["url"], r["title"], thumb=r.get("thumb") or "",
                            duration=int(r.get("duration") or 0))

    externals = [(m, r) for m, r in resolved if m.kind != "browser"]
    if externals and not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "VASS_HA_URL/VASS_HA_TOKEN missing to control players")
    errs = []
    failed: set[int] = set()
    if externals:
        outs = await asyncio.gather(*(launch(m, r) for m, r in externals),
                                     return_exceptions=True)
        for (m, _), o in zip(externals, outs):
            if isinstance(o, Exception):
                errs.append(f"{m.name}: {o}")
                failed.add(m.id)
        if len(errs) == len(externals):
            raise HTTPException(502, "no group member responded: " + "; ".join(errs))
    if start > 0:
        for m, r in externals:
            if m.id not in failed:
                prime_pos(m.id, r["title"], start)
    # sessions: one per successfully launched member (the old ones are
    # considered stopped)
    ok_members = [m for (m, _) in resolved
                  if m.kind == "browser" or m.id not in failed]
    # synchronize start (groupSync setting): the browser doesn't start until
    # the external screens report motion — the Show buffers more and without
    # this the TV goes a step behind the laptop
    if (br_any := any(m.kind == "browser" for m, _ in resolved)) and externals \
            and settings.current().get("groupSync"):
        sensors = {m.id: players.config_of(m).get("state_sensor")
                   for m, _ in externals}
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                st = {e["entity_id"]: e.get("state")
                      for e in await ha.get_states(ha.ha_url(), ha.ha_token())}
            except Exception:
                break
            if all(st.get(s) in ("playing", "buffering", "loading")
                   for s in sensors.values() if s):
                break
            await asyncio.sleep(0.4)
    first = resolved[0][1]
    for m in ok_members:
        for old in db.exec(select(PlaybackSession).where(
                PlaybackSession.player_id == m.id,
                PlaybackSession.state == "playing")).all():
            old.state = "stopped"
            db.add(old)
        r = dict(next(rr for mm, rr in resolved if mm.id == m.id))
        db.add(PlaybackSession(user_id=user_id, player_id=m.id,
                               item_ref=f"{target.get('kind')}:{target}",
                               item_key=ikey, position_s=int(start or 0),
                               title=r["title"], via_proxy=r["via"] == "proxy",
                               source=source_label(target),
                               stream_url=r["url"],
                               duration_s=int(r.get("duration") or 0),
                               thumb=(r.get("meta") or {}).get("thumb")
                               or r.get("thumb") or "",
                               tracks_json=(json.dumps(r["tracks"])
                                            if r.get("tracks") else ""),
                               audio=audio or "", subs=subs or ""))
    db.commit()
    if ikey and start > 0:
        watch.touch(db, user_id, ikey, start, first.get("duration") or 0,
                    first["title"], watch_kind)
    out = {"ok": True, "title": first["title"], "via": first["via"],
           "player": group.name, "group": True, "item_key": ikey,
           "members": [m.name for m in ok_members],
           "duration": first.get("duration", 0)}
    if start > 0 and first.get("via") != "plugin":
        out["start"] = int(start)
    elif first.get("start"):
        out["start"] = int(first["start"])
    for k in ("tracks", "dvr_seconds", "startTrimmed", "drm"):
        if first.get(k):
            out[k] = first[k]
    br = next((r for m, r in resolved if m.kind == "browser"), None)
    if br:
        # this tab is a member: it receives ITS resolution (direct copy if
        # it can; the 540p relay is only for the Show). Each proxy URL
        # carries its own &s= token, so the browser and the Show have
        # different ffmpeg sessions and don't step on each other when
        # deduplicating
        out.update(browser=True, url=br["url"], via=br["via"], title=br["title"],
                   duration=br.get("duration", 0))
        if br.get("cacheKey"):
            out["cacheKey"] = br["cacheKey"]
    if errs:
        out["errors"] = errs
    return out


async def _webplayer_play(db: Session, user_id: int, player: Player,
                           target: dict, request_id: str,
                           watch_kind: str = "", req: dict | None = None) -> dict:
    """Create the order and answer Firefox with the opening receipt (§5.2):
    browser:false, via:"webplayer", launch_id, state:"opening" — and no
    media. On success the destination is committed to the order, so its
    previous native playback is superseded (marked stopped, like every
    other launch). A failed launch never gets here: its error path leaves
    every existing session untouched — an error before the launch is
    confirmed must not cut a playback that was already running."""
    out = await webplayer.create_order(db, user_id, player, target,
                                       request_id, watch_kind, req)
    for old in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == player.id,
            PlaybackSession.state == "playing")).all():
        old.state = "stopped"
        db.add(old)
    db.commit()
    return out


async def play(db: Session, request, user_id: int, player_id: int,
               target: dict, audio: str = "", subs: str = "",
               caps: dict | None = None, members: list[int] | None = None,
               start: int = 0, watch_kind: str = "", request_id: str = "") -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    targets = targets_of(db, player, members)
    # --- webplayer orders (V2): protected plugin content goes to an Echo
    # through an order, never through resolve (which reserves a seat) nor
    # through the native launch (§0.3, §5). The classification is the
    # provider's side-effect-free declaration — a provider that doesn't
    # declare its DRM keeps the legacy road exactly as it was. Groups never
    # fan protected content out: the whole group is rejected before
    # launching any member (§5 table).
    if config.WEBPLAYER_ENABLED and target.get("kind") == "plugin" \
            and any(m.kind != "browser" for m in targets):
        req = await webplayer.requirements_of(target)
        if req and req.get("key_system"):
            non_browser = [m for m in targets if m.kind != "browser"]
            if len(targets) > 1:
                raise HTTPException(400, "protected content plays on a "
                                        "single screen: a group can't fan "
                                        "it out to the Web Player")
            if webplayer.order_route(non_browser[0]):
                return await _webplayer_play(db, user_id, non_browser[0],
                                             target, request_id, watch_kind,
                                             req)
            # not opted in: fall through — _resolve_plugin gives the honest 400
    if len(targets) > 1:
        return await _play_group(db, request, user_id, player, targets,
                                 target, audio, subs, caps, start, watch_kind)
    r = await resolve(db, request, target, player, audio, subs, caps,
                      start=start)
    ikey = watch.item_key_of(target)
    if player.kind == "browser":
        # the player is the SPA itself: there's nobody to call, we return
        # the resolved URL and the frontend mounts its <video> with it
        r["browser"] = True
    else:
        if not (ha.ha_url() and ha.ha_token()):
            raise HTTPException(503, "VASS_HA_URL/VASS_HA_TOKEN missing to control players")
        if start > 0 and target.get("kind") != "plugin":
            # plugin HLS carries its start inside the token (the relay cuts
            # the DVR window): the device just plays what we hand it
            r = await _started(db, request, target, player, r, start,
                               audio, subs, caps)
        elif start > 0 and r.get("start"):
            # plugin VOD file: the relaunch carries start= and the plugin's
            # relay cuts there — resume and the hot swap keep their position
            # on dumb devices too (serve_plugin forwards it upstream)
            r = dict(r, url=_with_start(r["url"], int(r["start"])))
        try:
            await _launch_on_ha(player, r["url"], r["title"],
                                thumb=r.get("thumb") or "",
                                duration=int(r.get("duration") or 0))
        except ha.HAError as e:
            raise HTTPException(502, f"HA couldn't launch playback: {e}")
        if start > 0:
            # the device's estimated clock starts from the resumed point
            prime_pos(player_id, r["title"], start)
    # the player's previous session is considered terminated
    for old in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == player_id,
            PlaybackSession.state == "playing")).all():
        old.state = "stopped"
        db.add(old)
    sess = PlaybackSession(user_id=user_id, player_id=player_id,
                           item_ref=f"{target.get('kind')}:{target}",
                           item_key=ikey,
                           title=r["title"], via_proxy=r["via"] == "proxy",
                           source=source_label(target),
                           stream_url=r["url"],
                           duration_s=int(r.get("duration") or 0))
    # the announced tracks and the launched choice ride with the session:
    # any bar (this browser or another) can offer the hot swap from /now
    if r.get("tracks"):
        sess.tracks_json = json.dumps(r["tracks"])
    sess.audio = audio or ""
    sess.subs = subs or ""
    if m := r.get("meta"):
        sess.watch_kind = m.get("watch_kind") or ""
        sess.show = m.get("show") or ""
        sess.season = m.get("season")
        sess.ep = m.get("ep")
        sess.thumb = m.get("thumb") or ""
    if not sess.thumb and r.get("thumb"):
        # a plugin resolve announced its own art: the bar (and any other
        # browser's /now) paints the content's card, not a blank poster
        sess.thumb = r["thumb"]
    if start > 0:
        sess.position_s = int(start)
    db.add(sess)
    db.commit()
    if ikey and start > 0:
        # the resumed start counts too (otherwise closing at 10 s wouldn't
        # leave a resume point until the job's first beat)
        watch.touch(db, user_id, ikey, start, sess.duration_s, r["title"],
                    watch_kind)
    out = {"ok": True, "title": r["title"], "via": r["via"],
           "player": player.name, "duration": r.get("duration", 0),
           "item_key": ikey}
    if start > 0 and r.get("via") != "plugin":
        out["start"] = int(start)
    elif r.get("start"):
        # a plugin VOD file carries its start back: the web seeks there
        out["start"] = int(r["start"])
    for k in ("tracks", "dvr_seconds", "startTrimmed", "drm"):
        if r.get(k):
            out[k] = r[k]
    if r.get("browser"):
        out.update({"url": r["url"], "browser": True})
    if r.get("cacheKey"):
        out["cacheKey"] = r["cacheKey"]
    if r.get("subsPending"):
        out["subsPending"] = True
    return out


async def stop(db: Session, player_id: int, members: list[int] | None = None,
               launch_id: str = "") -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    # an explicit launch_id stops exactly that order (W4 §11.1): an unknown
    # one is a 404, one belonging to another destination is a stale order —
    # it never fires a control, so the live session stays untouched. The
    # native stop_video never applies to a webplayer screen.
    lid = str(launch_id or "").strip()
    if lid:
        o = db.get(WebLaunch, lid)
        if not o:
            raise HTTPException(404, "unknown launch")
        if o.player_id != player_id:
            raise HTTPException(409, "stale order: that launch belongs to "
                                    "another destination")
        out = await webplayer.finish(db, lid)
        res = {"ok": True, "player": player.name, "launch_id": lid}
        # §V4.4: a failed stop control leaves a visible error (VA closed
        # its side anyway; the telemetry/deadline retires the page)
        if out.get("control_error"):
            res["control_error"] = out["control_error"]
        return res
    members = targets_of(db, player, members)
    # a live webplayer order on a member closes through the add-on, scoped
    # to its launch_id (VA knows the id: it created the order)
    web_done: set[int] = set()
    for m in members:
        o = webplayer.live_order(db, m.id)
        if o:
            await webplayer.finish(db, o.launch_id)
            web_done.add(m.id)
    if ha.ha_url() and ha.ha_token():
        async def one(m: Player):
            cfg = players.config_of(m)
            if cfg.get("stop_service"):
                domain, service = _split_service(cfg["stop_service"])
                try:
                    await ha.call_service(ha.ha_url(), ha.ha_token(),
                                          domain, service, {})
                except ha.HAError as e:
                    # firmware without the video component (Panel): stop via
                    # the Android layer if there is one
                    if "not found" not in str(e) or not cfg.get("media_player_entity"):
                        raise
                    await ha.call_service(ha.ha_url(), ha.ha_token(),
                                          "media_player", "media_stop",
                                          {"entity_id": cfg["media_player_entity"]})
            elif cfg.get("media_player_entity"):
                await ha.call_service(ha.ha_url(), ha.ha_token(),
                                      "media_player", "media_stop",
                                      {"entity_id": cfg["media_player_entity"]})
        stoppables = [m for m in members
                      if m.id not in web_done
                      and (players.config_of(m).get("stop_service")
                           or players.config_of(m).get("media_player_entity"))]
        outs = await asyncio.gather(*(one(m) for m in stoppables),
                                    return_exceptions=True)
        bad = [o for o in outs if isinstance(o, ha.HAError)]
        if bad and stoppables and len(bad) == len(stoppables):
            _raise_unsupported(bad[0], "stop")
    for s in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id.in_([m.id for m in members]),
            PlaybackSession.state == "playing")).all():
        # the point where we left it stays pointed for next time
        watch.persist_session(db, s, s.position_s)
        s.state = "stopped"
        db.add(s)
    db.commit()
    return {"ok": True, "player": player.name}


async def _transport(db: Session, player_id: int, key: str, verb: str,
                     members: list[int] | None = None) -> dict:
    """Pause/resume: an HA action with no more data (the Show exposes them
    that way). In groups it propagates to the members that support it; if
    none responds it fails, 502, and partial failures travel in "errors"."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    targets = [m for m in targets_of(db, player, members)
               if players.config_of(m).get(key)
               or players.config_of(m).get("media_player_entity")
               or webplayer.live_order(db, m.id)]
    if not targets:
        raise HTTPException(400, f"{player.name} doesn't support {verb}")
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "VASS_HA_URL/VASS_HA_TOKEN missing to control players")
    await _alive_check(player.name,
                       *[players.config_of(m).get("media_player_entity")
                         or players.config_of(m).get("state_sensor") or ""
                         for m in targets])

    async def one(m: Player):
        cfg = players.config_of(m)
        o = webplayer.live_order(db, m.id)
        if o:
            # a webplayer session pauses on the add-on, scoped to the order:
            # the firmware's pause_video would target the native player,
            # never the browser page
            await webplayer.send_transport(m, verb, o.launch_id)
            return
        if cfg.get(key):
            domain, service = _split_service(cfg[key])
            await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service, {})
        else:
            # HA generic without its own actions: the standard services
            svc = "media_pause" if key == "pause_service" else "media_play"
            await ha.call_service(ha.ha_url(), ha.ha_token(),
                                  "media_player", svc,
                                  {"entity_id": cfg["media_player_entity"]})

    outs = await asyncio.gather(*(one(m) for m in targets), return_exceptions=True)
    bad = [o for o in outs if isinstance(o, ha.HAError)]
    errs = [str(o) for o in bad]
    if bad and len(bad) == len(targets):
        _raise_unsupported(bad[0], verb)
    out = {"ok": True, "player": player.name}
    if errs:
        out["errors"] = errs
    return out


async def pause(db: Session, player_id: int, members: list[int] | None = None) -> dict:
    return await _transport(db, player_id, "pause_service", "pause", members)


async def resume(db: Session, player_id: int, members: list[int] | None = None) -> dict:
    return await _transport(db, player_id, "resume_service", "resume", members)


async def set_volume(db: Session, player_id: int, level: float,
                     members: list[int] | None = None) -> dict:
    """Volume of an external player: its config says which HA entity to send
    the volume_set to (on the Show, the TECHO5's master media_player).
    In groups the same level propagates to the members that support it."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    targets = [(m, players.config_of(m)["volume_entity"])
               for m in targets_of(db, player, members)
               if players.config_of(m).get("volume_entity")]
    if not targets:
        raise HTTPException(400, f"{player.name} has no volume entity")
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "VASS_HA_URL/VASS_HA_TOKEN missing to control players")
    await _alive_check(player.name, *[e for _, e in targets])
    level = min(max(float(level), 0.0), 1.0)

    async def one(ent: str):
        await ha.call_service(ha.ha_url(), ha.ha_token(), "media_player",
                              "volume_set", {"entity_id": ent, "volume_level": level})

    outs = await asyncio.gather(*(one(e) for _, e in targets), return_exceptions=True)
    errs = [f"{m.name}: {o}" for (m, _), o in zip(targets, outs) if isinstance(o, Exception)]
    if len(errs) == len(targets):
        raise HTTPException(502, "HA couldn't adjust the volume: " + "; ".join(errs))
    out = {"ok": True, "player": player.name, "volume": level}
    if errs:
        out["errors"] = errs
    return out


# estimated position of dumb players: they don't report where they're at, so
# we accumulate clock time while their sensor says "playing" between
# now_playing's poll and poll. It lives in memory: a VASS restart sends it
# back to zero (cosmetic: the real device's bar never learns).
_pos: dict[int, dict] = {}


def _estimate_pos(player_id: int, state: str, title: str) -> int | None:
    now = time.time()
    e = _pos.get(player_id)
    # a seek relaunches the video and the sensor goes through "loading": if
    # we treated it as a new start the bar would fall to 0 on every jump.
    # The grace window (prime_pos) says "this is still the same playback"
    seek_grace = bool(e) and (now - e.get("seek_ts", 0)) < 30
    if (state in ("idle", "asking", "") or not e or e.get("title") != title
            or (state == "loading" and not seek_grace)):
        e = {"title": title, "accum": 0.0}          # new item or stopped: to zero
    else:
        # only the clock counts in "playing": in buffering the device doesn't
        # advance (typical: the re-bufferize seconds after a seek)
        if e.get("state") == "playing":
            e["accum"] += max(0.0, now - e.get("ts", now))
    e["state"] = state
    e["ts"] = now
    _pos[player_id] = e
    return round(e["accum"]) if state in ("playing", "buffering", "paused") else None


def prime_pos(player_id: int, title: str, pos: float) -> None:
    """After a seek the estimated clock must start from the new point, not
    from zero: it's planted here with the relaunch's grace window."""
    now = time.time()
    _pos[player_id] = {"title": title, "accum": float(pos),
                       "state": "buffering", "ts": now, "seek_ts": now}


def _seek_grace(player_id: int) -> bool:
    """True in the seconds following a seek: the device is re-bufferizing,
    not stopped — the web must not collapse to «nothing playing» meanwhile."""
    e = _pos.get(player_id)
    return bool(e) and (time.time() - e.get("seek_ts", 0)) < 20


def _target_from_ref(item_ref: str) -> dict | None:
    """Target play() stored in the clear inside item_ref ("plex:{...}")."""
    import ast
    _, _, rest = item_ref.partition(":")
    try:
        t = ast.literal_eval(rest)
    except (ValueError, SyntaxError):
        return None
    return t if isinstance(t, dict) else None


def source_label(target: dict) -> str:
    """Where a playback comes from, in human words: what the history's «Vía»
    column shows, recorded at launch while the core still knows. Native kinds
    answer with their own name; a plugin answers with ITS display name (the
    manifest's: «RTVE Play», «YouTube»), because «plugin» says nothing to the
    user and the provider id is jargon. Unknown or empty target → ''."""
    kind = str((target or {}).get("kind") or "")
    if kind == "plex":
        return "plex"
    if kind == "file":
        return "local"
    if kind in ("darr", "darrvod"):
        return "dispatcharr"
    if kind == "plugin":
        provider = str((target or {}).get("provider") or "")
        name = ""
        if provider:
            try:
                from .plugins import registry
                pid = registry.owner_of(provider)
                info = registry.plugins.get(pid) if pid else None
                name = str((info.manifest.get("name") if info else "") or "").strip()
            except Exception:  # noqa: BLE001 — the label is a bonus: a registry
                pass           # that can't answer must never sink the playback
        return name or provider or "plugin"
    return kind


def _with_start(url: str, position: int) -> str:
    """URL with start= set (the one from a previous seek is removed); works
    for URLs that didn't carry a query too (the raw /files/)."""
    url = re.sub(r"[&?]start=[^&]*", "", url)
    return url + f"{'&' if '?' in url else '?'}start={position}"


async def _started(db: Session, request, target: dict, player: Player,
                   r: dict, start: int, audio: str, subs: str,
                   caps: dict | None) -> dict:
    """Resolved with a start cut (resuming on dumb devices, which don't know
    how to jump on their own): same recipe as _seek_one — if it was already
    coming by proxy or transcode, start= is added to it; if it was going raw
    (normalizable file) it goes to copied stream with start=; if it was
    going direct from Plex it's re-resolved forcing proxy."""
    if start <= 0:
        return r
    url = r["url"]
    if "/transcode" in url:
        return dict(r, url=_with_start(url, start))
    if "/files/" in url:
        if "stream=" not in url:
            url += ("&" if "?" in url else "?") + "stream=aa"
        if "fmt=" not in url:
            url += "&fmt=ts"
        return dict(r, url=_with_start(url, start))
    r2 = await resolve(db, request, target, player, audio, subs, caps,
                       force_proxy=True)
    return dict(r2, url=_with_start(r2["url"], start))


async def _seek_one(db: Session, request, m: Player, position: int) -> bool:
    """Seek on an external player; returns whether it had to switch from
    direct to proxy. The device can't jump inside the stream: it stops and
    the same URL is relaunched with start= (the proxy kills the old ffmpeg
    session as the new one is born — same key, core.start_session)."""
    s = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == m.id,
        PlaybackSession.state == "playing").order_by(
        PlaybackSession.id.desc())).first()
    if not s:
        raise HTTPException(400, "nothing playing")
    url = s.stream_url or ""
    downgraded = False
    if "/play/darrvod" in url:
        # Dispatcharr VOD: the relay makes the cut on its own (-ss exact)
        new_url = _with_start(url, position)
    elif "/play/darr" in url:
        raise HTTPException(400, "live TV can't be seeked")
    elif "/transcode" in url:
        new_url = _with_start(url, position)
    elif "/files/" in url:
        # file (local/NFS/CIFS): the endpoint sets the cut with -ss when it
        # normalizes. If it was going raw it switches to stream=aa — video
        # COPIED, zero picture loss; only the audio is re-encoded to AAC. In
        # TS: the Show doesn't digest fragmented fMP4 (empty moov), and TS
        # is what it already swallows from the proxy of old
        if "stream=" not in url:
            url += ("&" if "?" in url else "?") + "stream=aa"
        if "fmt=" not in url:
            url += "&fmt=ts"
        new_url = _with_start(url, position)
    elif "/play/plugin/" in url:
        # plugin stream. A VOD HLS (the probe saw ENDLIST/PLAYLIST-TYPE:VOD
        # on the origin: the whole program is in the playlist) is seekable
        # through the relay's own trim — the same cut «from the beginning»
        # uses, pointed forward. The trim speaks in seconds before the end
        # (that's what the web's hot swap already sends for these), so the
        # token carries duration − position; clearing its anchors lets the
        # new cut anchor fresh, and the relaunch re-reads the playlists
        # already cut: the cut lives in the token, not the URL (serve_plugin
        # answers the m3u8 branch before any start= could be forwarded).
        # A live rolling window has no position to jump to: it keeps its
        # honest refusal (the popup's «from the beginning» is its rewind).
        # A VOD file (no HLS) is cut by the plugin's own relay — the relaunch
        # carries start= and serve_plugin forwards it upstream (va-yt's
        # media.mp4 honors it, 0.3.0). The Panel could also seek natively
        # (Range reopen), but the relaunch is what every dumb device
        # digests, Echo included: one recipe, no per-entity feature roulette.
        ent = plugin_relay(relay_token_of(url))
        if ent is None:
            raise HTTPException(400, "this source doesn't support seek on this device")
        if ent.get("vod"):
            ent["start"] = max(0, int(ent.get("dvr") or 0) - position)
            ent["trim"] = {}
            new_url = url
        elif ent.get("dvr"):
            raise HTTPException(400, "this source doesn't support seek on this device")
        else:
            new_url = _with_start(url, position)
    else:
        # it was going direct: the device doesn't know how to jump in the
        # raw file, so the first seek re-resolves forcing proxy (quality
        # drops a bit)
        target = _target_from_ref(s.item_ref)
        if not target or target.get("kind") != "plex":
            raise HTTPException(400, "this source doesn't support seek on this device")
        r = await resolve(db, request, target, m, "", "", None, force_proxy=True)
        new_url = _with_start(r["url"], position)
        downgraded = True
    cfg = players.config_of(m)
    if cfg.get("stop_service"):
        domain, service = _split_service(cfg["stop_service"])
        await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service, {})
    domain, service = _split_service(cfg.get("play_service", ""))
    await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service,
                          {"url": new_url, "title": s.title})
    s.stream_url = new_url
    s.position_s = position
    db.add(s)
    db.commit()
    prime_pos(m.id, s.title, position)
    return downgraded


async def seek(db: Session, request, player_id: int, position: int,
               members: list[int] | None = None,
               launch_id: str = "") -> dict:
    """Seek on dumb players (the Show): stop + relaunch with offset.
    In groups it propagates to the external members (each with its URL);
    the browser moves on its own from the SPA. The {downgraded} warns of
    the ones that were going direct and now go by proxy.

    V5: a webplayer screen seeks on its own instance — the command rides to
    the page (scoped to the order's launch_id, the scoping stop established:
    unknown 404, another destination's 409 stale), never a stop+relaunch:
    no second seat, and the session position follows what the page reports."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    from . import webplayer_flow
    lid = str(launch_id or "").strip()
    if lid:
        o = db.get(WebLaunch, lid)
        if not o:
            raise HTTPException(404, "unknown launch")
        if o.player_id != player_id:
            raise HTTPException(409, "stale order: that launch belongs to "
                                    "another destination")
        out = webplayer_flow.queue_seek(db, lid, position)
        out["player"] = player.name
        return out
    targets = [m for m in targets_of(db, player, members) if m.kind != "browser"]
    if not targets:
        raise HTTPException(400, f"{player.name} doesn't support seek")
    position = max(0, int(position))
    # a destination whose screen is a webplayer order takes the command on
    # the page (V5); the native stop+relaunch never applies to a browser
    # session, and the refusal is gone: the current instance seeks itself
    native: list[Player] = []
    web_errs: list[str] = []
    web_queued: dict | None = None
    for m in targets:
        o = webplayer.live_order(db, m.id)
        if o is None:
            native.append(m)
            continue
        try:
            r = webplayer_flow.queue_seek(db, o.launch_id, position)
            web_queued = r.get("queued") or web_queued
        except HTTPException as e:
            web_errs.append(f"{m.name}: {e.detail}")
    if not native:
        if web_errs:
            raise HTTPException(502, "could not seek: " + "; ".join(web_errs))
        out = {"ok": True, "player": player.name, "position": position}
        if web_queued:
            out["queued"] = web_queued
        return out
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "VASS_HA_URL/VASS_HA_TOKEN missing to control players")
    errs: list[str] = []
    downgraded = False
    for m in native:
        try:
            downgraded = await _seek_one(db, request, m, position) or downgraded
        except HTTPException as e:
            errs.append(f"{m.name}: {e.detail}")
        except ha.HAError as e:
            errs.append(f"{m.name}: {e}")
    if errs and len(errs) == len(native) and not web_errs:
        raise HTTPException(502, "could not seek: " + "; ".join(errs))
    out = {"ok": True, "player": player.name, "position": position}
    if downgraded:
        out["downgraded"] = True
    if errs or web_errs:
        out["errors"] = errs + web_errs
    return out


async def set_tracks(db: Session, player_id: int, audio: str = "",
                     subs: str = "", launch_id: str = "") -> dict:
    """V5: change the audio/subtitle track of a webplayer order on the live
    page (Shaka's forced selection — the same switch the relay performs on an
    HLS master). Scoped like every other control: unknown id 404, another
    destination's 409 stale. Only webplayer screens take a hot track change
    through here — the native lanes relaunch with the new pick (the card's
    route), so a destination without a live order is an honest 400."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "player not found")
    from . import webplayer_flow
    lid = str(launch_id or "").strip()
    if not lid:
        o = webplayer.live_order(db, player_id)
        if not o:
            raise HTTPException(400, f"{player.name} has no live webplayer "
                                     "order to change tracks on")
        lid = o.launch_id
    else:
        o = db.get(WebLaunch, lid)
        if not o:
            raise HTTPException(404, "unknown launch")
        if o.player_id != player_id:
            raise HTTPException(409, "stale order: that launch belongs to "
                                    "another destination")
    out = webplayer_flow.queue_tracks(db, lid, audio, subs)
    out["player"] = player.name
    return out


# a live webplayer order's state → what the bar paints (§V4.3): while the
# order lives it owns the screen, so the native sensor's idle is not the
# truth. opening/authorizing/loading/stopping all read as «loading»: the
# screen is getting ready or closing, nothing has collapsed.
_WEB_ORDER_STATES = {"opening": "loading", "authorizing": "loading",
                     "loading": "loading", "playing": "playing",
                     "paused": "paused", "stopping": "loading"}


async def now_playing(db: Session) -> list[dict]:
    """Live status per player reading HA's sensors (cheap: one get_states)."""
    out = []
    states: dict[str, str] = {}
    vols: dict[str, float] = {}
    titles: dict[str, str] = {}
    if ha.ha_url() and ha.ha_token():
        try:
            for ent in await ha.get_states(ha.ha_url(), ha.ha_token()):
                eid = ent.get("entity_id", "")
                states[eid] = ent.get("state", "")
                a = ent.get("attributes") or {}
                vl = a.get("volume_level")
                if vl is not None:
                    vols[eid] = vl
                if a.get("media_title"):
                    titles[eid] = a["media_title"]
        except ha.HAError:
            pass
    entries: dict[int, dict] = {}
    for p in db.exec(select(Player).order_by(Player.id)).all():
        cfg = players.config_of(p)
        state = states.get(cfg.get("state_sensor", ""), "")
        title = states.get(cfg.get("title_sensor", ""), "")
        error = states.get(cfg.get("error_sensor", ""), "")
        vol_ent = cfg.get("volume_state") or cfg.get("volume_entity")
        # generic media_player (discovered): its own entity is the sensor
        mp = cfg.get("media_player_entity")
        if mp and not cfg.get("state_sensor"):
            state = states.get(mp, "")
            title = titles.get(mp, "")
        # the player's live session (play() left it): it dictates duration
        # and gives meaning to the seek's grace
        live = None
        if cfg.get("state_sensor") or mp:
            live = db.exec(select(PlaybackSession).where(
                PlaybackSession.player_id == p.id,
                PlaybackSession.state == "playing").order_by(
                PlaybackSession.id.desc())).first()
        # after a seek the device goes through loading/asking/idle for a few
        # seconds: with a live session and inside the grace it's painted as
        # "buffering" — it's playing, it's just re-bufferizing the relaunch
        if (live and state not in ("playing", "paused", "buffering")
                and _seek_grace(p.id)):
            state = "buffering"
        pos = _estimate_pos(p.id, state, title) if cfg.get("state_sensor") else None
        # duration of the item playing: the live session knows it (play()
        # left it): that way the bar works even if whoever plays is
        # elsewhere (voice, another browser, a curl…)
        dur = 0
        if state in ("playing", "paused", "buffering", "loading"):
            dur = live.duration_s if live else 0
        # a live webplayer order owns the screen (§V4.3): its state is the
        # truth, not the native sensor — the Show's video_state reads idle
        # while the browser page plays, and the bar would collapse. The
        # order's session (born with the first frames) carries the position
        # the page reports; V5 seeks and switches tracks on that instance.
        worder = webplayer.live_order(db, p.id) if p.kind != "browser" else None
        if worder:
            state = _WEB_ORDER_STATES.get(worder.state, "loading")
            title = worder.title or title
            wsess = (db.get(PlaybackSession, worder.session_id)
                     if worder.session_id else None)
            pos = wsess.position_s if wsess else None
            dur = wsess.duration_s if wsess else 0
        e = {**players.player_json(p),
             "ha_connected": bool(states),
             "state": state, "title": title, "error": error,
             "volume": vols.get(vol_ent) if vol_ent else None,
             "position": pos, "duration": dur or None,
             "playing": state in ("playing", "buffering"),
             "paused": state == "paused"}
        if worder:
            e["webplayer"] = {"launch_id": worder.launch_id,
                              "state": worder.state}
            # V5: the page seeks itself (the command rides to the instance,
            # no relaunch) — the bar may offer the seek row
            e["supports_seek"] = True
        if live:
            # card of what's sounding now (play() left it): the HA UI paints
            # content kind, series/episode and cover art with it
            e.update(watch_kind=live.watch_kind or "", show=live.show or "",
                     season=live.season, ep=live.ep, thumb=live.thumb or "")
            if live.item_key.startswith("plex:"):
                _, _, librk = live.item_key.partition(":")
                lib_id, _, rk = librk.partition(":")
                e["lib_id"] = int(lib_id) if lib_id.isdigit() else None
                e["rating_key"] = rk
            # a plugin relay session carries what the stream announced: the
            # web paints its track selectors and «from the beginning» with it
            ent = plugin_relay(relay_token_of(live.stream_url))
            if ent:
                # a VOD's window is the whole program, not a rewind window:
                # echoing it would hand the bar the frozen dvr/dvr clock
                e["dvr_seconds"] = 0 if ent.get("vod") else int(ent.get("dvr") or 0)
                # the launched choice: the token's when it recorded one, else
                # the session's (both are written by play(); either answers)
                e["audio"] = (str(ent["audio"]) if ent.get("audio") is not None
                              else live.audio or "")
                e["subs"] = (str(ent["subs"]) if ent.get("subs") is not None
                             else live.subs or "")
                e["start_back"] = int(ent.get("start") or 0)
                e["program_start"] = int(ent.get("program_start") or 0)
                e["program_end"] = int(ent.get("program_end") or 0)
            # what the stream announced: the relay's live entry when there is
            # one (the HLS probe or the resolve's own announcement), else the
            # session's copy — a VOD (Plex, files, Dispatcharr VOD, or a
            # plugin VOD whose resolve announced tracks): the bar paints its
            # selectors from it, with the choice this playback was launched
            # with
            tracks = (ent or {}).get("tracks")
            if not tracks and live.tracks_json:
                try:
                    tracks = json.loads(live.tracks_json)
                except ValueError:
                    tracks = None
            if tracks:
                e["tracks"] = tracks
                if not ent:
                    e["audio"] = live.audio
                    e["subs"] = live.subs
        if worder:
            # V5: the flow knows what the screen can switch — the tracks the
            # relay probed (or the resolve announced) and the track choice
            # queued so far. The bar paints its selectors with this, exactly
            # like it does for a relayed stream (same shape, same semantics).
            # The DVR window is NOT echoed: «from the beginning» would relaunch
            # (a new order on a busy screen); the seek caps to the window
            # server-side, where the flow's description knows it.
            from . import webplayer_flow
            fl = webplayer_flow._flow(db, worder.launch_id) or {}
            desc = fl.get("desc") or {}
            if desc.get("tracks"):
                e["tracks"] = desc["tracks"]
            e["audio"] = str(fl.get("audio") or "")
            e["subs"] = str(fl.get("subs") or "")
        entries[p.id] = e
        out.append(e)
    # groups have no sensor of their own: their state is their members'
    # (playing if any plays, paused if all the active ones are paused)
    for p in db.exec(select(Player).where(Player.kind == "group")).all():
        e = entries.get(p.id)
        if not e:
            continue
        mem = [entries[i] for i in (players.config_of(p).get("members") or [])
               if i in entries]
        sts = [m["state"] for m in mem]
        e["state"] = ("playing" if any(s in ("playing", "buffering") for s in sts)
                      else "paused" if "paused" in sts else "")
        e["playing"] = e["state"] in ("playing", "buffering")
        e["paused"] = e["state"] == "paused"
        e["title"] = next((m["title"] for m in mem if m["title"]), "")
        e["position"] = next((m["position"] for m in mem
                              if m.get("position") is not None), None)
        e["duration"] = next((m["duration"] for m in mem if m.get("duration")), None)
        e["supports_pause"] = any(m["supports_pause"] for m in mem)
        e["supports_seek"] = any(m.get("supports_seek") for m in mem)
        e["supports_volume"] = any(m["supports_volume"] for m in mem)
        e["volume"] = next((m["volume"] for m in mem if m.get("volume") is not None), None)
        e["members"] = [m["name"] for m in mem]
    return out
