"""Additive patient identity columns: date of birth + normalized lookup keys.

Revision ID: 0005_patient_identity_dob
Revises: 0004_agent_handoff_tickets
Create Date: 2026-12-04

The original voice-agent safety contract verifies **name + date of birth +
phone**. The business `patients` table only had full name + contact number, so
the agent gateway regressed to name/phone-only matching. This migration adds the
missing identity data and the indexed normalized keys used to match it without
scanning every patient:

- ``date_of_birth`` is nullable on purpose. Existing rows are not guessed or
  invented; a patient without a DOB fails verification closed until the record
  is onboarded.
- ``phone_normalized`` and ``name_normalized`` are backfilled from the existing
  columns so current rows are matchable immediately after upgrade.

No existing column is modified or dropped, and every new column is nullable, so
the public patient API and old rows keep working unchanged.

The composite index serves the gateway query
``phone_normalized = ? AND name_normalized = ? AND date_of_birth = ?``.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_patient_identity_dob"
down_revision: Union[str, None] = "0004_agent_handoff_tickets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("patients", sa.Column("date_of_birth", sa.Date(), nullable=True))
    op.add_column(
        "patients", sa.Column("phone_normalized", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "patients", sa.Column("name_normalized", sa.String(length=200), nullable=True)
    )

    # Backfill only the normalized lookup keys. Date of birth is deliberately
    # left NULL for pre-existing patients: fabricating it would be unsafe.
    op.execute(
        """
        UPDATE patients
        SET phone_normalized = CASE
                WHEN length(regexp_replace(contact_number, '[^0-9]', '', 'g')) >= 10
                THEN right(regexp_replace(contact_number, '[^0-9]', '', 'g'), 10)
                ELSE regexp_replace(contact_number, '[^0-9]', '', 'g')
            END,
            name_normalized = lower(regexp_replace(btrim(full_name), '[[:space:]]+', ' ', 'g'))
        """
    )

    op.create_index(
        "ix_patients_identity_lookup",
        "patients",
        ["phone_normalized", "name_normalized", "date_of_birth"],
    )


def downgrade() -> None:
    op.drop_index("ix_patients_identity_lookup", table_name="patients")
    op.drop_column("patients", "name_normalized")
    op.drop_column("patients", "phone_normalized")
    op.drop_column("patients", "date_of_birth")
