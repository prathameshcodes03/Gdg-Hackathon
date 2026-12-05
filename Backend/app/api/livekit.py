"""Browser voice transport: LiveKit room tokens.

The frontend never sees ``LIVEKIT_API_SECRET``. It asks the authenticated
backend for a short-lived token, then connects directly to LiveKit Cloud with
the returned URL/token. Caller tokens request an explicit agent dispatch; the
worker registers as ``LIVEKIT_AGENT_NAME`` (``dental-agent``).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status

from app.core.config import get_settings
from app.core.dependencies import get_current_user
from app.core.exceptions import ForbiddenError
from app.core.security import enforce_staff_rate_limit
from app.models.user import User
from app.schemas.livekit import (
    LiveKitStatusResponse,
    RoomTokenRequest,
    RoomTokenResponse,
)
from app.services.livekit_service import (
    caller_room_prefix,
    livekit_status,
    mint_room_token,
    token_ttl_seconds,
    validate_room_name,
)

router = APIRouter(prefix="/api/livekit", tags=["Live voice"])


def _caller_room(user: User, requested: str | None) -> str:
    prefix = caller_room_prefix(user.id)
    if requested:
        room = validate_room_name(requested)
        if not room.startswith(prefix):
            raise ForbiddenError("You cannot join a room that belongs to another caller.")
        return room
    return f"{prefix}{uuid.uuid4().hex[:12]}"


@router.get("/status", response_model=LiveKitStatusResponse)
def status_endpoint() -> dict[str, object]:
    """Public readiness check: no secrets, safe for the UI to poll."""
    return livekit_status()


@router.post(
    "/token",
    response_model=RoomTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def mint_caller_token(
    body: RoomTokenRequest,
    user: User = Depends(get_current_user),
) -> RoomTokenResponse:
    room_name = _caller_room(user, body.room_name)
    identity = (
        f"patient:{user.patient_id}" if user.patient_id is not None else f"user:{user.id}"
    )
    display_name = "Patient" if user.role == "PATIENT" else "Clinic Staff"
    settings = get_settings()
    token = mint_room_token(
        room_name=room_name,
        identity=identity,
        name=display_name,
        dispatch_agent=body.dispatch_agent,
    )
    return RoomTokenResponse(
        url=settings.livekit_url.strip(),
        token=token,
        room_name=room_name,
        identity=identity,
        expires_in=token_ttl_seconds(settings.livekit_token_ttl_seconds),
    )
