"""Shared authentication users table.

One auth system for PATIENT, DOCTOR and ADMIN roles.
- PATIENT and DOCTOR users link to exactly one patient/dentist profile.
- ADMIN users link to neither profile.
- Role/profile combinations are enforced at the database level.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.dentist import Dentist
from app.models.patient import Patient


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('ADMIN','DOCTOR','PATIENT')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "(role = 'PATIENT' AND patient_id IS NOT NULL AND dentist_id IS NULL) "
            "OR (role = 'DOCTOR' AND dentist_id IS NOT NULL AND patient_id IS NULL) "
            "OR (role = 'ADMIN' AND patient_id IS NULL AND dentist_id IS NULL)",
            name="ck_users_role_profile_match",
        ),
        UniqueConstraint("patient_id", name="uq_users_patient_id"),
        UniqueConstraint("dentist_id", name="uq_users_dentist_id"),
        # Case-insensitive email uniqueness at the database level (matches 0002_auth).
        Index("ux_users_email_lower", text("lower(email)"), unique=True),
        Index("ix_users_patient_id", "patient_id"),
        Index("ix_users_dentist_id", "dentist_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    patient_id: Mapped[int | None] = mapped_column(
        ForeignKey("patients.id", ondelete="RESTRICT"), nullable=True
    )
    dentist_id: Mapped[int | None] = mapped_column(
        ForeignKey("dentists.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    avatar_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # One-directional navigation: user -> profile. No back_populates to avoid
    # circular imports between user.py and patient.py / dentist.py.
    patient: Mapped[Patient | None] = relationship(
        Patient, uselist=False, foreign_keys=[patient_id]
    )
    dentist: Mapped[Dentist | None] = relationship(
        Dentist, uselist=False, foreign_keys=[dentist_id]
    )
