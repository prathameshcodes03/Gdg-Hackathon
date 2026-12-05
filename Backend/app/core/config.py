"""Environment-based configuration. No secrets hard-coded; `.env` not committed.

Database is **Neon PostgreSQL**. `DATABASE_URL` is required. No SQLite fallback.
"""
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Later files win, so the shared repo-root `.env` (also used by the agent
    # worker) overrides `Backend/.env` for any value present in both. OS
    # environment variables take precedence over both files.
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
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
    # One backend process is deployed, so the shared in-process limiter is exact.
    rate_limit_enabled: bool = True
    # Generic/legacy per-IP budget (kept for RATE_LIMIT_PER_MINUTE compatibility).
    rate_limit_per_minute: int = 120
    # Credential endpoints: tight per-IP budget + burst for login/register.
    rate_limit_auth_per_minute: int = 5
    rate_limit_auth_burst: int = 10
    # Agent tool gateway: per-call-id budget, plus a per-IP safety ceiling.
    rate_limit_agent_per_minute: int = 60
    rate_limit_agent_burst: int = 60
    rate_limit_agent_ip_per_minute: int = 120
    rate_limit_agent_ip_burst: int = 120
    # Authenticated APIs: stable per-user budget derived from the JWT subject.
    rate_limit_staff_per_minute: int = 120
    rate_limit_staff_burst: int = 120
    # Public discovery endpoints: per-IP budget.
    rate_limit_public_per_minute: int = 60
    rate_limit_public_burst: int = 60

    # In-process response cache (single-process deployment; no Redis).
    cache_enabled: bool = True
    cache_ttl_business_seconds: int = 300
    cache_ttl_availability_seconds: int = 10
    cache_ttl_analytics_seconds: int = 30
    cache_max_entries: int = 2048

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

    # ── AI voice agent gateway ─────────────────────────────────────
    # Shared with the agent worker's CONFIRMATION_SECRET. Used to verify the
    # HMAC reference minted only after the caller explicitly confirms.
    confirmation_secret: str = "dev-change-me"
    # Shared key the agent worker presents as `X-Agent-Api-Key` on every
    # `/api/agent` request. Empty keeps local development frictionless; the
    # gateway fails closed (503) when it is empty in production.
    agent_gateway_api_key: str = ""
    # Lifetime of the X-Verification-Token minted by /api/agent/identity/verify.
    agent_identity_ttl_seconds: int = 15 * 60

    # ── LiveKit transport (browser <-> agent worker) ──────────────
    # The backend mints short-lived room tokens so the browser never holds the
    # API secret. The caller token requests an explicit dispatch of the agent
    # worker registered under LIVEKIT_AGENT_NAME. Empty values disable voice
    # and the token endpoint fails closed with 503 instead of signing with a
    # blank key.
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_agent_name: str = "dental-agent"
    # Optional LiveKit Cloud deployment name; empty targets the default
    # deployment (matching services/agent/scripts/mint_token.py).
    livekit_deployment: str = ""
    # Browser join tokens are short-lived; the participant can rejoin with a
    # fresh token. 15 minutes is enough for one demo call.
    livekit_token_ttl_seconds: int = 15 * 60

    @property
    def livekit_configured(self) -> bool:
        """True only when a room token can be signed without blank credentials."""
        return bool(
            self.livekit_url.strip()
            and self.livekit_api_key.strip()
            and self.livekit_api_secret.strip()
        )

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

    @field_validator("confirmation_secret")
    @classmethod
    def _validate_confirmation_secret(cls, v: str, info) -> str:
        """Fail closed on the known development HMAC key in production.

        The confirmation reference is the only thing standing between a spoken
        "yes" and a mutation. A committed/known default key would let anyone
        mint a valid reference, so production must never boot with it.
        """
        env = ((info.data or {}).get("environment") or "").strip().lower()
        secret = (v or "").strip()
        placeholders = {
            "",
            "dev-change-me",
            "change-me",
            "changeme",
            "secret",
            "dev-secret",
            "test",
        }
        if env in {"production", "prod"}:
            if secret.lower() in placeholders or len(secret) < 32:
                raise ValueError(
                    "CONFIRMATION_SECRET must be a strong secret (>= 32 chars) in production."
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
