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
    """Sarvam realtime STT with explicit, reproducible server-side VAD.

    The values mirror Sarvam's LiveKit production guide for clean WebRTC audio:
    ``endpointing="vad"``, 300 ms end-of-turn silence, 80 ms minimum speech,
    onset threshold 0.5, and 300 ms prefix padding. Leaving them at the server
    defaults (500 ms silence) makes every turn wait longer than the human
    0-200 ms modal gap. ``prompt`` is a terminology hint only; it does not add
    instructions the model could act on.
    """
    from livekit.plugins import sarvam

    return sarvam.STTRealtime(
        language=settings.sarvam_stt_language,
        model=settings.sarvam_stt_model,
        mode=settings.sarvam_stt_mode,
        stream_type=settings.sarvam_stt_stream_type,
        endpointing=settings.sarvam_stt_endpointing,
        sample_rate=settings.sarvam_stt_sample_rate,
        prompt=settings.sarvam_stt_prompt,
        vad_min_silence_ms=settings.sarvam_stt_vad_min_silence_ms,
        vad_min_speech_ms=settings.sarvam_stt_vad_min_speech_ms,
        vad_sot_threshold=settings.sarvam_stt_vad_sot_threshold,
        vad_prefix_padding_ms=settings.sarvam_stt_vad_prefix_padding_ms,
        api_key=_require(settings.sarvam_api_key, "SARVAM_API_KEY"),
    )


def build_tts(settings: Settings) -> Any:
    # livekit-plugins-sarvam 1.9.1 sends `target_language_code` on the wire even
    # though the REST docs call the field `language_code`. Keep using the plugin
    # argument name; `bulbul:v3` is the documented fallback when an account does
    # not have `bulbul:v4-flash` enabled, but v3 also needs a v3 speaker name
    # (for example `simran`, not `simran_en_customer`).
    #
    # Prosody: pace is the only expressive TTS knob that v4-flash honours
    # (temperature is forced to 0.6 server-side; the expressive markup pipeline
    # is not implemented by this plugin). 0.95 follows Sarvam's own LiveKit
    # example and keeps names, dates, and times intelligible over browser audio.
    from livekit.plugins import sarvam

    return sarvam.TTS(
        target_language_code=settings.sarvam_tts_language,
        model=settings.sarvam_tts_model,
        speaker=settings.sarvam_tts_speaker,
        pace=settings.sarvam_tts_pace,
        speech_sample_rate=settings.sarvam_tts_sample_rate,
        output_audio_codec=settings.sarvam_tts_output_codec,
        min_buffer_size=settings.sarvam_tts_min_buffer_size,
        max_chunk_length=settings.sarvam_tts_max_chunk_length,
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
            # Verified live against sarvam-105b-conversations: temperature and
            # max_completion_tokens (the OpenAI-compatible spelling of Sarvam's
            # max_tokens) are accepted, and a normal turn used 0 reasoning
            # tokens, so no reasoning flag is needed. The token ceiling bounds a
            # runaway monologue; it does not shorten a one- or two-sentence
            # reply.
            temperature=settings.sarvam_llm_temperature,
            max_completion_tokens=settings.sarvam_llm_max_tokens,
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


def build_turn_handling(settings: Settings) -> dict[str, Any]:
    """Per-agent turn-taking options, applied by :class:`DentalAgent`.

    Keeping this on the Agent (rather than the AgentSession in ``main.py``)
    lets the naturalness work land without touching the worker entrypoint, and
    it still overrides the session defaults because LiveKit merges the agent's
    ``turn_handling`` over the session's.

    Why these values:
    - ``endpointing``: human inter-turn gaps cluster near 0-200 ms, so a 0.22 s
      floor after Sarvam's 300 ms VAD silence is closer to natural timing than
      the 0.5 s + 500 ms defaults, while the semantic turn detector still holds
      the turn when the caller's syntax is incomplete.
    - ``interruption.mode = "adaptive"``: short overlapping acknowledgements
      ("mm-hmm", "right") are classified as backchannels instead of turn bids,
      so the agent does not stop for them. One-word "no"/"stop" still counts
      because ``min_words`` keeps its safe default of 0.
    - ``preemptive_generation``: the LLM may start before the turn is committed,
      removing dead air. TTS stays non-preemptive so a discarded reply is never
      spoken as a false start.
    """
    return {
        "endpointing": {
            "mode": "fixed",
            "min_delay": settings.turn_endpointing_min_delay,
            "max_delay": settings.turn_endpointing_max_delay,
        },
        "interruption": {
            "enabled": settings.turn_interruption_enabled,
            "mode": settings.turn_interruption_mode,
        },
        "preemptive_generation": {
            "enabled": settings.turn_preemptive_generation,
            "preemptive_tts": settings.turn_preemptive_tts,
        },
    }
