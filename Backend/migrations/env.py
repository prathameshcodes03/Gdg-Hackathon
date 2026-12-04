"""Alembic env. URL from DATABASE_URL (Neon PostgreSQL). No secrets in source."""
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401 - register models
from app.core.database import Base, normalize_database_url
from app.core.config import get_settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Required: Neon PostgreSQL. Never SQLite. Never commit credentials.
# Prefer programmatic sqlalchemy.url (e.g. migration test), then DIRECT_DATABASE_URL,
# then DATABASE_URL.
configured_url = (config.get_main_option("sqlalchemy.url") or "").strip()
if configured_url:
    database_url = normalize_database_url(configured_url)
else:
    settings = get_settings()
    raw_url = (
        os.environ.get("DIRECT_DATABASE_URL")
        or settings.direct_database_url
        or os.environ.get("DATABASE_URL")
        or settings.database_url
    )
    database_url = normalize_database_url(raw_url)
config.set_main_option("sqlalchemy.url", database_url)


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {}) or {}
    section["sqlalchemy.url"] = database_url
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # one-off migration runner
        connect_args={"prepare_threshold": None},
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
