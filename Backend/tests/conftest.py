"""PostgreSQL test harness. **No SQLite.** Isolated PostgreSQL schema per test.

Tests run against a SEPARATE PostgreSQL test database / schema. `DATABASE_URL`
(app) and `TEST_DATABASE_URL` (tests) are distinct; tests never touch real
patient data. Point TEST_DATABASE_URL at a disposable PostgreSQL (e.g. Neon
test branch). Requires a running PostgreSQL.
"""
import os
import uuid
from datetime import time

import pytest

# ---- configure before importing app ----
os.environ["RATE_LIMIT_ENABLED"] = "false"

_TEST_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not _TEST_URL:
    raise RuntimeError(
        "PostgreSQL test DATABASE_URL required (set TEST_DATABASE_URL or DATABASE_URL); no SQLite."
    )
if _TEST_URL.strip().lower().startswith("sqlite"):
    raise RuntimeError("SQLite is not supported for tests; use PostgreSQL.")
os.environ["DATABASE_URL"] = _TEST_URL
os.environ.setdefault("TEST_DATABASE_URL", _TEST_URL)

import app.models  # noqa: F401,E402
from app.core.config import get_settings  # noqa: E402
from app.core.database import (  # noqa: E402
    Base,
    get_db,
    make_engine,
    make_session_factory,
    normalize_database_url,
)
from app.main import create_app  # noqa: E402
from app.models.clinic import Clinic  # noqa: E402
from app.models.dentist import Dentist, DentistSchedule  # noqa: E402
from app.models.service import Service  # noqa: E402

get_settings.cache_clear()

CLINIC_TZ = "Asia/Kolkata"
TEST_DB_URL = normalize_database_url(_TEST_URL)


def seed_min(db):
    clinic = Clinic(
        name="Test Clinic", address="Test", contact_number="+910000000000",
        email=None, timezone=CLINIC_TZ, opening_hours=time(9, 0), closing_hours=time(18, 0),
        working_days="1,2,3,4,5,6,7", active=True,
    )
    db.add(clinic); db.flush()

    a = Dentist(full_name="Dr. A", specialization="General Dentistry", description="x", active=True)
    db.add(a); db.flush()
    for wd in range(1, 8):
        db.add(DentistSchedule(dentist_id=a.id, working_day=wd, start_time=time(9, 0),
                               end_time=time(18, 0), break_start=time(13, 0), break_end=time(14, 0), active=True))

    b = Dentist(full_name="Dr. B", specialization="Orthodontics", description="x", active=True)
    db.add(b); db.flush()
    for wd in range(1, 8):
        db.add(DentistSchedule(dentist_id=b.id, working_day=wd, start_time=time(10, 0),
                               end_time=time(16, 0), break_start=None, break_end=None, active=True))

    db.add(Service(name="Dental consultation", description="x", duration_minutes=30, price="500.00",
                   required_specialization=None, active=True))
    db.add(Service(name="Teeth cleaning", description="x", duration_minutes=45, price="1000.00",
                   required_specialization=None, active=True))
    db.add(Service(name="Braces consultation", description="x", duration_minutes=45, price="1500.00",
                   required_specialization="Orthodontics", active=True))
    db.add(Service(name="Inactive service", description="x", duration_minutes=30, price=None,
                   required_specialization=None, active=False))
    db.commit()
    return clinic


@pytest.fixture()
def db():
    engine = make_engine(TEST_DB_URL)
    schema = f"test_{uuid.uuid4().hex}"
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))

    schema_engine = engine.execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(schema_engine)
    Session = make_session_factory(schema_engine)
    session = Session()
    seed_min(session)
    try:
        yield session
    finally:
        session.close()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


@pytest.fixture()
def client(db):
    from fastapi.testclient import TestClient

    app = create_app()
    # Each HTTP request gets its own session (reads committed data). The test
    # thread commits fixture data through `db`; the TestClient worker thread
    # reads through a separate session, so no SQLAlchemy Session is shared
    # across threads.
    Session = make_session_factory(db.bind)

    def override_get_db():
        session = Session()
        try:
            yield session
            session.commit()  # persist successful request transactions
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app, raise_server_exceptions=False)
