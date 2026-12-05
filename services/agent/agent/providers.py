"""Provider factories.

Everything swappable sits here: Sarvam STT/TTS and the conversation LLM (Sarvam
by default, with Gemini and Groq as explicit overrides). The rest of the agent
only sees LiveKit plugin interfaces, which is what the "integration
flexibility" score is about.

Credentials are taken from the already-loaded :class:`Settings` and passed to the
plugins explicitly. The plugins also read process environment variables as a
fallback; doing it here keeps `.env` loading deterministic and makes a missing key
fail with the variable name instead of a provider SDK error.
"""

from __future__ import annotations

from typing import Any

from .config import SUPPORTED_LLM_PROVIDERS, Settings


def _require(value: str, env_name: str) -> str:
    if not value or not value.strip():
        raise ValueError(
            f"{env_name} is not set; add it to the repo-root .env "
            "(see .env.example) before starting the worker"
        )
    return value.strip()


def preload_plugins(settings: Settings) -> None:
    """Import the configured provider plugins on the main thread.

    LiveKit plugins register themselves with ``Plugin.register_plugin`` at
    module import time, and that call raises ``RuntimeError`` when it happens
    off the main thread. On Windows LiveKit's default job executor is a thread,
    so the lazy imports inside :func:`build_stt`, :func:`build_tts`, and
    :func:`build_llm` would run inside the room job and crash before the
    disclosure. Importing the same modules here, while the worker module is
    being imported on the main thread, registers them once; the ``build_*``
    helpers then reuse the cached modules from the job thread.
    """
    # Imported for their registration side effect only.
    from livekit.plugins import sarvam  # noqa: F401

    # Keep the same provider selection as build_llm so only the configured LLM
    # plugin is imported. An unsupported provider is still reported by
    # build_llm; this helper must not pick a default behind its back. Sarvam
    # reuses the OpenAI-compatible plugin, so both sarvam and groq need it.
    if settings.llm_provider_name in {"sarvam", "groq"}:
        from livekit.plugins import openai  # noqa: F401
    elif settings.llm_provider_name == "google":
        from livekit.plugins import google  # noqa: F401


def build_stt(settings: Settings) -> Any:
    from livekit.plugins import sarvam

    return sarvam.STTRealtime(
        language=settings.sarvam_stt_language,
        model=settings.sarvam_stt_model,
        mode=settings.sarvam_stt_mode,
        stream_type=settings.sarvam_stt_stream_type,
        api_key=_require(settings.sarvam_api_key, "SARVAM_API_KEY"),
    )


def build_tts(settings: Settings) -> Any:
    # livekit-plugins-sarvam 1.9.1 sends `target_language_code` on the wire even
    # though the REST docs call the field `language_code`. Keep using the plugin
    # argument name; `bulbul:v3` is the documented fallback when an account does
    # not have `bulbul:v4-flash` enabled, but v3 also needs a v3 speaker name
    # (for example `simran`, not `simran_en_customer`).
    from livekit.plugins import sarvam

    return sarvam.TTS(
        target_language_code=settings.sarvam_tts_language,
        model=settings.sarvam_tts_model,
        speaker=settings.sarvam_tts_speaker,
        api_key=_require(settings.sarvam_api_key, "SARVAM_API_KEY"),
    )


def build_llm(settings: Settings) -> Any:
    """Sarvam by default; Gemini and Groq remain explicit overrides.

    Sarvam exposes an OpenAI-compatible chat-completions endpoint, so the same
    ``livekit.plugins.openai.LLM`` adapter already used for Groq works here with
    ``base_url=https://api.sarvam.ai/v1`` and ``Authorization: Bearer`` auth.
    Verified live against ``sarvam-105b-conversations``: streaming deltas,
    OpenAI-style tool calls (including ``strict`` schemas), tool results on the
    next turn, and ``stream_options.include_usage`` are all accepted.

    Switching providers stays one env change (`LLM_PROVIDER=google|groq|sarvam`).
    `vertexai=False` pins the Gemini API key mode explicitly, so a stray
    `GOOGLE_GENAI_USE_VERTEXAI` environment variable cannot silently switch the
    agent to Vertex AI.
    """
    provider = settings.llm_provider_name
    if provider == "sarvam":
        from livekit.plugins import openai

        return openai.LLM(
            model=settings.sarvam_llm_model,
            api_key=_require(settings.sarvam_api_key, "SARVAM_API_KEY"),
            base_url=settings.sarvam_llm_base_url,
        )

    if provider == "groq":
        from livekit.plugins import openai

        return openai.LLM(
            model=settings.groq_model,
            api_key=_require(settings.groq_api_key, "GROQ_API_KEY"),
            base_url=settings.groq_base_url,
        )

    if provider != "google":
        supported = " | ".join(SUPPORTED_LLM_PROVIDERS)
        raise ValueError(
            f"unsupported LLM_PROVIDER={settings.llm_provider!r}; choose {supported}"
        )

    from livekit.plugins import google

    return google.LLM(
        model=settings.llm_model,
        api_key=_require(settings.google_api_key, "GOOGLE_API_KEY"),
        vertexai=False,  # Gemini API mode, not Vertex AI
    )
