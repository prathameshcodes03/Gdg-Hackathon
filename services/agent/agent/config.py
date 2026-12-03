"""Typed environment configuration for the agent worker and MCP subprocess."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LiveKit
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_agent_name: str = "dental-agent"

    # Sarvam
    sarvam_api_key: str = ""
    sarvam_stt_language: str = "auto"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "codemix"
    sarvam_stt_stream_type: str = "fast"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_language: str = "en-IN"
    sarvam_tts_speaker: str = "simran_en_customer"

    # LLM
    llm_provider: str = "google"  # google | groq
    llm_model: str = "gemini-3.8-flash"
    google_api_key: str = ""
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # Backend contract
    api_base_url: str = "http://127.0.0.1:8001"
    api_timeout_seconds: float = 8.0

    # Neon / RAG
    database_url: str = ""
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768
    kb_match_threshold: float = 0.55

    # Safety / observability
    confirmation_secret: str = "dev-change-me"
    call_retention_days: int = 7
    recordings_dir: str = "./recordings"
    log_level: str = "INFO"

    @property
    def metrics_enabled(self) -> bool:
        return bool(self.database_url)

    @property
    def rag_enabled(self) -> bool:
        return bool(self.database_url and self.google_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
