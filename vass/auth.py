"""Video Assistant authentication.

Two ways:
  * local users (argon2) — the admin is created at first-run;
  * Home Assistant PAT — validated against HA via websocket
    (`auth/current_user`) and the VASS user is linked/created by `ha_user_id`.
"""
import secrets
from datetime import timedelta

import argon2
from fastapi import Depends, HTTPException, Request
from sqlmodel import Session, select

from . import config, ha
from .db import AuthSession, User, get_session, utcnow

_ph = argon2.PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _ph.verify(password_hash, password)
    except argon2.exceptions.VerifyMismatchError:
        return False


def create_session(db: Session, user: User) -> AuthSession:
    s = AuthSession(
        token=secrets.token_urlsafe(32),
        user_id=user.id,
        expires_at=utcnow() + timedelta(days=config.SESSION_DAYS),
    )
    db.add(s)
    db.commit()
    return s


def user_by_token(db: Session, token: str) -> User | None:
    s = db.get(AuthSession, token)
    if not s or s.expires_at < utcnow():
        return None
    return db.get(User, s.user_id)


def authenticate_local(db: Session, username: str, password: str) -> User | None:
    user = db.exec(select(User).where(User.username == username)).first()
    if user and verify_password(user.password_hash, password):
        return user
    return None


async def authenticate_ha(db: Session, pat: str) -> User:
    """Login with an HA PAT. Raises HTTPException(401) if HA rejects it."""
    if not ha.ha_url():
        raise HTTPException(503, "HA login not configured (VASS_HA_URL)")
    try:
        cu = await ha.current_user(ha.ha_url(), pat)
    except ha.HAAuthError:
        raise HTTPException(401, "the PAT was rejected by Home Assistant")
    except ha.HAError as e:
        raise HTTPException(502, f"could not talk to HA: {e}")

    user = db.exec(select(User).where(User.ha_user_id == cu["id"])).first()
    if user is None:
        from sqlmodel import func
        n_users = db.exec(select(func.count()).select_from(User)).one()
        if n_users == 0:
            role = "admin"  # the first HA login boots the system
        elif config.HA_ALLOW_NEW:
            role = "user"
        else:
            raise HTTPException(403, "HA user not registered in Video Assistant")
        name = (cu.get("name") or cu["id"])[:8]
        user = User(
            username=f"ha-{name}",
            role=role,
            ha_user_id=cu["id"],
            ha_name=cu.get("name"),
        )
        db.add(user)
    user.ha_name = cu.get("name")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# --- FastAPI dependencies ---

def _user_from_bearer(db: Session, request: Request) -> User | None:
    """Auth by API token: Authorization: Bearer vat_..."""
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer vat_"):
        return None
    import hashlib
    from .db import ApiToken
    token_hash = hashlib.sha256(header[7:].encode()).hexdigest()
    tok = db.exec(select(ApiToken).where(ApiToken.token_hash == token_hash)).first()
    if not tok:
        return None
    tok.last_used_at = utcnow()
    db.add(tok)
    db.commit()
    return db.get(User, tok.user_id)


def current_user_from_request(
    request: Request, db: Session = Depends(get_session)
) -> User | None:
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        user = user_by_token(db, token)
        if user:
            return user
    return _user_from_bearer(db, request)


def require_user(user: User | None = Depends(current_user_from_request)) -> User:
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "admin role required")
    return user


def user_public(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "ha_name": user.ha_name,
        "local": bool(user.password_hash),
    }
