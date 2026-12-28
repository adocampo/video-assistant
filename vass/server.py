"""Video Assistant FastAPI application.

Routes:
  /health /transcode      — contract inherited from proxy v0.1 (no auth, LAN)
  /api/*                  — own API (auth now; sources/catalog/players in F1-F2)
  /*                      — Vue SPA served from vass/static (if built)
"""
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, version_string
from . import casthls as casthls_mod
from . import ha as ha_mod
from . import preheat as preheat_mod
from . import settings as settings_mod
from .db import engine, init_db
from .routers import auth as auth_router
from .routers import discover as discover_router
from .routers import plex as plex_router
from .routers import playback as playback_router
from .routers import plugins as plugins_router
from .routers import preheat as preheat_router
from .routers import series as series_router
from .routers import settings as settings_router
from .routers import sources as sources_router
from .routers import system as system_router
from .routers import watch as watch_router
from .routers import webplayer as webplayer_router
from .transcode import core
from .transcode import router as transcode_router

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # uvicorn only configures its own loggers: without our own handler,
    # vass.* log.info messages were lost (lastResort only emits WARNING+).
    # With this, the add-on log shows key events like the picker auto-provision.
    vlog = logging.getLogger("vass")
    if not vlog.handlers:
        _h = logging.StreamHandler()
        _h.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        vlog.addHandler(_h)
        vlog.setLevel(logging.INFO)
        vlog.propagate = False
    config.ensure_dirs()
    init_db()
    from . import remuxcache
    remuxcache.cleanup_parts()
    from sqlmodel import Session
    from . import players as players_mod
    from . import webplayer as webplayer_mod
    with Session(engine) as db:
        players_mod.seed_builtin(db)
        settings_mod.load(db)
        # a restart expires stale webplayer orders — it never replays them
        # (V2 §2); the destinations come back free
        webplayer_mod.sweep(db)
    # early warning: without a service URL and PAT, sending to HA players
    # is dead (better to see it in the log than discover it mid-movie)
    if not (ha_mod.ha_url() and ha_mod.ha_token()):
        logging.getLogger("vass.ha").warning(
            "Home Assistant not configured (Settings → Home Assistant or "
            "VASS_HA_URL/VASS_HA_TOKEN): sending to HA players will not work")
    core.probe_gpu()
    _remount_sources()
    from . import plugins as plugins_mod
    await plugins_mod.registry.load(app)
    await preheat_mod.start()
    from . import epg as epg_mod
    await epg_mod.start()
    from . import teleonline as teleonline_mod
    await teleonline_mod.start()
    from . import hadiscover as hadiscover_mod
    await hadiscover_mod.start()
    from . import watch as watch_mod
    await watch_mod.start()
    # V5: the deadlines need a timer, not only the lazy sweeps — an order
    # whose page disappeared dies even if nobody ever calls the API again
    await webplayer_mod.start()
    await plugins_mod.registry.startup()
    yield
    await plugins_mod.registry.shutdown()
    await preheat_mod.stop()
    await epg_mod.stop()
    await teleonline_mod.stop()
    await hadiscover_mod.stop()
    await watch_mod.stop()
    await webplayer_mod.stop()
    casthls_mod.close_all()


def _remount_sources() -> None:
    """NFS/CIFS drop when VASS restarts: remount at startup (best effort)."""
    import json
    import logging

    from sqlmodel import Session, select

    from .db import Source
    log = logging.getLogger("vass.sources")
    with Session(engine) as db:
        for s in db.exec(select(Source).where(
                Source.kind.in_(("nfs", "cifs")))).all():
            ok, err = sources_router.mount_source(s)
            log.info("remount %s (%s): %s", s.name, s.kind,
                     "ok" if ok else f"failed: {err}")


def create_app() -> FastAPI:
    app = FastAPI(title="Video Assistant", version=__version__, lifespan=lifespan)
    app.include_router(auth_router.router)
    app.include_router(discover_router.router)
    app.include_router(plex_router.router)
    app.include_router(sources_router.router)
    app.include_router(playback_router.api)
    app.include_router(playback_router.router)
    app.include_router(plugins_router.api)
    app.include_router(watch_router.api)
    app.include_router(preheat_router.router)
    app.include_router(series_router.router)
    app.include_router(settings_router.router)
    app.include_router(system_router.router)
    app.include_router(transcode_router.router)
    # reserved /player prefix: registered before the SPA catch-all below
    app.include_router(webplayer_router.router)

    @app.get("/api/health")
    def api_health():
        from . import plugins as plugins_mod
        broken = [p["id"] for p in plugins_mod.registry.status()
                  if p["state"] in ("failed", "disabled")]
        return {
            "ok": True,
            "version": version_string(),
            "gpu": core.GPU,
            "transcode_sessions": core.session_count(),
            "ha": {"configured": bool(ha_mod.ha_url() and ha_mod.ha_token())},
            "plugins_broken": broken,
        }

    if STATIC_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"),
                  name="assets")
        # slot where the lifespan will insert the plugin routes: right
        # before the SPA catch-all (see Registry.add_router)
        app.state.plugin_slot = len(app.router.routes)

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = (STATIC_DIR / path).resolve()
            if path and f.is_file() and f.is_relative_to(STATIC_DIR.resolve()):
                return FileResponse(f)
            # index.html always revalidated: if the browser caches an old one
            # it drags the old hash bundle along and already-fixed bugs stay
            # alive for the user until a Ctrl+F5 (it happened to us with the
            # /movies↔/series refresh: the fix was being served and their
            # browser never saw it)
            return FileResponse(STATIC_DIR / "index.html",
                                headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
