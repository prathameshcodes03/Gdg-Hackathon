from datetime import datetime, time, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Dentist(Base):
    __tablename__ = "dentists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    specialization: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(String(600), nullable=True)
    contact_information: Mapped[str | None] = mapped_column(String(200), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    schedules: Mapped[list["DentistSchedule"]] = relationship(
        back_populates="dentist", cascade="all, delete-orphan"
    )


class DentistSchedule(Base):
    __tablename__ = "dentist_schedules"
    __table_args__ = (
        UniqueConstraint("dentist_id", "working_day", name="uq_dentist_schedule_day"),
        CheckConstraint("working_day BETWEEN 1 AND 7", name="ck_working_day_range"),
        CheckConstraint("end_time > start_time", name="ck_schedule_end_after_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dentist_id: Mapped[int] = mapped_column(
        ForeignKey("dentists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    working_day: Mapped[int] = mapped_column(Integer, nullable=False)  # 1=Mon..7=Sun
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    break_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    break_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    dentist: Mapped["Dentist"] = relationship(back_populates="schedules")
