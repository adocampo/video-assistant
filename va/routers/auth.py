"""Endpoints /api/auth: setup first-run, login local, login HA, sesión."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .. import config
from ..auth import (authenticate_ha, authenticate_local, create_session,
                    hash_password, require_user, user_public)
from ..db import AuthSession, User, get_session

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str = Field(min_length=4)


class HaLoginIn(BaseModel):
    pat: str = Field(min_length=10)


def _start_session(response: Response, db: Session, user: User) -> dict:
    s = create_session(db, user)
    response.set_cookie(
        config.SESSION_COOKIE, s.token,
        max_age=config.SESSION_DAYS * 86400,
        httponly=True, samesite="lax", path="/",
    )
    return user_public(user)


@router.get("/status")
def status(db: Session = Depends(get_session)):
    has_users = db.exec(select(User)).first() is not None
    return {
        "needs_setup": not has_users,
        "ha_login": bool(config.HA_URL),
        "ha_url": config.HA_URL or None,
    }


@router.post("/setup")
def setup(payload: LoginIn, response: Response, db: Session = Depends(get_session)):
    """Crea el primer admin. Solo funciona si no hay usuarios todavía."""
    if db.exec(select(User)).first() is not None:
        raise HTTPException(403, "ya hay usuarios: el setup está cerrado")
    user = User(username=payload.username,
                password_hash=hash_password(payload.password), role="admin")
    db.add(user)
    db.commit()
    db.refresh(user)
    return _start_session(response, db, user)


@router.post("/login")
def login(payload: LoginIn, response: Response, db: Session = Depends(get_session)):
    user = authenticate_local(db, payload.username, payload.password)
    if user is None:
        raise HTTPException(401, "usuario o contraseña incorrectos")
    return _start_session(response, db, user)


@router.post("/login/ha")
async def login_ha(payload: HaLoginIn, response: Response,
                   db: Session = Depends(get_session)):
    user = await authenticate_ha(db, payload.pat)
    return _start_session(response, db, user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session)):
    token = request.cookies.get(config.SESSION_COOKIE)
    s = db.get(AuthSession, token) if token else None
    if s:
        db.delete(s)
        db.commit()
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(require_user)):
    return user_public(user)
