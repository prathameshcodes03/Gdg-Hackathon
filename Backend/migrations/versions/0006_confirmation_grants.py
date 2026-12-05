"""Single-use confirmation grants for agent mutations.

Revision ID: 0006_confirmation_grants
Revises: 0005_patient_identity_dob
Create Date: 2026-12-05

The signed confirmation reference now carries a unique ``jti``. This additive
table records the grant inside the same transaction as the mutation, so an
issued confirmation can authorize at most one committed write even across
process restarts and concurrent retries. No existing table or column changes.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_confirmation_grants"
down_revision: Union[str, None] = "0005_patient_identity_dob"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "confirmation_grants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("confirmation_id", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.String(length=100), nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "confirmation_id", name="uq_confirmation_grants_confirmation_id"
        ),
    )
    op.create_index(
        "ix_confirmation_grants_appointment_id",
        "confirmation_grants",
        ["appointment_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_confirmation_grants_appointment_id", table_name="confirmation_grants"
    )
    op.drop_table("confirmation_grants")
