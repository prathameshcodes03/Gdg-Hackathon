"""Canonicalize patient phone_normalized keys.

Revision ID: 0009_phone_normalization
Revises: 0008_profile_imagekit
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0009_phone_normalization"
down_revision = "0008_profile_imagekit"
branch_labels = None
depends_on = None


def _key(contact: str) -> str:
    digits = "".join(ch for ch in (contact or "") if ch.isdigit())
    digits = digits.lstrip("0") or "0"
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    return digits[-10:] if len(digits) >= 10 else digits


def upgrade() -> None:
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, contact_number FROM patients")).fetchall()
    for patient_id, contact in rows:
        conn.execute(
            sa.text("UPDATE patients SET phone_normalized = :key WHERE id = :id"),
            {"key": _key(contact), "id": patient_id},
        )


def downgrade() -> None:
    raise RuntimeError("Refusing to revert phone normalization; it is a data repair.")
