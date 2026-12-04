from datetime import date, datetime, time

from pydantic import BaseModel, Field, field_validator

DATE_RE_MSG = "appointment_date must be ISO YYYY-MM-DD"
TIME_RE_MSG = "time must be HH:MM (24h)"


def _validate_iso_date(v: str) -> str:
    try:
        date.fromisoformat(v)
    except ValueError as exc:
        raise ValueError(DATE_RE_MSG) from exc
    return v


def _validate_hhmm(v: str) -> str:
    try:
        t = time.fromisoformat(v)
    except ValueError as exc:
        raise ValueError(TIME_RE_MSG) from exc
    if t.tzinfo is not None:
        raise ValueError(TIME_RE_MSG)
    return t.strftime("%H:%M")


class SlotOut(BaseModel):
    appointment_date: str
    start_time: str
    end_time: str
    dentist_id: int
    dentist_name: str
    specialization: str


class AvailabilityOut(BaseModel):
    service_id: int
    service_name: str
    duration_minutes: int
    appointment_date: str
    clinic_timezone: str
    dentist_id_filter: int | None = None
    eligible_dentists: list[int]
    available_dentists: list[int]
    slots: list[SlotOut]


class AppointmentCreate(BaseModel):
    patient_id: int
    service_id: int
    dentist_id: int | None = None  # optional auto-assignment
    appointment_date: str = Field(description=DATE_RE_MSG)
    start_time: str = Field(description=TIME_RE_MSG)
    idempotency_key: str = Field(min_length=1, max_length=200)

    @field_validator("appointment_date")
    @classmethod
    def _date_fmt(cls, v: str) -> str:
        return _validate_iso_date(v)

    @field_validator("start_time")
    @classmethod
    def _time_fmt(cls, v: str) -> str:
        return _validate_hhmm(v)


class AppointmentReschedule(BaseModel):
    appointment_date: str = Field(description=DATE_RE_MSG)
    start_time: str = Field(description=TIME_RE_MSG)
    dentist_id: int | None = None

    @field_validator("appointment_date")
    @classmethod
    def _date_fmt(cls, v: str) -> str:
        return _validate_iso_date(v)

    @field_validator("start_time")
    @classmethod
    def _time_fmt(cls, v: str) -> str:
        return _validate_hhmm(v)


class DentistBrief(BaseModel):
    id: int
    full_name: str
    specialization: str


class ServiceBrief(BaseModel):
    id: int
    name: str
    duration_minutes: int


class AppointmentOut(BaseModel):
    appointment_id: int
    booking_reference: str
    patient_id: int
    dentist: DentistBrief
    service: ServiceBrief
    appointment_date: str
    start_time: str
    end_time: str
    status: str
    cancellation_timestamp: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AppointmentConfirmation(BaseModel):
    verified: bool
    replayed: bool = False
    appointment: AppointmentOut


class AppointmentCancelled(BaseModel):
    verified: bool
    appointment: AppointmentOut
