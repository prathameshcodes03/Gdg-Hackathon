from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        # Serves the agent gateway's indexed identity lookup:
        # phone_normalized = ? AND name_normalized = ? AND date_of_birth = ?
        Index(
            "ix_patients_identity_lookup",
            "phone_normalized",
            "name_normalized",
            "date_of_birth",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_number: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Additive identity fields (migration 0005). All nullable so existing rows
    # and the public patient API stay backward compatible. A NULL DOB means the
    # record has not been onboarded; verification fails closed rather than
    # inventing a value.
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    phone_normalized: Mapped[str | None] = mapped_column(String(20), nullable=True)
    name_normalized: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # sha256 hash of a one-time issued access token; raw token never stored.
    access_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )
