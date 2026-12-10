"""Aplicación FastAPI de Video Assistant.

Rutas:
  /health /transcode      — contrato heredado del proxy v0.1 (sin auth, LAN)
  /api/*                  — API propia (auth ahora; fuentes/catálogo/reproductores en F1-F2)
  /*                      — SPA Vue servida desde vass/static (si está construido)
"""
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, version_string
from . import ha as ha_mod
from . import preheat as preheat_mod
from . import settings as settings_mod
from .db import engine, init_db
from .routers import auth as auth_router
from .routers import plex as plex_router
from .routers import playback as playback_router
from .routers import plugins as plugins_router
from .routers import preheat as preheat_router
from .routers import series as series_router
from .routers import settings as settings_router
from .routers import sources as sources_router
from .routers import system as system_router
from .routers import watch as watch_router
from .transcode import core
from .transcode import router as transcode_router

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # uvicorn solo configura sus propios loggers: sin handler propio, los
    # log.info de vass.* se perdían (lastResort solo saca WARNING+). Con esto
    # el log del add-on muestra eventos clave como el auto-proveído del picker.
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
    with Session(engine) as db:
        players_mod.seed_builtin(db)
        settings_mod.load(db)
    # aviso temprano: sin URL ni PAT de servicio el envío a reproductores HA
    # está muerto (mejor verlo en el log que descubrirlo a mitad de una peli)
    if not (ha_mod.ha_url() and ha_mod.ha_token()):
        logging.getLogger("vass.ha").warning(
            "Home Assistant sin configurar (Ajustes → Home Assistant o "
            "VASS_HA_URL/VASS_HA_TOKEN): el envío a reproductores HA no funcionará")
    core.probe_gpu()
    _remount_sources()
    from . import plugins as plugins_mod
    await plugins_mod.registry.load(app)
    await preheat_mod.start()
    from . import epg as epg_mod
    await epg_mod.start()
    from . import hadiscover as hadiscover_mod
    await hadiscover_mod.start()
    from . import watch as watch_mod
    await watch_mod.start()
    await plugins_mod.registry.startup()
    yield
    await plugins_mod.registry.shutdown()
    await preheat_mod.stop()
    await epg_mod.stop()
    await hadiscover_mod.stop()
    await watch_mod.stop()


def _remount_sources() -> None:
    """NFS/CIFS se caen cuando reinicia VASS: re-montar al arrancar (best effort)."""
    import json
    import logging

    from sqlmodel import Session, select

    from .db import Source
    log = logging.getLogger("vass.sources")
    with Session(engine) as db:
        for s in db.exec(select(Source).where(
                Source.kind.in_(("nfs", "cifs")))).all():
            ok, err = sources_router.mount_source(s)
            log.info("remontaje %s (%s): %s", s.name, s.kind,
                     "ok" if ok else f"falló: {err}")


def create_app() -> FastAPI:
    app = FastAPI(title="Video Assistant", version=__version__, lifespan=lifespan)
    app.include_router(auth_router.router)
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
        # hueco donde el lifespan insertará las rutas de los plugins: justo
        # antes del catch-all de la SPA (ver Registry.add_router)
        app.state.plugin_slot = len(app.router.routes)

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = (STATIC_DIR / path).resolve()
            if path and f.is_file() and f.is_relative_to(STATIC_DIR.resolve()):
                return FileResponse(f)
            # index.html siempre revalidado: si el navegador cachea uno viejo
            # arrastra el bundle hash-viejo y bugs ya corregidos siguen vivos
            # para el usuario hasta un Ctrl+F5 (nos pasó con el refresco
            # /movies↔/series: el fix estaba servido y su navegador no lo vio)
            return FileResponse(STATIC_DIR / "index.html",
                                headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
