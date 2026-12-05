"""Regression tests for per-event-loop metrics pools.

LiveKit's threaded job executor (the Windows path) runs every job in a thread
with its own event loop and closes that loop when the job ends. These tests are
keyless: they replace asyncpg with a fake that, like the real pool, refuses to
be used from a loop other than the one that created it.

Before the fix a module-global pool was reused across loops, so the second call
never persisted its row. Each test asserts both that the second call persisted
and that each loop got its own pool.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from agent import metrics


class _FakePool:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.executed: list[tuple] = []
        self.terminated = False

    async def execute(self, query: str, *args: object) -> None:
        # This is what a real asyncpg pool does once its loop is gone.
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("pool is bound to a different event loop")
        self.executed.append((query, args))

    def terminate(self) -> None:
        self.terminated = True


@pytest.fixture
def fake_metrics(monkeypatch: pytest.MonkeyPatch) -> list[_FakePool]:
    pools: list[_FakePool] = []
    pools_lock = threading.Lock()

    async def fake_create_pool(_dsn: str, **_kwargs: object) -> _FakePool:
        pool = _FakePool(asyncio.get_running_loop())
        with pools_lock:
            pools.append(pool)
        return pool

    monkeypatch.setattr(metrics, "_disabled", False)
    monkeypatch.setattr(
        metrics,
        "get_settings",
        lambda: SimpleNamespace(
            metrics_enabled=True,
            asyncpg_dsn="postgresql://metrics.test/db",
        ),
    )
    monkeypatch.setattr(metrics.asyncpg, "create_pool", fake_create_pool)
    return pools


def _start_call_thread(
    call_id: str,
    *,
    barrier: threading.Barrier | None = None,
    errors: list[BaseException] | None = None,
) -> threading.Thread:
    errors = errors if errors is not None else []

    async def run() -> None:
        if barrier is not None:
            # Keep both job loops alive at the same time, as warmed LiveKit
            # threads do.
            barrier.wait(timeout=5)
        await metrics.start_call(call_id)

    def target() -> None:
        try:
            asyncio.run(run())
        except BaseException as exc:  # noqa: BLE001 - surfaced by the caller
            errors.append(exc)

    thread = threading.Thread(target=target, name=f"job-{call_id}")
    thread.start()
    return thread


def _join(thread: threading.Thread, errors: list[BaseException]) -> None:
    thread.join(timeout=10)
    assert not thread.is_alive(), f"metrics call hung in {thread.name}"
    assert not errors, errors


def _run_in_new_loop(call_id: str) -> None:
    errors: list[BaseException] = []
    _join(_start_call_thread(call_id, errors=errors), errors)


def test_sequential_job_threads_get_isolated_pools(fake_metrics: list[_FakePool]) -> None:
    _run_in_new_loop("call-a")
    _run_in_new_loop("call-b")

    assert len(fake_metrics) == 2, "each event loop must create its own pool"
    assert all(pool.executed for pool in fake_metrics), (
        "a call was dropped instead of persisting on its own loop"
    )
    assert fake_metrics[0].terminated, "the first job's pool should be cleaned up"
    assert all("INSERT INTO calls" in pool.executed[0][0] for pool in fake_metrics)


def test_concurrent_job_threads_get_isolated_pools(fake_metrics: list[_FakePool]) -> None:
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []
    threads = [
        _start_call_thread(call_id, barrier=barrier, errors=errors)
        for call_id in ("call-a", "call-b")
    ]
    for thread in threads:
        _join(thread, errors)

    assert len(fake_metrics) == 2
    assert all(pool.executed for pool in fake_metrics)


def test_one_event_loop_still_pools_writes(fake_metrics: list[_FakePool]) -> None:
    async def run() -> None:
        await metrics.start_call("call-a")
        await metrics.start_call("call-b")

    asyncio.run(run())

    assert len(fake_metrics) == 1, "writes in the same loop should share a pool"
    assert len(fake_metrics[0].executed) == 2
