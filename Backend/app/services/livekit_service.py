"""LiveKit room-token minting for the browser and staff console.

The API secret never leaves the backend: the browser receives only a
short-lived join token. Caller tokens request an explicit dispatch of the
registered agent worker, so a new room starts the Sarvam voice pipeline.
Supervisor tokens join the same room without dispatching a second agent.

Docs: https://docs.livekit.io/home/server/generating-tokens/
"""
from __future__ import annotations

import re
import uuid
from datetime import timedelta

from app.core.config import get_settings
from app.core.exceptions import ServiceUnavailableError, ValidationError

# LiveKit room names are user-visible identifiers. Keep them URL/log safe and
# bounded; they are also used as the agent's call id (calls.id / handoff.call_id).
_ROOM_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
_IDENTITY_RE = re.compile(r"^[A-Za-z0-9:_.@-]{1,120}$")

_DEFAULT_TTL_SECONDS = 15 * 60


def caller_room_prefix(user_id: int) -> str:
    """A per-user room namespace prevents joining another caller's live call."""
    return f"call-u{int(user_id)}-"


def new_room_name(prefix: str = "call") -> str:
    """A unique room per browser call, so dispatches never stack up."""
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "", prefix)[:40] or "call"
    return f"{safe_prefix}-{uuid.uuid4().hex[:12]}"


def validate_room_name(value: str | None) -> str:
    name = (value or "").strip()
    if not name or not _ROOM_RE.fullmatch(name):
        raise ValidationError(
            "room_name must be 1-120 characters of letters, numbers, '_' or '-'."
        )
    return name


def normalize_identity(value: str) -> str:
    identity = (value or "").strip()
    if not identity or not _IDENTITY_RE.fullmatch(identity):
        raise ValidationError("A valid participant identity is required.")
    return identity


def livekit_status() -> dict[str, object]:
    """Non-secret readiness information for the UI."""
    settings = get_settings()
    return {
        "configured": settings.livekit_configured,
        "agent_name": settings.livekit_agent_name.strip() or None,
        "token_ttl_seconds": token_ttl_seconds(settings.livekit_token_ttl_seconds),
    }


def token_ttl_seconds(configured: int | None = None) -> int:
    try:
        ttl = int(configured or _DEFAULT_TTL_SECONDS)
    except (TypeError, ValueError):
        ttl = _DEFAULT_TTL_SECONDS
    return max(60, min(ttl, 60 * 60))


def _room_dispatch(agent_name: str, deployment: str):
    """Build RoomAgentDispatch, honoring the optional deployment override."""
    from livekit import api

    name = agent_name.strip()
    if not name:
        raise ServiceUnavailableError(
            "LIVEKIT_AGENT_NAME is not configured; the voice worker cannot be dispatched."
        )
    if not deployment.strip():
        return api.RoomAgentDispatch(agent_name=name)
    try:
        return api.RoomAgentDispatch(agent_name=name, deployment=deployment.strip())
    except TypeError as exc:
        raise ServiceUnavailableError(
            "The installed LiveKit SDK does not support LIVEKIT_DEPLOYMENT."
        ) from exc


# LiveKit ParticipantInfo.Kind values. AGENT participants include the voice
# worker; an agent-only room is not a live caller and must not accept staff.
_KIND_AGENT = 4


def _is_caller_participant(participant) -> bool:
    """A human caller, not the AI worker and not another supervisor.

    Backend-minted caller tokens use ``patient:<id>`` or ``user:<id>``; the dev
    helper uses ``caller``. Excluding AGENT kind and ``staff:`` identity is the
    important part: a lingering agent must never make a dead room look live.
    """
    identity = getattr(participant, "identity", "") or ""
    if identity.startswith("staff:"):
        return False
    if int(getattr(participant, "kind", 0) or 0) == _KIND_AGENT:
        return False
    return identity.startswith(("patient:", "user:", "caller"))


def _is_not_found(exc: Exception) -> bool:
    return getattr(exc, "status", None) == 404 or getattr(exc, "code", "") == "not_found"


async def room_is_joinable(room_name: str) -> bool:
    """True only when the call room exists and a human caller is still in it.

    Staff must never join a dead/expired room: minting a token and connecting
    would create an empty room and make a stale handoff look live. This uses the
    LiveKit server API, so it never creates a room as a side effect.

    A missing room (or a 404 from the participant listing) is a normal "call
    ended" outcome and returns False. Only transport/auth failures raise 503.
    """
    settings = get_settings()
    if not settings.livekit_configured:
        raise ServiceUnavailableError(
            "Voice calling is not configured. Set LIVEKIT_URL, LIVEKIT_API_KEY and "
            "LIVEKIT_API_SECRET on the backend."
        )

    room = validate_room_name(room_name)
    try:
        from livekit import api
    except ImportError as exc:  # pragma: no cover
        raise ServiceUnavailableError(
            "The LiveKit server SDK is not installed on the backend."
        ) from exc

    try:
        async with api.LiveKitAPI(
            url=settings.livekit_url.strip(),
            api_key=settings.livekit_api_key.strip(),
            api_secret=settings.livekit_api_secret.strip(),
        ) as livekit:
            # `list_participants` is the authoritative liveness check: it returns
            # 404 for a dead room and names the actual participants. Do NOT gate
            # on `list_rooms(names=[...])` first — LiveKit Cloud's filtered room
            # list is eventually consistent and can omit a freshly created room,
            # which made live calls look dead. It would also count the agent as
            # "presence"; the caller-identity check below prevents that.
            try:
                participants = await livekit.room.list_participants(
                    api.ListParticipantsRequest(room=room)
                )
            except Exception as exc:  # noqa: BLE001
                if _is_not_found(exc):
                    return False  # room expired / caller hangup
                raise
            return any(_is_caller_participant(p) for p in participants.participants)
    except ServiceUnavailableError:
        raise
    except Exception as exc:  # noqa: BLE001 - do not leak transport internals
        raise ServiceUnavailableError(
            "The voice service could not verify this live call. Try again shortly."
        ) from exc


def mint_room_token(
    *,
    room_name: str,
    identity: str,
    name: str | None = None,
    dispatch_agent: bool = False,
    can_publish: bool = True,
    can_subscribe: bool = True,
) -> str:
    """Mint a LiveKit join token. Raises a safe 503 when voice is disabled."""
    settings = get_settings()
    if not settings.livekit_configured:
        raise ServiceUnavailableError(
            "Voice calling is not configured. Set LIVEKIT_URL, LIVEKIT_API_KEY and "
            "LIVEKIT_API_SECRET on the backend."
        )

    room = validate_room_name(room_name)
    participant_identity = normalize_identity(identity)

    try:
        from livekit import api
    except ImportError as exc:  # pragma: no cover - requirements pin livekit-api
        raise ServiceUnavailableError(
            "The LiveKit server SDK is not installed on the backend."
        ) from exc

    token = (
        api.AccessToken(
            settings.livekit_api_key.strip(),
            settings.livekit_api_secret.strip(),
        )
        .with_identity(participant_identity)
        .with_name((name or participant_identity).strip()[:120])
        .with_ttl(timedelta(seconds=token_ttl_seconds(settings.livekit_token_ttl_seconds)))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room,
                can_publish=can_publish,
                can_subscribe=can_subscribe,
                can_publish_data=True,
            )
        )
    )

    if dispatch_agent:
        dispatch = _room_dispatch(
            settings.livekit_agent_name, settings.livekit_deployment
        )
        token = token.with_room_config(api.RoomConfiguration(agents=[dispatch]))

    try:
        return token.to_jwt()
    except Exception as exc:  # noqa: BLE001 - never expose signing internals
        raise ServiceUnavailableError(
            "Voice calling is temporarily unavailable. Try again shortly."
        ) from exc
