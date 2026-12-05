"""Focused tests for the knowledge-base ingest pipeline.

The unit tests are offline and deterministic. The publish test is opt-in and
uses a real PostgreSQL/pgvector database, for example:

    docker run --rm -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg18
    INGEST_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres \
        python -m pytest tests/test_ingest_kb.py -q
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from scripts import ingest_kb  # noqa: E402

_TEST_DSN = os.environ.get("INGEST_TEST_DATABASE_URL", "").strip()


def test_long_paragraph_terminates_and_covers_the_tail() -> None:
    paragraph = "".join(chr(ord("a") + index % 26) for index in range(5000))

    chunks = ingest_kb.chunk_text(paragraph, size=600, overlap=80)

    # floor((5000 - 600) / (600 - 80)) + 2 starts; a non-advancing tail loop
    # would never finish and would append the last overlap forever.
    assert len(chunks) == 10
    assert all(len(chunk) <= 600 for chunk in chunks)
    assert chunks[0] == paragraph[:600]
    assert paragraph.endswith(chunks[-1])


def test_oversized_paragraph_does_not_repeat_the_buffered_chunk() -> None:
    short = "A" * 120
    long = "B" * 1200

    chunks = ingest_kb.chunk_text(f"{short}\n\n{long}", size=600, overlap=80)

    assert chunks == [short, long[:600], long[520:1120], long[1040:1200]]
    assert chunks.count(short) == 1
    assert all("A" not in chunk for chunk in chunks[1:])


def test_short_paragraphs_are_packed_together() -> None:
    assert ingest_kb.chunk_text("one\n\ntwo", size=100, overlap=10) == ["one\n\ntwo"]


@pytest.mark.parametrize(
    ("size", "overlap"),
    [(0, 0), (-1, 0), (600, -1), (600, 600), (600, 700)],
)
def test_chunk_text_rejects_invalid_size_and_overlap(size: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        ingest_kb.chunk_text("text", size=size, overlap=overlap)


def test_stub_embedding_is_deterministic_and_unit_length() -> None:
    first = ingest_kb.stub_embedding("hello", 768)
    second = ingest_kb.stub_embedding("hello", 768)

    assert first == second
    assert len(first) == 768
    assert abs(sum(value * value for value in first) - 1.0) < 1e-9


async def test_embed_all_rejects_a_missing_vector() -> None:
    async def embedder(text: str) -> list[float] | None:
        return None if text == "missing" else [0.0] * 4

    with pytest.raises(ingest_kb.IngestError, match="no vector"):
        await ingest_kb.embed_all(
            [("a.md", 0, "ok"), ("a.md", 1, "missing")], embedder, 4
        )


async def test_embed_all_rejects_the_wrong_dimension() -> None:
    async def embedder(text: str) -> list[float]:
        return [0.0] * 767

    with pytest.raises(ingest_kb.IngestError, match="767 dimensions"):
        await ingest_kb.embed_all([("a.md", 0, "text")], embedder, 768)


def test_collect_chunks_keeps_empty_files_as_managed_sources(tmp_path: Path) -> None:
    populated = tmp_path / "a.md"
    emptied = tmp_path / "empty.md"
    populated.write_text("hello", encoding="utf-8")
    emptied.write_text("", encoding="utf-8")

    rows, sources = ingest_kb.collect_chunks([populated, emptied])

    assert rows == [("a.md", 0, "hello")]
    assert sources == ["a.md", "empty.md"]


@pytest.mark.skipif(
    not _TEST_DSN,
    reason="set INGEST_TEST_DATABASE_URL to run the pgvector publish test",
)
async def test_publish_is_atomic_and_prunes_only_managed_sources() -> None:
    schema = f"ingest_test_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(_TEST_DSN)
    try:
        await admin.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await admin.execute(f'CREATE SCHEMA "{schema}"')
        await admin.execute(
            f'CREATE TABLE "{schema}".kb_chunks ('
            "id bigserial PRIMARY KEY, "
            "source text NOT NULL, "
            "chunk_index int NOT NULL, "
            "content text NOT NULL, "
            "embedding vector(4) NOT NULL, "
            "updated_at timestamptz NOT NULL DEFAULT now(), "
            "UNIQUE (source, chunk_index))"
        )
        await admin.execute(
            f'CREATE FUNCTION "{schema}".fail_on_boom() RETURNS trigger AS $$ '
            "BEGIN "
            "IF NEW.content = 'boom' THEN RAISE EXCEPTION 'boom'; END IF; "
            "RETURN NEW; "
            "END; "
            "$$ LANGUAGE plpgsql"
        )
        await admin.execute(
            f'CREATE TRIGGER fail_on_boom BEFORE INSERT OR UPDATE '
            f'ON "{schema}".kb_chunks FOR EACH ROW '
            f'EXECUTE FUNCTION "{schema}".fail_on_boom()'
        )
    finally:
        await admin.close()

    pool = await asyncpg.create_pool(
        _TEST_DSN,
        min_size=1,
        max_size=2,
        server_settings={"search_path": f'"{schema}",public'},
    )
    try:
        async with pool.acquire() as connection:
            await connection.execute(
                "INSERT INTO kb_chunks (source, chunk_index, content, embedding) "
                "VALUES ('other.md', 0, 'keep me', '[1,0,0,0]'), "
                "('bright_smile.md', 5, 'stale', '[1,0,0,0]'), "
                "('empty.md', 0, 'stale', '[1,0,0,0]')"
            )

        rows = [("bright_smile.md", 0, "new zero"), ("bright_smile.md", 1, "new one")]
        vectors = [ingest_kb.stub_embedding(content, 4) for _, _, content in rows]
        upserted, pruned = await ingest_kb.publish_kb(
            pool,
            rows,
            vectors,
            ["bright_smile.md", "empty.md"],
            4,
        )
        assert (upserted, pruned) == (2, 2)

        async with pool.acquire() as connection:
            stored = await connection.fetch(
                "SELECT source, chunk_index, content FROM kb_chunks "
                "ORDER BY source, chunk_index"
            )
            assert [(row["source"], row["chunk_index"]) for row in stored] == [
                ("bright_smile.md", 0),
                ("bright_smile.md", 1),
                ("other.md", 0),
            ]
            assert stored[0]["content"] == "new zero"
            assert stored[2]["content"] == "keep me"

            # The trigger raises on the second row, so the first upsert must be
            # rolled back with the transaction instead of leaving a partial KB.
            failing_rows = [
                ("bright_smile.md", 0, "collision"),
                ("bright_smile.md", 1, "boom"),
            ]
            failing_vectors = [
                ingest_kb.stub_embedding(content, 4) for _, _, content in failing_rows
            ]
            with pytest.raises(asyncpg.PostgresError):
                await ingest_kb.publish_kb(
                    pool,
                    failing_rows,
                    failing_vectors,
                    ["bright_smile.md"],
                    4,
                )

            after = await connection.fetch(
                "SELECT source, chunk_index, content FROM kb_chunks "
                "ORDER BY source, chunk_index"
            )
            assert [(row["source"], row["chunk_index"], row["content"]) for row in after] == [
                ("bright_smile.md", 0, "new zero"),
                ("bright_smile.md", 1, "new one"),
                ("other.md", 0, "keep me"),
            ]
    finally:
        await pool.close()
        cleanup = await asyncpg.connect(_TEST_DSN)
        try:
            await cleanup.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            await cleanup.close()
