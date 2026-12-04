"""Add shared authentication users table.

Revision ID: 0002_auth
Revises: 0001_initial_pg
Create Date: 2026-12-04

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_auth"
down_revision: Union[str, None] = "0001_initial_pg"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, index=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "dentist_id",
            sa.Integer(),
            sa.ForeignKey("dentists.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('ADMIN','DOCTOR','PATIENT')", name="ck_users_role"
        ),
        sa.CheckConstraint(
            "(role = 'PATIENT' AND patient_id IS NOT NULL AND dentist_id IS NULL) "
            "OR (role = 'DOCTOR' AND dentist_id IS NOT NULL AND patient_id IS NULL) "
            "OR (role = 'ADMIN' AND patient_id IS NULL AND dentist_id IS NULL)",
            name="ck_users_role_profile_match",
        ),
        sa.UniqueConstraint("patient_id", name="uq_users_patient_id"),
        sa.UniqueConstraint("dentist_id", name="uq_users_dentist_id"),
    )
    # Case-insensitive email uniqueness.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email_lower ON users (lower(email))"
    )


def downgrade() -> None:
    op.drop_index("ux_users_email_lower", table_name="users")
    op.drop_table("users")
