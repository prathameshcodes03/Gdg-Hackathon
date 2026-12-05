"""Alembic migration from an empty PostgreSQL database. No SQLite."""
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, inspect, text

from alembic import command
from alembic.config import Config

from app.core.database import normalize_database_url
from tests.conftest import TEST_DB_URL


def _swap_db(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", parts.query, parts.fragment))


def test_migration_from_empty_database(tmp_path, monkeypatch):
    admin_url = _swap_db(TEST_DB_URL, "postgres")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    mig_db = "dental_migration_test"
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS {mig_db} WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE {mig_db}'))
    admin.dispose()

    mig_url = normalize_database_url(_swap_db(TEST_DB_URL, mig_db))
    monkeypatch.setenv("DATABASE_URL", mig_url)
    monkeypatch.delenv("DIRECT_DATABASE_URL", raising=False)
    from app.core.config import get_settings

    get_settings.cache_clear()

    import os

    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config(os.path.join(backend_root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_root, "migrations"))
    cfg.set_main_option("sqlalchemy.url", mig_url)

    command.upgrade(cfg, "head")  # migration from empty DB

    eng = create_engine(mig_url)
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    assert {"clinics", "dentists", "dentist_schedules", "services", "patients",
            "appointments", "idempotency_records", "audit_logs", "users",
            "handoff_tickets", "confirmation_grants", "alembic_version"} <= tables
    user_indexes = {idx["name"] for idx in insp.get_indexes("users")}
    assert "ux_users_email_lower" in user_indexes
    with eng.connect() as c:
        assert c.execute(text("SELECT extname FROM pg_extension WHERE extname='btree_gist'")).scalar() == "btree_gist"
        # exclusion constraint present
        con = c.execute(text(
            "SELECT conname FROM pg_constraint WHERE conname='excl_appointment_dentist_no_overlap'"
        )).scalar()
        assert con == "excl_appointment_dentist_no_overlap"
    eng.dispose()

    command.downgrade(cfg, "base")  # clean downgrade

    # cleanup
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS {mig_db} WITH (FORCE)'))
    admin.dispose()
