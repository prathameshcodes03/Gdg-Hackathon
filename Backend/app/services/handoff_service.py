"""Idempotent creation of human-handoff tickets.

Both the AI agent gateway (``POST /api/agent/handoffs``) and the caller UI
(``POST /api/handoffs``) can create a ticket for the same call. The agent's MCP
client retries timeouts/429/5xx, so a retry after a committed insert must not
create a second ticket.

The deployment runs one backend process, so a process-wide lock makes the
find-then-insert atomic across both endpoints and across retries; no schema
change is required. A closed ticket no longer blocks a new one — only ``open``
and ``claimed`` tickets are considered active.
"""
from __future__ import annotations

import threading
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.handoff_ticket import (
    STATUS_CLAIMED,
    STATUS_OPEN,
    HandoffTicket,
)

_creation_lock = threading.RLock()


def find_active_ticket(db: Session, call_id: str) -> HandoffTicket | None:
    """Most recent open/claimed ticket for a call, if any."""
    return db.scalars(
        select(HandoffTicket)
        .where(
            HandoffTicket.call_id == call_id,
            HandoffTicket.status.in_((STATUS_OPEN, STATUS_CLAIMED)),
        )
        .order_by(HandoffTicket.created_at.desc(), HandoffTicket.id.desc())
        .limit(1)
    ).first()


def get_or_create_active_ticket(
    db: Session,
    *,
    call_id: str,
    build_ticket: Callable[[], HandoffTicket],
) -> tuple[HandoffTicket, bool]:
    """Return ``(ticket, created)``, reusing an active ticket for ``call_id``.

    ``build_ticket`` runs only when a new ticket is needed, so endpoint-specific
    validation (the staff route validates its reason only on creation) retains
    its existing behavior. The lock is held through commit so a concurrent
    retry cannot slip a duplicate insert between the lookup and the commit.
    """
    with _creation_lock:
        existing = find_active_ticket(db, call_id)
        if existing is not None:
            return existing, False
        ticket = build_ticket()
        db.add(ticket)
        db.commit()
        db.refresh(ticket)
        return ticket, True
