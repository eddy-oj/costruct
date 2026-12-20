from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from .config import settings

hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return hasher.verify(encoded, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: UUID, *, mfa_verified_at: datetime | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=settings.effective_access_token_minutes),
    }
    if mfa_verified_at is not None:
        payload["mfa_at"] = int(mfa_verified_at.timestamp())
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def create_mfa_setup_token(user_id: UUID, secret: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "sub": str(user_id),
        "type": "mfa_setup",
        "secret": secret,
        "iat": now,
        "exp": now + timedelta(minutes=10),
    }, settings.jwt_secret, algorithm="HS256")


def create_refresh_token(user_id: UUID, session_hours: int | None = None) -> tuple[str, str, datetime]:
    now = datetime.now(timezone.utc)
    # Refresh tokens rotate whenever an active browser renews its short-lived
    # access token, making this an inactivity window rather than a fixed login.
    expires = now + timedelta(hours=session_hours if session_hours is not None else settings.effective_refresh_session_hours)
    nonce = secrets.token_urlsafe(32)
    payload = {"sub": str(user_id), "type": "refresh", "jti": nonce, "iat": now, "exp": expires}
    token = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    return token, token_digest(token), expires


def decode_token(token: str, expected_type: str) -> dict:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError("Unexpected token type")
    return payload


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_single_use_token(prefix: str) -> tuple[str, str]:
    """Return an opaque token and the only representation safe to persist."""
    raw = f"{prefix}_{secrets.token_urlsafe(32)}"
    return raw, token_digest(raw)
