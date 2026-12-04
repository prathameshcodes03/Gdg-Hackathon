from datetime import date, datetime, time, timezone

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Time,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

STATUS_CONFIRMED = "CONFIRMED"
STATUS_CANCELLED = "CANCELLED"
STATUS_COMPLETED = "COMPLETED"
STATUS_NO_SHOW = "NO_SHOW"
ALL_STATUSES = (STATUS_CONFIRMED, STATUS_CANCELLED, STATUS_COMPLETED, STATUS_NO_SHOW)
BLOCKING_STATUSES = (STATUS_CONFIRMED,)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('CONFIRMED','CANCELLED','COMPLETED','NO_SHOW')",
            name="ck_appointment_status",
        ),
        CheckConstraint("end_time > start_time", name="ck_appointment_end_after_start"),
        CheckConstraint("end_dt_utc > start_dt_utc", name="ck_appointment_utc_end_after_start"),
        Index("ix_appointment_dentist_time", "dentist_id", "start_dt_utc", "end_dt_utc"),
        # Database-level prevention of overlapping appointments for the same dentist.
        # Requires PostgreSQL `btree_gist`. CONFIRMED appointments only.
        ExcludeConstraint(
            (text("dentist_id"), "="),
            (text("tstzrange(start_dt_utc, end_dt_utc, '[)')"), "&&"),
            name="excl_appointment_dentist_no_overlap",
            using="gist",
            where=text("status = 'CONFIRMED'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    dentist_id: Mapped[int] = mapped_column(ForeignKey("dentists.id"), nullable=False, index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"), nullable=False, index=True)

    appointment_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    start_dt_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_dt_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_CONFIRMED)
    booking_reference: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)

    cancellation_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
