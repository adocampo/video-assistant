"""Lightweight web player pages (experimental, TECHO5 Echo Show bench).

V1 is a single development page: ``/player/demo`` plays a public Widevine
sample with the same configuration the techo5-webplayer renderer uses in
its own demo. V2 adds the per-launch shells: ``/player/r/{launch_id}``
answers with a public shell that shows the order's state and NOTHING else —
no title, no reference, no manifest, no license (the launch_id identifies
the order, it never grants access). The claim/approve/start flow that
turns the shell into the real player page arrives with the next increment.

The whole ``/player`` prefix is reserved: with ``VASS_WEBPLAYER_ENABLED``
off (the default) every route under it answers 404 — the SPA catch-all
must never swallow it into ``index.html`` with a 200.

The demo page is built by Vite (entry ``web/player.html`` →
``vass/static/player.html``) and served here with no-store/no-referrer and
a CSP narrowed to what the player actually needs: own scripts, own styles
(inline), manifests and licenses over https, media through MSE blobs.
"""
import html
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from .. import config, webplayer
from ..db import WebLaunch, engine
from sqlmodel import Session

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

# order states → what the shell reads while the order is live. Later phases
# (authorizing/loading/playing/paused) arrive with the events flow; they are
# listed so the shell never shows a state it cannot name.
_SHELL_STATES = {
    "opening": ("Opening", "The screen is opening this launch."),
    "authorizing": ("Waiting for approval", "Confirm the launch on the signed-in screen."),
    "loading": ("Loading", "The player is loading the content."),
    "playing": ("Playing", ""),
    "paused": ("Paused", ""),
    "stopping": ("Closing", "The launch is closing."),
}

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

_SHELL_CSS = """
  html, body { margin: 0; height: 100%; background: #000; color: #eee;
               font: 16px/1.5 system-ui, sans-serif; }
  main { position: fixed; inset: 0; display: flex; flex-direction: column;
         align-items: center; justify-content: center; text-align: center;
         padding: 0 1.5rem; box-sizing: border-box; }
  h1 { font-size: 1.25rem; font-weight: 600; margin: 0 0 .5rem; }
  p { opacity: .75; margin: 0; max-width: 30rem; }
  footer { position: fixed; bottom: 1rem; left: 0; right: 0; text-align: center;
           opacity: .4; font-size: .75rem; }
"""


def _shell(title: str, detail: str, launch_id: str) -> HTMLResponse:
    """The public shell: state and nothing else. Everything dynamic is
    escaped; the only ids that reach it are validated UUIDs (the route
    404s anything else before the lookup)."""
    body = (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1,"
        " viewport-fit=cover\">\n"
        "<title>Video Assistant — launch</title>\n"
        f"<style>{_SHELL_CSS}</style>\n</head>\n<body>\n<main>\n"
        f"<h1>{html.escape(title)}</h1>\n"
        + (f"<p>{html.escape(detail)}</p>\n" if detail else "")
        + f"<footer>launch {html.escape(launch_id)}</footer>\n"
        "</main>\n</body>\n</html>\n"
    )
    return HTMLResponse(body, headers=PAGE_HEADERS)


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
    """The per-launch shell (V2): a public page with the order's state and
    no content data. An expired or finished order gets its final message;
    an id that was never an order 404s (the SPA must not answer it either)."""
    _enabled()
    if not _UUID_RE.match(launch_id):
        raise HTTPException(404)
    with Session(engine) as db:
        order = db.get(WebLaunch, launch_id)
        if order and order.state in webplayer.ACTIVE_STATES:
            # lazy expiry: a passed deadline is a final message, not a live
            # order (the sweep never replays, only retires)
            webplayer.sweep(db, order.player_id)
            order = db.get(WebLaunch, launch_id)
    if not order:
        raise HTTPException(404, "unknown launch")
    if order.state in webplayer.TERMINAL_STATES:
        if order.state == "error" and order.error and order.error != "expired":
            detail = f"This launch is no longer active ({order.error})."
        elif order.error == "expired":
            detail = "This launch has expired."
        else:
            detail = "This launch has finished."
        return _shell("No longer active", detail, launch_id)
    title, detail = _SHELL_STATES.get(order.state, ("Opening", ""))
    return _shell(title, detail, launch_id)


@router.get("/player/{rest:path}", include_in_schema=False)
def reserved(rest: str):
    # shield the prefix from the SPA catch-all, flag on or off
    raise HTTPException(404)
