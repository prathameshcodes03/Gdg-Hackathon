"""Contract-complete mock of the business API.

This exists so the AI pipeline can be built and tested before the real FastAPI
backend lands. The real backend must match these routes, status codes, and the
identity/confirmation token semantics. Fault injection is development-only.

Run:
    uvicorn services.mock_api.app:app --port 8001 --reload
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

# ── Configuration ──────────────────────────────────────────────────
IDENTITY_SECRET = os.getenv("IDENTITY_SECRET", "dev-identity-secret")
CONFIRMATION_SECRET = os.getenv("CONFIRMATION_SECRET", "dev-change-me")
IDENTITY_TTL_SECONDS = 15 * 60
CONFIRMATION_TTL_SECONDS = 120
IST = timezone(timedelta(hours=5, minutes=30))

_fault: contextvars.ContextVar[str] = contextvars.ContextVar("fault", default="off")

app = FastAPI(title="Dentora Dental Clinic mock business API", version="0.1.0")
_lock = threading.Lock()


# ── Seed data ──────────────────────────────────────────────────────
def _seed() -> dict[str, Any]:
    patients = {
        "919876543210": {
            "id": "11111111-1111-4111-8111-111111111111",
            "name": "Asha Rao",
            "dob": "1987-04-12",
            "phone": "919876543210",
        },
        "919812345678": {
            "id": "22222222-2222-4222-8222-222222222222",
            "name": "Rohan Mehta",
            "dob": "1992-11-03",
            "phone": "919812345678",
        },
    }
    services = {
        "svc_checkup": {"id": "svc_checkup", "name": "Dental check-up", "duration_min": 20, "price_inr": 500},
        "svc_cleaning": {"id": "svc_cleaning", "name": "Dental cleaning", "duration_min": 30, "price_inr": 1200},
        "svc_root_canal": {"id": "svc_root_canal", "name": "Root canal", "duration_min": 60, "price_inr": 8000},
        "svc_whitening": {"id": "svc_whitening", "name": "Teeth whitening", "duration_min": 45, "price_inr": 6000},
    }
    # weekday: (opens, closes) or None when closed. 0 = Sunday.
    hours = {
        0: None,
        1: (dtime(9, 0), dtime(18, 0)),
        2: (dtime(9, 0), dtime(18, 0)),
        3: (dtime(9, 0), dtime(18, 0)),
        4: (dtime(9, 0), dtime(18, 0)),
        5: (dtime(9, 0), dtime(18, 0)),
        6: (dtime(9, 0), dtime(14, 0)),
    }
    return {
        "patients": patients,
        "services": services,
        "hours": hours,
        "appointments": {},
        "idempotency": {},
        "grants": {},
        "tickets": {},
    }


STORE: dict[str, Any] = _seed()


# ── Tokens ─────────────────────────────────────────────────────────
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sign(secret: str, payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def _verify(secret: str, token: str) -> dict[str, Any]:
    try:
        body, sig = token.rsplit(".", 1)
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "malformed token") from exc
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad token signature")
    payload = json.loads(_unb64(body))
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token expired")
    return payload


def _mint_identity(customer_id: str) -> str:
    return _sign(IDENTITY_SECRET, {"sub": customer_id, "exp": int(time.time()) + IDENTITY_TTL_SECONDS})


def _require_identity(token: str | None) -> dict[str, Any]:
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "identity verification required")
    payload = _verify(IDENTITY_SECRET, token)
    patient = next((p for p in STORE["patients"].values() if p["id"] == payload["sub"]), None)
    if patient is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown customer")
    return patient


def _canon(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _target_key(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): _canon(item) for key, item in value.items()}


def _require_confirmation(
    ref: str | None,
    call_id: str | None,
    action: str,
    patient_id: str,
    target: dict[str, str],
) -> str:
    """Verify the reference and return its single-use grant id (``jti``)."""
    if not ref or not call_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "caller confirmation required before this action",
        )
    try:
        payload = _verify(CONFIRMATION_SECRET, ref)
    except HTTPException as exc:
        # The contract treats a missing, malformed, expired, or bad-signature
        # confirmation as 403, not 401 (which is reserved for identity).
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "confirmation invalid or expired"
        ) from exc
    grant_id = _canon(payload.get("jti"))
    if (
        payload.get("call_id") != call_id
        or payload.get("action") != action
        or _canon(payload.get("patient_id")) != _canon(patient_id)
        or _target_key(payload.get("target")) != _target_key(target)
        or not grant_id
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "confirmation does not match this patient/action/target",
        )
    return grant_id


def _grant_hash(action: str, target: dict[str, str], key: str) -> str:
    return json.dumps(
        {"action": action, "target": target, "idempotency_key": key},
        sort_keys=True,
        separators=(",", ":"),
    )


def _idem_hash(action: str, target: dict[str, str]) -> str:
    return json.dumps(
        {"action": action, "target": target},
        sort_keys=True,
        separators=(",", ":"),
    )


def _check_grant(grant_id: str, action: str, target: dict[str, str], key: str):
    """Return the stored response for an exact grant retry, else None."""
    existing = STORE["grants"].get(grant_id)
    if existing is None:
        return None
    if existing["hash"] != _grant_hash(action, target, key):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "caller confirmation was already used for a different request",
        )
    return existing["response"]


def _remember_grant(
    grant_id: str, action: str, target: dict[str, str], key: str, response: dict
) -> None:
    STORE["grants"][grant_id] = {
        "hash": _grant_hash(action, target, key),
        "response": dict(response),
    }


# ── Helpers ────────────────────────────────────────────────────────
def _norm_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    return digits[-10:]


def _find_patient_by_phone(phone: str) -> dict[str, Any] | None:
    want = _norm_phone(phone)
    for patient in STORE["patients"].values():
        if _norm_phone(patient["phone"]) == want:
            return patient
    return None


def _slot_exists(service_id: str, starts_at: datetime) -> bool:
    for appt in STORE["appointments"].values():
        if appt["status"] == "booked" and appt["service_id"] == service_id and appt["starts_at"] == starts_at:
            return True
    return False


def _slots(service_id: str, date_from: date, date_to: date) -> list[dict[str, Any]]:
    service = STORE["services"].get(service_id)
    if service is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown service")
    out: list[dict[str, Any]] = []
    day = date_from
    now = datetime.now(IST)
    while day <= date_to:
        # Python weekday(): Monday=0. Our table uses Sunday=0.
        window = STORE["hours"].get((day.weekday() + 1) % 7)
        if window is not None:
            opens, closes = window
            cursor = datetime.combine(day, opens, tzinfo=IST)
            end = datetime.combine(day, closes, tzinfo=IST)
            while cursor < end:
                if cursor > now and not _slot_exists(service_id, cursor):
                    out.append(
                        {
                            "slot_id": cursor.isoformat(),
                            "starts_at": cursor.isoformat(),
                            "duration_min": service["duration_min"],
                        }
                    )
                cursor += timedelta(minutes=30)
        day += timedelta(days=1)
    return out


def _public_appointment(appt: dict[str, Any]) -> dict[str, Any]:
    return {
        "appointment_id": appt["id"],
        "service_id": appt["service_id"],
        "service_name": STORE["services"][appt["service_id"]]["name"],
        "starts_at": appt["starts_at"].isoformat(),
        "status": appt["status"],
    }


# ── Models ─────────────────────────────────────────────────────────
class VerifyRequest(BaseModel):
    name: str = Field(min_length=2)
    dob: str = Field(description="YYYY-MM-DD")
    phone: str


class BookingRequest(BaseModel):
    service_id: str
    slot_id: str = Field(description="Slot id returned by /availability")
    idempotency_key: str = Field(min_length=8)


class RescheduleRequest(BaseModel):
    new_slot_id: str
    idempotency_key: str = Field(min_length=8)


class CancelRequest(BaseModel):
    idempotency_key: str = Field(min_length=8)


class HandoffRequest(BaseModel):
    call_id: str
    reason: str
    summary: str


# ── Fault injection middleware ─────────────────────────────────────
@app.middleware("http")
async def fault_middleware(request, call_next):
    fault = request.headers.get("x-fault") or os.getenv("FAULT_MODE", "off")
    _fault.set(fault)
    if request.url.path in ("/health", "/admin/reset"):
        return await call_next(request)
    if fault == "timeout":
        await asyncio.sleep(30)
        return _json({"detail": "upstream timed out"}, 504)
    if fault == "error500":
        return _json({"detail": "upstream failure"}, 500)
    if fault == "slow":
        await asyncio.sleep(1.5)
    return await call_next(request)


def _json(payload: dict[str, Any], code: int):
    from fastapi.responses import JSONResponse

    return JSONResponse(payload, status_code=code)


# ── Routes ─────────────────────────────────────────────────────────
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/business")
async def business() -> dict[str, Any]:
    days = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    hours = []
    for weekday in range(7):
        window = STORE["hours"][weekday]
        hours.append(
            {
                "weekday": days[weekday],
                "opens_at": window[0].strftime("%H:%M") if window else None,
                "closes_at": window[1].strftime("%H:%M") if window else None,
                "closed": window is None,
            }
        )
    return {
        "name": "Dentora Dental Clinic",
        "address": "2nd Floor, City Centre, MG Road, Mangaluru 575003",
        "phone": "+91 824 555 0101",
        "timezone": "Asia/Kolkata",
        "hours": hours,
        "services": list(STORE["services"].values()),
        "policies": {
            "cancellation": "Free cancellation up to 12 hours before the appointment.",
            "late_arrival": "Please arrive 10 minutes early. Slots are released after 15 minutes.",
            "insurance": "We accept major dental insurance; bring your policy card.",
        },
    }


@app.get("/services")
async def services() -> dict[str, Any]:
    return {"services": list(STORE["services"].values())}


@app.get("/availability")
async def availability(service_id: str, date_from: str | None = None, date_to: str | None = None):
    today = datetime.now(IST).date()
    start = date.fromisoformat(date_from) if date_from else today
    end = date.fromisoformat(date_to) if date_to else start + timedelta(days=7)
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "date_to before date_from")
    if (end - start).days > 14:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "range too wide")
    return {"service_id": service_id, "slots": _slots(service_id, start, end)}


@app.post("/identity/verify")
async def verify_identity(body: VerifyRequest) -> dict[str, Any]:
    patient = _find_patient_by_phone(body.phone)
    if patient is None:
        return {"verified": False, "message": "No record matches that phone number."}
    dob_matches = patient["dob"] == body.dob
    name_matches = patient["name"].strip().lower() == body.name.strip().lower()
    if not (dob_matches and name_matches):
        return {"verified": False, "message": "Details do not match our records."}
    return {
        "verified": True,
        "customer_id": patient["id"],
        "customer_name": patient["name"],
        "token": _mint_identity(patient["id"]),
    }


@app.post("/appointments", status_code=201)
async def book(
    body: BookingRequest,
    x_verification_token: str | None = Header(default=None),
    x_confirmation_ref: str | None = Header(default=None),
    x_call_id: str | None = Header(default=None),
):
    patient = _require_identity(x_verification_token)
    target = {"service_id": body.service_id, "slot_id": body.slot_id}
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "book",
        patient["id"],
        target,
    )
    if body.service_id not in STORE["services"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown service")
    try:
        starts_at = datetime.fromisoformat(body.slot_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad slot id") from exc
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=IST)

    with _lock:
        replay = _check_grant(grant_id, "book", target, body.idempotency_key)
        if replay is not None:
            return {**replay, "replayed": True}

        existing = STORE["idempotency"].get(body.idempotency_key)
        if existing is not None:
            if existing["hash"] != _idem_hash("book", target):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "idempotency_key reused with a different request",
                )
            appt = STORE["appointments"].get(existing["appointment_id"])
            if appt is not None and appt["patient_id"] == patient["id"]:
                response = _public_appointment(appt)
                _remember_grant(
                    grant_id, "book", target, body.idempotency_key, response
                )
                return {**response, "replayed": True}

        if _fault.get() == "slot_taken":
            # Simulate another caller winning the race between quote and commit.
            other = next(p for p in STORE["patients"].values() if p["id"] != patient["id"])
            raced = {
                "id": secrets.token_hex(8),
                "patient_id": other["id"],
                "service_id": body.service_id,
                "starts_at": starts_at,
                "status": "booked",
            }
            STORE["appointments"][raced["id"]] = raced
            raise HTTPException(status.HTTP_409_CONFLICT, "That slot was just taken. Offer another slot.")

        for appt in STORE["appointments"].values():
            if (
                appt["status"] == "booked"
                and appt["service_id"] == body.service_id
                and appt["starts_at"] == starts_at
            ):
                raise HTTPException(status.HTTP_409_CONFLICT, "That slot was just taken. Offer another slot.")

        appt = {
            "id": secrets.token_hex(8),
            "patient_id": patient["id"],
            "service_id": body.service_id,
            "starts_at": starts_at,
            "status": "booked",
            "idempotency_key": body.idempotency_key,
        }
        STORE["appointments"][appt["id"]] = appt
        STORE["idempotency"][body.idempotency_key] = {
            "appointment_id": appt["id"],
            "hash": _idem_hash("book", target),
        }
        response = _public_appointment(appt)
        _remember_grant(grant_id, "book", target, body.idempotency_key, response)
        return response


@app.post("/appointments/{appointment_id}/reschedule")
async def reschedule(
    appointment_id: str,
    body: RescheduleRequest,
    x_verification_token: str | None = Header(default=None),
    x_confirmation_ref: str | None = Header(default=None),
    x_call_id: str | None = Header(default=None),
):
    patient = _require_identity(x_verification_token)
    target = {"appointment_id": appointment_id, "new_slot_id": body.new_slot_id}
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "reschedule",
        patient["id"],
        target,
    )
    appt = STORE["appointments"].get(appointment_id)
    if appt is None or appt["patient_id"] != patient["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "appointment not found")
    try:
        new_start = datetime.fromisoformat(body.new_slot_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad slot id") from exc
    if new_start.tzinfo is None:
        new_start = new_start.replace(tzinfo=IST)

    with _lock:
        replay = _check_grant(grant_id, "reschedule", target, body.idempotency_key)
        if replay is not None:
            return {**replay, "replayed": True}

        existing = STORE["idempotency"].get(body.idempotency_key)
        if existing is not None:
            if existing["hash"] != _idem_hash("reschedule", target):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "idempotency_key reused with a different request",
                )
            if existing["appointment_id"] == appointment_id:
                response = _public_appointment(appt)
                _remember_grant(
                    grant_id, "reschedule", target, body.idempotency_key, response
                )
                return {**response, "replayed": True}

        if _slot_exists(appt["service_id"], new_start) and appt["starts_at"] != new_start:
            raise HTTPException(status.HTTP_409_CONFLICT, "That slot was just taken. Offer another slot.")
        appt["starts_at"] = new_start
        appt["status"] = "booked"
        STORE["idempotency"][body.idempotency_key] = {
            "appointment_id": appointment_id,
            "hash": _idem_hash("reschedule", target),
        }
        response = _public_appointment(appt)
        _remember_grant(grant_id, "reschedule", target, body.idempotency_key, response)
        return response


@app.post("/appointments/{appointment_id}/cancel")
async def cancel(
    appointment_id: str,
    body: CancelRequest,
    x_verification_token: str | None = Header(default=None),
    x_confirmation_ref: str | None = Header(default=None),
    x_call_id: str | None = Header(default=None),
):
    patient = _require_identity(x_verification_token)
    target = {"appointment_id": appointment_id}
    grant_id = _require_confirmation(
        x_confirmation_ref,
        x_call_id,
        "cancel",
        patient["id"],
        target,
    )
    appt = STORE["appointments"].get(appointment_id)
    if appt is None or appt["patient_id"] != patient["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "appointment not found")
    with _lock:
        replay = _check_grant(grant_id, "cancel", target, body.idempotency_key)
        if replay is not None:
            return {**replay, "replayed": True}

        existing = STORE["idempotency"].get(body.idempotency_key)
        if existing is not None:
            if existing["hash"] != _idem_hash("cancel", target):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "idempotency_key reused with a different request",
                )
            if existing["appointment_id"] == appointment_id:
                response = _public_appointment(appt)
                _remember_grant(
                    grant_id, "cancel", target, body.idempotency_key, response
                )
                return {**response, "replayed": True}

        appt["status"] = "cancelled"
        STORE["idempotency"][body.idempotency_key] = {
            "appointment_id": appointment_id,
            "hash": _idem_hash("cancel", target),
        }
        response = _public_appointment(appt)
        _remember_grant(grant_id, "cancel", target, body.idempotency_key, response)
        return response


@app.get("/appointments")
async def list_appointments(
    x_verification_token: str | None = Header(default=None),
):
    patient = _require_identity(x_verification_token)
    appts = [
        _public_appointment(a)
        for a in STORE["appointments"].values()
        if a["patient_id"] == patient["id"] and a["status"] == "booked"
    ]
    return {"appointments": appts}


@app.get("/appointments/{appointment_id}")
async def get_appointment(
    appointment_id: str,
    x_verification_token: str | None = Header(default=None),
):
    patient = _require_identity(x_verification_token)
    appt = STORE["appointments"].get(appointment_id)
    if appt is None or appt["patient_id"] != patient["id"]:
        # Do not reveal whether someone else's appointment exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "appointment not found")
    return _public_appointment(appt)


@app.post("/handoffs", status_code=201)
async def create_handoff(body: HandoffRequest) -> dict[str, Any]:
    ticket = {
        "ticket_id": secrets.token_hex(8),
        "call_id": body.call_id,
        "reason": body.reason,
        "summary": body.summary,
        "status": "open",
        "created_at": datetime.now(IST).isoformat(),
    }
    STORE["tickets"][ticket["ticket_id"]] = ticket
    return ticket


@app.post("/admin/reset")
async def reset() -> dict[str, str]:
    global STORE
    STORE = _seed()
    return {"status": "reset"}


@app.get("/admin/state")
async def state() -> dict[str, Any]:
    """Dev-only inspection endpoint for tests and the demo dashboard."""
    return {
        "appointments": [_public_appointment(a) for a in STORE["appointments"].values()],
        "tickets": list(STORE["tickets"].values()),
    }
