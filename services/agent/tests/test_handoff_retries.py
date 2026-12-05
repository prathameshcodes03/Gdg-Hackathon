"""Handoff-ticket retry policy.

Only transient failures (timeout/connection, 429, 5xx) are retried, at most
three attempts, with backoff. Other 4xx responses are final.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from agent.tools import mcp_server


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setattr(mcp_server, "HANDOFF_RETRY_BASE_SECONDS", 0.0)
    record = AsyncMock()
    monkeypatch.setattr(mcp_server, "_record", record)
    return record


async def _create_ticket() -> dict:
    return await mcp_server.create_handoff_ticket(
        "call-42", "caller_request", "Caller wants a human."
    )


@pytest.mark.asyncio
async def test_handoff_succeeds_on_third_attempt(monkeypatch):
    results = [
        {"ok": False, "status": 503, "error": "upstream unavailable"},
        {"ok": False, "status": 0, "error": "timeout: the backend did not respond"},
        {"ok": True, "status": 200, "data": {"status": "open"}},
    ]
    call = AsyncMock(side_effect=results)
    monkeypatch.setattr(mcp_server, "_call", call)

    result = await _create_ticket()

    assert result == results[-1]
    assert call.await_count == 3
    body = call.call_args.kwargs["json_body"]
    assert body == {
        "call_id": "call-42",
        "reason": "caller_request",
        "summary": "Caller wants a human.",
    }


@pytest.mark.asyncio
async def test_handoff_retries_429(monkeypatch):
    results = [
        {"ok": False, "status": 429, "error": "rate limited"},
        {"ok": True, "status": 200, "data": {"status": "open"}},
    ]
    call = AsyncMock(side_effect=results)
    monkeypatch.setattr(mcp_server, "_call", call)

    assert (await _create_ticket()) == results[-1]
    assert call.await_count == 2


@pytest.mark.asyncio
async def test_handoff_does_not_retry_other_4xx(monkeypatch):
    failure = {"ok": False, "status": 400, "error": "invalid summary"}
    call = AsyncMock(return_value=failure)
    monkeypatch.setattr(mcp_server, "_call", call)

    result = await _create_ticket()

    assert result == failure
    assert call.await_count == 1


@pytest.mark.asyncio
async def test_handoff_returns_structured_error_after_exhaustion(monkeypatch):
    failures = [
        {"ok": False, "status": 500, "error": "first"},
        {"ok": False, "status": 502, "error": "second"},
        {"ok": False, "status": 503, "error": "third"},
    ]
    call = AsyncMock(side_effect=failures)
    monkeypatch.setattr(mcp_server, "_call", call)

    result = await _create_ticket()

    assert result == failures[-1]
    assert call.await_count == mcp_server.HANDOFF_MAX_ATTEMPTS == 3
    record = mcp_server._record
    record.assert_awaited_once()
    assert record.await_args.args[3] == failures[-1]
