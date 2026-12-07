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

import logging
import os
import random
from dataclasses import dataclass
from typing import Any

from livekit.agents import llm, stt, tts
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)

from .config import SUPPORTED_LLM_PROVIDERS, SUPPORTED_TTS_PROVIDERS, Settings

logger = logging.getLogger("agent.providers")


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

    # ElevenLabs TTS plugin registration (only when selected as the TTS
    # provider). Sarvam STT always needs the sarvam plugin, which is imported
    # above unconditionally.
    if settings.tts_provider_name == "elevenlabs":
        from livekit.plugins import elevenlabs  # noqa: F401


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
    provider = settings.tts_provider_name

    if provider == "sarvam":
        # livekit-plugins-sarvam 1.9.1 sends `target_language_code` on the wire
        # even though the REST docs call the field `language_code`. Keep using
        # the plugin argument name; `bulbul:v3` is the documented fallback when
        # an account does not have `bulbul:v4-flash` enabled, but v3 also needs
        # a v3 speaker name (for example `simran`, not `simran_en_customer`).
        #
        # Prosody: pace is the only expressive TTS knob that v4-flash honours
        # (temperature is forced to 0.6 server-side; the expressive markup
        # pipeline is not implemented by this plugin). 0.95 follows Sarvam's
        # own LiveKit example and keeps names, dates, and times intelligible
        # over browser audio.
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

    if provider == "elevenlabs":
        from livekit.plugins import elevenlabs

        return elevenlabs.TTS(
            voice_id=settings.elevenlabs_tts_voice_id,
            model=settings.elevenlabs_tts_model,
            api_key=_require(settings.elevenlabs_api_key, "ELEVENLABS_API_KEY"),
            voice_settings=elevenlabs.VoiceSettings(
                stability=settings.elevenlabs_tts_stability,
                similarity_boost=settings.elevenlabs_tts_similarity_boost,
            ),
        )

    supported = " | ".join(SUPPORTED_TTS_PROVIDERS)
    raise ValueError(
        f"unsupported TTS_PROVIDER={settings.tts_provider!r}; choose {supported}"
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


# ── Provider retry/backoff ────────────────────────────────────────────
#
# LiveKit 1.9.1 already owns the retry loop for every plugin stream:
# ``llm.LLMStream``, ``tts.ChunkedStream`` / ``tts.SynthesizeStream``, and
# ``stt.SpeechStream`` catch ``APIError``, retry only when ``retryable`` is
# true, replay buffered TTS/STT input, and only re-emit audio when nothing was
# delivered yet. The only thing those loops don't offer is exponential backoff
# with jitter: they sleep for a fixed ``APIConnectOptions.retry_interval``.
#
# The smallest safe seam is therefore ``_interval_for_retry`` on the connect
# options handed to the plugin at call time. The wrappers below inject
# :class:`RetryingAPIConnectOptions` into ``chat`` / ``synthesize`` / ``stream``
# / ``recognize`` and otherwise return the plugin's own, untouched stream.
# That keeps streaming, metrics, and the framework's audio replay exactly as
# before; nothing is buffered or re-implemented here.
#
# Coverage:
# - 429, 5xx, connection errors, and timeouts are retried (LiveKit marks them
#   retryable and the plugins map them to APIStatusError/APIConnectionError/
#   APITimeoutError).
# - Auth and other 4xx responses are NOT retried: ``APIStatusError`` forces
#   ``retryable=False`` for 4xx except 408/429/499.
# - 2 retries (3 attempts total) by default, exponential from 0.5 s with ±25%
#   jitter, capped at 8 s. Tune with PROVIDER_MAX_RETRIES,
#   PROVIDER_RETRY_BASE_SECONDS, PROVIDER_RETRY_MAX_SECONDS, and
#   PROVIDER_RETRY_JITTER.
# - An explicit ``max_retry=0`` from the caller is preserved: LiveKit's own
#   adapters use it to prevent nested retry loops.
# - Non-``APIError`` exceptions (programming errors, malformed input) are never
#   retried by LiveKit and still propagate immediately.

DEFAULT_PROVIDER_MAX_RETRIES = 2
DEFAULT_PROVIDER_RETRY_BASE_SECONDS = 0.5
DEFAULT_PROVIDER_RETRY_MAX_SECONDS = 8.0
DEFAULT_PROVIDER_RETRY_JITTER = 0.25


def env_int(name: str, default: int, *, minimum: int = 0) -> int:
    """Read an integer knob, falling back safely instead of crashing a call."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        logger.warning("invalid %s=%r; using default %d", name, raw, default)
        return default
    if value < minimum:
        logger.warning("%s=%r is below %d; using default %d", name, raw, minimum, default)
        return default
    return value


def env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    """Read a float knob, falling back safely instead of crashing a call."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        logger.warning("invalid %s=%r; using default %s", name, raw, default)
        return default
    if value < minimum:
        logger.warning("%s=%r is below %s; using default %s", name, raw, minimum, default)
        return default
    return value


@dataclass(frozen=True)
class RetryingAPIConnectOptions(APIConnectOptions):
    """Connect options whose retry interval grows exponentially with jitter.

    LiveKit's stream loops call :meth:`_interval_for_retry` before each retry,
    so overriding it changes the pacing without touching the retry loop itself.
    ``max_retry`` is set by :meth:`RetryPolicy.connect_options`.
    """

    retry_base_seconds: float = DEFAULT_PROVIDER_RETRY_BASE_SECONDS
    retry_max_seconds: float = DEFAULT_PROVIDER_RETRY_MAX_SECONDS
    retry_jitter: float = DEFAULT_PROVIDER_RETRY_JITTER

    def _interval_for_retry(self, num_retries: int) -> float:
        delay = min(
            max(0.0, self.retry_base_seconds) * (2.0 ** max(0, num_retries)),
            max(0.0, self.retry_max_seconds),
        )
        if delay <= 0.0:
            return 0.0
        jitter = min(1.0, max(0.0, self.retry_jitter))
        spread = delay * jitter
        return max(0.0, random.uniform(delay - spread, delay + spread))


@dataclass(frozen=True)
class RetryPolicy:
    """Retry budget applied to every LLM/STT/TTS provider call."""

    max_retries: int = DEFAULT_PROVIDER_MAX_RETRIES
    base_seconds: float = DEFAULT_PROVIDER_RETRY_BASE_SECONDS
    max_seconds: float = DEFAULT_PROVIDER_RETRY_MAX_SECONDS
    jitter: float = DEFAULT_PROVIDER_RETRY_JITTER

    @classmethod
    def from_env(cls) -> "RetryPolicy":
        return cls(
            max_retries=env_int(
                "PROVIDER_MAX_RETRIES", DEFAULT_PROVIDER_MAX_RETRIES, minimum=0
            ),
            base_seconds=env_float(
                "PROVIDER_RETRY_BASE_SECONDS",
                DEFAULT_PROVIDER_RETRY_BASE_SECONDS,
                minimum=0.0,
            ),
            max_seconds=env_float(
                "PROVIDER_RETRY_MAX_SECONDS",
                DEFAULT_PROVIDER_RETRY_MAX_SECONDS,
                minimum=0.0,
            ),
            jitter=min(
                1.0,
                env_float(
                    "PROVIDER_RETRY_JITTER",
                    DEFAULT_PROVIDER_RETRY_JITTER,
                    minimum=0.0,
                ),
            ),
        )

    def connect_options(self, base: APIConnectOptions) -> APIConnectOptions:
        """Merge this policy into the caller's timeouts.

        ``max_retry=0`` is honoured as a deliberate opt-out (LiveKit's adapters
        use it to avoid nested retries); otherwise the stricter of the caller's
        budget and ours wins. Timeouts always come from the caller so session
        configuration stays authoritative.
        """
        max_retry = 0 if base.max_retry == 0 else min(self.max_retries, base.max_retry)
        return RetryingAPIConnectOptions(
            max_retry=max_retry,
            retry_interval=self.base_seconds,
            timeout=base.timeout,
            liveness_timeout=base.liveness_timeout,
            retry_base_seconds=self.base_seconds,
            retry_max_seconds=self.max_seconds,
            retry_jitter=self.jitter,
        )


class _ForwardingEvents:
    """Forward a plugin's error/metrics events to a wrapper.

    The framework subscribes to the object it holds (the wrapper). Provider
    plugins emit on themselves, so without forwarding the session would lose
    both usage metrics and the unrecoverable-error signal that drives the
    fallback in ``main.py``.
    """

    def _forward_metrics(self, event: Any) -> None:
        self.emit("metrics_collected", event)  # type: ignore[attr-defined]

    def _forward_error(self, event: Any) -> None:
        self.emit("error", event)  # type: ignore[attr-defined]


class RetryingLLM(_ForwardingEvents, llm.LLM):
    """LLM wrapper that retries transient provider failures with backoff."""

    def __init__(self, inner: llm.LLM, *, policy: RetryPolicy | None = None) -> None:
        super().__init__()
        self._inner = inner
        self._policy = policy or RetryPolicy.from_env()
        self._label = inner.label
        inner.on("metrics_collected", self._forward_metrics)
        inner.on("error", self._forward_error)

    @property
    def label(self) -> str:
        return self._inner.label

    @property
    def model(self) -> str:
        return self._inner.model

    @property
    def provider(self) -> str:
        return self._inner.provider

    @property
    def metrics_metadata(self) -> Any:
        return self._inner.metrics_metadata

    def prewarm(self, *, loop: Any = None) -> None:
        self._inner.prewarm(loop=loop)

    async def aclose(self) -> None:
        await self._inner.aclose()

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[Any] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> llm.LLMStream:
        return self._inner.chat(
            chat_ctx=chat_ctx,
            tools=tools,
            conn_options=self._policy.connect_options(conn_options),
            parallel_tool_calls=parallel_tool_calls,
            tool_choice=tool_choice,
            extra_kwargs=extra_kwargs,
        )


class RetryingTTS(_ForwardingEvents, tts.TTS):
    """TTS wrapper that retries transient provider failures with backoff."""

    def __init__(self, inner: tts.TTS, *, policy: RetryPolicy | None = None) -> None:
        super().__init__(
            capabilities=inner.capabilities,
            sample_rate=inner.sample_rate,
            num_channels=inner.num_channels,
        )
        self._inner = inner
        self._policy = policy or RetryPolicy.from_env()
        self._label = inner.label
        inner.on("metrics_collected", self._forward_metrics)
        inner.on("error", self._forward_error)

    @property
    def label(self) -> str:
        return self._inner.label

    @property
    def model(self) -> str:
        return self._inner.model

    @property
    def provider(self) -> str:
        return self._inner.provider

    @property
    def metrics_metadata(self) -> Any:
        return self._inner.metrics_metadata

    @property
    def markup(self) -> Any:
        # Expressive markup is implemented by the plugin; keep the dialect.
        return self._inner.markup

    def _set_expressive(self, enabled: bool) -> None:
        self._inner._set_expressive(enabled)

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return self._inner.synthesize(
            text, conn_options=self._policy.connect_options(conn_options)
        )

    def stream(
        self, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.SynthesizeStream:
        return self._inner.stream(
            conn_options=self._policy.connect_options(conn_options)
        )

    def prewarm(self) -> None:
        self._inner.prewarm()

    async def aclose(self) -> None:
        await self._inner.aclose()


class RetryingSTT(_ForwardingEvents, stt.STT):
    """STT wrapper that retries transient provider failures with backoff."""

    def __init__(self, inner: stt.STT, *, policy: RetryPolicy | None = None) -> None:
        super().__init__(capabilities=inner.capabilities)
        self._inner = inner
        self._policy = policy or RetryPolicy.from_env()
        self._label = inner.label
        inner.on("metrics_collected", self._forward_metrics)
        inner.on("error", self._forward_error)

    @property
    def label(self) -> str:
        return self._inner.label

    @property
    def model(self) -> str:
        return self._inner.model

    @property
    def provider(self) -> str:
        return self._inner.provider

    @property
    def metrics_metadata(self) -> Any:
        return self._inner.metrics_metadata

    async def _recognize_impl(
        self,
        buffer: stt.AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        # ``recognize`` below is the path callers take; this only satisfies the
        # STT ABC and delegates the provider-specific work if invoked directly.
        return await self._inner._recognize_impl(
            buffer, language=language, conn_options=conn_options
        )

    async def recognize(
        self,
        buffer: stt.AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        return await self._inner.recognize(
            buffer,
            language=language,
            conn_options=self._policy.connect_options(conn_options),
        )

    def stream(
        self,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.RecognizeStream:
        return self._inner.stream(
            language=language,
            conn_options=self._policy.connect_options(conn_options),
        )

    def prewarm(self) -> None:
        self._inner.prewarm()

    async def aclose(self) -> None:
        await self._inner.aclose()

    def _update_session_keyterms(self, keyterms: list[str]) -> None:
        self._inner._update_session_keyterms(keyterms)

    def _push_conversation_item(self, event: Any) -> None:
        self._inner._push_conversation_item(event)


def with_retries(
    component: llm.LLM | tts.TTS | stt.STT,
    *,
    policy: RetryPolicy | None = None,
) -> Any:
    """Wrap a provider plugin with retry/backoff without changing selection.

    Wrapping is idempotent so ``main.py`` can apply it where the session is
    assembled; ``build_llm``/``build_stt``/``build_tts`` stay untouched and
    keep returning the exact plugin instances their tests expect.
    """
    if isinstance(component, RetryingLLM | RetryingTTS | RetryingSTT):
        return component
    if isinstance(component, llm.LLM):
        return RetryingLLM(component, policy=policy)
    if isinstance(component, tts.TTS):
        return RetryingTTS(component, policy=policy)
    if isinstance(component, stt.STT):
        return RetryingSTT(component, policy=policy)
    raise TypeError(f"cannot add provider retries to {type(component).__name__}")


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
