"""Align users profile foreign keys to ON DELETE RESTRICT.

Revision ID: 0003_user_fk_restrict
Revises: 0002_auth
Create Date: 2026-12-04

Prevents deleting a referenced patient or dentist row from setting
users.patient_id / users.dentist_id to NULL in violation of
ck_users_role_profile_match. Non-destructive to existing rows.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003_user_fk_restrict"
down_revision: Union[str, None] = "0002_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_patient_id_fkey")
    op.create_foreign_key(
        "users_patient_id_fkey",
        "users",
        "patients",
        ["patient_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_dentist_id_fkey")
    op.create_foreign_key(
        "users_dentist_id_fkey",
        "users",
        "dentists",
        ["dentist_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_patient_id_fkey")
    op.create_foreign_key(
        "users_patient_id_fkey",
        "users",
        "patients",
        ["patient_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_dentist_id_fkey")
    op.create_foreign_key(
        "users_dentist_id_fkey",
        "users",
        "dentists",
        ["dentist_id"],
        ["id"],
        ondelete="SET NULL",
    )
