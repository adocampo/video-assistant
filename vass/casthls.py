"""HLS wrapper for Google Cast devices.

Cast's media receiver does not play a bare MPEG-TS stream, which is what VASS
serves for live TV and for anything normalized. The same stream repackaged as
HLS (copy, no re-encoding) plays, as long as the sender says the segments are
TS. Sessions are created by VASS itself: the public URL carries only a random
id, never a source URL.
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config

log = logging.getLogger("vass.casthls")

_ROOT = Path(config.CACHE_DIR) / "casthls"
_NAME_RE = re.compile(r"index\.m3u8|seg\d+\.ts")
_OVEN_RE = re.compile(r"[?&](aindex|sindex|venc|start|vh)=")
MAX_SESSIONS = 4
# seconds without a request before ffmpeg is stopped: a playing live stream
# polls every few seconds; a paused movie may stay quiet for long
_IDLE = {True: 60, False: 1800}

_sessions: dict[str, "_Session"] = {}
_reaper: asyncio.Task | None = None


class _Session:
    def __init__(self, src: str, live: bool):
        self.live = live
        self.dir = _ROOT / secrets.token_urlsafe(16)
        self.dir.mkdir(parents=True)
        self.seen = time.monotonic()
        window = (["-hls_list_size", "6", "-hls_flags", "delete_segments"]
                  if live else
                  ["-hls_list_size", "0", "-hls_playlist_type", "event"])
        self.proc = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src,
             "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
             "-f", "hls", "-hls_time", "2", *window,
             "-hls_segment_filename", str(self.dir / "seg%05d.ts"),
             str(self.dir / "index.m3u8")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


def needs_wrap(url: str) -> bool:
    """Is this one of VASS's MPEG-TS URLs?"""
    u = urlsplit(url)
    if u.path.startswith("/play/darr/"):
        return True
    if u.path.startswith("/play/darrvod/"):
        return bool(_OVEN_RE.search(url))        # the direct branch isn't TS
    if "fmt=ts" in u.query:
        return True
    return u.path == "/transcode" and "fmt=mp4" not in u.query


def is_live(url: str) -> bool:
    return urlsplit(url).path.startswith("/play/darr/")


def wrap(url: str) -> str:
    """Start repackaging `url` and return the playlist URL on the same server."""
    global _reaper
    while len(_sessions) >= MAX_SESSIONS:
        oldest = min(_sessions, key=lambda k: _sessions[k].seen)
        _sessions.pop(oldest).close()
    session = _Session(url, is_live(url))
    _sessions[session.dir.name] = session
    if _reaper is None or _reaper.done():
        _reaper = asyncio.get_running_loop().create_task(_reap_loop())
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}/play/hls/{session.dir.name}/index.m3u8"


async def file_for(sid: str, name: str) -> Path | None:
    """The playlist or segment to serve; waits for ffmpeg's first playlist."""
    session = _sessions.get(sid)
    if not session or not _NAME_RE.fullmatch(name):
        return None
    session.seen = time.monotonic()
    path = session.dir / name
    for _ in range(200):
        if path.is_file():
            return path
        if name != "index.m3u8" or session.proc.poll() is not None:
            break
        await asyncio.sleep(0.1)
    return path if path.is_file() else None


def reap(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for sid, s in list(_sessions.items()):
        if now - s.seen > _IDLE[s.live]:
            log.info("cast hls: closing idle session %s", sid[:6])
            _sessions.pop(sid).close()


def close_all() -> None:
    while _sessions:
        _sessions.popitem()[1].close()


async def _reap_loop() -> None:
    while _sessions:
        await asyncio.sleep(10)
        reap()
