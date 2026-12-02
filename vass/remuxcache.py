"""Caché de remux: los streams normalizados (aa/va/remux) empiezan a volar
inmediatamente como fMP4 por pipe, y en background se remuxea el fichero
completo a un MP4 con moov al principio; cuando está, el frontend salta a él
y recupera el avance rápido (servido con Range).
"""
import hashlib
import subprocess
import threading
from pathlib import Path

from . import config

CACHE_DIR = Path(config.DATA_DIR) / "remuxcache"
MAX_BYTES = 15 * 1024 ** 3          # techo del caché; se purga por LRU (atime)
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def key_for(ident: str) -> str:
    return hashlib.sha1(ident.encode()).hexdigest()


def cached(key: str) -> Path | None:
    p = CACHE_DIR / f"{key}.mp4"
    return p if p.is_file() else None


def start(key: str, cmd: list[str]) -> None:
    """Lanza el ffmpeg de remux (cmd sin fichero de salida) una sola vez por
    clave. Al terminar renombra .part → .mp4; el error se guarda en el estado
    para no reintentar en bucle."""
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
    """Los .part huérfanos de un corte brusco no valen: fuera al arrancar."""
    try:
        for p in CACHE_DIR.glob("*.part"):
            p.unlink(missing_ok=True)
    except OSError:
        pass
