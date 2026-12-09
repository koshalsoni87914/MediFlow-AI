from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from app.core.config import settings
from app.schemas.auth import TokenPayload

password_hasher = PasswordHash.recommended()


class TokenAuthError(Exception):
    """Raised when a JWT token is missing config, invalid, or expired."""


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored password hash."""
    return password_hasher.verify(plain_password, password_hash)


def _require_jwt_secret() -> str:
    secret = settings.JWT_SECRET.strip()
    if not secret:
        raise RuntimeError("JWT_SECRET is not configured.")
    return secret


def create_access_token(
    *,
    subject: str,
    role: str,
    facility_id: str | None = None,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed expiring JWT access token and return (token, expires_in_seconds)."""
    secret = _require_jwt_secret()
    delta = expires_delta or timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    now = datetime.now(timezone.utc)
    expire_at = now + delta

    payload = {
        "sub": subject,
        "role": role,
        "facility_id": facility_id,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=settings.JWT_ALGORITHM)
    return token, max(0, int(delta.total_seconds()))


def decode_access_token(token: str) -> TokenPayload:
    """Decode and validate an expiring JWT access token."""
    secret = _require_jwt_secret()
    try:
        decoded = jwt.decode(
            token,
            secret,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "sub", "role"]},
        )
        return TokenPayload.model_validate(decoded)
    except jwt.ExpiredSignatureError as exc:
        raise TokenAuthError("Token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenAuthError("Invalid authentication token") from exc
