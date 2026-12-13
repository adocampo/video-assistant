"""/api/auth endpoints: first-run setup, local login, HA login, session, profile."""
import hashlib
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .. import config, ha
from ..auth import (authenticate_ha, authenticate_local, create_session,
                    hash_password, require_user, user_public, verify_password)
from ..db import ApiToken, AuthSession, User, get_session, utcnow

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str = Field(min_length=4)


class HaLoginIn(BaseModel):
    pat: str = Field(min_length=10)


class ProfileIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=64)
    avatar_url: str | None = Field(default=None, max_length=512)


class PasswordIn(BaseModel):
    password: str = Field(min_length=4)


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=48)


def _client_label(request: Request) -> str:
    """User-agent summary for 'active sessions' (MA style)."""
    ua = request.headers.get("user-agent", "")
    if "Firefox" in ua:
        return "Web (Firefox)"
    if "Edg" in ua:
        return "Web (Edge)"
    if "Chrome" in ua:
        return "Web (Chrome)"
    if "Safari" in ua:
        return "Web (Safari)"
    return "Web"


def _start_session(request: Request, response: Response, db: Session,
                   user: User) -> dict:
    s = create_session(db, user)
    s.client = _client_label(request)
    db.add(s)
    db.commit()
    response.set_cookie(
        config.SESSION_COOKIE, s.token,
        max_age=config.SESSION_DAYS * 86400,
        httponly=True, samesite="lax", path="/",
    )
    return user_public(user)


def _has_admin(db: Session) -> bool:
    """With at least one admin the setup has done its job: it un-publishes."""
    return db.exec(select(User).where(User.role == "admin")).first() is not None


@router.get("/status")
def status(db: Session = Depends(get_session)):
    return {
        "needs_setup": not _has_admin(db),
        "ha_login": bool(ha.ha_url()),
        "ha_url": ha.ha_url() or None,
    }


@router.post("/setup")
def setup(payload: LoginIn, request: Request, response: Response,
          db: Session = Depends(get_session)):
    """Creates the first admin. It un-publishes as soon as an admin exists."""
    if _has_admin(db):
        raise HTTPException(403, "setup is closed: there's already an administrator")
    user = User(username=payload.username,
                password_hash=hash_password(payload.password), role="admin")
    db.add(user)
    db.commit()
    db.refresh(user)
    return _start_session(request, response, db, user)


@router.post("/login")
def login(payload: LoginIn, request: Request, response: Response,
          db: Session = Depends(get_session)):
    user = authenticate_local(db, payload.username, payload.password)
    if user is None:
        raise HTTPException(401, "wrong username or password")
    return _start_session(request, response, db, user)


@router.post("/login/ha")
async def login_ha(payload: HaLoginIn, request: Request, response: Response,
                   db: Session = Depends(get_session)):
    user = await authenticate_ha(db, payload.pat)
    return _start_session(request, response, db, user)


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


# --- profile ---

@router.post("/profile")
def update_profile(payload: ProfileIn, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip() or None
    if payload.avatar_url is not None:
        url = payload.avatar_url.strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "the avatar URL must start with http(s)://")
        user.avatar_url = url or None
    db.add(user)
    db.commit()
    db.refresh(user)
    return user_public(user)


@router.post("/password")
def change_password(payload: PasswordIn, user: User = Depends(require_user),
                    db: Session = Depends(get_session)):
    user.password_hash = hash_password(payload.password)
    db.add(user)
    db.commit()
    return {"ok": True}


@router.get("/sessions")
def my_sessions(request: Request, user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    current = request.cookies.get(config.SESSION_COOKIE)
    sessions = db.exec(
        select(AuthSession)
        .where(AuthSession.user_id == user.id)
        .order_by(AuthSession.created_at.desc())
    ).all()
    return [
        {
            "token": s.token,
            "client": s.client or "Web",
            "created_at": s.created_at.isoformat(),
            "expires_at": s.expires_at.isoformat(),
            "current": s.token == current,
        }
        for s in sessions
    ]


@router.delete("/sessions/{session_token}")
def delete_session(session_token: str, user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    """Closes one of the user's sessions (if it's the current one, the
    client gets disconnected)."""
    s = db.get(AuthSession, session_token)
    if not s or s.user_id != user.id:
        raise HTTPException(404, "session not found")
    db.delete(s)
    db.commit()
    return {"ok": True}


# --- API tokens ---

@router.get("/tokens")
def list_tokens(user: User = Depends(require_user),
                db: Session = Depends(get_session)):
    toks = db.exec(
        select(ApiToken).where(ApiToken.user_id == user.id)
        .order_by(ApiToken.created_at.desc())
    ).all()
    return [
        {
            "id": t.id,
            "name": t.name,
            "prefix": t.prefix,
            "created_at": t.created_at.isoformat(),
            "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
        }
        for t in toks
    ]


@router.post("/tokens")
def create_token(payload: TokenIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    raw = "vat_" + secrets.token_urlsafe(40)
    tok = ApiToken(
        user_id=user.id,
        name=payload.name.strip(),
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        prefix=raw[:12],
    )
    db.add(tok)
    db.commit()
    db.refresh(tok)
    # the full token is shown only once
    return {"id": tok.id, "name": tok.name, "token": raw}


@router.delete("/tokens/{token_id}")
def delete_token(token_id: int, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    tok = db.get(ApiToken, token_id)
    if not tok or tok.user_id != user.id:
        raise HTTPException(404, "token not found")
    db.delete(tok)
    db.commit()
    return {"ok": True}
