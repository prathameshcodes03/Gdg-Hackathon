"""Agent gateway — the AI voice agent's tool boundary.

The MCP stdio server speaks the contract in `docs/CONTRACT.md`. These routes
adapt that stable contract to the real backend's schemas and services, and are
mounted under `/api/agent` so they never collide with the public API.

Design choices forced by the real schema:

- The original safety contract verifies **name + date of birth + phone**.
  `date_of_birth` is now an additive nullable column (migration 0005); records
  created before it have NULL DOB and fail verification closed until onboarded.
  Matching uses the indexed normalized phone/name keys and an exact DOB; it never
  scans the patient table.
- Business services use integer ids; the gateway exposes them as strings so the
  agent can pass them back unchanged.
- Availability is computed per day by the backend engine; the gateway unions the
  days into the contract's `date_from`/`date_to` window and deduplicates slots
  offered by multiple eligible dentists. Booking auto-assigns an eligible dentist.
- Mutations reuse the backend services, so verification, idempotency, audit,
  read-back checks, and the PostgreSQL exclusion constraint all still apply.
  The gateway verifies the agent's signed identity token and confirmation
  reference first, then calls the service as an internal principal bound to the
  verified patient id.
- Confirmation references bind the exact operation, target (patient id,
  service/slot or appointment/new slot), and a unique signed ``jti`` grant id.
  A reference minted for one target cannot authorize another. The grant is
  persisted with the mutation, so it authorizes at most one committed write:
  an exact same-key retry replays, while a changed key or a stale reschedule is
  rejected with 409. A genuinely new operation needs a new confirmation.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.agent_gateway_auth import require_agent_gateway_key
from app.core.cache import cached, make_cache_key
from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    UnavailableError,
    UnauthorizedError,
    ValidationError,
)
from app.core.security import enforce_agent_rate_limits
from app.models.appointment import (
    STATUS_CONFIRMED,
    Appointment,
)
from app.models.handoff_ticket import STATUS_OPEN, HandoffTicket
from app.models.patient import Patient
from app.models.service import Service
from app.services.appointment_service import (
    book_appointment,
    cancel_appointment,
    reschedule_appointment,
)
from app.services.availability_service import find_free_dentist, generate_availability
from app.services.clinic_service import get_active_clinic
from app.services.handoff_service import get_or_create_active_ticket
from app.services.service_service import get_active_service, list_active_services
from app.utils.datetime_utils import (
    clinic_today,
    fmt_time,
    get_tz,
    parse_hhmm,
    parse_iso_date,
)

router = APIRouter(
    prefix="/api/agent",
    tags=["Agent Gateway"],
    dependencies=[
        Depends(enforce_agent_rate_limits),
        Depends(require_agent_gateway_key),
    ],
)

CONTRACT_STATUS = {
    "CONFIRMED": "booked",
    "CANCELLED": "cancelled",
    "COMPLETED": "completed",
    "NO_SHOW": "no_show",
}
HANDOFF_REASONS = {
    "caller_request",
    "verification_failed",
    "tool_failure",
    "complex_request",
}


# ── Signed identity token ─────────────────────────────────────────
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _identity_secret() -> bytes:
    """Domain-separated key derived from the configured JWT secret.

    Deriving keeps deployment to one existing secret: no extra env var is
    required for the agent gateway to work.
    """
    base = get_settings().jwt_secret_key.encode("utf-8")
    return hmac.new(base, b"agent-identity-v1", hashlib.sha256).digest()


def _mint_identity(patient_id: int) -> str:
    payload = {
        "sub": int(patient_id),
        "scope": "agent-identity",
        "exp": int(time.time()) + get_settings().agent_identity_ttl_seconds,
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(_identity_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def _require_identity(token: str | None, db: Session) -> Patient:
    if not token:
        raise UnauthorizedError("Identity verification required.")
    try:
        body, sig = token.rsplit(".", 1)
    except ValueError as exc:
        raise UnauthorizedError("Invalid identity token.") from exc
    expected = hmac.new(_identity_secret(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise UnauthorizedError("Invalid identity token.")
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise UnauthorizedError("Invalid identity token.") from exc
    if payload.get("scope") != "agent-identity":
        raise UnauthorizedError("Invalid identity token.")
    try:
        if int(payload.get("exp", 0)) < int(time.time()):
            raise UnauthorizedError("Identity token has expired.")
        patient = db.get(Patient, int(payload.get("sub", 0)))
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("Invalid identity token.") from exc
    if patient is None:
        raise UnauthorizedError("Unknown patient identity.")
    return patient


def _require_confirmation(
    ref: str | None,
    call_id: str | None,
    action: str,
    patient_id: int,
    target: dict[str, str],
) -> str:
    """Verify a signed reference and return its single-use grant id.

    Binding the verified patient id and the action-specific target (slot,
    appointment, service) closes the action-only reuse hole: a reference minted
    for one booking cannot authorize a different slot, a different appointment,
    or another patient's record.

    The signed ``jti`` is the durable dedupe key. The backend persists it in the
    same transaction as the mutation, so one issued confirmation can authorize
    at most one committed write. Exact retries replay; a changed idempotency key
    or a stale reschedule is rejected with ``409``.
    """
    if not ref or not call_id:
        raise ForbiddenError("Caller confirmation required before this action.")
    secret = get_settings().confirmation_secret
    if not secret:
        # Fail closed rather than accepting an HMAC under an empty key.
        raise ForbiddenError("Caller confirmation is unavailable.")
    try:
        body, sig = ref.rsplit(".", 1)
    except ValueError as exc:
        raise ForbiddenError("Caller confirmation is invalid.") from exc
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise ForbiddenError("Caller confirmation is invalid.")
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ForbiddenError("Caller confirmation is invalid.") from exc
    if not isinstance(payload, dict):
        raise ForbiddenError("Caller confirmation is invalid.")
    try:
        not_expired = int(payload.get("exp", 0)) >= int(time.time())
    except (TypeError, ValueError) as exc:
        raise ForbiddenError("Caller confirmation is invalid.") from exc
    grant_id = _canon(payload.get("jti"))
    if (
        payload.get("call_id") != call_id
        or payload.get("action") != action
        or _canon(payload.get("patient_id")) != _canon(patient_id)
        or _target_key(payload.get("target")) != target
        or not grant_id
        or len(grant_id) > 64
        or not not_expired
    ):
        raise ForbiddenError(
            "Caller confirmation is missing, expired, or for another "
            "patient/action/target."
        )
    return grant_id


class _AgentPrincipal:
    """Internal principal used after the gateway has verified a patient token.

    The backend services only branch on `role`; an ADMIN principal is allowed to
    act for the supplied patient id. The gateway binds that id to the signed
    identity token, so the agent cannot act for another patient.
    """

    role = "ADMIN"
    id = 0
    patient = None
    dentist_id = None


_AGENT = _AgentPrincipal()


# ── Serialization helpers ─────────────────────────────────────────
def _service_contract(service: Service) -> dict[str, Any]:
    return {
        "id": str(service.id),
        "name": service.name,
        "duration_min": service.duration_minutes,
        "price_inr": float(service.price) if service.price is not None else None,
    }


def _service_id(value: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise NotFoundError(f"Service {value!r} not found.") from exc


def _appointment_contract(payload: dict[str, Any], tz) -> dict[str, Any]:
    day = date.fromisoformat(payload["appointment_date"])
    start = parse_hhmm(payload["start_time"])
    starts_at = datetime.combine(day, start).replace(tzinfo=tz)
    service = payload.get("service") or {}
    return {
        "appointment_id": str(payload["appointment_id"]),
        "service_id": str(service.get("id", "")),
        "service_name": service.get("name"),
        "starts_at": starts_at.isoformat(),
        "status": CONTRACT_STATUS.get(payload["status"], str(payload["status"]).lower()),
        "booking_reference": payload.get("booking_reference"),
        "dentist_id": str(payload["dentist"]["id"]) if payload.get("dentist") else None,
    }


def _orm_payload(db: Session, appt: Appointment) -> dict[str, Any]:
    service = db.get(Service, appt.service_id)
    return {
        "appointment_id": appt.id,
        "booking_reference": appt.booking_reference,
        "service": {
            "id": appt.service_id,
            "name": service.name if service else None,
            "duration_minutes": service.duration_minutes if service else None,
        },
        "appointment_date": appt.appointment_date.isoformat(),
        "start_time": appt.start_time.strftime("%H:%M"),
        "status": appt.status,
    }


def _slot_parts(slot_id: str, tz) -> tuple[str, str]:
    try:
        parsed = datetime.fromisoformat(slot_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("slot_id must be an ISO date-time.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    local = parsed.astimezone(tz)
    return local.date().isoformat(), local.strftime("%H:%M")


def _phone_key(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def _name_key(value: str) -> str:
    return " ".join(value.split()).lower()


def _canon(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _target(action: str, **fields: Any) -> dict[str, str]:
    """Canonical, action-specific target binding for a confirmation reference.

    The agent's ``prepare_action`` builds the same shape. Keep the two in sync:
    the reference is only accepted when this dict matches the mutation exactly.
    """
    if action == "book":
        return {
            "service_id": _canon(fields["service_id"]),
            "slot_id": _canon(fields["slot_id"]),
        }
    if action == "reschedule":
        return {
            "appointment_id": _canon(fields["appointment_id"]),
            "new_slot_id": _canon(fields["new_slot_id"]),
        }
    if action == "cancel":
        return {"appointment_id": _canon(fields["appointment_id"])}
    raise ValueError(f"unknown action {action!r}")


def _target_key(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): _canon(item) for key, item in value.items()}


def _verification_unavailable(reason: str) -> dict[str, Any]:
    """Fail closed, but tell the agent to hand off instead of guessing.

    The human readable message never says which field failed. ``reason`` is a
    coarse machine-readable hint; both values require a human, not a record
    disclosure.
    """
    return {
        "verified": False,
        "message": "We could not verify those details. A team member can help.",
        "reason": reason,
        "handoff_required": True,
    }


# ── Request models ────────────────────────────────────────────────
class VerifyRequest(BaseModel):
    name: str = Field(min_length=1)
    phone: str = Field(min_length=1)
    # Required: the original safety contract is name + DOB + phone. Pydantic
    # rejects a missing or malformed date with 422 before any lookup.
    dob: date


class BookingRequest(BaseModel):
    service_id: str
    slot_id: str
    idempotency_key: str = Field(min_length=1, max_length=200)


class RescheduleRequest(BaseModel):
    new_slot_id: str
    idempotency_key: str | None = None


class CancelRequest(BaseModel):
    idempotency_key: str | None = None


class HandoffRequest(BaseModel):
    call_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    summary: str = Field(min_length=1)


# ── Read tools ────────────────────────────────────────────────────
@router.get("/health")
def health() -> dict[str, str]:
    """Gateway liveness; the public `/api/health` still checks the database."""
    return {"status": "ok"}


@router.get("/business")
def business(db: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()

    def load() -> dict[str, Any]:
        clinic = get_active_clinic(db)
        working = clinic.working_day_set()
        day_names = [
            "Sunday",
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
        ]
        hours = []
        for index, name in enumerate(day_names):
            iso_weekday = 7 if index == 0 else index
            open_day = iso_weekday in working
            hours.append(
                {
                    "weekday": name,
                    "opens_at": fmt_time(clinic.opening_hours) if open_day else None,
                    "closes_at": fmt_time(clinic.closing_hours) if open_day else None,
                    "closed": not open_day,
                }
            )
        return {
            "name": clinic.name,
            "address": clinic.address,
            "phone": clinic.contact_number,
            "email": clinic.email,
            "timezone": clinic.timezone,
            "hours": hours,
            "services": [_service_contract(s) for s in list_active_services(db)],
            "policies": {},
        }

    return cached(
        make_cache_key("business", resource="agent_business"),
        settings.cache_ttl_business_seconds,
        load,
    )


@router.get("/services")
def services(db: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="agent_services"),
        settings.cache_ttl_business_seconds,
        lambda: {"services": [_service_contract(s) for s in list_active_services(db)]},
    )


@router.get("/availability")
def availability(
    service_id: str = Query(..., description="Service id returned by /services"),
    date_from: str = "",
    date_to: str = "",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sid = _service_id(service_id)
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    today = clinic_today(tz)

    start = parse_iso_date(date_from) if date_from else today
    end = parse_iso_date(date_to) if date_to else start + timedelta(days=7)
    if end < start:
        raise ValidationError("date_to must not precede date_from.")
    if (end - start).days > 14:
        raise ValidationError("availability range must be at most 14 days.")
    if start < today:
        start = today

    def load() -> dict[str, Any]:
        slots: list[dict[str, Any]] = []
        seen: set[tuple[date, str]] = set()
        day = start
        while day <= end:
            result = generate_availability(db, service_id=sid, day=day)
            for slot in result["slots"]:
                key = (day, slot["start_time"])
                if key in seen:
                    continue  # another eligible dentist offers the same time
                seen.add(key)
                starts_at = datetime.combine(
                    day, parse_hhmm(slot["start_time"])
                ).replace(tzinfo=tz)
                slots.append(
                    {
                        "slot_id": starts_at.isoformat(),
                        "starts_at": starts_at.isoformat(),
                        "duration_min": result["duration_minutes"],
                    }
                )
            day += timedelta(days=1)
        slots.sort(key=lambda item: item["starts_at"])
        return {"service_id": str(sid), "slots": slots}

    return cached(
        make_cache_key(
            "availability",
            resource="agent",
            service_id=sid,
            date_from=start.isoformat(),
            date_to=end.isoformat(),
        ),
        get_settings().cache_ttl_availability_seconds,
        load,
    )


@router.post("/identity/verify")
def verify_identity(body: VerifyRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    wanted_name = _name_key(body.name)
    wanted_phone = _phone_key(body.phone)
    if not wanted_name or not wanted_phone:
        return {"verified": False, "message": "Details do not match our records."}

    # Indexed exact lookup: normalized phone + normalized name + exact DOB.
    matches = db.scalars(
        select(Patient).where(
            Patient.phone_normalized == wanted_phone,
            Patient.name_normalized == wanted_name,
            Patient.date_of_birth == body.dob,
        )
    ).all()

    if len(matches) > 1:
        # Duplicate records cannot be resolved safely; never pick one.
        return _verification_unavailable("ambiguous_identity")
    if len(matches) == 1:
        match = matches[0]
        return {
            "verified": True,
            "customer_id": str(match.id),
            "customer_name": match.full_name,
            "token": _mint_identity(match.id),
        }

    # No exact match. If a patient with this normalized name + phone exists but
    # has no DOB on file (created before migration 0005), verification cannot
    # succeed. Fail closed and direct the agent to a human rather than letting
    # it retry or invent a DOB.
    legacy = db.scalars(
        select(Patient).where(
            Patient.phone_normalized == wanted_phone,
            Patient.name_normalized == wanted_name,
            Patient.date_of_birth.is_(None),
        )
    ).all()
    if legacy:
        return _verification_unavailable("verification_unavailable")

    # Do not reveal which field failed.
    return {"verified": False, "message": "Details do not match our records."}


@router.get("/appointments")
def list_appointments(
    x_verification_token: str | None = Header(default=None, alias="X-Verification-Token"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    patient = _require_identity(x_verification_token, db)
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    rows = db.scalars(
        select(Appointment)
        .where(
            Appointment.patient_id == patient.id,
            Appointment.status == STATUS_CONFIRMED,
        )
        .order_by(Appointment.start_dt_utc)
    ).all()
    return {
        "appointments": [
            _appointment_contract(_orm_payload(db, appt), tz) for appt in rows
        ]
    }


@router.get("/appointments/{appointment_id}")
def get_appointment(
    appointment_id: int,
    x_verification_token: str | None = Header(default=None, alias="X-Verification-Token"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    patient = _require_identity(x_verification_token, db)
    appt = db.get(Appointment, appointment_id)
    if appt is None or appt.patient_id != patient.id:
        # Do not distinguish "missing" from "not yours".
        raise NotFoundError("Appointment not found.")
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    return _appointment_contract(_orm_payload(db, appt), tz)


# ── Mutations ─────────────────────────────────────────────────────
@router.post("/appointments", status_code=201)
def create_appointment(
    body: BookingRequest,
    x_verification_token: str | None = Header(default=None, alias="X-Verification-Token"),
    x_confirmation_ref: str | None = Header(default=None, alias="X-Confirmation-Ref"),
    x_call_id: str | None = Header(default=None, alias="X-Call-Id"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    patient = _require_identity(x_verification_token, db)
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "book",
        patient.id,
        _target("book", service_id=body.service_id, slot_id=body.slot_id),
    )
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    appointment_date, start_time = _slot_parts(body.slot_id, tz)

    result = book_appointment(
        db,
        patient_id=patient.id,
        service_id=_service_id(body.service_id),
        dentist_id=None,  # auto-assign an eligible dentist
        appointment_date=appointment_date,
        start_time=start_time,
        idempotency_key=body.idempotency_key,
        patient_token=None,
        current_user=_AGENT,
        actor=f"agent:{x_call_id}",
        confirmation_id=grant_id,
    )
    payload = _appointment_contract(result["appointment"], tz)
    payload["replayed"] = bool(result.get("replayed"))
    return payload


@router.post("/appointments/{appointment_id}/reschedule")
def reschedule(
    appointment_id: int,
    body: RescheduleRequest,
    x_verification_token: str | None = Header(default=None, alias="X-Verification-Token"),
    x_confirmation_ref: str | None = Header(default=None, alias="X-Confirmation-Ref"),
    x_call_id: str | None = Header(default=None, alias="X-Call-Id"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    patient = _require_identity(x_verification_token, db)
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "reschedule",
        patient.id,
        _target(
            "reschedule",
            appointment_id=appointment_id,
            new_slot_id=body.new_slot_id,
        ),
    )
    appt = db.get(Appointment, appointment_id)
    if appt is None or appt.patient_id != patient.id:
        raise NotFoundError("Appointment not found.")
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    appointment_date, start_time = _slot_parts(body.new_slot_id, tz)
    service_id = appt.service_id
    current_dentist_id = appt.dentist_id

    # The service persists the client key and signed grant with the mutation, so
    # an exact retry replays and a stale/changed-key replay is rejected.
    try:
        # Prefer keeping the current dentist.
        result = reschedule_appointment(
            db,
            appointment_id=appointment_id,
            appointment_date=appointment_date,
            start_time=start_time,
            dentist_id=None,
            patient_token=None,
            current_user=_AGENT,
            actor=f"agent:{x_call_id}",
            idempotency_key=body.idempotency_key,
            confirmation_id=grant_id,
        )
    except UnavailableError:
        # Availability is deduplicated across dentists, so the offered time may
        # be free with a different eligible dentist. Move to that dentist rather
        # than reporting a conflict for a slot we just quoted.
        service = get_active_service(db, service_id)
        start = parse_hhmm(start_time)
        start_min = start.hour * 60 + start.minute
        chosen = find_free_dentist(
            db,
            clinic=clinic,
            service=service,
            day=date.fromisoformat(appointment_date),
            start_min=start_min,
            exclude_appointment_id=appointment_id,
        )
        if chosen is None or chosen.id == current_dentist_id:
            raise
        result = reschedule_appointment(
            db,
            appointment_id=appointment_id,
            appointment_date=appointment_date,
            start_time=start_time,
            dentist_id=chosen.id,
            patient_token=None,
            current_user=_AGENT,
            actor=f"agent:{x_call_id}",
            idempotency_key=body.idempotency_key,
            confirmation_id=grant_id,
        )
    return _appointment_contract(result["appointment"], tz)


@router.post("/appointments/{appointment_id}/cancel")
def cancel(
    appointment_id: int,
    body: CancelRequest | None = None,
    x_verification_token: str | None = Header(default=None, alias="X-Verification-Token"),
    x_confirmation_ref: str | None = Header(default=None, alias="X-Confirmation-Ref"),
    x_call_id: str | None = Header(default=None, alias="X-Call-Id"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    patient = _require_identity(x_verification_token, db)
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "cancel",
        patient.id,
        _target("cancel", appointment_id=appointment_id),
    )
    appt = db.get(Appointment, appointment_id)
    if appt is None or appt.patient_id != patient.id:
        raise NotFoundError("Appointment not found.")
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)

    # The service owns the contract-level idempotency: an exact retry replays the
    # original response, and a fresh grant for an already-cancelled appointment
    # returns the same final state without a second audit row.
    result = cancel_appointment(
        db,
        appointment_id=appointment_id,
        patient_token=None,
        current_user=_AGENT,
        actor=f"agent:{x_call_id}",
        idempotency_key=body.idempotency_key if body else None,
        confirmation_id=grant_id,
    )
    return _appointment_contract(result["appointment"], tz)


def _handoff_payload(ticket: HandoffTicket) -> dict[str, Any]:
    return {
        "ticket_id": str(ticket.id),
        "call_id": ticket.call_id,
        "reason": ticket.reason,
        "summary": ticket.summary,
        "status": ticket.status,
        "created_at": ticket.created_at.isoformat() if ticket.created_at else None,
    }


@router.post("/handoffs", status_code=201)
def create_handoff(
    body: HandoffRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if body.reason not in HANDOFF_REASONS:
        raise ValidationError(
            "reason must be one of: " + ", ".join(sorted(HANDOFF_REASONS))
        )
    # The MCP client retries timeouts/429/5xx; a retry for the same live call
    # must return the already-open ticket instead of creating a duplicate.
    ticket, _created = get_or_create_active_ticket(
        db,
        call_id=body.call_id,
        build_ticket=lambda: HandoffTicket(
            call_id=body.call_id,
            reason=body.reason,
            summary=body.summary,
            status=STATUS_OPEN,
        ),
    )
    return _handoff_payload(ticket)
