"""Environment-based configuration. No secrets hard-coded; `.env` not committed.

Database is **Neon PostgreSQL**. `DATABASE_URL` is required. No SQLite fallback.
"""
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AI Dental Clinic Receptionist"
    environment: str = "development"

    # Neon PostgreSQL. Required. e.g.
    # postgresql://user:pass@ep-xxx-pooler.neon.tech/dbname?sslmode=require
    # (scheme normalized to postgresql+psycopg:// in core.database; no SQLite).
    database_url: str
    # Optional direct Neon URL for Alembic migrations (falls back to database_url).
    direct_database_url: str | None = None

    # Single-clinic MVP timezone.
    clinic_timezone: str = "Asia/Kolkata"

    # SQLAlchemy QueuePool (Neon-compatible). pool_pre_ping + recycle for serverless.
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 300  # seconds; refresh connections (Neon scales to zero)

    # Basic abuse protection (not production-grade auth).
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 120

    # Comma-separated browser origins allowed by CORS (empty disables cross-origin requests).
    # Wildcard "*" is rejected so credentials/auth headers cannot be exposed to arbitrary origins.
    cors_origins: str = ""

    # JWT configuration. Secrets must come from environment variables; the
    # default is a development-only placeholder and MUST be overridden in
    # production.
    jwt_secret_key: str = "dev-change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30

    # Brevo transactional email delivery for registration verification codes.
    brevo_api_key: str | None = None
    brevo_sender_email: str | None = None
    brevo_sender_name: str = "Dentora"

    # ImageKit client upload signing and private asset management.
    imagekit_public_key: str | None = None
    imagekit_private_key: str | None = None
    imagekit_url_endpoint: str | None = None

    # Optional admin bootstrap credentials (used only by `python -m app.cli bootstrap-admin`).
    admin_email: str | None = None
    admin_password: str | None = None

    @field_validator("jwt_secret_key")
    @classmethod
    def _validate_jwt_secret(cls, v: str, info) -> str:
        env = ((info.data or {}).get("environment") or "").strip().lower()
        secret = (v or "").strip()
        placeholders = {
            "",
            "dev-change-me-in-production",
            "change-me-to-a-strong-random-secret",
            "replace_with_your_512_bit_random_secret",
            "secret",
            "changeme",
        }
        if env in {"production", "prod"}:
            if secret.lower() in placeholders or len(secret) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be a strong secret (>= 32 chars) in production."
                )
        return v

    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        if "*" in origins:
            raise ValueError("CORS_ORIGINS cannot contain wildcard '*' when credentials are enabled.")
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
