"""FastAPI authentication dependencies.

Shared for PATIENT, DOCTOR and ADMIN. No per-role auth implementations.
"""
from fastapi import Depends, Request

from app.core.auth import decode_access_token
from app.core.database import get_db
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.models.user import User


def get_bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return authorization.split(" ", 1)[1]


def authenticate_user(db, token: str) -> User:
    """Decode JWT, load user, reject if missing/disabled. Generic error messages."""
    payload = decode_access_token(token)
    raw_sub = payload.get("sub")
    if raw_sub is None or isinstance(raw_sub, bool):
        raise UnauthorizedError("Invalid authentication credentials.")
    try:
        user_id = int(str(raw_sub))
    except (ValueError, TypeError) as exc:
        raise UnauthorizedError("Invalid authentication credentials.") from exc
    if user_id <= 0:
        raise UnauthorizedError("Invalid authentication credentials.")
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise UnauthorizedError("User not found or disabled.")
    return user


def get_current_user(
    request: Request, db=Depends(get_db)
) -> User:
    """Require a valid bearer token and an active user."""
    token = get_bearer_token(request)
    if not token:
        raise UnauthorizedError("Missing bearer token.")
    return authenticate_user(db, token)


def get_current_user_optional(
    request: Request, db=Depends(get_db)
) -> User | None:
    """Return the JWT user if a bearer token is present; else None (legacy path)."""
    token = get_bearer_token(request)
    if not token:
        return None
    return authenticate_user(db, token)


def require_role(*allowed_roles: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise ForbiddenError(
                f"Role '{user.role}' is not authorized for this action.",
                details={"required_roles": list(allowed_roles)},
            )
        return user

    return checker
