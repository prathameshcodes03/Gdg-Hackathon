"""Persist hashed, short lived email registration challenges.

Revision ID: 0007_email_verification
Revises: 0006_confirmation_grants
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0007_email_verification"
down_revision = "0006_confirmation_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute("""
            CREATE TABLE IF NOT EXISTS email_verifications (
                email VARCHAR(255) PRIMARY KEY,
                otp_hash VARCHAR(64) NOT NULL,
                expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
                resend_after TIMESTAMP WITH TIME ZONE NOT NULL,
                attempts INTEGER NOT NULL,
                verified_token_hash VARCHAR(64),
                verified_expires_at TIMESTAMP WITH TIME ZONE
            )
        """)
        return
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("email_verifications"):
        op.create_table(
            "email_verifications",
            sa.Column("email", sa.String(255), primary_key=True),
            sa.Column("otp_hash", sa.String(64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resend_after", sa.DateTime(timezone=True), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("verified_token_hash", sa.String(64), nullable=True),
            sa.Column("verified_expires_at", sa.DateTime(timezone=True), nullable=True),
        )
    else:
        columns = {column["name"] for column in inspector.get_columns("email_verifications")}
        expected = {
            "email", "otp_hash", "expires_at", "resend_after", "attempts",
            "verified_token_hash", "verified_expires_at",
        }
        if not expected <= columns:
            raise RuntimeError("Existing email_verifications schema is incomplete; refusing to change it automatically.")
        primary_key = inspector.get_pk_constraint("email_verifications").get("constrained_columns") or []
        if primary_key != ["email"]:
            raise RuntimeError("Existing email_verifications primary key differs from the expected schema.")


def downgrade() -> None:
    raise RuntimeError("Refusing to drop email_verifications because it may contain live OTP state.")
