"""Worker call admission and provider-exhaustion fallback tests.

``WorkerCallLimiter`` uses a ``threading.BoundedSemaphore`` because LiveKit's
thread job executor (the Windows default) runs each job in its own thread with
its own event loop; these tests prove the limit, the bounded wait/bypass, and
the idempotent release without starting a worker.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from agent.main import (
    PROVIDER_EXHAUSTION_FALLBACK_TEXT,
    ProviderExhaustionFallback,
    WorkerCallLimiter,
    provider_retries_exhausted,
)


def _provider_error(kind: str, *, recoverable: bool) -> Any:
    return SimpleNamespace(type=kind, recoverable=recoverable)


async def test_worker_limiter_enforces_limit_and_releases() -> None:
    limiter = WorkerCallLimiter(limit=2, wait_timeout=5.0)
    hold = asyncio.Event()
    entered: list[int] = []

    async def call(index: int) -> None:
        slot = await limiter.acquire(call_id=f"call-{index}")
        try:
            entered.append(index)
            await hold.wait()
        finally:
            await slot.release()

    tasks = [asyncio.create_task(call(index)) for index in range(3)]
    await asyncio.sleep(0.05)

    # The first two calls hold the slots; the third is waiting, not dropped.
    assert limiter.active == 2
    assert limiter.peak == 2
    assert len(entered) == 2

    hold.set()
    await asyncio.gather(*tasks)

    assert limiter.active == 0
    assert limiter.peak == 2
    assert len(entered) == 3


async def test_worker_limiter_admits_over_limit_after_wait_timeout() -> None:
    limiter = WorkerCallLimiter(limit=1, wait_timeout=0.05)

    first = await limiter.acquire(call_id="first")
    try:
        second = await limiter.acquire(call_id="second")

        # Waited out the bound, then proceeded instead of being dropped.
        assert second.acquired is False
        assert limiter.active == 2
        assert limiter.peak == 2
        await second.release()
    finally:
        await first.release()

    assert limiter.active == 0


async def test_call_slot_release_is_idempotent() -> None:
    limiter = WorkerCallLimiter(limit=1, wait_timeout=0.1)

    slot = await limiter.acquire(call_id="once")
    assert limiter.active == 1

    await slot.release()
    await slot.release()  # e.g. entrypoint error path plus shutdown callback
    assert limiter.active == 0

    # No over-release: the semaphore still admits exactly one caller.
    again = await limiter.acquire(call_id="again")
    assert again.acquired is True
    await again.release()
    assert limiter.active == 0


class _FakeSpeechHandle:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.played = False

    async def wait_for_playout(self) -> None:
        if self._fail:
            raise RuntimeError("TTS unavailable")
        self.played = True


async def test_fallback_speaks_booking_free_message_then_ends_call() -> None:
    said: list[str] = []
    handles: list[_FakeSpeechHandle] = []
    ended: list[bool] = []

    def say(text: str) -> _FakeSpeechHandle:
        said.append(text)
        handle = _FakeSpeechHandle()
        handles.append(handle)
        return handle

    fallback = ProviderExhaustionFallback(
        say=say, end_call=lambda: ended.append(True)
    )

    handled = await fallback.handle(_provider_error("llm_error", recoverable=False))

    assert handled is True
    assert said == [PROVIDER_EXHAUSTION_FALLBACK_TEXT]
    assert "Nothing has been booked or changed" in said[0]
    assert handles[0].played is True
    assert ended == [True]


async def test_fallback_logs_and_ends_without_speech_when_tts_exhausted() -> None:
    said: list[str] = []
    ended: list[bool] = []

    fallback = ProviderExhaustionFallback(
        say=lambda text: said.append(text), end_call=lambda: ended.append(True)
    )

    handled = await fallback.handle(_provider_error("tts_error", recoverable=False))

    assert handled is True
    assert said == []
    assert ended == [True]


async def test_fallback_ignores_recoverable_and_duplicate_errors() -> None:
    said: list[str] = []
    ended: list[bool] = []

    def say(text: str) -> _FakeSpeechHandle:
        said.append(text)
        return _FakeSpeechHandle()

    fallback = ProviderExhaustionFallback(say=say, end_call=lambda: ended.append(True))

    assert await fallback.handle(_provider_error("llm_error", recoverable=True)) is False
    assert await fallback.handle(_provider_error("stt_error", recoverable=False)) is True
    assert await fallback.handle(_provider_error("stt_error", recoverable=False)) is False

    assert len(said) == 1  # STT exhaustion still has TTS, so it speaks once
    assert ended == [True]


async def test_fallback_still_ends_call_if_speech_fails() -> None:
    ended: list[bool] = []

    fallback = ProviderExhaustionFallback(
        say=lambda text: _FakeSpeechHandle(fail=True),
        end_call=lambda: ended.append(True),
    )

    handled = await fallback.handle(_provider_error("llm_error", recoverable=False))

    assert handled is True
    assert ended == [True]


def test_provider_retries_exhausted_classification() -> None:
    assert provider_retries_exhausted(_provider_error("llm_error", recoverable=False))
    assert provider_retries_exhausted(_provider_error("stt_error", recoverable=False))
    assert provider_retries_exhausted(_provider_error("tts_error", recoverable=False))
    assert not provider_retries_exhausted(_provider_error("llm_error", recoverable=True))
    assert not provider_retries_exhausted(_provider_error("tool_error", recoverable=False))
    assert not provider_retries_exhausted(None)
