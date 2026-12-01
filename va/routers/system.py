"""Endpoints /api: información del sistema, estado de HA, usuarios."""
import sys

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, func, select

from .. import config, ha, version_string
from ..auth import hash_password, require_admin, require_user
from ..db import User, get_session

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/system")
def system_info(user: User = Depends(require_user)):
    return {
        "version": version_string(),
        "python": sys.version.split()[0],
        "data_dir": str(config.DATA_DIR),
        "subcache": config.CACHE_DIR,
        "max_sessions": config.MAX_SESSIONS,
        "default_maxh": config.DEF_MAXH,
        "bitrate": config.VB,
        "ha": {"configured": bool(ha.ha_url() and ha.ha_token()),
               "url": ha.ha_url() or None},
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


class UserCreate(BaseModel):
    username: str
    password: str
    role: str = "user"


class UserUpdate(BaseModel):
    password: str | None = None
    role: str | None = None


def _public(u: User) -> dict:
    return {"id": u.id, "username": u.username, "role": u.role,
            "ha_name": u.ha_name, "local": bool(u.password_hash),
            "created_at": u.created_at.isoformat()}


@router.post("/users", status_code=201)
def create_user(body: UserCreate, admin: User = Depends(require_admin),
                db: Session = Depends(get_session)):
    name = body.username.strip()
    if not name:
        raise HTTPException(400, "el nombre de usuario no puede estar vacío")
    if len(body.password) < 6:
        raise HTTPException(400, "la contraseña debe tener al menos 6 caracteres")
    if body.role not in ("admin", "user"):
        raise HTTPException(400, "rol inválido")
    if db.exec(select(User).where(User.username == name)).first():
        raise HTTPException(409, "ya existe un usuario con ese nombre")
    u = User(username=name, password_hash=hash_password(body.password),
             role=body.role)
    db.add(u)
    db.commit()
    db.refresh(u)
    return _public(u)


@router.put("/users/{uid}")
def update_user(uid: int, body: UserUpdate, admin: User = Depends(require_admin),
                db: Session = Depends(get_session)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "usuario no encontrado")
    if body.role is not None:
        if body.role not in ("admin", "user"):
            raise HTTPException(400, "rol inválido")
        if u.role == "admin" and body.role != "admin" and _admin_count(db) <= 1:
            raise HTTPException(400, "no puedes degradar al último administrador")
        u.role = body.role
    if body.password:
        if len(body.password) < 6:
            raise HTTPException(400, "la contraseña debe tener al menos 6 caracteres")
        u.password_hash = hash_password(body.password)
    db.add(u)
    db.commit()
    db.refresh(u)
    return _public(u)


@router.delete("/users/{uid}")
def delete_user(uid: int, admin: User = Depends(require_admin),
                db: Session = Depends(get_session)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "usuario no encontrado")
    if u.id == admin.id:
        raise HTTPException(400, "no puedes eliminarte a ti mismo")
    if u.role == "admin" and _admin_count(db) <= 1:
        raise HTTPException(400, "no puedes eliminar al último administrador")
    db.delete(u)
    db.commit()
    return {"ok": True}


def _admin_count(db: Session) -> int:
    return db.exec(select(func.count()).select_from(User).where(
        User.role == "admin")).one()
