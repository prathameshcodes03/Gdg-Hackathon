"""Add profile avatars and one-time ImageKit upload challenges.

Revision ID: 0008_profile_imagekit
Revises: 0007_email_verification
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0008_profile_imagekit"
down_revision = "0007_email_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(1024)")
        op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_file_id VARCHAR(255)")
        op.execute("""
            CREATE TABLE IF NOT EXISTS avatar_upload_challenges (
                token_hash VARCHAR(64) PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expected_file_name VARCHAR(100) NOT NULL,
                expires_at TIMESTAMP WITH TIME ZONE NOT NULL
            )
        """)
        op.execute("CREATE INDEX IF NOT EXISTS ix_avatar_upload_challenges_user_id ON avatar_upload_challenges (user_id)")
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    if "avatar_url" not in user_columns:
        op.add_column("users", sa.Column("avatar_url", sa.String(length=1024), nullable=True))
    if "avatar_file_id" not in user_columns:
        op.add_column("users", sa.Column("avatar_file_id", sa.String(length=255), nullable=True))

    inspector = sa.inspect(bind)
    if not inspector.has_table("avatar_upload_challenges"):
        op.create_table(
            "avatar_upload_challenges",
            sa.Column("token_hash", sa.String(length=64), primary_key=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("expected_file_name", sa.String(length=100), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        )
    else:
        columns = {column["name"] for column in inspector.get_columns("avatar_upload_challenges")}
        expected = {"token_hash", "user_id", "expected_file_name", "expires_at"}
        if not expected <= columns:
            raise RuntimeError("Existing avatar_upload_challenges schema is incomplete; refusing to change it automatically.")
        primary_key = inspector.get_pk_constraint("avatar_upload_challenges").get("constrained_columns") or []
        if primary_key != ["token_hash"]:
            raise RuntimeError("Existing avatar_upload_challenges primary key differs from the expected schema.")
        foreign_keys = inspector.get_foreign_keys("avatar_upload_challenges")
        has_user_fk = any(
            fk.get("constrained_columns") == ["user_id"]
            and fk.get("referred_table") == "users"
            and (fk.get("options") or {}).get("ondelete", "").upper() == "CASCADE"
            for fk in foreign_keys
        )
        if not has_user_fk:
            op.create_foreign_key(
                "avatar_upload_challenges_user_id_fkey",
                "avatar_upload_challenges", "users", ["user_id"], ["id"], ondelete="CASCADE",
            )
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("avatar_upload_challenges")}
    if "ix_avatar_upload_challenges_user_id" not in indexes:
        op.create_index("ix_avatar_upload_challenges_user_id", "avatar_upload_challenges", ["user_id"])


def downgrade() -> None:
    raise RuntimeError("Refusing to drop avatar data or upload challenges during downgrade.")
