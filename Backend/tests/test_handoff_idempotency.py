"""Handoff creation is idempotent per call_id while a ticket is open/claimed.

The agent's MCP handoff tool retries timeouts/429/5xx, so a retry after a
committed insert must return the existing ticket rather than creating a
duplicate. Both the agent gateway and the caller/staff route share the same
`get_or_create_active_ticket` helper.
"""
import os
from datetime import datetime, timezone

# Constructing the FastAPI app (for the dependency-override test) needs a
# Settings object but never opens a database connection.
os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/testdb")
os.environ.setdefault("CACHE_ENABLED", "false")

import pytest
from sqlalchemy import select

from app.core.auth import create_access_token
from app.models.handoff_ticket import STATUS_CLAIMED, STATUS_OPEN, HandoffTicket
from app.services import handoff_service
from app.services.handoff_service import get_or_create_active_ticket
from tests._helpers import make_patient_with_user

AGENT_PAYLOAD = {
    "call_id": "call-idem-agent",
    "reason": "caller_request",
    "summary": "Caller wants a person.",
}


class _FakeSession:
    """Just enough Session for the helper's non-SQL control flow."""

    def __init__(self) -> None:
        self.added: list[HandoffTicket] = []
        self.commits = 0

    def add(self, obj) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        self.commits += 1

    def refresh(self, obj) -> None:
        obj.id = 99


def test_helper_returns_existing_ticket_without_insert(monkeypatch):
    existing = HandoffTicket(
        id=5,
        call_id="call-unit-1",
        reason="caller_request",
        summary="Existing",
        status=STATUS_OPEN,
    )
    monkeypatch.setattr(
        handoff_service, "find_active_ticket", lambda db, call_id: existing
    )
    db = _FakeSession()

    ticket, created = get_or_create_active_ticket(
        db,
        call_id="call-unit-1",
        build_ticket=lambda: pytest.fail("must not build a duplicate"),
    )

    assert ticket is existing
    assert created is False
    assert db.added == []
    assert db.commits == 0


def test_helper_creates_and_commits_when_no_active_ticket(monkeypatch):
    monkeypatch.setattr(handoff_service, "find_active_ticket", lambda db, call_id: None)
    db = _FakeSession()
    built = HandoffTicket(
        call_id="call-unit-2",
        reason="caller_request",
        summary="New",
        status=STATUS_OPEN,
    )

    ticket, created = get_or_create_active_ticket(
        db, call_id="call-unit-2", build_ticket=lambda: built
    )

    assert ticket is built
    assert created is True
    assert db.added == [built]
    assert db.commits == 1


class _FakeHandoffSession:
    """In-memory stand-in for the two endpoint calls in the dedupe test."""

    def __init__(self) -> None:
        self.tickets: list[HandoffTicket] = []
        self.pending: HandoffTicket | None = None
        self.next_id = 1

    def add(self, ticket: HandoffTicket) -> None:
        self.pending = ticket

    def commit(self) -> None:
        ticket = self.pending
        self.pending = None
        if ticket is None:
            return
        if ticket.id is None:
            ticket.id = self.next_id
            self.next_id += 1
        if ticket.created_at is None:
            ticket.created_at = datetime.now(timezone.utc)
        self.tickets.append(ticket)

    def refresh(self, _ticket: HandoffTicket) -> None:
        return None


def test_agent_endpoint_two_requests_create_one_ticket_without_db(monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main_module
    from app.core.database import get_db

    fake = _FakeHandoffSession()

    def fake_find(db, call_id):
        for ticket in reversed(db.tickets):
            if ticket.call_id == call_id and ticket.status in (
                STATUS_OPEN,
                STATUS_CLAIMED,
            ):
                return ticket
        return None

    monkeypatch.setattr(handoff_service, "find_active_ticket", fake_find)

    def override_db():
        yield fake

    main_module.app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(main_module.app, raise_server_exceptions=False)
        payload = {
            "call_id": "call-fake-idem",
            "reason": "caller_request",
            "summary": "Caller wants a person.",
        }
        first = client.post("/api/agent/handoffs", json=payload)
        second = client.post("/api/agent/handoffs", json=payload)
    finally:
        main_module.app.dependency_overrides.pop(get_db, None)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["ticket_id"] == second.json()["ticket_id"]
    assert len(fake.tickets) == 1


def _ticket_count(db, call_id: str) -> int:
    db.expire_all()
    rows = db.scalars(
        select(HandoffTicket).where(HandoffTicket.call_id == call_id)
    ).all()
    return len(rows)


def test_agent_handoff_retry_reuses_the_same_ticket(client, db):
    first = client.post("/api/agent/handoffs", json=AGENT_PAYLOAD)
    second = client.post("/api/agent/handoffs", json=AGENT_PAYLOAD)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["ticket_id"] == second.json()["ticket_id"]
    assert _ticket_count(db, AGENT_PAYLOAD["call_id"]) == 1


def test_agent_handoff_retry_reuses_a_claimed_ticket(client, db):
    payload = {**AGENT_PAYLOAD, "call_id": "call-idem-claimed"}
    first = client.post("/api/agent/handoffs", json=payload)
    assert first.status_code == 201, first.text
    ticket_id = int(first.json()["ticket_id"])

    ticket = db.get(HandoffTicket, ticket_id)
    assert ticket is not None
    ticket.status = STATUS_CLAIMED
    db.commit()

    retry = client.post("/api/agent/handoffs", json=payload)
    assert retry.status_code == 201, retry.text
    assert retry.json()["ticket_id"] == str(ticket_id)
    assert _ticket_count(db, payload["call_id"]) == 1


def test_staff_handoff_retry_reuses_the_same_ticket(client, db):
    _, user_id = make_patient_with_user(db, email="idem@example.invalid")
    headers = {"Authorization": f"Bearer {create_access_token(user_id, 'PATIENT')}"}
    payload = {
        "call_id": f"call-u{user_id}-idem",
        "reason": "caller_request",
        "summary": "Caller pressed help twice.",
    }

    first = client.post("/api/handoffs", json=payload, headers=headers)
    second = client.post("/api/handoffs", json=payload, headers=headers)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["id"] == second.json()["id"]
    assert _ticket_count(db, payload["call_id"]) == 1
