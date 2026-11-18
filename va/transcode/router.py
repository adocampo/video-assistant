"""Rutas /transcode y /health — contrato idéntico al proxy v0.1 para que
script.plex_a_despacho siga funcionando sin tocar nada.

Nota de seguridad: van SIN auth (igual que v0.1) porque el script de HA las
usa; la protección real es que solo escucha en LAN. Endpoints propios van
bajo /api/*.
"""
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse

from .. import config
from . import core

router = APIRouter()


@router.get("/health")
def health():
    return {"ok": True, "gpu": core.GPU, "sessions": core.session_count()}


@router.get("/transcode")
def transcode(src: str = "", item: str = "", audio: str = "", subs: str = "",
              fmt: str = "ts", maxh: int | None = None, start: float = 0):
    if not src:
        return JSONResponse({"error": "falta src"}, status_code=400)
    if fmt not in ("ts", "mp4"):
        return JSONResponse({"error": "fmt debe ser ts o mp4"}, status_code=400)
    try:
        proc, sid, headers = core.start_session(
            src, item or None, audio, subs, fmt, maxh or config.DEF_MAXH,
            max(0.0, start))
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)

    def stream():
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            # el cliente se fue (stop del reproductor) o terminó: matar ffmpeg
            core.stop_session(sid, proc)

    return StreamingResponse(
        stream(),
        media_type="video/mp2t" if fmt == "ts" else "video/mp4",
        headers=headers,
    )
