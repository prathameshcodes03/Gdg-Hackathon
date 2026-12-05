from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user_optional
from app.core.security import ACCESS_TOKEN_HEADER, enforce_rate_limit, enforce_staff_rate_limit
from app.models.user import User
from app.schemas.appointment import AppointmentCreate, AppointmentReschedule
from app.services.appointment_service import (
    book_appointment,
    cancel_appointment,
    reschedule_appointment,
    retrieve_appointment,
)

router = APIRouter(prefix="/api/appointments", tags=["Appointments"])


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
