"""Endpoints /api: información del sistema, estado de HA, usuarios."""
import sys

from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from .. import __version__, config, ha
from ..auth import require_admin, require_user
from ..db import User, get_session

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/system")
def system_info(user: User = Depends(require_user)):
    return {
        "version": __version__,
        "python": sys.version.split()[0],
        "data_dir": str(config.DATA_DIR),
        "subcache": config.CACHE_DIR,
        "max_sessions": config.MAX_SESSIONS,
        "default_maxh": config.DEF_MAXH,
        "bitrate": config.VB,
        "ha": {"configured": bool(config.HA_URL and config.HA_TOKEN),
               "url": config.HA_URL or None},
    }


@router.get("/ha/status")
async def ha_status(user: User = Depends(require_user)):
    return await ha.ha_alive()


@router.get("/users")
def list_users(user: User = Depends(require_admin),
               db: Session = Depends(get_session)):
    users = db.exec(select(User).order_by(User.id)).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "role": u.role,
            "ha_name": u.ha_name,
            "local": bool(u.password_hash),
            "created_at": u.created_at.isoformat(),
        }
        for u in users
    ]
