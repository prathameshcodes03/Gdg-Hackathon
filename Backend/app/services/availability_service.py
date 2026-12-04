"""Deterministic availability engine.

No LLM. Respects clinic operating hours + working days, per-dentist schedule,
breaks, existing CONFIRMED appointments, service duration, eligible
specialization, active flags, and rejects past dates. All times are computed in
clinic local time and converted to UTC for overlap checks.
"""
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, ValidationError
from app.models.appointment import BLOCKING_STATUSES, Appointment
from app.models.clinic import Clinic
from app.models.dentist import Dentist, DentistSchedule
from app.models.service import Service
from app.services.clinic_service import get_active_clinic
from app.services.dentist_service import eligible_dentists, is_specialization_match
from app.services.service_service import get_active_service
from app.utils.datetime_utils import (
    as_utc,
    clinic_today,
    fmt_date,
    fmt_time,
    get_tz,
    local_to_utc,
)


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and a_end > b_start


def _subtract_break(windows: list[tuple[int, int]], brk: tuple[int, int] | None) -> list[tuple[int, int]]:
    if not brk:
        return windows
    bs, be = brk
    out: list[tuple[int, int]] = []
    for s, e in windows:
        if not _overlaps(s, e, bs, be):
            out.append((s, e))
            continue
        if s < bs:
            out.append((s, min(e, bs)))
        if e > be:
            out.append((max(s, be), e))
    return [(s, e) for s, e in out if e > s]


def _confirmed_for_day(db: Session, dentist_id: int, start_utc, end_utc) -> list[Appointment]:
    stmt = select(Appointment).where(
        and_(
            Appointment.dentist_id == dentist_id,
            Appointment.status.in_(BLOCKING_STATUSES),
            Appointment.start_dt_utc < as_utc(end_utc),
            Appointment.end_dt_utc > as_utc(start_utc),
        )
    )
    return list(db.scalars(stmt).all())


def schedule_for_day(db: Session, dentist_id: int, weekday: int) -> DentistSchedule | None:
    return db.scalars(
        select(DentistSchedule).where(
            and_(
                DentistSchedule.dentist_id == dentist_id,
                DentistSchedule.working_day == weekday,
                DentistSchedule.active.is_(True),
            )
        )
    ).first()


def is_clinic_open(clinic: Clinic, day: date) -> bool:
    if not clinic.active:
        return False
    return day.isoweekday() in clinic.working_day_set()


def _windows_for_dentist(
    clinic: Clinic, sched: DentistSchedule, duration: int
) -> list[tuple[int, int]]:
    clinic_open = _minutes(clinic.opening_hours)
    clinic_close = _minutes(clinic.closing_hours)
    sched_start = max(_minutes(sched.start_time), clinic_open)
    sched_end = min(_minutes(sched.end_time), clinic_close)
    if sched_end <= sched_start:
        return []
    windows = [(sched_start, sched_end)]
    if sched.break_start and sched.break_end:
        brk = (_minutes(sched.break_start), _minutes(sched.break_end))
        windows = _subtract_break(windows, brk)
    return [(s, e) for s, e in windows if (e - s) >= duration]


def _slots_in_windows(
    windows: list[tuple[int, int]], duration: int
) -> list[tuple[int, int]]:
    slots: list[tuple[int, int]] = []
    for s, e in windows:
        cur = s
        while cur + duration <= e:
            slots.append((cur, cur + duration))
            cur += duration
    return slots


def generate_availability(
    db: Session,
    *,
    service_id: int,
    day: date,
    dentist_id: int | None = None,
    clinic: Clinic | None = None,
) -> dict:
    clinic = clinic or get_active_clinic(db)
    service: Service = get_active_service(db, service_id)
    tz = get_tz(clinic.timezone)

    # reject invalid + past dates
    today = clinic_today(tz)
    if day < today:
        raise ValidationError("appointment_date must not be in the past.")

    duration = service.duration_minutes
    if duration <= 0:
        raise ValidationError("Service duration must be positive.")

    eligible = eligible_dentists(db, service.required_specialization)
    eligible_ids = [d.id for d in eligible]

    # determine candidate dentists
    if dentist_id is not None:
        dentist = db.get(Dentist, dentist_id)
        if dentist is None or not dentist.active:
            raise NotFoundError(f"Dentist {dentist_id} not found or inactive.")
        if not is_specialization_match(dentist, service.required_specialization):
            raise ValidationError(
                f"Dentist {dentist_id} is not qualified for service {service_id}."
            )
        candidates = [dentist]
    else:
        candidates = eligible

    slots: list[dict] = []
    available_dentists: set[int] = set()

    if is_clinic_open(clinic, day):
        weekday = day.isoweekday()
        day_start_utc = local_to_utc(day, time(0, 0), tz)
        day_end_utc = local_to_utc(day + timedelta(days=1), time(0, 0), tz)
        from app.utils.datetime_utils import now_utc as _now_utc

        now = _now_utc()

        for d in candidates:
            sched = schedule_for_day(db, d.id, weekday)
            if sched is None:
                continue
            windows = _windows_for_dentist(clinic, sched, duration)
            occupied = _confirmed_for_day(db, d.id, day_start_utc, day_end_utc)
            occ = [
                (_minutes_of_dt(o.start_dt_utc, tz, day), _minutes_of_dt(o.end_dt_utc, tz, day))
                for o in occupied
            ]

            for s_min, e_min in _slots_in_windows(windows, duration):
                # occupied check in local minutes-of-day for this day
                if any(_overlaps(s_min, e_min, os, oe) for os, oe in occ):
                    continue
                slot_start_local = datetime.combine(day, _from_minutes(s_min))
                slot_end_local = datetime.combine(day, _from_minutes(e_min))
                start_utc = local_to_utc(day, _from_minutes(s_min), tz)
                local_to_utc(day, _from_minutes(e_min), tz)
                if start_utc <= now:
                    continue  # no past slots
                slots.append(
                    {
                        "appointment_date": fmt_date(day),
                        "start_time": fmt_time(slot_start_local.time()),
                        "end_time": fmt_time(slot_end_local.time()),
                        "dentist_id": d.id,
                        "dentist_name": d.full_name,
                        "specialization": d.specialization,
                    }
                )
                available_dentists.add(d.id)

    slots.sort(key=lambda s: (s["start_time"], s["dentist_id"]))

    return {
        "service_id": service.id,
        "service_name": service.name,
        "duration_minutes": duration,
        "appointment_date": fmt_date(day),
        "clinic_timezone": clinic.timezone,
        "dentist_id_filter": dentist_id,
        "eligible_dentists": eligible_ids,
        "available_dentists": sorted(available_dentists),
        "slots": slots,
    }


def _from_minutes(minutes: int) -> time:
    return time(hour=minutes // 60, minute=minutes % 60)


def _minutes_of_dt(dt, tz, day: date) -> int:
    """Minutes-of-day for a UTC dt in clinic tz, clamped to [0,1440] for `day`."""
    local = as_utc(dt).astimezone(tz)
    if local.date() < day:
        return 0
    if local.date() > day:
        return 24 * 60
    return local.hour * 60 + local.minute


def is_slot_available(
    db: Session,
    *,
    clinic: Clinic,
    service: Service,
    dentist: Dentist,
    day: date,
    start_min: int,
    exclude_appointment_id: int | None = None,
) -> bool:
    """Full validation for a concrete slot. Used inside the booking transaction."""
    tz = get_tz(clinic.timezone)
    duration = service.duration_minutes
    end_min = start_min + duration

    if not is_clinic_open(clinic, day):
        return False
    if day.isoweekday() not in clinic.working_day_set():
        return False
    clinic_open = _minutes(clinic.opening_hours)
    clinic_close = _minutes(clinic.closing_hours)
    if start_min < clinic_open or end_min > clinic_close:
        return False
    if not dentist.active:
        return False
    if not is_specialization_match(dentist, service.required_specialization):
        return False

    sched = schedule_for_day(db, dentist.id, day.isoweekday())
    if sched is None:
        return False
    sched_start = _minutes(sched.start_time)
    sched_end = _minutes(sched.end_time)
    if start_min < sched_start or end_min > sched_end:
        return False
    if sched.break_start and sched.break_end:
        if _overlaps(start_min, end_min, _minutes(sched.break_start), _minutes(sched.break_end)):
            return False

    start_utc = local_to_utc(day, _from_minutes(start_min), tz)
    end_utc = local_to_utc(day, _from_minutes(end_min), tz)

    # not in the past
    from app.utils.datetime_utils import now_utc as _now_utc

    if start_utc <= _now_utc():
        return False

    # overlap against confirmed appointments for this dentist (exclude self)
    stmt = select(Appointment).where(
        and_(
            Appointment.dentist_id == dentist.id,
            Appointment.status.in_(BLOCKING_STATUSES),
            Appointment.start_dt_utc < as_utc(end_utc),
            Appointment.end_dt_utc > as_utc(start_utc),
        )
    )
    if exclude_appointment_id is not None:
        stmt = stmt.where(Appointment.id != exclude_appointment_id)
    if db.scalars(stmt).first() is not None:
        return False

    return True


def find_free_dentist(
    db: Session,
    *,
    clinic: Clinic,
    service: Service,
    day: date,
    start_min: int,
    exclude_appointment_id: int | None = None,
) -> Dentist | None:
    for d in eligible_dentists(db, service.required_specialization):
        if is_slot_available(
            db,
            clinic=clinic,
            service=service,
            dentist=d,
            day=day,
            start_min=start_min,
            exclude_appointment_id=exclude_appointment_id,
        ):
            return d
    return None


def alternative_slots(
    db: Session, *, service_id: int, day: date, dentist_id: int | None, limit: int = 5
) -> list[dict]:
    try:
        result = generate_availability(db, service_id=service_id, day=day, dentist_id=dentist_id)
    except (ValidationError, NotFoundError):
        return []
    return result["slots"][:limit]
