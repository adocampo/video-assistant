"""/transcode and /health routes — contract identical to proxy v0.1 so old
integrations keep working without touching anything.

Security note: they go WITHOUT auth (same as v0.1) because the HA scripts use
them; the real protection is that it only listens on LAN. Own endpoints go
under /api/*.
"""
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
import anyio

from .. import config
from . import core

router = APIRouter()


@router.get("/health")
def health():
    return {"ok": True, "gpu": core.GPU, "sessions": core.session_count()}


@router.get("/transcode")
def transcode(src: str = "", item: str = "", audio: str = "", subs: str = "",
              fmt: str = "ts", maxh: int | None = None, start: float = 0,
              s: str = ""):
    # s: player session tag (each member of a group requests the same stream;
    # without a tag the second one would kill the first when deduplicating)
    if not src:
        return JSONResponse({"error": "src is missing"}, status_code=400)
    if fmt not in ("ts", "mp4"):
        return JSONResponse({"error": "fmt must be ts or mp4"}, status_code=400)
    try:
        proc, sid, headers = core.start_session(
            src, item or None, audio, subs, fmt, maxh or config.DEF_MAXH,
            max(0.0, start), stag=s[:16])
    except Exception as e:
        # without a log there's no way to know why a seek returns 502
        print(f"[transcode] 502: {e}", flush=True)
        return JSONResponse({"error": str(e)}, status_code=502)

    async def stream():
        # ASYNC generator on purpose: when the client leaves, Starlette
        # cancels the task and the CancelledError lands on the await → the
        # finally always kills ffmpeg. With the classic sync generator the
        # thread stayed blocked in read() and the session was left orphaned
        try:
            while True:
                chunk = await anyio.to_thread.run_sync(proc.stdout.read, 65536)
                if not chunk:
                    break
                yield chunk
        finally:
            # the client left (player stop) or finished: kill ffmpeg
            core.stop_session(sid, proc)

    return StreamingResponse(
        stream(),
        media_type="video/mp2t" if fmt == "ts" else "video/mp4",
        headers=headers,
    )
