"""Unit tests for the search_knowledge PostgreSQL cache and ingest invalidation.

Everything here is mocked: no PostgreSQL server, Google key, or network access
is required.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from agent.tools import mcp_server  # noqa: E402
from scripts import ingest_kb  # noqa: E402

CACHED = [{"source": "pricing.md", "content": "Cleaning is INR 1200.", "score": 0.91}]
LIVE_ROWS = [
    {"source": "pricing.md", "content": "Cleaning is INR 1200.", "score": 0.91},
    {"source": "faq.md", "content": "Unrelated chunk.", "score": 0.12},
]


class _FakeEmbeddingResponse:
    status_code = 200

    def json(self) -> dict:
        return {"embedding": {"values": [0.1] * 768}}


class _FakeAsyncClient:
    """Stands in for the Gemini embedding call; no network is touched."""

    calls: list[dict] = []

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    async def __aenter__(self) -> "_FakeAsyncClient":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def post(self, *_args: object, **kwargs: object) -> _FakeEmbeddingResponse:
        self.calls.append(kwargs)
        return _FakeEmbeddingResponse()

    async def request(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("search_knowledge must not call the backend")


@pytest.fixture(autouse=True)
def _reset_counters() -> None:
    for key in mcp_server._KB_CACHE_STATS:
        mcp_server._KB_CACHE_STATS[key] = 0
    _FakeAsyncClient.calls.clear()


@pytest.fixture
def kb_env(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    pool = AsyncMock()
    monkeypatch.setattr(mcp_server, "_get_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(mcp_server, "_record", AsyncMock())
    monkeypatch.setattr(mcp_server.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("KB_CACHE_TTL_SECONDS", "900")
    return pool


@pytest.mark.asyncio
async def test_cache_hit_returns_stored_results_without_embedding(kb_env):
    kb_env.fetchrow.return_value = {"results": json.dumps(CACHED), "expired": False}

    result = await mcp_server.search_knowledge("  HOW much is Cleaning? ")

    assert result == {
        "ok": True,
        "results": CACHED,
        "threshold": mcp_server.KB_MATCH_THRESHOLD,
    }
    assert _FakeAsyncClient.calls == []
    kb_env.fetch.assert_not_awaited()
    assert mcp_server.kb_cache_stats()["hit"] == 1
    assert mcp_server.kb_cache_stats()["miss"] == 0


@pytest.mark.asyncio
async def test_cache_miss_embeds_searches_and_upserts(kb_env):
    kb_env.fetchrow.return_value = None
    kb_env.fetch.return_value = LIVE_ROWS

    result = await mcp_server.search_knowledge("  HOW much   is Cleaning? ", top_k=2)

    expected = [LIVE_ROWS[0]]
    assert result == {
        "ok": True,
        "results": expected,
        "threshold": mcp_server.KB_MATCH_THRESHOLD,
    }
    assert len(_FakeAsyncClient.calls) == 1
    assert _FakeAsyncClient.calls[0]["json"]["outputDimensionality"] == 768
    kb_env.fetch.assert_awaited_once()

    query, hash_arg, normalized, top_k, payload, ttl = kb_env.execute.call_args.args
    assert "INSERT INTO kb_query_cache" in query
    assert hash_arg == mcp_server._kb_query_key("how much is cleaning?", 2)
    assert normalized == "how much is cleaning?"
    assert top_k == 2
    assert json.loads(payload) == expected
    assert ttl == 900

    stats = mcp_server.kb_cache_stats()
    assert stats["miss"] == 1
    assert stats["write"] == 1
    assert stats["hit"] == 0


@pytest.mark.asyncio
async def test_expired_row_is_deleted_and_looked_up_live(kb_env):
    kb_env.fetchrow.return_value = {"results": json.dumps(CACHED), "expired": True}
    kb_env.fetch.return_value = LIVE_ROWS

    result = await mcp_server.search_knowledge("cleaning price")

    assert result["results"] == [LIVE_ROWS[0]]
    stats = mcp_server.kb_cache_stats()
    assert stats["expired"] == 1
    assert stats["miss"] == 1

    executed = [call.args[0] for call in kb_env.execute.call_args_list]
    assert any("DELETE FROM kb_query_cache WHERE query_hash" in sql for sql in executed)
    assert any("INSERT INTO kb_query_cache" in sql for sql in executed)


@pytest.mark.asyncio
async def test_cache_lookup_failure_falls_back_to_live_search(kb_env):
    kb_env.fetchrow.side_effect = RuntimeError("cache table unavailable")
    kb_env.fetch.return_value = LIVE_ROWS

    result = await mcp_server.search_knowledge("cleaning price")

    assert result["results"] == [LIVE_ROWS[0]]
    assert len(_FakeAsyncClient.calls) == 1
    kb_env.fetch.assert_awaited_once()
    assert mcp_server.kb_cache_stats()["error"] == 1


# ── Ingest invalidation ────────────────────────────────────────────
class _FakeTransaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeConnection:
    def __init__(self) -> None:
        self.executions: list[tuple[str, str]] = []

    async def fetchval(self, _query: str) -> str:
        return "vector(4)"

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction()

    async def executemany(self, query: str, _payload: list[tuple]) -> None:
        self.executions.append(("executemany", query))

    async def execute(self, query: str, *_args: object) -> str:
        self.executions.append(("execute", query))
        if query == ingest_kb._CACHE_INVALIDATE_SQL:
            return "DELETE 7"
        return "DELETE 0"


class _FakeAcquire:
    def __init__(self, connection: _FakeConnection) -> None:
        self.connection = connection

    async def __aenter__(self) -> _FakeConnection:
        return self.connection

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakePool:
    def __init__(self, connection: _FakeConnection) -> None:
        self.connection = connection

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.connection)


@pytest.mark.asyncio
async def test_publish_kb_clears_query_cache_after_commit():
    connection = _FakeConnection()
    upserted, pruned = await ingest_kb.publish_kb(
        _FakePool(connection),
        [("clinic.md", 0, "hello")],
        [[1.0, 0.0, 0.0, 0.0]],
        ["clinic.md"],
        4,
    )

    assert (upserted, pruned) == (1, 0)
    kinds = [query for _, query in connection.executions]
    upsert_index = next(
        index for index, query in enumerate(kinds) if "INSERT INTO kb_chunks" in query
    )
    invalidate_index = next(
        index
        for index, query in enumerate(kinds)
        if query == ingest_kb._CACHE_INVALIDATE_SQL
    )
    assert invalidate_index > upsert_index


@pytest.mark.asyncio
async def test_publish_kb_survives_missing_cache_table():
    class _MissingCacheConnection(_FakeConnection):
        async def execute(self, query: str, *args: object) -> str:
            if query == ingest_kb._CACHE_INVALIDATE_SQL:
                raise RuntimeError("relation \"kb_query_cache\" does not exist")
            return await super().execute(query, *args)

    upserted, pruned = await ingest_kb.publish_kb(
        _FakePool(_MissingCacheConnection()),
        [("clinic.md", 0, "hello")],
        [[1.0, 0.0, 0.0, 0.0]],
        ["clinic.md"],
        4,
    )

    assert (upserted, pruned) == (1, 0)
