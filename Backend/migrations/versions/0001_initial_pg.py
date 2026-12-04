"""initial Neon PostgreSQL schema + no-overlap exclusion constraint

Revision ID: 0001_initial_pg
Revises:
Create Date: 2026-12-03

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ExcludeConstraint

revision: str = "0001_initial_pg"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")

    op.create_table(
        "clinics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("address", sa.String(400), nullable=False),
        sa.Column("contact_number", sa.String(40), nullable=False),
        sa.Column("email", sa.String(200), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column("opening_hours", sa.Time(), nullable=False),
        sa.Column("closing_hours", sa.Time(), nullable=False),
        sa.Column("working_days", sa.String(32), nullable=False, server_default="1,2,3,4,5,6"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "dentists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("specialization", sa.String(200), nullable=False),
        sa.Column("description", sa.String(600), nullable=True),
        sa.Column("contact_information", sa.String(200), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "dentist_schedules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dentist_id", sa.Integer(), sa.ForeignKey("dentists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("working_day", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("break_start", sa.Time(), nullable=True),
        sa.Column("break_end", sa.Time(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("dentist_id", "working_day", name="uq_dentist_schedule_day"),
        sa.CheckConstraint("working_day BETWEEN 1 AND 7", name="ck_working_day_range"),
        sa.CheckConstraint("end_time > start_time", name="ck_schedule_end_after_start"),
    )
    op.create_index("ix_dentist_schedules_dentist_id", "dentist_schedules", ["dentist_id"])

    op.create_table(
        "services",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(600), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("required_specialization", sa.String(200), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "patients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("contact_number", sa.String(40), nullable=False),
        sa.Column("email", sa.String(200), nullable=True),
        sa.Column("access_token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_patients_contact_number", "patients", ["contact_number"])

    op.create_table(
        "appointments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("dentist_id", sa.Integer(), sa.ForeignKey("dentists.id"), nullable=False),
        sa.Column("service_id", sa.Integer(), sa.ForeignKey("services.id"), nullable=False),
        sa.Column("appointment_date", sa.Date(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("start_dt_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_dt_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="CONFIRMED"),
        sa.Column("booking_reference", sa.String(40), nullable=False),
        sa.Column("cancellation_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("booking_reference", name="uq_appointments_booking_reference"),
        sa.CheckConstraint(
            "status IN ('CONFIRMED','CANCELLED','COMPLETED','NO_SHOW')", name="ck_appointment_status"
        ),
        sa.CheckConstraint("end_time > start_time", name="ck_appointment_end_after_start"),
        sa.CheckConstraint("end_dt_utc > start_dt_utc", name="ck_appointment_utc_end_after_start"),
        # No overlapping CONFIRMED appointments for the same dentist (PostgreSQL).
        ExcludeConstraint(
            (sa.text("dentist_id"), "="),
            (sa.text("tstzrange(start_dt_utc, end_dt_utc, '[)')"), "&&"),
            name="excl_appointment_dentist_no_overlap",
            using="gist",
            where=sa.text("status = 'CONFIRMED'"),
        ),
    )
    op.create_index("ix_appointments_patient_id", "appointments", ["patient_id"])
    op.create_index("ix_appointments_dentist_id", "appointments", ["dentist_id"])
    op.create_index("ix_appointments_service_id", "appointments", ["service_id"])
    op.create_index("ix_appointments_appointment_date", "appointments", ["appointment_date"])
    op.create_index("ix_appointment_dentist_time", "appointments", ["dentist_id", "start_dt_utc", "end_dt_utc"])

    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_key", sa.String(200), nullable=False),
        sa.Column("endpoint", sa.String(100), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("request_key", name="uq_idempotency_request_key"),
    )
    op.create_index("ix_idempotency_request_key", "idempotency_records", ["request_key"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("actor", sa.String(60), nullable=False, server_default="system"),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_logs_appointment_id", "audit_logs", ["appointment_id"])
    op.create_index("ix_audit_logs_patient_id", "audit_logs", ["patient_id"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("idempotency_records")
    op.drop_table("appointments")
    op.drop_table("patients")
    op.drop_table("services")
    op.drop_table("dentist_schedules")
    op.drop_table("dentists")
    op.drop_table("clinics")
