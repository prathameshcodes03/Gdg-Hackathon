"""Provider retry/backoff tests with fake LiveKit LLM and TTS streams.

The wrappers only inject ``RetryingAPIConnectOptions``; the retry loop itself is
LiveKit 1.9.1's own ``LLMStream`` / ``ChunkedStream`` machinery. These tests
therefore exercise the real production retry path without any network or
provider credentials: a fake stream raises ``APIStatusError``/``APITimeoutError``
on the first attempt(s) and succeeds on a later one.
"""

from __future__ import annotations

from typing import Any

import pytest
from livekit.agents import llm, stt, tts
from livekit.agents._exceptions import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
)
from livekit.agents.types import APIConnectOptions, DEFAULT_API_CONNECT_OPTIONS

from agent.providers import (
    RetryPolicy,
    RetryingAPIConnectOptions,
    RetryingLLM,
    RetryingSTT,
    RetryingTTS,
    with_retries,
)

_ENV_KNOBS = (
    "PROVIDER_MAX_RETRIES",
    "PROVIDER_RETRY_BASE_SECONDS",
    "PROVIDER_RETRY_MAX_SECONDS",
    "PROVIDER_RETRY_JITTER",
)

# No sleeping in tests; the retry decisions and attempt counts are what matter.
FAST = RetryPolicy(max_retries=2, base_seconds=0.0, max_seconds=0.0, jitter=0.0)


def _raise_for(outcome: str) -> None:
    if outcome == "429":
        raise APIStatusError("rate limited", status_code=429)
    if outcome == "503":
        raise APIStatusError("service unavailable", status_code=503)
    if outcome == "401":
        raise APIStatusError("unauthorized", status_code=401)
    if outcome == "timeout":
        raise APITimeoutError("request timed out")
    raise AssertionError(f"unexpected fake outcome {outcome!r}")


class _FakeLLMStream(llm.LLMStream):
    def __init__(
        self,
        owner: "_FakeLLM",
        *,
        chat_ctx: llm.ChatContext,
        tools: list[Any],
        conn_options: APIConnectOptions,
        outcomes: list[str],
    ) -> None:
        super().__init__(
            llm=owner, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options
        )
        self._outcomes = list(outcomes)
        self.attempts = 0

    async def _run(self) -> None:
        self.attempts += 1
        outcome = self._outcomes.pop(0) if self._outcomes else "ok"
        if outcome == "ok":
            self._event_ch.send_nowait(
                llm.ChatChunk(
                    id="chunk-1",
                    delta=llm.ChoiceDelta(content="hello"),
                )
            )
            return
        _raise_for(outcome)


class _FakeLLM(llm.LLM):
    def __init__(self, outcomes: list[str]) -> None:
        super().__init__()
        self._outcomes = list(outcomes)
        self.streams: list[_FakeLLMStream] = []
        self.received_conn_options: list[APIConnectOptions] = []

    @property
    def model(self) -> str:
        return "fake-llm"

    @property
    def provider(self) -> str:
        return "fake"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[Any] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        **_kwargs: Any,
    ) -> llm.LLMStream:
        self.received_conn_options.append(conn_options)
        stream = _FakeLLMStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
            outcomes=self._outcomes,
        )
        self.streams.append(stream)
        return stream


async def _collect_llm(stream: llm.LLMStream) -> list[llm.ChatChunk]:
    chunks: list[llm.ChatChunk] = []
    async with stream:
        async for chunk in stream:
            chunks.append(chunk)
    return chunks


@pytest.mark.parametrize("failure", ["429", "503", "timeout"])
async def test_llm_retries_transient_failure_then_succeeds(failure: str) -> None:
    fake = _FakeLLM([failure, "ok"])
    wrapped = RetryingLLM(fake, policy=FAST)
    errors: list[Any] = []
    wrapped.on("error", errors.append)

    chunks = await _collect_llm(wrapped.chat(chat_ctx=llm.ChatContext()))

    assert "".join(chunk.delta.content or "" for chunk in chunks) == "hello"
    assert fake.streams[0].attempts == 2
    # Exactly one recoverable error was forwarded (the failed first attempt).
    assert len(errors) == 1
    assert errors[0].recoverable is True
    injected = fake.received_conn_options[0]
    assert isinstance(injected, RetryingAPIConnectOptions)
    assert injected.max_retry == 2


async def test_llm_429_exhaustion_stops_after_two_retries() -> None:
    fake = _FakeLLM(["429", "429", "429"])
    wrapped = RetryingLLM(fake, policy=FAST)
    errors: list[Any] = []
    wrapped.on("error", errors.append)

    with pytest.raises(APIConnectionError):
        await _collect_llm(wrapped.chat(chat_ctx=llm.ChatContext()))

    assert fake.streams[0].attempts == 3  # initial + 2 retries
    assert errors[-1].recoverable is False
    assert sum(1 for error in errors if error.recoverable) == 2


async def test_llm_non_retryable_4xx_propagates_immediately() -> None:
    fake = _FakeLLM(["401"])
    wrapped = RetryingLLM(fake, policy=FAST)

    with pytest.raises(APIStatusError) as excinfo:
        await _collect_llm(wrapped.chat(chat_ctx=llm.ChatContext()))

    assert excinfo.value.status_code == 401
    assert fake.streams[0].attempts == 1


class _FakeChunkedStream(tts.ChunkedStream):
    def __init__(
        self,
        owner: "_FakeTTS",
        *,
        input_text: str,
        conn_options: APIConnectOptions,
        outcomes: list[str],
    ) -> None:
        super().__init__(
            tts=owner, input_text=input_text, conn_options=conn_options
        )
        self._outcomes = list(outcomes)
        self.attempts = 0

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        self.attempts += 1
        outcome = self._outcomes.pop(0) if self._outcomes else "ok"
        if outcome != "ok":
            _raise_for(outcome)
        output_emitter.initialize(
            request_id="tts-request-1",
            sample_rate=16000,
            num_channels=1,
            mime_type="audio/pcm",
            stream=False,
        )
        # 100 ms of silence; enough for the framework to count pushed audio.
        output_emitter.push(b"\x00\x00" * 1600)
        output_emitter.flush()


class _FakeTTS(tts.TTS):
    def __init__(self, outcomes: list[str]) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=16000,
            num_channels=1,
        )
        self._outcomes = list(outcomes)
        self.streams: list[_FakeChunkedStream] = []
        self.received_conn_options: list[APIConnectOptions] = []

    @property
    def model(self) -> str:
        return "fake-tts"

    @property
    def provider(self) -> str:
        return "fake"

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        self.received_conn_options.append(conn_options)
        stream = _FakeChunkedStream(
            self,
            input_text=text,
            conn_options=conn_options,
            outcomes=self._outcomes,
        )
        self.streams.append(stream)
        return stream


async def test_tts_retries_transient_failure_then_succeeds() -> None:
    fake = _FakeTTS(["429", "ok"])
    wrapped = RetryingTTS(fake, policy=FAST)
    errors: list[Any] = []
    wrapped.on("error", errors.append)

    frames = []
    async with wrapped.synthesize("hello") as stream:
        async for event in stream:
            frames.append(event.frame)

    assert frames
    assert fake.streams[0].attempts == 2
    assert len(errors) == 1
    assert errors[0].recoverable is True
    injected = fake.received_conn_options[0]
    assert isinstance(injected, RetryingAPIConnectOptions)
    assert injected.max_retry == 2


async def test_tts_429_exhaustion_reports_unrecoverable_error() -> None:
    fake = _FakeTTS(["429", "429", "429"])
    wrapped = RetryingTTS(fake, policy=FAST)
    errors: list[Any] = []
    wrapped.on("error", errors.append)

    with pytest.raises(APIStatusError):
        async with wrapped.synthesize("hi") as stream:
            async for _event in stream:
                pass

    assert fake.streams[0].attempts == 3
    assert errors[-1].recoverable is False


def test_retry_policy_defaults_are_two_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_KNOBS:
        monkeypatch.delenv(name, raising=False)

    policy = RetryPolicy.from_env()

    assert policy.max_retries == 2
    assert policy.base_seconds == 0.5
    assert policy.max_seconds == 8.0
    assert policy.jitter == 0.25


def test_connect_options_apply_exponential_backoff_with_jitter() -> None:
    policy = RetryPolicy(max_retries=2, base_seconds=1.0, max_seconds=4.0, jitter=0.25)
    base = APIConnectOptions(
        max_retry=3, retry_interval=2.0, timeout=7.0, liveness_timeout=5.0
    )

    options = policy.connect_options(base)

    assert isinstance(options, RetryingAPIConnectOptions)
    assert options.max_retry == 2
    # Caller timeouts stay authoritative.
    assert options.timeout == 7.0
    assert options.liveness_timeout == 5.0
    for attempt, center in ((0, 1.0), (1, 2.0), (5, 4.0)):
        for _ in range(100):
            delay = options._interval_for_retry(attempt)
            assert center * 0.75 <= delay <= center * 1.25


def test_explicit_zero_retries_is_preserved() -> None:
    policy = RetryPolicy(max_retries=2)

    options = policy.connect_options(APIConnectOptions(max_retry=0))

    assert options.max_retry == 0


class _FakeSTT(stt.STT):
    """Minimal concrete STT; the wrapper must satisfy the ABC's private hook."""

    def __init__(self) -> None:
        super().__init__(
            capabilities=stt.STTCapabilities(streaming=False, interim_results=False)
        )

    async def _recognize_impl(
        self,
        buffer: stt.AudioBuffer,
        *,
        language: Any = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        raise AssertionError("not used by this test")

    def stream(
        self,
        *,
        language: Any = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.RecognizeStream:
        raise AssertionError("not used by this test")


def test_with_retries_dispatches_and_is_idempotent() -> None:
    fake_llm = _FakeLLM([])
    wrapped_llm = with_retries(fake_llm, policy=FAST)
    assert isinstance(wrapped_llm, RetryingLLM)
    assert with_retries(wrapped_llm, policy=FAST) is wrapped_llm

    fake_tts = _FakeTTS([])
    wrapped_tts = with_retries(fake_tts, policy=FAST)
    assert isinstance(wrapped_tts, RetryingTTS)
    assert with_retries(wrapped_tts, policy=FAST) is wrapped_tts

    fake_stt = _FakeSTT()
    wrapped_stt = with_retries(fake_stt, policy=FAST)
    assert isinstance(wrapped_stt, RetryingSTT)
    assert wrapped_stt.capabilities is fake_stt.capabilities
    assert wrapped_stt.label == fake_stt.label
    assert with_retries(wrapped_stt, policy=FAST) is wrapped_stt
