"""Lightweight web player pages (experimental, TECHO5 Echo Show bench).

V1 is a single development page: ``/player/demo`` plays a public Widevine
sample with the same configuration the techo5-webplayer renderer uses in
its own demo. It carries no catalog, no login and no content data, and it
accepts no external URL as a parameter.

The whole ``/player`` prefix is reserved: with ``VASS_WEBPLAYER_ENABLED``
off (the default) every route under it answers 404 — the SPA catch-all
must never swallow it into ``index.html`` with a 200. ``/player/r/{id}``
is reserved for V2 (per-launch shells) and 404s for now.

The page is built by Vite (entry ``web/player.html`` → ``vass/static/player.html``)
and served here with no-store/no-referrer and a CSP narrowed to what the
player actually needs: own scripts, own styles (inline), manifests and
licenses over https, media through MSE blobs.
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import config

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
    # reserved for V2 (authorized per-launch shells); never a public shell
    # that leaks content, and never a redirect to an outside URL
    _enabled()
    raise HTTPException(404, "launch pages are not available yet")


@router.get("/player/{rest:path}", include_in_schema=False)
def reserved(rest: str):
    # shield the prefix from the SPA catch-all, flag on or off
    raise HTTPException(404)
