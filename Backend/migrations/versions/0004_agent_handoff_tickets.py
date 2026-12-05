"""Agent handoff tickets.

Revision ID: 0004_agent_handoff_tickets
Revises: 0003_user_fk_restrict
Create Date: 2026-12-04

Additive table for the AI voice agent gateway. The agent creates a ticket when a
caller asks for a human or a workflow cannot complete safely; the supervisor
dashboard reads it. No change to existing business tables.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_agent_handoff_tickets"
down_revision: Union[str, None] = "0003_user_fk_restrict"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "handoff_tickets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("call_id", sa.String(length=120), nullable=False),
        sa.Column("reason", sa.String(length=60), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="open",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('open','claimed','closed')",
            name="ck_handoff_ticket_status",
        ),
    )
    op.create_index("ix_handoff_tickets_call_id", "handoff_tickets", ["call_id"])
    op.create_index("ix_handoff_tickets_status", "handoff_tickets", ["status"])


def downgrade() -> None:
    op.drop_index("ix_handoff_tickets_status", table_name="handoff_tickets")
    op.drop_index("ix_handoff_tickets_call_id", table_name="handoff_tickets")
    op.drop_table("handoff_tickets")
