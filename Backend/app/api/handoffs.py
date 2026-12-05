"""Human-handoff queue used by the caller UI and the staff console.

The AI worker creates tickets through ``POST /api/agent/handoffs``. The caller
UI can also create one when the patient presses "Human help", and staff
(DOCTOR/ADMIN) read the queue, claim a ticket, and join the same LiveKit room
with a supervisor token.

A ticket's ``call_id`` is the LiveKit room name, which is also the agent's
``calls.id``. That is what lets staff join the live audio without a separate
mapping table.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.security import enforce_staff_rate_limit
from app.models.handoff_ticket import (
    STATUS_CLAIMED,
    STATUS_CLOSED,
    STATUS_OPEN,
    HandoffTicket,
)
from app.models.user import User
from app.schemas.handoff import (
    HANDOFF_REASONS,
    HandoffCreateRequest,
    HandoffJoinResponse,
    HandoffListResponse,
    HandoffStatusUpdate,
    HandoffTicketOut,
)
from app.services.handoff_service import get_or_create_active_ticket
from app.services.livekit_service import (
    caller_room_prefix,
    mint_room_token,
    room_is_joinable,
    token_ttl_seconds,
    validate_room_name,
)

router = APIRouter(prefix="/api/handoffs", tags=["Human handoffs"])
_STATUSES = {STATUS_OPEN, STATUS_CLAIMED, STATUS_CLOSED}
_STAFF = ("DOCTOR", "ADMIN")


def _serialize(ticket: HandoffTicket) -> HandoffTicketOut:
    return HandoffTicketOut(
        id=str(ticket.id),
        ticket_id=str(ticket.id),
        call_id=ticket.call_id,
        room=ticket.call_id,
        reason=ticket.reason,
        summary=ticket.summary,
        status=ticket.status,
        created_at=ticket.created_at,
    )


def _get_ticket(db: Session, ticket_id: int) -> HandoffTicket:
    ticket = db.get(HandoffTicket, ticket_id)
    if ticket is None:
        raise NotFoundError("Handoff ticket not found.")
    return ticket


@router.get(
    "",
    response_model=HandoffListResponse,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def list_handoffs(
    status_filter: str | None = Query(default=None, alias="status"),
    include_closed: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> HandoffListResponse:
    stmt = select(HandoffTicket)
    if status_filter:
        wanted = status_filter.strip().lower()
        if wanted not in _STATUSES:
            raise ValidationError(
                "status must be one of: " + ", ".join(sorted(_STATUSES))
            )
        stmt = stmt.where(HandoffTicket.status == wanted)
    elif not include_closed:
        stmt = stmt.where(HandoffTicket.status != STATUS_CLOSED)
    rows = db.scalars(
        stmt.order_by(HandoffTicket.created_at.desc(), HandoffTicket.id.desc()).limit(limit)
    ).all()
    tickets = [_serialize(ticket) for ticket in rows]
    return HandoffListResponse(handoffs=tickets, count=len(tickets))


@router.post(
    "",
    response_model=HandoffTicketOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def create_handoff(
    body: HandoffCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> HandoffTicketOut:
    """Caller-side "Human help" button.

    Idempotent for a live call: pressing it twice reuses the active ticket
    instead of filling the queue with duplicates. The room must be in the
    caller's own namespace, so a ticket can never expose another caller's room
    to staff.
    """
    call_id = validate_room_name(body.call_id)
    if not call_id.startswith(caller_room_prefix(user.id)):
        raise ForbiddenError("You cannot request a handoff for another caller's room.")

    def build_ticket() -> HandoffTicket:
        # Preserve the existing contract: an invalid reason is rejected only
        # when a new ticket would be created; a retry for an active ticket
        # returns that ticket unchanged.
        if body.reason not in HANDOFF_REASONS:
            raise ValidationError(
                "reason must be one of: " + ", ".join(sorted(HANDOFF_REASONS))
            )
        return HandoffTicket(
            call_id=call_id,
            reason=body.reason,
            summary=body.summary,
            status=STATUS_OPEN,
        )

    ticket, _created = get_or_create_active_ticket(
        db, call_id=call_id, build_ticket=build_ticket
    )
    return _serialize(ticket)


@router.get(
    "/{ticket_id}",
    response_model=HandoffTicketOut,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def get_handoff(
    ticket_id: int,
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> HandoffTicketOut:
    return _serialize(_get_ticket(db, ticket_id))


@router.patch(
    "/{ticket_id}",
    response_model=HandoffTicketOut,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def update_handoff(
    ticket_id: int,
    body: HandoffStatusUpdate,
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> HandoffTicketOut:
    ticket = _get_ticket(db, ticket_id)
    ticket.status = body.status
    db.commit()
    db.refresh(ticket)
    return _serialize(ticket)


@router.post(
    "/{ticket_id}/join",
    response_model=HandoffJoinResponse,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
async def join_handoff(
    ticket_id: int,
    db: Session = Depends(get_db),
    staff: User = Depends(require_role(*_STAFF)),
) -> HandoffJoinResponse:
    """Mint a supervisor token for the ticket's LiveKit room and claim it.

    The room is checked first. If the call has ended, the ticket is left
    untouched and the response is a conflict: staff see a fallback message with
    the ticket context instead of being dropped into an empty room.
    """
    ticket = _get_ticket(db, ticket_id)
    if ticket.status == STATUS_CLOSED:
        raise ConflictError("This handoff ticket is already closed.")

    if not await room_is_joinable(ticket.call_id):
        raise ConflictError(
            "This live call has ended. The handoff ticket is kept in the queue for follow-up."
        )

    settings = get_settings()
    identity = f"staff:{staff.id}"
    token = mint_room_token(
        room_name=ticket.call_id,
        identity=identity,
        name="Clinic Staff",
        dispatch_agent=False,  # the agent is already in this room
    )
    # Claim only after a token exists; a missing LiveKit config must not mutate
    # the queue.
    if ticket.status == STATUS_OPEN:
        ticket.status = STATUS_CLAIMED
        db.commit()
        db.refresh(ticket)
    return HandoffJoinResponse(
        url=settings.livekit_url.strip(),
        token=token,
        room_name=ticket.call_id,
        identity=identity,
        expires_in=token_ttl_seconds(settings.livekit_token_ttl_seconds),
        ticket=_serialize(ticket),
    )
