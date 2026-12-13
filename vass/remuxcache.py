"""Remux cache: normalized streams (aa/va/remux) start flying immediately as
fMP4 over a pipe, and in the background the full file gets remuxed to an MP4
with moov at the front; when it's ready the frontend jumps to it and regains
fast-forward (served with Range).
"""
import hashlib
import subprocess
import threading
from pathlib import Path

from . import config

CACHE_DIR = Path(config.DATA_DIR) / "remuxcache"
MAX_BYTES = 15 * 1024 ** 3          # cache ceiling; purged LRU-style (atime)
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def key_for(ident: str) -> str:
    return hashlib.sha1(ident.encode()).hexdigest()


def cached(key: str) -> Path | None:
    p = CACHE_DIR / f"{key}.mp4"
    return p if p.is_file() else None


def start(key: str, cmd: list[str]) -> None:
    """Launches the remux ffmpeg (cmd without output file) once per key.
    On success it renames .part → .mp4; the error is stored in the state so
    we don't retry in a loop."""
    with _lock:
        if key in _jobs:
            return
        _jobs[key] = {"state": "running"}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def run():
        part = CACHE_DIR / f"{key}.part"
        try:
            r = subprocess.run(cmd + ["-y", str(part)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0 and part.is_file() and part.stat().st_size > 0:
                part.rename(CACHE_DIR / f"{key}.mp4")
                _evict()
                with _lock:
                    _jobs[key]["state"] = "ready"
                return
            part.unlink(missing_ok=True)
        except Exception:
            part.unlink(missing_ok=True)
        with _lock:
            _jobs[key]["state"] = "error"

    threading.Thread(target=run, daemon=True).start()


def _evict() -> None:
    try:
        files = sorted(CACHE_DIR.glob("*.mp4"), key=lambda f: f.stat().st_atime)
    except OSError:
        return
    total = sum(f.stat().st_size for f in files)
    for f in files:
        if total <= MAX_BYTES:
            break
        try:
            total -= f.stat().st_size
            f.unlink()
        except OSError:
            pass


def cleanup_parts() -> None:
    """Orphan .part files from a hard kill are worthless: gone at startup."""
    try:
        for p in CACHE_DIR.glob("*.part"):
            p.unlink(missing_ok=True)
    except OSError:
        pass
