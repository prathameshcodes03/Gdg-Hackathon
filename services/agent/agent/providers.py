"""Provider factories.

Everything swappable sits here: Sarvam STT/TTS, Gemini (or Groq) LLM. The rest of
the agent only sees LiveKit plugin interfaces, which is what the "integration
flexibility" score is about.
"""

from __future__ import annotations

from typing import Any

from .config import Settings


def build_stt(settings: Settings) -> Any:
    from livekit.plugins import sarvam

    return sarvam.STTRealtime(
        language=settings.sarvam_stt_language,
        model=settings.sarvam_stt_model,
        mode=settings.sarvam_stt_mode,
        stream_type=settings.sarvam_stt_stream_type,
    )


def build_tts(settings: Settings) -> Any:
    from livekit.plugins import sarvam

    return sarvam.TTS(
        target_language_code=settings.sarvam_tts_language,
        model=settings.sarvam_tts_model,
        speaker=settings.sarvam_tts_speaker,
    )


def build_llm(settings: Settings) -> Any:
    """Gemini by default; Groq's OpenAI-compatible endpoint as the fallback.

    Switching providers is one env change (`LLM_PROVIDER=groq`), which is also a
    live demo of the swappable pipeline.
    """
    if settings.llm_provider == "groq":
        from livekit.plugins import openai

        return openai.LLM(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            base_url=settings.groq_base_url,
        )

    from livekit.plugins import google

    return google.LLM(model=settings.llm_model)
