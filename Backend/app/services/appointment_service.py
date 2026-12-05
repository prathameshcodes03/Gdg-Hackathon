"""Appointment management.

Understand → Act → Verify → Recover → Improve. Every critical write happens
inside a DB transaction, re-validates inside the transaction, is written, then
read back and verified before any success is returned. No LLM. No fake success.
No physical deletion. Booking is idempotent. Concurrent booking/rescheduling is
serialized (in-process lock) + transaction re-check + unique constraints +
**PostgreSQL exclusion constraint** (no overlapping CONFIRMED appointments for
the same dentist). DB-level protection holds across processes.
"""
import hashlib
import json
import secrets
import threading
from datetime import date

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.cache import invalidate_availability
from app.core.exceptions import (
    ConflictError,
    DatabaseError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    UnavailableError,
    ValidationError,
)
from app.models.appointment import (
    STATUS_CANCELLED,
    STATUS_CONFIRMED,
    Appointment,
)
from app.models.audit_log import AuditLog
from app.models.confirmation_grant import ConfirmationGrant
from app.models.dentist import Dentist
from app.models.idempotency import IdempotencyRecord
from app.models.service import Service
from app.models.user import User
from app.services.availability_service import (
    alternative_slots,
    find_free_dentist,
    is_slot_available,
)
from app.services.clinic_service import get_active_clinic
from app.services.dentist_service import is_specialization_match
from app.services.patient_service import require_appointment_access
from app.services.service_service import get_active_service
from app.utils.datetime_utils import (
    as_utc,
    clinic_today,
    fmt_date,
    fmt_time,
    get_tz,
    local_to_utc,
    now_utc,
    parse_hhmm,
    parse_iso_date,
)

ENDPOINT_BOOK = "/api/appointments"
ENDPOINT_RESCHEDULE = "/api/appointments/reschedule"
ENDPOINT_CANCEL = "/api/appointments/cancel"
booking_lock = threading.RLock()


# ---------- helpers ----------

def _minutes_of_hhmm(value: str) -> int:
    t = parse_hhmm(value)
    return t.hour * 60 + t.minute


def _booking_reference() -> str:
    return "DCL-" + secrets.token_hex(4).upper() + "-" + secrets.token_hex(2).upper()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_request(
    *, patient_id: int, service_id: int, dentist_id: int | None,
    appointment_date: str, start_time: str,
) -> str:
    return json.dumps(
        {
            "patient_id": patient_id,
            "service_id": service_id,
            "dentist_id": dentist_id,
            "appointment_date": appointment_date,
            "start_time": start_time,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _fingerprint(
    *, endpoint: str, patient_id: int, target: dict, idempotency_key: str | None = None
) -> str:
    """Stable request fingerprint for grant/idempotency comparisons.

    The grant id is deliberately *not* part of this hash. Including the client
    idempotency key means the same grant cannot be replayed with a changed key,
    while a new grant can still replay a legitimate same-key retry.
    """
    body = {"endpoint": endpoint, "patient_id": patient_id, "target": target}
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    return _sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str))


def _claim_grant(
    db: Session,
    *,
    confirmation_id: str,
    endpoint: str,
    patient_id: int,
    request_hash: str,
) -> tuple[bool, ConfirmationGrant]:
    """Atomically claim a signed confirmation grant.

    ``INSERT ... ON CONFLICT DO NOTHING`` is the cross-process mutex: a
    concurrent caller with the same grant blocks until the owner commits or
    rolls back, then either sees the committed row (replay) or wins the insert.
    The row lives in the same transaction as the mutation, so a failure rolls
    the grant back with it and a successful commit makes the grant durable.
    """
    statement = (
        pg_insert(ConfirmationGrant)
        .values(
            confirmation_id=confirmation_id,
            endpoint=endpoint,
            patient_id=patient_id,
            request_hash=request_hash,
        )
        .on_conflict_do_nothing(index_elements=["confirmation_id"])
        .returning(ConfirmationGrant.id)
    )
    new_id = db.execute(statement).scalar_one_or_none()
    if new_id is not None:
        grant = db.get(ConfirmationGrant, new_id)
        if grant is None:  # pragma: no cover - defensive
            raise DatabaseError("Confirmation grant was not persisted.")
        return True, grant

    grant = db.scalars(
        select(ConfirmationGrant).where(
            ConfirmationGrant.confirmation_id == confirmation_id
        )
    ).one_or_none()
    if grant is None:  # pragma: no cover - defensive
        raise DatabaseError("Confirmation grant could not be resolved.")
    return False, grant


def _grant_replay(grant: ConfirmationGrant, request_hash: str) -> dict:
    if grant.request_hash != request_hash:
        raise ConflictError(
            "This caller confirmation was already used for a different request; "
            "ask the caller to confirm again."
        )
    if grant.response_body is None:
        # The owner is still committing, or a previous attempt failed between
        # claiming and storing the result. Never mutate twice: report a conflict
        # so the caller retries the exact request.
        raise ConflictError("This caller confirmation is already being processed.")
    return {
        "verified": True,
        "replayed": True,
        "appointment": json.loads(grant.response_body),
    }


def _attach_grant(
    grant: ConfirmationGrant, *, appointment_id: int | None, payload: dict
) -> None:
    grant.appointment_id = appointment_id
    grant.response_body = json.dumps(payload)


def _replay_record(record: IdempotencyRecord, request_hash: str) -> dict:
    if record.request_hash != request_hash:
        raise ConflictError("idempotency_key reused with a different request payload.")
    return json.loads(record.response_body or "{}")


def _audit(
    db: Session, *, appointment_id: int | None, patient_id: int | None,
    action: str, actor: str = "system", details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            appointment_id=appointment_id,
            patient_id=patient_id,
            action=action,
            actor=actor,
            details=json.dumps(details or {}, default=str),
        )
    )


def _serialize(db: Session, appt: Appointment) -> dict:
    dentist = db.get(Dentist, appt.dentist_id)
    service = db.get(Service, appt.service_id)
    return {
        "appointment_id": appt.id,
        "booking_reference": appt.booking_reference,
        "patient_id": appt.patient_id,
        "dentist": {
            "id": dentist.id if dentist else appt.dentist_id,
            "full_name": dentist.full_name if dentist else None,
            "specialization": dentist.specialization if dentist else None,
        },
        "service": {
            "id": service.id if service else appt.service_id,
            "name": service.name if service else None,
            "duration_minutes": service.duration_minutes if service else None,
        },
        "appointment_date": fmt_date(appt.appointment_date),
        "start_time": fmt_time(appt.start_time),
        "end_time": fmt_time(appt.end_time),
        "status": appt.status,
        "cancellation_timestamp": as_utc(appt.cancellation_timestamp).isoformat()
        if appt.cancellation_timestamp
        else None,
        "created_at": as_utc(appt.created_at).isoformat() if appt.created_at else None,
        "updated_at": as_utc(appt.updated_at).isoformat() if appt.updated_at else None,
    }


def _verify_persisted(
    db: Session, appointment_id: int, *, expected_status: str,
    expected_dentist_id: int | None = None, expected_patient_id: int | None = None,
    expected_service_id: int | None = None, expected_start_utc=None,
    expected_end_utc=None,
) -> Appointment:
    """Read appointment back from DB and verify persisted state."""
    db.flush()
    reloaded = db.get(Appointment, appointment_id)
    if reloaded is None:
        raise DatabaseError("Appointment was not persisted.")
    db.refresh(reloaded)
    if reloaded.status != expected_status:
        raise DatabaseError("Appointment status verification failed.")
    if expected_dentist_id is not None and reloaded.dentist_id != expected_dentist_id:
        raise DatabaseError("Appointment dentist verification failed.")
    if expected_patient_id is not None and reloaded.patient_id != expected_patient_id:
        raise DatabaseError("Appointment patient verification failed.")
    if expected_service_id is not None and reloaded.service_id != expected_service_id:
        raise DatabaseError("Appointment service verification failed.")
    if expected_start_utc is not None and as_utc(reloaded.start_dt_utc) != as_utc(expected_start_utc):
        raise DatabaseError("Appointment start verification failed.")
    if expected_end_utc is not None and as_utc(reloaded.end_dt_utc) != as_utc(expected_end_utc):
        raise DatabaseError("Appointment end verification failed.")
    return reloaded


def get_appointment_or_404(db: Session, appointment_id: int) -> Appointment:
    appt = db.get(Appointment, appointment_id)
    if appt is None:
        raise NotFoundError(f"Appointment {appointment_id} not found.")
    return appt


def appointment_out(db: Session, appointment_id: int) -> dict:
    return _serialize(db, get_appointment_or_404(db, appointment_id))


def _can_transition(status: str, target: str) -> bool:
    allowed = {
        STATUS_CONFIRMED: {STATUS_CANCELLED, "COMPLETED", "NO_SHOW", STATUS_CONFIRMED},
    }
    return target in allowed.get(status, set())


def _linked_patient_id(current_user: User | None) -> int | None:
    if current_user is None or current_user.role != "PATIENT":
        return None
    linked = current_user.patient
    return linked.id if linked is not None else None


def _resolve_actor(current_user: User | None, actor: str | None) -> str:
    if actor is not None:
        return actor
    if current_user is not None:
        return f"{current_user.role.lower()}:{current_user.id}"
    return "patient"


def _authorize_booking(
    db: Session, patient_id: int, current_user: User | None, patient_token: str | None
) -> None:
    """JWT takes precedence; legacy X-Patient-Token is the fallback."""
    if current_user is not None:
        if current_user.role == "DOCTOR":
            raise ForbiddenError("Doctors cannot book appointments.")
        if current_user.role == "PATIENT":
            linked_id = _linked_patient_id(current_user)
            if linked_id is None:
                raise DatabaseError("Patient profile not linked to account.")
            if patient_id != linked_id:
                raise ForbiddenError("Cannot book an appointment on behalf of another patient.")
        # ADMIN: books on behalf of the supplied patient_id.
        return
    require_appointment_access(db, patient_id, patient_token)


def _authorize_appointment_access(
    db: Session,
    appt: Appointment,
    current_user: User | None,
    patient_token: str | None,
    allow_doctor_assigned: bool = False,
) -> None:
    """Ownership check for retrieve / reschedule / cancel. Legacy token fallback."""
    if current_user is not None:
        if current_user.role == "ADMIN":
            return
        if current_user.role == "PATIENT":
            linked_id = _linked_patient_id(current_user)
            if linked_id is None or appt.patient_id != linked_id:
                raise ForbiddenError("Cannot access another patient's appointment.")
            return
        if current_user.role == "DOCTOR":
            if allow_doctor_assigned and current_user.dentist_id is not None and appt.dentist_id == current_user.dentist_id:
                return
            raise ForbiddenError("Doctors are not authorized for this appointment action.")
        raise ForbiddenError("You are not authorized for this action.")
    # Legacy token path.
    require_appointment_access(db, appt.patient_id, patient_token)


def book_appointment(
    db: Session, *, patient_id: int, service_id: int, dentist_id: int | None,
    appointment_date: str, start_time: str, idempotency_key: str,
    patient_token: str | None, current_user: User | None = None,
    actor: str | None = None, confirmation_id: str | None = None,
) -> dict:
    resolved_actor = _resolve_actor(current_user, actor)
    day: date = parse_iso_date(appointment_date)
    start_min = _minutes_of_hhmm(start_time)
    canonical = _canonical_request(
        patient_id=patient_id, service_id=service_id, dentist_id=dentist_id,
        appointment_date=fmt_date(day), start_time=parse_hhmm(start_time).strftime("%H:%M"),
    )
    request_hash = _sha256(canonical)
    grant_hash = _fingerprint(
        endpoint=ENDPOINT_BOOK,
        patient_id=patient_id,
        target={
            "service_id": service_id,
            "appointment_date": fmt_date(day),
            "start_time": parse_hhmm(start_time).strftime("%H:%M"),
        },
        idempotency_key=idempotency_key,
    )

    with booking_lock:
        db.rollback()  # end any implicit read txn before explicit begin
        try:
            with db.begin():
                # authorization inside txn (JWT takes precedence; legacy token fallback)
                _authorize_booking(db, patient_id, current_user, patient_token)

                # A signed confirmation grant may authorize at most one committed
                # mutation. Check it before any availability check so an exact
                # retry replays even after the slot was cancelled/freed.
                grant = None
                if confirmation_id:
                    created, grant = _claim_grant(
                        db,
                        confirmation_id=confirmation_id,
                        endpoint=ENDPOINT_BOOK,
                        patient_id=patient_id,
                        request_hash=grant_hash,
                    )
                    if not created:
                        return _grant_replay(grant, grant_hash)

                service = get_active_service(db, service_id)
                clinic = get_active_clinic(db)
                tz = get_tz(clinic.timezone)

                # reject past dates
                if day < clinic_today(tz):
                    raise ValidationError("appointment_date must not be in the past.")

                # client-key idempotency inside txn (legacy/public retry semantics)
                existing_idem = db.scalars(
                    select(IdempotencyRecord).where(
                        IdempotencyRecord.request_key == idempotency_key
                    )
                ).first()
                if existing_idem is not None:
                    stored = _replay_record(existing_idem, request_hash)
                    if grant is not None:
                        # Bind this fresh grant to the same committed result so it
                        # cannot later authorize a different mutation.
                        _attach_grant(
                            grant,
                            appointment_id=existing_idem.appointment_id,
                            payload=stored,
                        )
                    db.flush()
                    return {"verified": True, "replayed": True, "appointment": stored}

                duration = service.duration_minutes
                if duration <= 0:
                    raise ValidationError("Service duration must be positive.")
                end_min = start_min + duration
                # Guard against crossing midnight before converting end_min to time.
                if end_min >= 24 * 60:
                    raise UnavailableError("Appointment would cross clinic day boundary.")
                start_utc = local_to_utc(day, parse_hhmm(start_time).replace(second=0, microsecond=0), tz)
                end_utc = local_to_utc(day, _from_minutes_local(end_min), tz)

                # choose dentist
                if dentist_id is not None:
                    dentist = db.get(Dentist, dentist_id)
                    if dentist is None or not dentist.active:
                        raise NotFoundError(f"Dentist {dentist_id} not found or inactive.")
                    if not is_specialization_match(dentist, service.required_specialization):
                        raise ValidationError(
                            f"Dentist {dentist_id} is not qualified for service {service_id}."
                        )
                    if not is_slot_available(
                        db, clinic=clinic, service=service, dentist=dentist,
                        day=day, start_min=start_min,
                    ):
                        raise UnavailableError(
                            "Requested slot is not available.",
                            details={"alternatives": alternative_slots(
                                db, service_id=service_id, day=day, dentist_id=dentist_id
                            )},
                        )
                    chosen = dentist
                else:
                    chosen = find_free_dentist(
                        db, clinic=clinic, service=service, day=day, start_min=start_min
                    )
                    if chosen is None:
                        raise UnavailableError(
                            "No eligible dentist available at the requested time.",
                            details={"alternatives": alternative_slots(
                                db, service_id=service_id, day=day, dentist_id=None
                            )},
                        )

                # re-check chosen dentist right before insert (inside txn)
                if not is_slot_available(
                    db, clinic=clinic, service=service, dentist=chosen,
                    day=day, start_min=start_min,
                ):
                    raise UnavailableError("Requested slot is not available.")

                appt = Appointment(
                    patient_id=patient_id,
                    dentist_id=chosen.id,
                    service_id=service.id,
                    appointment_date=day,
                    start_time=parse_hhmm(start_time).replace(second=0, microsecond=0),
                    end_time=_from_minutes_local(end_min),
                    start_dt_utc=start_utc,
                    end_dt_utc=end_utc,
                    status=STATUS_CONFIRMED,
                    booking_reference=_booking_reference(),
                )
                db.add(appt)
                db.flush()  # obtain id + surface IntegrityError

                # VERIFY read-back inside txn
                _verify_persisted(
                    db, appt.id, expected_status=STATUS_CONFIRMED,
                    expected_dentist_id=chosen.id, expected_patient_id=patient_id,
                    expected_service_id=service.id,
                    expected_start_utc=start_utc, expected_end_utc=end_utc,
                )

                _audit(
                    db, appointment_id=appt.id, patient_id=patient_id,
                    action="APPOINTMENT_CREATED", actor=resolved_actor,
                    details={
                        "dentist_id": chosen.id, "service_id": service.id,
                        "appointment_date": fmt_date(day),
                        "start_time": appt.start_time.strftime("%H:%M"),
                        "booking_reference": appt.booking_reference,
                    },
                )

                appointment_payload = _serialize(db, appt)
                db.add(
                    IdempotencyRecord(
                        request_key=idempotency_key,
                        endpoint=ENDPOINT_BOOK,
                        request_hash=request_hash,
                        appointment_id=appt.id,
                        response_body=json.dumps(appointment_payload),
                    )
                )
                if grant is not None:
                    _attach_grant(
                        grant, appointment_id=appt.id, payload=appointment_payload
                    )
                db.flush()
                appointment_id = appt.id
        except IntegrityError as exc:
            db.rollback()
            # possible concurrent idempotency/grant insert; replay if identical
            replay = _try_replay_after_conflict(
                db,
                idempotency_key,
                request_hash,
                confirmation_id=confirmation_id,
                grant_request_hash=grant_hash,
                endpoint=ENDPOINT_BOOK,
                patient_id=patient_id,
            )
            if replay is not None:
                return replay
            raise ConflictError("Appointment conflicts with an existing record.") from exc
        except SQLAlchemyError as exc:
            db.rollback()
            raise DatabaseError("Failed to create appointment.") from exc

    # VERIFY again after commit, read back from DB
    db.expire_all()
    persisted = _verify_persisted(
        db, appointment_id, expected_status=STATUS_CONFIRMED,
        expected_dentist_id=chosen.id, expected_patient_id=patient_id,
        expected_service_id=service.id, expected_start_utc=start_utc, expected_end_utc=end_utc,
    )
    # A committed booking changes the public availability view immediately.
    invalidate_availability()
    return {"verified": True, "replayed": False, "appointment": _serialize(db, persisted)}


def _try_replay_after_conflict(
    db: Session,
    idempotency_key: str,
    request_hash: str,
    *,
    confirmation_id: str | None = None,
    grant_request_hash: str | None = None,
    endpoint: str | None = None,
    patient_id: int | None = None,
) -> dict | None:
    """Recover a unique-constraint race by replaying the committed winner.

    Runs in a fresh transaction because the failed statement rolled the caller's
    transaction back. A grant that exists with a matching fingerprint is
    authoritative; otherwise the client-key record is. When only the client-key
    record exists, bind the fresh grant to it so it is consumed exactly once.
    """
    db.rollback()
    try:
        with db.begin():
            if confirmation_id and grant_request_hash is not None:
                grant = db.scalars(
                    select(ConfirmationGrant).where(
                        ConfirmationGrant.confirmation_id == confirmation_id
                    )
                ).one_or_none()
                if grant is not None:
                    return _grant_replay(grant, grant_request_hash)

            rec = db.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.request_key == idempotency_key
                )
            ).first()
            if rec is None:
                return None
            payload = _replay_record(rec, request_hash)

            if confirmation_id and grant_request_hash is not None:
                created, grant = _claim_grant(
                    db,
                    confirmation_id=confirmation_id,
                    endpoint=endpoint or ENDPOINT_BOOK,
                    patient_id=patient_id or 0,
                    request_hash=grant_request_hash,
                )
                if created:
                    _attach_grant(
                        grant,
                        appointment_id=rec.appointment_id,
                        payload=payload,
                    )
                elif grant.request_hash != grant_request_hash:
                    raise ConflictError(
                        "This caller confirmation was already used for a different "
                        "request; ask the caller to confirm again."
                    )
                elif grant.response_body is None:
                    _attach_grant(
                        grant,
                        appointment_id=rec.appointment_id,
                        payload=payload,
                    )
            return {"verified": True, "replayed": True, "appointment": payload}
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseError("Failed to resolve a concurrent request.") from exc


def _from_minutes_local(minutes: int):
    from datetime import time as _time

    if minutes < 0 or minutes >= 24 * 60:
        raise ValidationError("Appointment time out of day range.")
    return _time(hour=minutes // 60, minute=minutes % 60)


# ---------- retrieval ----------

def retrieve_appointment(
    db: Session, appointment_id: int, patient_token: str | None,
    current_user: User | None = None,
) -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    _authorize_appointment_access(db, appt, current_user, patient_token)
    return _serialize(db, appt)


# ---------- reschedule ----------

def reschedule_appointment(
    db: Session, *, appointment_id: int, appointment_date: str, start_time: str,
    dentist_id: int | None, patient_token: str | None,
    current_user: User | None = None, actor: str | None = None,
    idempotency_key: str | None = None,
    confirmation_id: str | None = None,
) -> dict:
    resolved_actor = _resolve_actor(current_user, actor)
    day: date = parse_iso_date(appointment_date)
    start_min = _minutes_of_hhmm(start_time)
    request_key = idempotency_key
    if request_key is None and confirmation_id:
        # An armed confirmation is itself a single-use request identity.
        request_key = f"confirmation:{confirmation_id}"
    target = {
        "appointment_id": appointment_id,
        "appointment_date": fmt_date(day),
        "start_time": parse_hhmm(start_time).strftime("%H:%M"),
    }
    request_hash = _fingerprint(
        endpoint=ENDPOINT_RESCHEDULE, patient_id=0, target=target
    )
    grant_hash = _fingerprint(
        endpoint=ENDPOINT_RESCHEDULE,
        patient_id=0,
        target=target,
        idempotency_key=request_key,
    )
    patient_id = None

    with booking_lock:
        db.rollback()
        try:
            with db.begin():
                appt = get_appointment_or_404(db, appointment_id)
                _authorize_appointment_access(db, appt, current_user, patient_token, allow_doctor_assigned=False)
                patient_id = appt.patient_id
                request_hash = _fingerprint(
                    endpoint=ENDPOINT_RESCHEDULE,
                    patient_id=patient_id,
                    target=target,
                )
                grant_hash = _fingerprint(
                    endpoint=ENDPOINT_RESCHEDULE,
                    patient_id=patient_id,
                    target=target,
                    idempotency_key=request_key,
                )

                # A signed confirmation grant may authorize one committed
                # mutation. Check it before status/availability so an exact
                # retry replays and a stale grant cannot undo a newer change.
                grant = None
                if confirmation_id:
                    created, grant = _claim_grant(
                        db,
                        confirmation_id=confirmation_id,
                        endpoint=ENDPOINT_RESCHEDULE,
                        patient_id=patient_id,
                        request_hash=grant_hash,
                    )
                    if not created:
                        return _grant_replay(grant, grant_hash)

                if request_key:
                    existing_idem = db.scalars(
                        select(IdempotencyRecord).where(
                            IdempotencyRecord.request_key == request_key
                        )
                    ).first()
                    if existing_idem is not None:
                        stored = _replay_record(existing_idem, request_hash)
                        if grant is not None:
                            _attach_grant(
                                grant,
                                appointment_id=existing_idem.appointment_id,
                                payload=stored,
                            )
                        db.flush()
                        return {
                            "verified": True,
                            "replayed": True,
                            "appointment": stored,
                        }

                if appt.status != STATUS_CONFIRMED:
                    raise InvalidStateError(
                        f"Cannot reschedule appointment in status {appt.status}."
                    )
                if not _can_transition(appt.status, STATUS_CONFIRMED):
                    raise InvalidStateError("Invalid status transition.")

                service = get_active_service(db, appt.service_id)
                clinic = get_active_clinic(db)
                tz = get_tz(clinic.timezone)

                if day < clinic_today(tz):
                    raise ValidationError("appointment_date must not be in the past.")

                target_dentist_id = dentist_id if dentist_id is not None else appt.dentist_id
                dentist = db.get(Dentist, target_dentist_id)
                if dentist is None or not dentist.active:
                    raise NotFoundError(f"Dentist {target_dentist_id} not found or inactive.")
                if not is_specialization_match(dentist, service.required_specialization):
                    raise ValidationError(
                        f"Dentist {target_dentist_id} is not qualified for service {appt.service_id}."
                    )

                duration = service.duration_minutes
                end_min = start_min + duration
                if end_min >= 24 * 60:
                    raise UnavailableError("Appointment would cross clinic day boundary.")
                start_utc = local_to_utc(day, parse_hhmm(start_time).replace(second=0, microsecond=0), tz)
                end_utc = local_to_utc(day, _from_minutes_local(end_min), tz)

                # availability excluding self
                if not is_slot_available(
                    db, clinic=clinic, service=service, dentist=dentist,
                    day=day, start_min=start_min, exclude_appointment_id=appt.id,
                ):
                    raise UnavailableError(
                        "Requested new slot is not available.",
                        details={"alternatives": alternative_slots(
                            db, service_id=appt.service_id, day=day, dentist_id=target_dentist_id
                        )},
                    )

                old = {
                    "appointment_date": fmt_date(appt.appointment_date),
                    "start_time": appt.start_time.strftime("%H:%M"),
                    "end_time": appt.end_time.strftime("%H:%M"),
                    "dentist_id": appt.dentist_id,
                }

                appt.appointment_date = day
                appt.start_time = parse_hhmm(start_time).replace(second=0, microsecond=0)
                appt.end_time = _from_minutes_local(end_min)
                appt.start_dt_utc = start_utc
                appt.end_dt_utc = end_utc
                appt.dentist_id = dentist.id
                appt.updated_at = now_utc()
                db.flush()

                _verify_persisted(
                    db, appt.id, expected_status=STATUS_CONFIRMED,
                    expected_dentist_id=dentist.id, expected_patient_id=appt.patient_id,
                    expected_service_id=appt.service_id,
                    expected_start_utc=start_utc, expected_end_utc=end_utc,
                )

                _audit(
                    db, appointment_id=appt.id, patient_id=appt.patient_id,
                    action="APPOINTMENT_RESCHEDULED", actor=resolved_actor,
                    details={
                        "old": old,
                        "new": {
                            "appointment_date": fmt_date(day),
                            "start_time": appt.start_time.strftime("%H:%M"),
                            "end_time": appt.end_time.strftime("%H:%M"),
                            "dentist_id": appt.dentist_id,
                        },
                    },
                )

                appointment_payload = _serialize(db, appt)
                if request_key:
                    db.add(
                        IdempotencyRecord(
                            request_key=request_key,
                            endpoint=ENDPOINT_RESCHEDULE,
                            request_hash=request_hash,
                            appointment_id=appt.id,
                            response_body=json.dumps(appointment_payload),
                        )
                    )
                if grant is not None:
                    _attach_grant(
                        grant, appointment_id=appt.id, payload=appointment_payload
                    )
                db.flush()
                appointment_id = appt.id
        except IntegrityError as exc:
            db.rollback()
            replay = _try_replay_after_conflict(
                db,
                request_key or "",
                request_hash,
                confirmation_id=confirmation_id,
                grant_request_hash=grant_hash,
                endpoint=ENDPOINT_RESCHEDULE,
                patient_id=patient_id,
            )
            if replay is not None:
                return replay
            raise ConflictError("Rescheduled slot conflicts with an existing appointment.") from exc
        except SQLAlchemyError as exc:
            db.rollback()
            raise DatabaseError("Failed to reschedule appointment.") from exc

    db.expire_all()
    persisted = _verify_persisted(db, appointment_id, expected_status=STATUS_CONFIRMED)
    # A committed reschedule frees the old slot and occupies the new one.
    invalidate_availability()
    return {"verified": True, "appointment": _serialize(db, persisted)}


# ---------- cancel ----------

def cancel_appointment(
    db: Session, *, appointment_id: int, patient_token: str | None,
    current_user: User | None = None, actor: str | None = None,
    idempotency_key: str | None = None,
    confirmation_id: str | None = None,
) -> dict:
    resolved_actor = _resolve_actor(current_user, actor)
    request_key = idempotency_key
    if request_key is None and confirmation_id:
        request_key = f"confirmation:{confirmation_id}"
    target = {"appointment_id": appointment_id}
    request_hash = _fingerprint(endpoint=ENDPOINT_CANCEL, patient_id=0, target=target)
    grant_hash = _fingerprint(
        endpoint=ENDPOINT_CANCEL,
        patient_id=0,
        target=target,
        idempotency_key=request_key,
    )
    patient_id = None
    with booking_lock:
        db.rollback()
        try:
            with db.begin():
                appt = get_appointment_or_404(db, appointment_id)
                _authorize_appointment_access(db, appt, current_user, patient_token, allow_doctor_assigned=False)
                patient_id = appt.patient_id
                request_hash = _fingerprint(
                    endpoint=ENDPOINT_CANCEL, patient_id=patient_id, target=target
                )
                grant_hash = _fingerprint(
                    endpoint=ENDPOINT_CANCEL,
                    patient_id=patient_id,
                    target=target,
                    idempotency_key=request_key,
                )

                grant = None
                if confirmation_id:
                    created, grant = _claim_grant(
                        db,
                        confirmation_id=confirmation_id,
                        endpoint=ENDPOINT_CANCEL,
                        patient_id=patient_id,
                        request_hash=grant_hash,
                    )
                    if not created:
                        return _grant_replay(grant, grant_hash)

                if request_key:
                    existing_idem = db.scalars(
                        select(IdempotencyRecord).where(
                            IdempotencyRecord.request_key == request_key
                        )
                    ).first()
                    if existing_idem is not None:
                        stored = _replay_record(existing_idem, request_hash)
                        if grant is not None:
                            _attach_grant(
                                grant,
                                appointment_id=existing_idem.appointment_id,
                                payload=stored,
                            )
                        db.flush()
                        return {
                            "verified": True,
                            "replayed": True,
                            "appointment": stored,
                        }

                if appt.status == STATUS_CANCELLED:
                    if confirmation_id is None:
                        raise InvalidStateError(
                            f"Cannot cancel appointment in status {appt.status}."
                        )
                    # A fresh confirmation for an already-finished cancellation
                    # is a safe no-op. Consume it and return the same final state.
                    appointment_payload = _serialize(db, appt)
                    if request_key:
                        db.add(
                            IdempotencyRecord(
                                request_key=request_key,
                                endpoint=ENDPOINT_CANCEL,
                                request_hash=request_hash,
                                appointment_id=appt.id,
                                response_body=json.dumps(appointment_payload),
                            )
                        )
                    if grant is not None:
                        _attach_grant(
                            grant, appointment_id=appt.id, payload=appointment_payload
                        )
                    db.flush()
                    appointment_id = appt.id
                else:
                    if appt.status != STATUS_CONFIRMED:
                        raise InvalidStateError(
                            f"Cannot cancel appointment in status {appt.status}."
                        )
                    if not _can_transition(appt.status, STATUS_CANCELLED):
                        raise InvalidStateError("Invalid status transition.")

                    appt.status = STATUS_CANCELLED
                    appt.cancellation_timestamp = now_utc()
                    appt.updated_at = now_utc()
                    db.flush()

                    _verify_persisted(db, appt.id, expected_status=STATUS_CANCELLED)

                    _audit(
                        db, appointment_id=appt.id, patient_id=appt.patient_id,
                        action="APPOINTMENT_CANCELLED", actor=resolved_actor,
                        details={"cancellation_timestamp": appt.cancellation_timestamp.isoformat()},
                    )
                    appointment_payload = _serialize(db, appt)
                    if request_key:
                        db.add(
                            IdempotencyRecord(
                                request_key=request_key,
                                endpoint=ENDPOINT_CANCEL,
                                request_hash=request_hash,
                                appointment_id=appt.id,
                                response_body=json.dumps(appointment_payload),
                            )
                        )
                    if grant is not None:
                        _attach_grant(
                            grant, appointment_id=appt.id, payload=appointment_payload
                        )
                    db.flush()
                    appointment_id = appt.id
        except IntegrityError as exc:
            db.rollback()
            replay = _try_replay_after_conflict(
                db,
                request_key or "",
                request_hash,
                confirmation_id=confirmation_id,
                grant_request_hash=grant_hash,
                endpoint=ENDPOINT_CANCEL,
                patient_id=patient_id,
            )
            if replay is not None:
                return replay
            raise ConflictError("Cancellation conflicts with an existing record.") from exc
        except SQLAlchemyError as exc:
            db.rollback()
            raise DatabaseError("Failed to cancel appointment.") from exc

    db.expire_all()
    persisted = _verify_persisted(db, appointment_id, expected_status=STATUS_CANCELLED)
    # A committed cancellation frees the slot for other callers.
    invalidate_availability()
    return {"verified": True, "appointment": _serialize(db, persisted)}


def audit_history(db: Session, appointment_id: int) -> list[dict]:
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.appointment_id == appointment_id)
        .order_by(AuditLog.created_at, AuditLog.id)
    ).all()
    return [
        {
            "action": r.action,
            "actor": r.actor,
            "appointment_id": r.appointment_id,
            "patient_id": r.patient_id,
            "details": json.loads(r.details) if r.details else {},
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
