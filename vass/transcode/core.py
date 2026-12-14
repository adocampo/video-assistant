"""Core of the transcode-proxy — ported verbatim from app.py v0.1.

Same design decisions (see docs/architecture.md): MPEG-TS over a pipe, local
reads when the file is mounted, subs extracted with cache and never blocking
the stream, audio selection with fallbacks, NVENC with CPU fallback, session
life tied to the connection.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
import uuid

from .. import config

VID, AUD, SUB = 1, 2, 3
# requested language -> ISO-639-2/1 codes to hunt in languageCode/languageTag
LANG = {"es": ("spa", "es"), "en": ("eng", "en"), "fr": ("fre", "fr"),
        "de": ("ger", "de"), "it": ("ita", "it"), "pt": ("por", "pt"),
        "ja": ("jpn", "ja"), "ca": ("cat", "ca")}
TEXT_SUBS = {"subrip", "ass", "ssa", "srt", "webvtt", "mov_text"}
# image subtitles (PGS): cached as .sup and burned via pgssub→libass
# (Plex reports the codec as "pgs"; ffprobe, as "hdmv_pgs_subtitle")
PGS_CODECS = {"hdmv_pgs_subtitle", "pgs"}
PGS = {"enabled": False}   # turned on by vass/settings.py (global settings)


def sub_codec_ok(codec: str) -> bool:
    """Can we serve this subtitle track (per global settings)?"""
    return codec in TEXT_SUBS or (PGS["enabled"] and codec in PGS_CODECS)


sessions: dict[str, subprocess.Popen] = {}
# sid → stream key (src+item+audio+subs+fmt+maxh): a seek relaunches the
# same key with another start; the old session is killed as the new one is
# born without waiting for the router to notice the disconnect (Starlette's
# sync generators don't always get to close and left orphaned ffmpegs)
session_keys: dict[str, str] = {}
sessions_lock = threading.Lock()
GPU = {"nvenc": False, "note": "not tested"}

# HDR (PQ/HLG) → SDR: without tonemap the conversion to 8 bits leaves the
# image almost black on any normal screen (PQ values get painted as if they
# were SDR). Chain in linear p010: measured on an RTX 3070 Ti + x264-nvenc
# over 4K HEVC, it gives ~1.3x when downscaling to 720 (at 1080 it doesn't
# beat direct play). It goes AFTER the scale: the float pipeline at 4K would
# eat the time the scale saves for the rest.
TONEMAP_VF = ["zscale=t=linear:npl=100", "tonemap=hable",
              "zscale=t=bt709:p=bt709:m=bt709:r=tv"]

sub_locks: dict = {}
# subtitle preparation jobs (progress for the frontend)
sub_jobs: dict[str, dict] = {}


def sub_job_key(item, want) -> str:
    return hashlib.sha1(f"{item}:{want}".encode()).hexdigest()


def register_sub_job(key: str) -> dict:
    """The in-flight job for that key, or a new one. Purges old finished ones."""
    job = sub_jobs.get(key)
    if not job or job["state"] != "running":
        if len(sub_jobs) > 200:
            for k in [k for k, v in sub_jobs.items() if v["state"] != "running"][:100]:
                del sub_jobs[k]
        job = {"state": "running", "pct": 0}
        sub_jobs[key] = job
    return job


def probe_gpu():
    """Checks whether this container can use NVENC (and therefore NVDEC)."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             # 64x64 NO: it's below NVENC's minimum («Frame Dimension less
             # than the minimum supported value») and the probe lied: a healthy
             # GPU passed for a nonexistent one and everything cooked on CPU at ~1x
             "-i", "color=c=black:s=320x240:d=0.1", "-c:v", "h264_nvenc",
             "-f", "null", "-"], capture_output=True, timeout=30)
        if r.returncode == 0:
            GPU.update(nvenc=True, note="h264_nvenc OK")
        else:
            GPU.update(nvenc=False, note="no NVENC: " + r.stderr.decode()[-160:])
    except Exception as e:
        GPU.update(nvenc=False, note=f"error: {e}")


def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def sub_ext(codec: str) -> str:
    """Cache extension per codec: ASS/SSA are stored as .ass (with their
    styles); converting them to SRT degrades the font size (leftover
    <font size=..> tags that libass interprets as enormous)."""
    return ".ass" if codec in ("ass", "ssa") else ".srt"


def extract_sub(path, index, dest, job=None, total_s=0, mode="srt"):
    """Extracts an embedded subtitle to SRT/ASS (full read of the file).
    mode="sup" dumps PGS as-is (stream copy, no decoding).

    With `job` + `total_s` it reports progress (ffmpeg's out_time / duration)
    so the frontend can show a bar while it prepares.
    """
    tmp = dest + ".tmp"
    codec_args = (["-c:s", "copy", "-f", "sup"] if mode == "sup"
                  else ["-c:s", "copy", "-f", "ass"] if mode == "ass"
                  else ["-c:s", "srt", "-f", "srt"])
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1",
           "-i", path, "-map", f"0:{index}", *codec_args, "-y", tmp]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        for line in proc.stdout:
            if job is not None and total_s and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    job["pct"] = max(0, min(99, int(us / (total_s * 1e6) * 100)))
                except ValueError:
                    pass
        proc.wait(timeout=60)
    except Exception:
        proc.kill()
        raise
    if proc.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise RuntimeError(f"subtitle extraction failed (rc={proc.returncode})")
    if dest.endswith(".ass"):
        # MKVs' ASS extradata usually carries a NUL that ffmpeg dumps verbatim;
        # libass stops parsing events from there on and NO subtitle shows
        # (silently). Out it goes.
        with open(tmp, "rb") as f:
            raw = f.read()
        if b"\x00" in raw:
            with open(tmp, "wb") as f:
                f.write(raw.replace(b"\x00", b""))
    os.replace(tmp, dest)
    if job is not None:
        job["pct"] = 100


def sub_cached(sub):
    """Cache file for that text track (.srt, or .ass for ASS/SSA).

    PGS are NO LONGER cached: the sup muxer rewrites the PTS from the internal
    headers of the segments instead of copying the container's, and subs
    burned from a .sup come out desynchronized («they start before the
    footage»). They're burned in-stream with sub_pgs_pad over the file itself,
    which is what mpv/Plex do."""
    cache = os.path.join(config.CACHE_DIR,
                         f"{sub['id']}{sub_ext(sub.get('codec') or '')}")
    return cache if (os.path.exists(cache) and os.path.getsize(cache) > 0) \
        else None


def sub_pgs_pad(streams, sub):
    """Filter pad to burn a PGS in-stream: '[0:s:N]' where N is its relative
    index among the file's subtitle tracks. None if it's not PGS (or the
    frontend didn't ask it by id and pick_sub returned something else)."""
    if not sub or (sub.get("codec") or "") not in PGS_CODECS:
        return None
    subs = sorted((s for s in streams if s.get("streamType") == SUB),
                  key=lambda s: s.get("index")
                  if s.get("index") is not None else 1 << 30)
    for i, s in enumerate(subs):
        if s.get("id") == sub.get("id"):
            return f"[0:s:{i}]"
    return None


def sub_cue_count(path):
    """Number of cues of a cached subtitle.

    SRT: '-->' lines. ASS: 'Dialogue:' events. PGS (.sup): packet count; we
    overcount (each cue is several segments + EOF) but for the «full track»
    threshold it doesn't matter: a credits track still has very few."""
    if path.endswith(".sup"):
        try:
            r = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "s",
                 "-count_packets", "-show_entries", "stream=nb_read_packets",
                 "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=60)
            return int((r.stdout or "0").strip() or 0)
        except Exception:
            return 0
    needle = "Dialogue:" if path.endswith(".ass") else "-->"
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return sum(1 for ln in f if needle in ln)
    except OSError:
        return 0


def extract_bg(sub, src, job=None, total_s=0):
    """Extracts subs in the background: the first playback will go without
    them, the following ones will have them cached (we don't make the player
    wait). `src` can be a local file or Plex's HTTP URL (ffmpeg reads both).
    Returns the number of cues extracted (0 if it failed). PGS are not
    extracted: they're burned in-stream (see sub_pgs_pad)."""
    if (sub.get("codec") or "") in PGS_CODECS:
        return 0
    try:
        ext = sub_ext(sub.get("codec") or "")
        cache = os.path.join(config.CACHE_DIR, f"{sub['id']}{ext}")
        lock = sub_locks.setdefault(sub["id"], threading.Lock())
        with lock:
            if not (os.path.exists(cache) and os.path.getsize(cache) > 0):
                extract_sub(src, sub["index"], cache, job, total_s,
                            mode=ext[1:])
        return sub_cue_count(cache)
    except Exception as e:
        sys.stderr.write(f"extract_bg {sub['id']} failed: {e}\n")
        if job is not None:
            job["state"] = "error"
        return 0


def extract_candidates_bg(cands, src, min_cues, job=None, total_s=0):
    """Some releases carry partial SRTs (signs only) as first track: extract
    candidates in series until one looks complete."""
    for s in cands:
        hit = sub_cached(s)
        if hit:
            if sub_cue_count(hit) >= min_cues:
                return
            continue
        if job is not None:
            job["pct"] = 0
        if extract_bg(s, src, job, total_s) >= min_cues:
            return


def subs_prepare_bg(cands, src, min_cues, job, total_s=0):
    """Preparation thread: leaves the job ready/error for polling."""
    try:
        extract_candidates_bg(cands, src, min_cues, job, total_s)
        if job["state"] == "running":
            job["state"] = "ready"
    except Exception as e:
        sys.stderr.write(f"subs_prepare failed: {e}\n")
        job["state"] = "error"


def part_from_src(src, item):
    """Plex part (with its Stream) via /library/metadata/<ratingKey>.

    /library/parts/<id> serves the file, not metadata.
    """
    m = re.search(r"/library/parts/(\d+)/", src)
    if not m:
        raise ValueError("src must be a Plex URL /library/parts/<id>/...")
    if not item:
        raise ValueError("item missing (ratingKey of the Plex item)")
    tok = re.search(r"[?&]X-Plex-Token=([^&]+)", src)
    from urllib.parse import urlparse
    u = urlparse(src)
    api = f"{u.scheme}://{u.netloc}/library/metadata/{item}?includeDetails=1"
    if tok:
        api += f"&X-Plex-Token={tok.group(1)}"
    mc = get_json(api).get("MediaContainer") or {}
    metas = mc.get("Metadata") or []
    if not metas:
        raise ValueError("Plex did not return the item")
    part_id = m.group(1)
    for media in (metas[0].get("Media") or []):
        for part in (media.get("Part") or []):
            if str(part.get("id")) == part_id:
                part["_base"] = f"{u.scheme}://{u.netloc}"
                part["_tok"] = tok.group(1) if tok else ""
                return part
    raise ValueError("the src's partID is not in the item")


def lang_ok(stream, want):
    codes = LANG.get(want, (want,))
    return (stream.get("languageCode") in codes
            or stream.get("languageTag") in codes)


def sub_forced(sub):
    """Forced track: by the container's flag or by the title («Forced»,
    «Forzados»…). Many re-releases only mark it in the title, and forced
    tracks (signs) must never be picked as the normal subtitle."""
    return bool(sub.get("forced")) or bool(
        re.search(r"forc|forz", sub.get("title") or "", re.I))


def pick_audio(streams, want):
    auds = [s for s in streams if s.get("streamType") == AUD]
    if not auds:
        raise ValueError("no audio tracks")
    if want:
        if str(want).isdigit():
            # the bar's popup asks for the exact track by Plex id (several
            # tracks can share a language: the first isn't necessarily it)
            hit = next((s for s in auds if s.get("id") == int(want)), None)
            if hit:
                return hit, True
        for s in auds:
            if lang_ok(s, want):
                return s, True
    for key in ("selected", "default"):
        for s in auds:
            if s.get(key):
                return s, False
    return auds[0], False


def pick_sub(streams, want):
    if not want:
        return None
    if str(want).isdigit():
        # the frontend can ask for the exact track by Plex id (several tracks
        # in the same language: the first isn't necessarily the good one)
        return next((s for s in streams if s.get("streamType") == SUB
                     and s.get("id") == int(want)), None)
    subs = [s for s in streams if s.get("streamType") == SUB
            and sub_codec_ok(s.get("codec") or "") and lang_ok(s, want)]
    # prefer a full subtitle: the «forced» one only carries on-screen texts
    subs = [s for s in subs if not sub_forced(s)] or subs
    # if we already have one extracted, stick with the fullest one: between
    # tracks of the same language the first is sometimes signs only. Text
    # tracks beat PGS even with fewer cues (cheap and editable)
    best, best_n = None, -2
    for s in subs:
        p = sub_cached(s)
        n = sub_cue_count(p) if p else -1
        if p and p.endswith(".sup"):
            n -= 10 ** 9
        if n > best_n:
            best, best_n = s, n
    return best


_no_hwaccel: set[str] = set()   # sources whose NVDEC stream didn't swallow
                                # the trimmed surfaces (see drain_stderr)


def build_cmd(src, streams, video, audio, sub_file, maxh, fmt, pgs_pad=None,
              start=0.0, fast_seek=True, hwaccel=True):
    # PGS: the subtitles filter only accepts text; image tracks are composed
    # in-stream (sub2video + scale2ref to the output size + overlay) using the
    # file itself, with the container's PTS (those of an extracted .sup come
    # from the PGS headers and come out desynchronized)
    # `start` (seconds) enables seeking: -ss on the INPUT (fast: byte seek on
    # files and Range on HTTP) and the output stream starts at ~0.
    # `fast_seek=False` puts it AFTER -i: there are containers (AVI without
    # index over HTTP) where the byte cut lands mid-GOP and inside is junk:
    # the h264 that comes out has no SPS and the device won't probe it
    # («it's H264 and cannot be decoded»). Decoding from 0 to the cut is
    # slow but clean.
    pgs = bool(pgs_pad)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning"]
    if GPU["nvenc"] and hwaccel:
        cmd += ["-hwaccel", "cuda"]
    if start > 0 and fast_seek:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-analyzeduration", "20000000", "-probesize", "20000000",
            "-rw_timeout", "20000000", "-i", src]
    if start > 0 and not fast_seek:
        cmd += ["-ss", f"{start:.3f}"]
    scale = f"scale=-2:{maxh}" if (video.get("height") or 0) > maxh else None
    if pgs:
        ref = "[0:v]"
        fc = []
        if scale:
            fc.append(f"[0:v]{scale}[base]")
            ref = "[base]"
        fc += [f"{pgs_pad}{ref}scale2ref[pgs][m]",
               "[m][pgs]overlay=eof_action=pass,format=yuv420p[v]"]
        cmd += ["-filter_complex", ";".join(fc), "-map", "[v]"]
    else:
        cmd += ["-map", f"0:{video['index']}"]
    cmd += ["-map", f"0:{audio['index']}", "-sn", "-dn", "-map_chapters", "-1"]
    if not pgs:
        vf = []
        if scale:
            vf.append(scale)
        if video.get("hdr"):
            # -pix_fmt yuv420p below already trims the bits, but without
            # tonemap the PQ gets painted as SDR: on the Show/Panel the movie
            # comes out pitch black
            vf += TONEMAP_VF
        if sub_file:
            # after -ss on the input the PTS come out overshooting to ~0, but
            # the SRT keeps its absolute times: we shift the timeline for the
            # subtitles filter and put it back right after
            if start > 0:
                vf += [f"setpts=PTS+{start:.3f}/TB"]
            vf += ["format=yuv420p", f"subtitles=filename={sub_file}"]
            if start > 0:
                vf += [f"setpts=PTS-{start:.3f}/TB"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
    if GPU["nvenc"]:
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr",
                "-b:v", config.VB, "-maxrate", config.VB, "-bufsize", "6000k"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    cmd += ["-pix_fmt", "yuv420p", "-g", "50",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    if fmt == "mp4":
        cmd += ["-f", "mp4", "-movflags",
                "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
    else:
        cmd += ["-f", "mpegts", "-muxdelay", "0", "-muxpreload", "0", "pipe:1"]
    return cmd


def drain_stderr(proc, sid, key=None):
    # «NVDEC requires N decode surfaces, exceeding the hardware limit…»: the
    # stream asks for more surfaces than NVDEC gives (driver's ceiling, not
    # ffmpeg's: extra_hw_frames doesn't paint here) and ffmpeg trims «Decoding
    # may fail». It might still decode (the ceiling is the level's worst
    # case); if it ALSO dies, we mark the source: the next session goes
    # without hwaccel (decode by CPU; the filter and NVENC work in memory
    # anyway)
    suspect = False
    for line in iter(proc.stderr.readline, b""):
        txt = line.decode(errors="replace")
        sys.stderr.write(f"[ffmpeg {sid}] {txt}")
        if key and "exceeding the hardware limit" in txt:
            suspect = True
    if suspect and proc.wait() != 0:
        if len(_no_hwaccel) > 100:
            _no_hwaccel.clear()
        _no_hwaccel.add(key)
        sys.stderr.write(f"[ffmpeg {sid}] NVDEC can't digest this stream "
                         f"(surfaces trimmed and it died): no hwaccel from here on\n")


def start_session(src: str, item: str | None, audio_want: str, subs_want: str,
                  fmt: str, maxh: int, start: float = 0.0, stag: str = ""):
    """Prepares everything (Plex metadata, subs, ffmpeg) before sending headers.

    `start` = seek seconds: the frontend requeues the session there when the
    user drags the bar (a live stream can't be scrubbed).

    Returns (proc, sid, headers). Any failure here is translated into a
    JSON 502 in the router — same as v0.1.
    """
    part = part_from_src(src, item)
    streams = part.get("Stream", [])
    video = next((s for s in streams if s.get("streamType") == VID), None)
    if video is None:
        raise ValueError("the part has no video track")
    audio, audio_matched = pick_audio(streams, audio_want)
    # if the file is mounted here (same path Plex sees), local read beats HTTP
    local = part.get("file")
    input_src = local if (local and os.path.exists(local)) else src
    sub = pick_sub(streams, subs_want)
    sub_file = None
    sub_pending = False
    pgs_pad = None
    if sub:
        by_id = str(subs_want).isdigit()
        pgs_pad = sub_pgs_pad(streams, sub)
        # «complete» ≈ one cue per 2 min of footage (conservative threshold)
        min_cues = max(10, int(part.get("duration") or 0) // 120000)
        sub_file = sub_cached(sub) if pgs_pad is None else None
        # a cached but partial track (signs-only SRT) is worthless: better to
        # go without subs and let the thread try the sibling tracks
        if sub_file and not by_id and sub_cue_count(sub_file) < min_cues:
            sub_file = None
        if pgs_pad is None and sub_file is None:
            # never block or bring the stream down for subs: extract in the
            # background (mounted file or HTTP against Plex) and play this
            # time without them; next time they'll be cached
            src_file = local if (local and os.path.exists(local)) else src
            if by_id:
                cands, min_cues = [sub], 0
            else:
                cands = [s for s in streams if s.get("streamType") == SUB
                         and s.get("codec") in TEXT_SUBS
                         and lang_ok(s, subs_want)
                         and not sub_forced(s)] or [sub]
            job = register_sub_job(sub_job_key(item or "", subs_want))
            threading.Thread(target=subs_prepare_bg,
                             args=(cands, src_file, min_cues, job,
                                   (part.get("duration") or 0) / 1000),
                             daemon=True).start()
            sub_pending = True
    with sessions_lock:
        # same key = same stream (typical: seek requeueing). Nobody consumes
        # the old session anymore: out it goes
        key = f"{src}|{item}|{audio_want}|{subs_want}|{fmt}|{maxh}|{stag}"
        stale = [(s, pr) for s, pr in sessions.items() if session_keys.get(s) == key]
        for s, _ in stale:
            sessions.pop(s, None)
            session_keys.pop(s, None)
        if len(sessions) >= config.MAX_SESSIONS:
            raise RuntimeError(f"proxy saturated ({config.MAX_SESSIONS} sessions)")
        proc = subprocess.Popen(
            build_cmd(input_src, streams, video, audio, sub_file, maxh, fmt,
                      pgs_pad=pgs_pad, start=max(0.0, start),
                      # AVI over HTTP doesn't allow the byte cut (lands mid-
                      # GOP: junk → h264 without SPS): seek by decoding
                      fast_seek=(part.get("container") or "").lower() != "avi",
                      # stream that already blew up with the trimmed NVDEC
                      # surfaces: software decoding from here on
                      hwaccel=src not in _no_hwaccel),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # uuid and not id(proc): when a dead Popen is collected Python reuses
        # its address and the new one inherited the old's sid → the previous
        # stream's finally deleted the new session from the registry (orphans)
        sid = uuid.uuid4().hex
        sessions[sid] = proc
        session_keys[sid] = key
    for s, p in stale:
        threading.Thread(target=stop_session, args=(s, p), daemon=True).start()
    threading.Thread(target=drain_stderr, args=(proc, sid, src), daemon=True).start()
    headers = {
        "X-Audio-Lang": audio.get("languageTag") or audio.get("languageCode") or "",
        "X-Audio-Matched": "1" if audio_matched else "0",
        "X-Subs": "pending" if sub_pending else ("1" if sub_file or pgs_pad else "0"),
    }
    return proc, sid, headers


def stop_session(sid: str, proc):
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass
    with sessions_lock:
        sessions.pop(sid, None)
        session_keys.pop(sid, None)


def session_count() -> int:
    with sessions_lock:
        return len(sessions)
