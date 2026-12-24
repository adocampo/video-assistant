"""Web player pages and the V4 launch flow.

Two families of routes live here:

1. The reserved ``/player`` pages (experimental, TECHO5 Echo Show bench).
   ``/player/demo`` plays the public Widevine sample; ``/player/r/{launch_id}``
   serves the SAME built player page, which — from V4 on — is the real launch
   page: it claims the order, fetches the playback description and reports
   frames. The launch_id identifies the order, it never grants access (the
   claim token does, and only for that order). With ``VASS_WEBPLAYER_ENABLED``
   off (the default) every route under ``/player`` answers 404 — the SPA
   catch-all must never swallow it into ``index.html`` with a 200.

2. The flow API (``/api/webplayer/{launch_id}/…``, V4): claim, state, start,
   events, end, eme. The page (the Echo's browser) has no VASS session: its
   credential is the claim token, valid for one order. There is no approval
   route — the claim is the whole authorization (the owner runs a trusted
   home: voice in, playback out). Timing follows §5 of the common contract
   (30 s open, 45 s first frame, 10 s heartbeat, 40 s expiry); the server's
   clock is the only clock that counts.

The whole ``/player`` prefix is reserved: the demo page is built by Vite
(entry ``web/player.html`` → ``vass/static/player.html``) and served here
with no-store/no-referrer and a CSP narrowed to what the player actually
needs: own scripts, own styles (inline), manifests and licenses over https,
media through MSE blobs.
"""
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session

from .. import config, webplayer, webplayer_flow
from ..db import engine

router = APIRouter(tags=["webplayer"])

# vite build output; tests repoint this to a fixture file
STATIC_DIR = Path(__file__).parent.parent / "static"
PLAYER_HTML = STATIC_DIR / "player.html"

PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline';"
        " img-src 'self' data:; media-src blob:; manifest-src 'self';"
        " connect-src 'self' https:; worker-src blob:; child-src blob:"
    ),
}

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _enabled() -> None:
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)


@router.get("/player/demo", include_in_schema=False)
def demo_page():
    _enabled()
    if not PLAYER_HTML.is_file():
        # built output missing: say so instead of serving the SPA by mistake
        raise HTTPException(503, "player page not built (npm --prefix web run build)")
    return FileResponse(PLAYER_HTML, media_type="text/html", headers=PAGE_HEADERS)


@router.get("/player/r/{launch_id}", include_in_schema=False)
def launch_page(launch_id: str):
    """The per-launch page (V4): the same built player page as the demo —
    its script claims the order and plays right away (there is no approval
    code). The route itself carries NO order data (an id that was
    never an order is answered by the page's own claim/state calls, not by
    the HTML). An id that is not a UUID was never an order: 404 (the SPA
    must not answer it either)."""
    _enabled()
    if not _UUID_RE.match(launch_id):
        raise HTTPException(404)
    if not PLAYER_HTML.is_file():
        raise HTTPException(503, "player page not built (npm --prefix web run build)")
    return FileResponse(PLAYER_HTML, media_type="text/html", headers=PAGE_HEADERS)


@router.get("/player/{rest:path}", include_in_schema=False)
def reserved(rest: str):
    # shield the prefix from the SPA catch-all, flag on or off
    raise HTTPException(404)


# --- the flow API (V4) --------------------------------------------------------
# The page's credential is the claim token (one per order, born with the
# claim). These routes are unauthenticated by design: the Echo's browser
# has no VASS session, and the launch_id + token grant nothing but this
# order's own flow — no media, no other order, no account. There is no
# signed-in route: the claim is the whole authorization.

class StartIn(BaseModel):
    token: str = ""


class EventsIn(BaseModel):
    token: str = ""
    state: str = ""
    seq: int = 0
    # V5: position/duration are REPORTED, not defaulted — a beat that carries
    # no position never rewrites the last real one (the heartbeat used to
    # arrive without one and the session clock fell to 0)
    position: float | None = None
    duration: float | None = None
    error: str = ""


class EndIn(BaseModel):
    token: str = ""


class ControlsIn(BaseModel):
    token: str = ""
    since: int = 0            # last command id this page applied


class EmeIn(BaseModel):
    token: str = ""
    key_systems: list[str] = []


def _lid(launch_id: str) -> str:
    """The flow routes only ever see UUID-shaped ids (the page's URL is the
    exact three-segment path); anything else 404s before the DB."""
    if not _UUID_RE.match(launch_id):
        raise HTTPException(404)
    return launch_id


@router.post("/api/webplayer/{launch_id}/claim")
def flow_claim(launch_id: str):
    """The screen claims the order: the token that signs its further calls.
    Only while the order is `opening`."""
    _enabled()
    with Session(engine) as db:
        return webplayer_flow.claim(db, _lid(launch_id))


@router.get("/api/webplayer/{launch_id}/state")
def flow_state(launch_id: str):
    """The order's public state (no content data): what shows the final
    message when the order is terminal."""
    _enabled()
    with Session(engine) as db:
        return webplayer_flow.state(db, _lid(launch_id))


@router.post("/api/webplayer/{launch_id}/start")
async def flow_start(launch_id: str, payload: StartIn):
    """The claimed screen fetches the playback description — exactly one
    emission is opened here, and a repeat returns the same description."""
    _enabled()
    with Session(engine) as db:
        return await webplayer_flow.start(db, _lid(launch_id), payload.token)


@router.post("/api/webplayer/{launch_id}/events")
async def flow_events(launch_id: str, payload: EventsIn):
    """One telemetry beat (sequence, state, position, duration): the first
    `playing` opens the single session; every beat renews the report
    deadline. Old sequences are refused."""
    _enabled()
    body = payload.model_dump()
    token = body.pop("token")
    with Session(engine) as db:
        return await webplayer_flow.events(db, _lid(launch_id), token, body)


@router.post("/api/webplayer/{launch_id}/controls")
def flow_controls(launch_id: str, payload: ControlsIn):
    """The page's control poll (V5): the seek/track commands queued on the
    order after `since`, for the claimed instance only. The page applies
    them with Shaka on its own instance — no relaunch, no second seat."""
    _enabled()
    with Session(engine) as db:
        return webplayer_flow.controls(db, _lid(launch_id), payload.token,
                                       payload.since)


@router.post("/api/webplayer/{launch_id}/end")
async def flow_end(launch_id: str, payload: EndIn):
    """Idempotent close from the screen (its claim token). A terminal order
    is an honest no-op."""
    _enabled()
    with Session(engine) as db:
        return await webplayer_flow.end(db, _lid(launch_id),
                                        token=payload.token)


@router.post("/api/webplayer/{launch_id}/eme")
def flow_eme(launch_id: str, payload: EmeIn):
    """Seal the Widevine proof (V3's signal 3) from a real launch: the page
    played protected content with that key system on this very Echo."""
    _enabled()
    with Session(engine) as db:
        return webplayer_flow.eme_test(db, _lid(launch_id), payload.token,
                                       payload.key_systems)