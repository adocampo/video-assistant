"""Aplicación FastAPI de Video Assistant.

Rutas:
  /health /transcode      — contrato heredado del proxy v0.1 (sin auth, LAN)
  /api/*                  — API propia (auth ahora; fuentes/catálogo/reproductores en F1-F2)
  /*                      — SPA Vue servida desde va/static (si está construido)
"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config
from .db import engine, init_db
from .routers import auth as auth_router
from .routers import plex as plex_router
from .routers import sources as sources_router
from .routers import system as system_router
from .transcode import core
from .transcode import router as transcode_router

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    init_db()
    core.probe_gpu()
    _remount_sources()
    yield


def _remount_sources() -> None:
    """NFS/CIFS se caen cuando reinicia VA: re-montar al arrancar (best effort)."""
    import json
    import logging

    from sqlmodel import Session, select

    from .db import Source
    log = logging.getLogger("va.sources")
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
    app.include_router(system_router.router)
    app.include_router(transcode_router.router)

    @app.get("/api/health")
    def api_health():
        return {
            "ok": True,
            "version": __version__,
            "gpu": core.GPU,
            "transcode_sessions": core.session_count(),
            "ha": {"configured": bool(config.HA_URL and config.HA_TOKEN)},
        }

    if STATIC_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"),
                  name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = (STATIC_DIR / path).resolve()
            if path and f.is_file() and f.is_relative_to(STATIC_DIR.resolve()):
                return FileResponse(f)
            return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
