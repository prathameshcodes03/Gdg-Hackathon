"""Durable, single-use authorization for an agent mutation.

A signed confirmation reference carries a unique ``jti`` (grant id). The first
mutation that presents that grant inserts a row here **inside the same database
transaction as the write**. The unique ``confirmation_id`` therefore makes the
grant a one-shot capability across retries, concurrent requests, and process
restarts:

- the first request owns the grant and commits the mutation plus this row;
- an exact retry reads the stored response and performs no mutation;
- the same grant with a different request (for example a changed idempotency
  key, or a stale reschedule after a newer one) is rejected with ``409``.

``request_hash`` deliberately excludes the grant id and includes the client
idempotency key, so an exact retry matches while a changed key does not.
"""
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ConfirmationGrant(Base):
    __tablename__ = "confirmation_grants"
    __table_args__ = (
        UniqueConstraint(
            "confirmation_id", name="uq_confirmation_grants_confirmation_id"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    confirmation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    patient_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    appointment_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), server_default=func.now()
    )
