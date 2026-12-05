"""Migration graph tests against uniquely named disposable PostgreSQL databases."""
import os
import uuid
from urllib.parse import urlsplit, urlunsplit

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.core.database import Base, normalize_database_url
from app.models.avatar_upload_challenge import AvatarUploadChallenge
from app.models.email_verification import EmailVerification
from tests.conftest import TEST_DB_URL


def _swap_db(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", parts.query, parts.fragment))


def _create_test_database():
    dbname = f"dentora_migration_{uuid.uuid4().hex[:16]}"
    admin_url = normalize_database_url(_swap_db(TEST_DB_URL, "postgres"))
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{dbname}"'))
    finally:
        admin.dispose()
    return dbname, admin_url, normalize_database_url(_swap_db(TEST_DB_URL, dbname))


def _drop_test_database(dbname: str, admin_url: str) -> None:
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _alembic_config(database_url: str) -> Config:
    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    config = Config(os.path.join(backend_root, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(backend_root, "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _assert_model_schema_matches(engine):
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.connect() as connection:
        database_constraints = {
            table_name: names
            for table_name, names in connection.execute(text("""
                SELECT rel.relname, array_agg(con.conname)
                FROM pg_constraint con
                JOIN pg_class rel ON rel.oid = con.conrelid
                JOIN pg_namespace ns ON ns.oid = rel.relnamespace
                WHERE ns.nspname = current_schema()
                GROUP BY rel.relname
            """))
        }
    for table_name, model_table in Base.metadata.tables.items():
        assert table_name in tables, f"Missing ORM table: {table_name}"
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        assert set(model_table.columns.keys()) <= columns, f"Missing ORM columns in {table_name}"
        indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        for model_index in model_table.indexes:
            assert model_index.name in indexes, f"Missing ORM index: {model_index.name}"
        expected_constraints = {constraint.name for constraint in model_table.constraints if constraint.name}
        assert expected_constraints <= set(database_constraints.get(table_name, [])), f"Missing ORM constraint in {table_name}"

    user_columns = {column["name"] for column in inspector.get_columns("users")}
    assert {"avatar_url", "avatar_file_id"} <= user_columns
    assert "ux_users_email_lower" in {index["name"] for index in inspector.get_indexes("users")}


def test_migration_from_empty_database_has_complete_model_schema():
    dbname, admin_url, migration_url = _create_test_database()
    try:
        command.upgrade(_alembic_config(migration_url), "head")
        engine = create_engine(migration_url)
        try:
            _assert_model_schema_matches(engine)
            inspector = inspect(engine)
            tables = set(inspector.get_table_names())
            assert {
                "confirmation_grants", "handoff_tickets", "email_verifications",
                "avatar_upload_challenges", "alembic_version",
            } <= tables
            confirmation_indexes = {index["name"] for index in inspector.get_indexes("confirmation_grants")}
            assert "ix_confirmation_grants_appointment_id" in confirmation_indexes
            assert "uq_confirmation_grants_confirmation_id" in confirmation_indexes
            assert "ix_patients_identity_lookup" in {index["name"] for index in inspector.get_indexes("patients")}
            with engine.connect() as connection:
                assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_phone_normalization"
                assert connection.execute(text("SELECT extname FROM pg_extension WHERE extname='btree_gist'")).scalar_one() == "btree_gist"
                assert connection.execute(text(
                    "SELECT conname FROM pg_constraint WHERE conname='excl_appointment_dentist_no_overlap'"
                )).scalar_one() == "excl_appointment_dentist_no_overlap"
        finally:
            engine.dispose()
    finally:
        _drop_test_database(dbname, admin_url)


def test_upgrade_from_existing_0006_preserves_grants_and_existing_otp_tables():
    dbname, admin_url, migration_url = _create_test_database()
    try:
        config = _alembic_config(migration_url)
        command.upgrade(config, "0006_confirmation_grants")
        engine = create_engine(migration_url)
        try:
            # Match the observed Neon state: application startup has already
            # created the OTP/challenge tables, while Alembic remains at 0006.
            EmailVerification.__table__.create(engine, checkfirst=True)
            AvatarUploadChallenge.__table__.create(engine, checkfirst=True)
            with engine.begin() as connection:
                user_id = connection.execute(text("""
                    INSERT INTO users (email, password_hash, role, is_active)
                    VALUES ('migration-preserve@example.invalid', 'test-hash', 'ADMIN', true)
                    RETURNING id
                """)).scalar_one()
                connection.execute(text("""
                    INSERT INTO confirmation_grants (confirmation_id, endpoint, request_hash)
                    VALUES ('preserve-grant', '/appointments/test', :request_hash)
                """), {"request_hash": "a" * 64})
                connection.execute(text("""
                    INSERT INTO email_verifications
                        (email, otp_hash, expires_at, resend_after, attempts)
                    VALUES ('preserve-otp@example.invalid', :otp_hash, now(), now(), 2)
                """), {"otp_hash": "b" * 64})
                connection.execute(text("""
                    INSERT INTO avatar_upload_challenges
                        (token_hash, user_id, expected_file_name, expires_at)
                    VALUES (:token_hash, :user_id, 'avatar_test.png', now())
                """), {"token_hash": "c" * 64, "user_id": user_id})
                assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006_confirmation_grants"

            assert "avatar_url" not in {column["name"] for column in inspect(engine).get_columns("users")}
        finally:
            engine.dispose()

        command.upgrade(config, "head")
        engine = create_engine(migration_url)
        try:
            _assert_model_schema_matches(engine)
            with engine.connect() as connection:
                assert connection.execute(text("SELECT count(*) FROM confirmation_grants WHERE confirmation_id='preserve-grant'")).scalar_one() == 1
                assert connection.execute(text("SELECT count(*) FROM email_verifications WHERE email='preserve-otp@example.invalid' AND attempts=2")).scalar_one() == 1
                assert connection.execute(
                    text("SELECT count(*) FROM avatar_upload_challenges WHERE token_hash=:token_hash"),
                    {"token_hash": "c" * 64},
                ).scalar_one() == 1
                assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_phone_normalization"
        finally:
            engine.dispose()
    finally:
        _drop_test_database(dbname, admin_url)
