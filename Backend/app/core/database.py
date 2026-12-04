"""SQLAlchemy engine / session — **Neon PostgreSQL only**. No SQLite.

- psycopg v3 driver (`postgresql+psycopg://`).
- `DATABASE_URL` required. `postgres://`/`postgresql://` schemes normalized.
- Neon SSL via `sslmode=require` in DATABASE_URL (Neon provides). No SQLite.
- QueuePool with `pool_pre_ping`, `pool_recycle`, `pool_timeout`, sizing for
  Neon serverless + optional Neon pooled (`-pooler.neon.tech`) connections.
- `prepare_threshold=None` to avoid prepared-statement issues with pooled
  PgBouncer-style connections. (Verify against live Neon before production.)
- Schema via **Alembic** in production. `init_db()` is for tests/local.
"""
from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from app.core.config import get_settings

Base = declarative_base()

_PSYCOPG = "postgresql+psycopg://"


def normalize_database_url(url: str) -> str:
    """Require PostgreSQL; convert scheme to psycopg v3. **No SQLite.**"""
    if not url or not url.strip():
        raise ValueError("DATABASE_URL is required (Neon PostgreSQL); no SQLite fallback.")
    url = url.strip()
    lowered = url.lower()
    if lowered.startswith("sqlite"):
        raise ValueError("SQLite is not supported. Neon PostgreSQL is required; no SQLite fallback.")
    # Neon uses postgresql:// or postgres:// ; SQLAlchemy+psycopg3 needs +psycopg
    if lowered.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
        lowered = url.lower()
    if lowered.startswith("postgresql+psycopg2://"):
        url = _PSYCOPG + url[len("postgresql+psycopg2://"):]
        lowered = url.lower()
    if lowered.startswith(_PSYCOPG):
        return url
    if lowered.startswith("postgresql://"):
        return _PSYCOPG + url[len("postgresql://"):]
    # leave other postgresql+driver forms but require postgresql
    if lowered.startswith("postgresql+"):
        return url
    raise ValueError(
        "DATABASE_URL must be a PostgreSQL connection string (Neon); no SQLite fallback."
    )


def make_engine(database_url: str | None = None):
    settings = get_settings()
    url = normalize_database_url(database_url or settings.database_url)
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
        pool_use_lifo=True,
        connect_args={"prepare_threshold": None},
        future=True,
    )


def make_session_factory(engine):
    return sessionmaker(
        bind=engine, autoflush=False, autocommit=False, future=True, class_=Session
    )


# Default app-wide engine / session factory (DATABASE_URL required).
_settings = get_settings()
engine = make_engine(_settings.database_url)
SessionLocal = make_session_factory(engine)


def init_db(target_engine=None) -> None:
    """Create extension + tables. **Use Alembic in production**; this is for tests/local."""
    target = target_engine or engine
    with target.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
    Base.metadata.create_all(bind=target)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
