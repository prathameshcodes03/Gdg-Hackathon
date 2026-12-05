from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user_optional, require_role
from app.core.exceptions import ValidationError
from app.core.security import ACCESS_TOKEN_HEADER, enforce_rate_limit, enforce_staff_rate_limit
from app.models.appointment import Appointment
from app.models.dentist import Dentist
from app.models.patient import Patient
from app.models.service import Service
from app.models.user import User
from app.schemas.appointment import AppointmentCreate, AppointmentReschedule
from app.services.appointment_service import (
    book_appointment,
    cancel_appointment,
    reschedule_appointment,
    retrieve_appointment,
)
from app.services.clinic_service import get_active_clinic
from app.utils.datetime_utils import clinic_today, get_tz

router = APIRouter(prefix="/api/appointments", tags=["Appointments"])
_STATUSES = {"CONFIRMED", "CANCELLED", "COMPLETED", "NO_SHOW"}


@router.get("", dependencies=[Depends(enforce_staff_rate_limit)])
def list_appointments(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("DOCTOR", "ADMIN")),
):
    """Staff view of booked slots, including AI-booked appointments.

    This is what lets the front desk see a caller's request as soon as the
    voice agent commits it. DOCTOR accounts are scoped to their own dentist
    profile; ADMIN sees the whole clinic. Personal data is never cached.
    """
    clinic = get_active_clinic(db)
    tz = get_tz(clinic.timezone)
    today = clinic_today(tz)
    start = date_from or today
    end = date_to or (start + timedelta(days=13))
    if end < start:
        raise ValidationError("date_to must not precede date_from.")
    if (end - start).days > 60:
        raise ValidationError("date range must be at most 60 days.")

    stmt = (
        select(
            Appointment,
            Patient.full_name,
            Patient.contact_number,
            Service.name,
            Dentist.full_name,
        )
        .join(Patient, Patient.id == Appointment.patient_id)
        .join(Service, Service.id == Appointment.service_id)
        .join(Dentist, Dentist.id == Appointment.dentist_id)
        .where(
            Appointment.appointment_date >= start,
            Appointment.appointment_date <= end,
        )
    )
    if status_filter:
        status = status_filter.strip().upper()
        if status not in _STATUSES:
            raise ValidationError("unknown appointment status.")
        stmt = stmt.where(Appointment.status == status)
    if current_user.role == "DOCTOR":
        if current_user.dentist_id is None:
            raise ValidationError("this account has no dentist profile.")
        stmt = stmt.where(Appointment.dentist_id == current_user.dentist_id)
    stmt = stmt.order_by(
        Appointment.appointment_date,
        Appointment.start_time,
        Appointment.id,
    ).limit(limit)

    rows = db.execute(stmt).all()
    appointments = []
    for appointment, patient_name, patient_phone, service_name, dentist_name in rows:
        starts_at = datetime.combine(
            appointment.appointment_date, appointment.start_time, tzinfo=tz
        )
        appointments.append(
            {
                "appointment_id": appointment.id,
                "status": appointment.status,
                "booking_reference": appointment.booking_reference,
                "appointment_date": appointment.appointment_date.isoformat(),
                "start_time": appointment.start_time.strftime("%H:%M"),
                "end_time": appointment.end_time.strftime("%H:%M"),
                "starts_at": starts_at.isoformat(),
                "patient": {
                    "id": appointment.patient_id,
                    "full_name": patient_name,
                    "contact_number": patient_phone,
                },
                "service": {
                    "id": appointment.service_id,
                    "name": service_name,
                },
                "dentist": {
                    "id": appointment.dentist_id,
                    "full_name": dentist_name,
                },
                "created_at": appointment.created_at.isoformat(),
            }
        )
    return {
        "appointments": appointments,
        "count": len(appointments),
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
    }


@router.post("", status_code=201)
@router.post("/", status_code=201, include_in_schema=False)
def create_appointment(
    data: AppointmentCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_patient_token: str | None = Header(default=None, alias=ACCESS_TOKEN_HEADER),
):
    enforce_rate_limit(request)
    return book_appointment(
        db,
        patient_id=data.patient_id,
        service_id=data.service_id,
        dentist_id=data.dentist_id,
        appointment_date=data.appointment_date,
        start_time=data.start_time,
        idempotency_key=data.idempotency_key,
        patient_token=x_patient_token,
        current_user=current_user,
    )


@router.get("/{appointment_id}", dependencies=[Depends(enforce_staff_rate_limit)])
def read_appointment(
    appointment_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_patient_token: str | None = Header(default=None, alias=ACCESS_TOKEN_HEADER),
):
    return retrieve_appointment(db, appointment_id, x_patient_token, current_user)


@router.patch(
    "/{appointment_id}/reschedule",
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def reschedule(
    appointment_id: int,
    data: AppointmentReschedule,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_patient_token: str | None = Header(default=None, alias=ACCESS_TOKEN_HEADER),
):
    return reschedule_appointment(
        db,
        appointment_id=appointment_id,
        appointment_date=data.appointment_date,
        start_time=data.start_time,
        dentist_id=data.dentist_id,
        patient_token=x_patient_token,
        current_user=current_user,
    )


@router.delete("/{appointment_id}", dependencies=[Depends(enforce_staff_rate_limit)])
def cancel(
    appointment_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_patient_token: str | None = Header(default=None, alias=ACCESS_TOKEN_HEADER),
):
    return cancel_appointment(
        db, appointment_id=appointment_id, patient_token=x_patient_token,
        current_user=current_user,
    )
