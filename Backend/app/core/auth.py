"""Authentication: Argon2 password hashing + PyJWT access tokens.

Shared authentication system for PATIENT, DOCTOR and ADMIN users.

- Stateless, short-lived access tokens (no refresh tokens, no insecure refresh
  system).
- Tokens carry: sub (user id), role, iat, exp, jti.
- Secrets come from environment variables only; no hardcoded secrets.
"""
import uuid
from datetime import datetime, timedelta, timezone

import jwt as pyjwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError, ValidationError

_ph = PasswordHasher()
# Precomputed dummy hash used when an account does not exist so login timing
# stays close to real password verification.
_DUMMY_PASSWORD_HASH = _ph.hash("Dummy-Timing-Mitigation-98765!")


def hash_password(password: str) -> str:
    """Argon2 hash of a plaintext password. Never stores plaintext."""
    return _ph.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Constant-time-safe verification through the hashing library."""
    try:
        return _ph.verify(hashed_password, plain_password)
    except (Argon2Error, ValueError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run Argon2 verification against a dummy hash to reduce timing differences."""
    verify_password(plain_password, _DUMMY_PASSWORD_HASH)


def validate_password_strength(password: str) -> None:
    if len(password) < 8:
        raise ValidationError("Password must be at least 8 characters.")
    if not any(c.isalpha() for c in password):
        raise ValidationError("Password must contain at least one letter.")
    if not any(c.isdigit() for c in password):
        raise ValidationError("Password must contain at least one digit.")


def _jwt_settings():
    s = get_settings()
    return s.jwt_secret_key, s.jwt_algorithm, s.jwt_access_token_expire_minutes


def create_access_token(user_id: int, role: str, expires_minutes: int | None = None) -> str:
    secret, algorithm, default_exp = _jwt_settings()
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=expires_minutes or default_exp)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": expire,
        "jti": str(uuid.uuid4()),
    }
    return pyjwt.encode(payload, secret, algorithm=algorithm)


def decode_access_token(token: str) -> dict:
    secret, algorithm, _ = _jwt_settings()
    try:
        payload = pyjwt.decode(token, secret, algorithms=[algorithm])
    except pyjwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Token has expired.") from exc
    except pyjwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid authentication credentials.") from exc
    return payload
