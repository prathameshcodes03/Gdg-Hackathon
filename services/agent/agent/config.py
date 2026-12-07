"""Typed environment configuration for the agent worker and MCP subprocess."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the canonical dotenv files regardless of the process CWD (Windows
# shortcuts, IDE runners, `python -m` from another directory). Later files win,
# so the repo-root `.env` overrides `services/agent/.env`, matching the previous
# order while no longer depending on where the command was launched.
_AGENT_DIR = Path(__file__).resolve().parents[1]  # services/agent
try:
    _REPO_ROOT = Path(__file__).resolve().parents[3]  # repo root
except IndexError:
    # Container image layout (/app/agent/config.py); values come from env.
    _REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "Backend"  # FastAPI app that owns the database

SUPPORTED_LLM_PROVIDERS = ("sarvam", "google", "groq")
SUPPORTED_TTS_MODELS = ("bulbul:v3", "bulbul:v4-flash")
SUPPORTED_TTS_PROVIDERS = ("sarvam", "elevenlabs")

# Production fail-closed guards. These mirror the backend's `app/core/config.py`
# so the agent worker cannot boot with a committed development HMAC key that
# would let anyone mint a valid confirmation reference.
_PRODUCTION_ENVIRONMENTS = {"production", "prod"}
_INSECURE_CONFIRMATION_SECRETS = {
    "",
    "dev-change-me",
    "change-me",
    "changeme",
    "secret",
    "dev-secret",
    "test",
}
_MIN_PRODUCTION_SECRET_LENGTH = 32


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

    # Deployment environment. Any value other than production/prod keeps the
    # development defaults below so local runs and tests need no extra config.
    environment: str = "development"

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
    # Server-side VAD. Sarvam's LiveKit production guide recommends, for clean
    # WebRTC/headset audio: silence 300 ms, min speech 80 ms, onset threshold
    # 0.5, prefix padding 300 ms. The 500 ms server default adds avoidable dead
    # air because LiveKit's endpointing delay is applied on top of it.
    sarvam_stt_endpointing: str = "vad"
    sarvam_stt_sample_rate: int = 16000
    sarvam_stt_vad_min_silence_ms: int = 300
    sarvam_stt_vad_min_speech_ms: int = 80
    sarvam_stt_vad_sot_threshold: float = 0.5
    sarvam_stt_vad_prefix_padding_ms: int = 300
    # Domain vocabulary hint (Sarvam `prompt`); improves recognition of clinic
    # names and service terms without changing the model.
    sarvam_stt_prompt: str = (
        "Dentora Dental Clinic, Mangaluru. Services: cleaning, root canal, "
        "extraction, braces, dental implant. Callers may speak Indian English "
        "or mix Hindi and English."
    )
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_language: str = "en-IN"
    sarvam_tts_speaker: str = "simran_en_customer"
    # Naturalness/prosody. 0.95 is Sarvam's own LiveKit starting point; it is
    # within the documented 0.5-2.0 range for both bulbul:v3 and v4-flash.
    sarvam_tts_pace: float = 0.95
    sarvam_tts_sample_rate: int = 24000
    sarvam_tts_output_codec: str = "linear16"
    # Start synthesis after a short buffer (Sarvam range 30-200) while keeping
    # sentence-level chunks for stable prosody (range 50-500).
    sarvam_tts_min_buffer_size: int = 30
    sarvam_tts_max_chunk_length: int = 150

    # TTS provider selection. Sarvam is the default so existing deployments are
    # unchanged; set TTS_PROVIDER=elevenlabs to switch voice output.
    tts_provider: str = "sarvam"  # sarvam | elevenlabs

    # ElevenLabs TTS. All values are read from the environment; nothing is
    # hardcoded. The voice ID below pins Dentora's "Siren" voice.
    elevenlabs_api_key: str = ""
    elevenlabs_tts_model: str = "eleven_multilingual_v2"
    elevenlabs_tts_voice_id: str = "eXpIbVcVbLo8ZJQDlDnl"
    elevenlabs_tts_stability: float = 0.5
    elevenlabs_tts_similarity_boost: float = 0.8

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
    # Sarvam accepts temperature 0-2 (default 0.5 with reasoning on, 0.2 with
    # reasoning off) and max_tokens up to the plan ceiling (default 2048).
    # 0.4 keeps booking wording stable without making it sound canned; 512 is a
    # ceiling, not a target: the prompt still asks for one or two short
    # sentences, so normal turns finish far below it while runaway monologues
    # cannot consume the caller's turn.
    sarvam_llm_temperature: float = 0.4
    sarvam_llm_max_tokens: int = 512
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

    # Turn handling / response pacing. These are applied on the DentalAgent, so
    # they override the AgentSession defaults without changing main.py.
    # Human turn transitions cluster near 0-200 ms (Heldner & Edlund 2010;
    # Levinson & Torreira 2015), but the semantic end-of-turn model still needs
    # a floor after speech. 0.22 s is Sarvam's own LiveKit starting point; it
    # stacks with the 300 ms server VAD above. The cap keeps long pauses from
    # turning into dead air without cutting off a caller who is mid-thought.
    turn_endpointing_min_delay: float = 0.22
    turn_endpointing_max_delay: float = 2.0
    # Adaptive interruption classifies short overlapping "mm-hmm"/"right" as a
    # backchannel and keeps the agent speaking; explicit yes/no barge-ins still
    # pass through. It requires VAD, so this worker keeps LiveKit's default VAD.
    turn_interruption_enabled: bool = True
    turn_interruption_mode: str = "adaptive"
    # Preemptive generation is off. It starts the reply before the turn is
    # committed, which let a get_confirmation_ref tool call run before the
    # final caller transcript reached the code-owned gate (the live browser
    # booking call reproduced this: the gate granted one millisecond after the
    # model had already asked for a reference). The confirmation invariant is
    # worth more than the few hundred milliseconds it saves. Preemptive TTS
    # stays off too: speaking a reply that is discarded when the caller keeps
    # talking is a false start, not a natural turn.
    turn_preemptive_generation: bool = False
    turn_preemptive_tts: bool = False

    # Safety / observability
    confirmation_secret: str = "dev-change-me"
    # Shared transport key the MCP subprocess sends as X-Agent-Api-Key.
    agent_gateway_api_key: str = ""
    call_retention_days: int = 7
    recordings_dir: str = "./recordings"
    log_level: str = "INFO"
    # Tool-event telemetry is batched to keep the audit trail off the live-call
    # hot path. Rows are written at `tool_event_batch_size` or every
    # `tool_event_flush_interval_ms`, whichever comes first; the buffer bound
    # stops a slow database from growing memory without limit (oldest dropped).
    tool_event_batch_size: int = 20
    tool_event_flush_interval_ms: int = 500
    tool_event_buffer_max: int = 200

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

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "Settings":
        """Refuse to boot in production with placeholder or weak secrets.

        The confirmation secret is the only thing standing between a spoken
        "yes" and a mutation, so a committed development key must fail closed.
        The LiveKit secret signs room tokens, so an empty one fails closed too.
        Development is left untouched.
        """
        environment = (self.environment or "").strip().lower()
        if environment not in _PRODUCTION_ENVIRONMENTS:
            return self

        secret = (self.confirmation_secret or "").strip()
        if (
            secret.lower() in _INSECURE_CONFIRMATION_SECRETS
            or len(secret) < _MIN_PRODUCTION_SECRET_LENGTH
        ):
            raise ValueError(
                "CONFIRMATION_SECRET must be a strong secret "
                "(>= 32 chars, not a placeholder) in production."
            )
        if not (self.livekit_api_secret or "").strip():
            raise ValueError("LIVEKIT_API_SECRET must be set in production.")
        return self

    @property
    def tts_provider_name(self) -> str:
        """The TTS provider as selected, normalized for comparisons."""
        return self.tts_provider.strip().lower()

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
