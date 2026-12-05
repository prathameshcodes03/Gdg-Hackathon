"""Typed environment configuration for the agent worker and MCP subprocess."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the canonical dotenv files regardless of the process CWD (Windows
# shortcuts, IDE runners, `python -m` from another directory). Later files win,
# so the repo-root `.env` overrides `services/agent/.env`, matching the previous
# order while no longer depending on where the command was launched.
_AGENT_DIR = Path(__file__).resolve().parents[1]  # services/agent
_REPO_ROOT = Path(__file__).resolve().parents[3]  # repo root
_BACKEND_DIR = _REPO_ROOT / "Backend"  # FastAPI app that owns the database

SUPPORTED_LLM_PROVIDERS = ("sarvam", "google", "groq")
SUPPORTED_TTS_MODELS = ("bulbul:v3", "bulbul:v4-flash")


class _BackendDatabaseSettings(BaseSettings):
    """Only the database URLs from `Backend/.env`.

    The agent and the backend share one Neon database, but the backend keeps
    its `DATABASE_URL` in `Backend/.env`, which the agent's own dotenv chain
    does not read. Declaring only these two fields means nothing else from the
    backend configuration (JWT, admin bootstrap, ...) can leak into the agent.
    """

    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = ""
    direct_database_url: str = ""


def _backend_database_settings() -> _BackendDatabaseSettings:
    # `_env_file` overrides the model config so tests can point the fallback at
    # a temporary file; production always reads the canonical backend dotenv.
    return _BackendDatabaseSettings(_env_file=str(_BACKEND_DIR / ".env"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_AGENT_DIR / ".env"), str(_REPO_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LiveKit
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_agent_name: str = "dental-agent"
    # Optional LiveKit Cloud deployment name. Empty targets the production
    # deployment, which is what a single-deployment hackathon project uses.
    livekit_deployment: str = ""

    # Sarvam
    sarvam_api_key: str = ""
    sarvam_stt_language: str = "auto"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "codemix"
    sarvam_stt_stream_type: str = "fast"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_language: str = "en-IN"
    sarvam_tts_speaker: str = "simran_en_customer"

    # LLM. Sarvam is the default so the conversation LLM matches the Sarvam
    # STT/TTS stack; Google and Groq remain explicit opt-in overrides.
    llm_provider: str = "sarvam"  # sarvam | google | groq
    # Google model, used only when LLM_PROVIDER=google.
    llm_model: str = "gemini-3.8-flash"
    # Sarvam's OpenAI-compatible chat endpoint. It authenticates with the same
    # SARVAM_API_KEY as STT/TTS. sarvam-105b-conversations is the 32K real-time
    # dialogue model; set SARVAM_LLM_MODEL=sarvam-105b for the 128K reasoning
    # model if tool calling or context needs it.
    sarvam_llm_model: str = "sarvam-105b-conversations"
    sarvam_llm_base_url: str = "https://api.sarvam.ai/v1"
    google_api_key: str = ""
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # Backend contract. The real FastAPI serves the agent gateway at
    # /api/agent; set API_PREFIX= (empty) and port 8001 for the mock.
    api_base_url: str = "http://127.0.0.1:8000"
    api_prefix: str = "/api/agent"
    api_timeout_seconds: float = 8.0

    # Neon / RAG
    database_url: str = ""
    # Optional direct (non-pooled) Neon URL for DDL/migrations. Falls back to
    # database_url, matching the backend's Alembic configuration.
    direct_database_url: str = ""
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768
    kb_match_threshold: float = 0.55

    # Safety / observability
    confirmation_secret: str = "dev-change-me"
    call_retention_days: int = 7
    recordings_dir: str = "./recordings"
    log_level: str = "INFO"

    def __init__(self, **values: object) -> None:
        # Explicit constructor values win over everything and are also the way
        # callers (notably tests) opt out: `Settings(database_url="")` means
        # "no database", not "go look in Backend/.env".
        explicit_database_url = "database_url" in values
        super().__init__(**values)
        if not explicit_database_url:
            self._inherit_backend_database()

    def _inherit_backend_database(self) -> None:
        """Reuse `Backend/.env`'s database URLs when the agent has none.

        Process environment, `services/agent/.env`, and the repo-root `.env`
        have already been resolved into these fields, so this only runs as a
        last resort. It is deliberately all-or-nothing: an agent that already
        configures `DATABASE_URL` never gets a direct DSN from the backend,
        which could otherwise point at a different database.
        """
        if self.database_url.strip():
            return
        backend = _backend_database_settings()
        if not backend.database_url.strip():
            return
        self.database_url = backend.database_url
        if not self.direct_database_url.strip():
            self.direct_database_url = backend.direct_database_url

    @property
    def llm_provider_name(self) -> str:
        """The provider as selected, normalized for comparisons."""
        return self.llm_provider.strip().lower()

    @property
    def llm_provider_error(self) -> str | None:
        """A human-readable error for an unsupported LLM_PROVIDER, if any."""
        if self.llm_provider_name not in SUPPORTED_LLM_PROVIDERS:
            supported = " | ".join(SUPPORTED_LLM_PROVIDERS)
            return (
                f"unsupported LLM_PROVIDER={self.llm_provider!r}; "
                f"choose {supported}"
            )
        return None

    @staticmethod
    def _asyncpg_dsn(url: str) -> str:
        """asyncpg wants postgresql://, not the backend's postgresql+psycopg://."""
        dsn = url.replace("postgresql+psycopg://", "postgresql://", 1)
        if dsn.startswith("postgres://"):
            dsn = "postgresql://" + dsn[len("postgres://") :]
        return dsn

    @property
    def asyncpg_dsn(self) -> str:
        return self._asyncpg_dsn(self.database_url)

    @property
    def asyncpg_direct_dsn(self) -> str:
        """Direct URL when provided, otherwise the pooled runtime URL."""
        return self._asyncpg_dsn(self.direct_database_url or self.database_url)

    @property
    def metrics_enabled(self) -> bool:
        return bool(self.database_url)

    @property
    def rag_enabled(self) -> bool:
        # Retrieval uses Google embeddings regardless of which LLM provider is
        # selected (the existing Neon index is gemini-embedding-001), so the
        # Google key is still required for RAG even on the Sarvam stack.
        return bool(self.database_url and self.google_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
