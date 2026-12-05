"""LiveKit token + handoff queue contracts for the browser caller and staff UI."""
from __future__ import annotations

import jwt
import pytest

import app.api.handoffs as handoffs_api
from app.core.auth import create_access_token
from app.core.config import get_settings
from app.models.handoff_ticket import STATUS_CLAIMED, STATUS_CLOSED, STATUS_OPEN
from app.services.livekit_service import _is_caller_participant
from tests._helpers import make_admin, make_patient_with_user

SECRET = "test-livekit-secret-32-bytes-long-abcdef"


@pytest.fixture()
def livekit_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_url", "wss://test.livekit.cloud", raising=False)
    monkeypatch.setattr(settings, "livekit_api_key", "test-key", raising=False)
    monkeypatch.setattr(settings, "livekit_api_secret", SECRET, raising=False)
    monkeypatch.setattr(settings, "livekit_agent_name", "dental-agent", raising=False)
    monkeypatch.setattr(settings, "livekit_deployment", "", raising=False)
    monkeypatch.setattr(settings, "livekit_token_ttl_seconds", 900, raising=False)

    async def _joinable(_room: str) -> bool:
        return True

    # Unit tests do not call LiveKit Cloud; the room probe is covered by the
    # explicit dead-room and unconfigured tests below.
    monkeypatch.setattr(handoffs_api, "room_is_joinable", _joinable)
    return settings


def bearer(user_id: int, role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role)}"}


class _Participant:
    def __init__(self, identity: str, kind: int = 0):
        self.identity = identity
        self.kind = kind


def test_room_presence_requires_an_actual_caller():
    assert _is_caller_participant(_Participant("patient:42"))
    assert _is_caller_participant(_Participant("user:7"))
    assert _is_caller_participant(_Participant("caller"))
    # The AI worker alone must never make a dead room look live.
    assert not _is_caller_participant(_Participant("agent-abc", kind=4))
    assert not _is_caller_participant(_Participant("staff:7"))
    assert not _is_caller_participant(_Participant("unrelated-identity"))


def decode(token: str) -> dict:
    return jwt.decode(token, SECRET, algorithms=["HS256"])


def test_status_is_public_and_reports_configuration(client, livekit_settings):
    res = client.get("/api/livekit/status")
    assert res.status_code == 200
    body = res.json()
    assert body["configured"] is True
    assert body["agent_name"] == "dental-agent"
    # Never expose the API secret.
    assert SECRET not in res.text


def test_caller_token_requires_authentication(client):
    assert client.post("/api/livekit/token", json={}).status_code == 401


def test_caller_token_is_user_namespaced_and_dispatches_agent(
    client, db, livekit_settings
):
    patient_id, user_id = make_patient_with_user(db, email="voice@example.invalid")
    headers = bearer(user_id, "PATIENT")

    res = client.post("/api/livekit/token", json={}, headers=headers)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["room_name"].startswith(f"call-u{user_id}-")
    assert body["identity"] == f"patient:{patient_id}"
    assert body["url"] == "wss://test.livekit.cloud"
    assert body["expires_in"] == 900

    claims = decode(body["token"])
    assert claims["sub"] == f"patient:{patient_id}"
    assert claims["video"]["room"] == body["room_name"]
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["canPublish"] is True
    assert claims["video"]["canSubscribe"] is True
    assert claims["roomConfig"]["agents"][0]["agentName"] == "dental-agent"


def test_caller_token_rejects_another_users_room(client, db, livekit_settings):
    _, user_id = make_patient_with_user(db, email="voice2@example.invalid")
    res = client.post(
        "/api/livekit/token",
        json={"room_name": "call-u999-someone-else"},
        headers=bearer(user_id, "PATIENT"),
    )
    assert res.status_code == 403


def test_token_endpoint_fails_closed_without_configuration(client, db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_api_key", "", raising=False)
    monkeypatch.setattr(settings, "livekit_api_secret", "", raising=False)
    _, user_id = make_patient_with_user(db, email="voice3@example.invalid")
    res = client.post(
        "/api/livekit/token", json={}, headers=bearer(user_id, "PATIENT")
    )
    assert res.status_code == 503
    assert "not configured" in res.json()["error"]["message"].lower()


def test_caller_handoff_requires_own_room_and_deduplicates(
    client, db, livekit_settings
):
    _, user_id = make_patient_with_user(db, email="handoff@example.invalid")
    headers = bearer(user_id, "PATIENT")
    own_room = f"call-u{user_id}-live"

    forbidden = client.post(
        "/api/handoffs",
        json={"call_id": "call-u999-other", "summary": "help"},
        headers=headers,
    )
    assert forbidden.status_code == 403

    created = client.post(
        "/api/handoffs",
        json={
            "call_id": own_room,
            "reason": "caller_request",
            "summary": "Caller wants a person.",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    ticket = created.json()
    assert ticket["call_id"] == own_room
    assert ticket["room"] == own_room
    assert ticket["status"] == STATUS_OPEN

    duplicate = client.post(
        "/api/handoffs",
        json={
            "call_id": own_room,
            "reason": "caller_request",
            "summary": "Caller pressed help twice.",
        },
        headers=headers,
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == ticket["id"]


def test_staff_list_join_and_close_handoff(client, db, livekit_settings):
    _, patient_user_id = make_patient_with_user(db, email="handoff2@example.invalid")
    admin = make_admin(db, email="staff@example.invalid")
    room = f"call-u{patient_user_id}-stafftest"

    created = client.post(
        "/api/handoffs",
        json={"call_id": room, "summary": "Need help changing a booking."},
        headers=bearer(patient_user_id, "PATIENT"),
    )
    ticket_id = created.json()["id"]

    # Patients cannot read the staff queue.
    assert (
        client.get(
            "/api/handoffs", headers=bearer(patient_user_id, "PATIENT")
        ).status_code
        == 403
    )

    listing = client.get("/api/handoffs", headers=bearer(admin.id, "ADMIN"))
    assert listing.status_code == 200
    assert any(item["id"] == ticket_id for item in listing.json()["handoffs"])

    joined = client.post(
        f"/api/handoffs/{ticket_id}/join", headers=bearer(admin.id, "ADMIN")
    )
    assert joined.status_code == 200, joined.text
    body = joined.json()
    assert body["room_name"] == room
    assert body["ticket"]["status"] == STATUS_CLAIMED
    assert body["identity"] == f"staff:{admin.id}"
    claims = decode(body["token"])
    assert claims["video"]["room"] == room
    assert claims["video"]["canPublish"] is True
    # Supervisor join must not dispatch a second agent.
    assert "roomConfig" not in claims

    closed = client.patch(
        f"/api/handoffs/{ticket_id}",
        json={"status": "closed"},
        headers=bearer(admin.id, "ADMIN"),
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == STATUS_CLOSED

    again = client.post(
        f"/api/handoffs/{ticket_id}/join", headers=bearer(admin.id, "ADMIN")
    )
    assert again.status_code == 409


def test_join_dead_room_conflicts_and_keeps_ticket(
    client, db, livekit_settings, monkeypatch
):
    async def _dead(_room: str) -> bool:
        return False

    monkeypatch.setattr(handoffs_api, "room_is_joinable", _dead)
    _, patient_user_id = make_patient_with_user(db, email="dead@example.invalid")
    admin = make_admin(db, email="deadstaff@example.invalid")
    room = f"call-u{patient_user_id}-ended"

    created = client.post(
        "/api/handoffs",
        json={"call_id": room, "summary": "Need help, call later ended."},
        headers=bearer(patient_user_id, "PATIENT"),
    )
    ticket_id = created.json()["id"]

    res = client.post(
        f"/api/handoffs/{ticket_id}/join", headers=bearer(admin.id, "ADMIN")
    )
    assert res.status_code == 409
    assert "ended" in res.json()["error"]["message"].lower()

    listing = client.get("/api/handoffs", headers=bearer(admin.id, "ADMIN"))
    ticket = next(item for item in listing.json()["handoffs"] if item["id"] == ticket_id)
    # The dead room must not claim or close the ticket.
    assert ticket["status"] == STATUS_OPEN


def test_join_does_not_claim_when_livekit_is_unconfigured(client, db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_api_key", "", raising=False)
    monkeypatch.setattr(settings, "livekit_api_secret", "", raising=False)
    _, patient_user_id = make_patient_with_user(db, email="handoff3@example.invalid")
    admin = make_admin(db, email="staff2@example.invalid")
    room = f"call-u{patient_user_id}-unconfigured"

    created = client.post(
        "/api/handoffs",
        json={"call_id": room, "summary": "Need help."},
        headers=bearer(patient_user_id, "PATIENT"),
    )
    ticket_id = created.json()["id"]

    res = client.post(
        f"/api/handoffs/{ticket_id}/join", headers=bearer(admin.id, "ADMIN")
    )
    assert res.status_code == 503

    listing = client.get("/api/handoffs", headers=bearer(admin.id, "ADMIN"))
    ticket = next(item for item in listing.json()["handoffs"] if item["id"] == ticket_id)
    assert ticket["status"] == STATUS_OPEN
