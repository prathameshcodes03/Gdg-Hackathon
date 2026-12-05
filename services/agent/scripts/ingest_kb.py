"""Chunk the approved KB, embed it with Gemini, and publish it into pgvector.

Embeddings are fully materialised before the database is touched, and the
upsert plus stale-chunk prune for the managed sources runs in one transaction.
A provider failure therefore leaves the previously published KB intact, and a
database failure rolls the whole publish back.

Usage (from services/agent):
    python scripts/ingest_kb.py --dry-run
    python scripts/ingest_kb.py
    python scripts/ingest_kb.py --stub-embeddings   # offline validation only
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import math
import random
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

import asyncpg
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import get_settings  # noqa: E402

DEFAULT_CHUNK_SIZE = 600
DEFAULT_CHUNK_OVERLAP = 80

Embedder = Callable[[str], Awaitable[Sequence[float] | None]]
Row = tuple[str, int, str]

_UPSERT_SQL = """
INSERT INTO kb_chunks (source, chunk_index, content, embedding)
VALUES ($1, $2, $3, $4::vector)
ON CONFLICT (source, chunk_index) DO UPDATE SET
    content = EXCLUDED.content,
    embedding = EXCLUDED.embedding,
    updated_at = now()
"""

# Chunk indexes are contiguous from zero, so everything at or past the number
# of freshly published chunks is stale. Restricting the delete to the source
# keeps unrelated sources in the table untouched.
_PRUNE_SQL = """
DELETE FROM kb_chunks
WHERE source = $1 AND chunk_index >= $2
"""

# Any cached search answer may reference chunks that were just replaced.
# Clearing the whole table is cheap at this scale and is the preferred approach
# over maintaining a version column. Failure here is non-fatal: the cache is
# short-lived (15 minutes) and the new KB is already published.
_CACHE_INVALIDATE_SQL = "DELETE FROM kb_query_cache"

_SCHEMA_DIMENSION_SQL = """
SELECT format_type(a.atttypid, a.atttypmod)
FROM pg_attribute a
WHERE a.attrelid = to_regclass('kb_chunks')
  AND a.attname = 'embedding'
  AND NOT a.attisdropped
"""


class IngestError(RuntimeError):
    """A validation or embedding failure that must abort the publish."""


def chunk_text(
    text: str,
    size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """Split markdown text into chunks of at most ``size`` characters.

    Paragraphs are packed together while they fit. A paragraph longer than
    ``size`` is split with a fixed ``overlap``; the step is ``size - overlap`` so
    the loop always advances and stops as soon as the tail is emitted.
    """
    if size <= 0:
        raise ValueError("chunk size must be positive")
    if overlap < 0:
        raise ValueError("chunk overlap must not be negative")
    if overlap >= size:
        raise ValueError("chunk overlap must be smaller than chunk size")

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    for paragraph in paragraphs:
        separator = 2 if current else 0
        if len(paragraph) <= size and len(current) + separator + len(paragraph) <= size:
            current = f"{current}\n\n{paragraph}" if current else paragraph
            continue

        # The buffered paragraph is complete; clear it so it is never emitted
        # twice if the incoming paragraph also needs splitting.
        flush()

        if len(paragraph) <= size:
            current = paragraph
            continue

        start = 0
        while start < len(paragraph):
            end = min(start + size, len(paragraph))
            chunks.append(paragraph[start:end])
            if end == len(paragraph):
                break
            start = end - overlap  # advances by size - overlap > 0

    flush()
    return chunks


def _validate_dimension(dimension: int) -> None:
    if dimension <= 0:
        raise IngestError("embedding dimension must be positive")


def validate_vector(
    vector: Sequence[float] | None,
    dimension: int,
    *,
    source: str,
    index: int,
) -> list[float]:
    """Return a plain float list, rejecting empty, wrong-size, or non-finite vectors."""
    if vector is None:
        raise IngestError(f"{source} #{index}: embedding provider returned no vector")
    values = [float(value) for value in vector]
    if len(values) != dimension:
        raise IngestError(
            f"{source} #{index}: embedding has {len(values)} dimensions, "
            f"expected {dimension}"
        )
    if not all(math.isfinite(value) for value in values):
        raise IngestError(f"{source} #{index}: embedding contains a non-finite value")
    return values


def format_vector(values: Sequence[float]) -> str:
    """Render a pgvector literal without relying on the vector package."""
    return "[" + ",".join(f"{value:.8f}" for value in values) + "]"


def stub_embedding(text: str, dimension: int) -> list[float]:
    """Deterministic unit-length embedding for offline validation only."""
    _validate_dimension(dimension)
    seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    values = [rng.uniform(-1.0, 1.0) for _ in range(dimension)]
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


def make_stub_embedder(dimension: int) -> Embedder:
    async def _embed(text: str) -> list[float]:
        return stub_embedding(text, dimension)

    return _embed


async def embed(text: str) -> list[float] | None:
    settings = get_settings()
    if not settings.google_api_key:
        return None
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.embedding_model}:embedContent"
    )
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            url,
            headers={"x-goog-api-key": settings.google_api_key},
            json={
                "model": f"models/{settings.embedding_model}",
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": settings.embedding_dim,
            },
        )
    response.raise_for_status()
    values = response.json().get("embedding", {}).get("values")
    return values if values else None


def collect_chunks(
    files: Sequence[Path],
    size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> tuple[list[Row], list[str]]:
    """Build rows and the managed-source list from the KB markdown files."""
    rows: list[Row] = []
    sources: list[str] = []
    for path in files:
        sources.append(path.name)
        chunks = chunk_text(path.read_text(encoding="utf-8"), size, overlap)
        rows.extend((path.name, index, content) for index, content in enumerate(chunks))
    return rows, sorted(set(sources))


async def embed_all(
    rows: Sequence[Row],
    embedder: Embedder,
    dimension: int,
) -> list[list[float]]:
    """Embed every row before any database mutation."""
    _validate_dimension(dimension)
    vectors: list[list[float]] = []
    for source, index, content in rows:
        vector = await embedder(content)
        vectors.append(
            validate_vector(vector, dimension, source=source, index=index)
        )
    return vectors


async def _schema_dimension(connection: asyncpg.Connection) -> int:
    column_type = await connection.fetchval(_SCHEMA_DIMENSION_SQL)
    if not column_type:
        raise IngestError(
            "kb_chunks.embedding not found; run scripts/apply_agent_schema.py first"
        )
    if not column_type.startswith("vector(") or not column_type.endswith(")"):
        raise IngestError(f"unexpected kb_chunks.embedding type: {column_type}")
    return int(column_type[len("vector(") : -1])


async def publish_kb(
    pool: asyncpg.Pool,
    rows: Sequence[Row],
    vectors: Sequence[Sequence[float]],
    managed_sources: Sequence[str],
    dimension: int,
) -> tuple[int, int]:
    """Atomically upsert chunks and prune stale chunks for managed sources.

    Sources outside ``managed_sources`` are never read or modified. Returns
    ``(upserted, pruned)``.
    """
    if len(rows) != len(vectors):
        raise IngestError("row and vector counts differ")
    _validate_dimension(dimension)

    for source, index, _ in rows:
        if index < 0:
            raise IngestError(f"{source}: negative chunk index")
    for (source, index, _), vector in zip(rows, vectors, strict=True):
        validate_vector(vector, dimension, source=source, index=index)

    counts = Counter(source for source, _, _ in rows)
    payload = [
        (source, index, content, format_vector(vector))
        for (source, index, content), vector in zip(rows, vectors, strict=True)
    ]

    upserted = 0
    pruned = 0
    async with pool.acquire() as connection:
        schema_dimension = await _schema_dimension(connection)
        if schema_dimension != dimension:
            raise IngestError(
                f"EMBEDDING_DIM={dimension} does not match "
                f"kb_chunks.embedding vector({schema_dimension})"
            )
        async with connection.transaction():
            await connection.executemany(_UPSERT_SQL, payload)
            upserted = len(payload)
            for source in managed_sources:
                status = await connection.execute(
                    _PRUNE_SQL, source, counts.get(source, 0)
                )
                if status.startswith("DELETE "):
                    pruned += int(status.rsplit(" ", 1)[-1])

        # Only after the publish commits. A stale cache entry is worse than no
        # cache, but a missing cache table or a failed delete must not undo a
        # successful publish.
        try:
            status = await connection.execute(_CACHE_INVALIDATE_SQL)
            if status.startswith("DELETE "):
                invalidated = int(status.rsplit(" ", 1)[-1])
                if invalidated:
                    print(f"invalidated {invalidated} cached KB queries")
        except Exception as exc:  # noqa: BLE001 - publish already succeeded
            print(
                "warning: published KB but could not clear kb_query_cache: "
                f"{exc}",
                file=sys.stderr,
            )
    return upserted, pruned


async def main(
    dry_run: bool,
    *,
    stub_embeddings: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> None:
    settings = get_settings()
    kb_dir = Path(__file__).resolve().parents[1] / "kb"
    files = sorted(kb_dir.glob("*.md"))
    if not files:
        raise SystemExit(f"no markdown files in {kb_dir}")

    try:
        rows, managed_sources = collect_chunks(files, chunk_size, chunk_overlap)
    except ValueError as exc:
        raise SystemExit(f"invalid chunk configuration: {exc}") from exc

    print(f"{len(rows)} chunks from {len(files)} files")
    if dry_run:
        for source, index, content in rows:
            print(f"\n--- {source} #{index} ({len(content)} chars)\n{content[:160]}...")
        return

    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required")
    if not stub_embeddings and not settings.google_api_key:
        raise SystemExit(
            "GOOGLE_API_KEY is required; use --stub-embeddings only for offline "
            "validation"
        )

    if stub_embeddings:
        print("WARNING: using deterministic stub embeddings; do not use in production")
        embedder = make_stub_embedder(settings.embedding_dim)
    else:
        embedder = embed

    try:
        vectors = await embed_all(rows, embedder, settings.embedding_dim)
    except (httpx.HTTPError, IngestError, ValueError) as exc:
        raise SystemExit(f"embedding failed; published KB left unchanged: {exc}") from exc

    pool = await asyncpg.create_pool(settings.asyncpg_dsn, min_size=1, max_size=2)
    assert pool is not None
    try:
        try:
            upserted, pruned = await publish_kb(
                pool,
                rows,
                vectors,
                managed_sources,
                settings.embedding_dim,
            )
        except IngestError as exc:
            raise SystemExit(
                f"publish failed; published KB left unchanged: {exc}"
            ) from exc
    finally:
        await pool.close()

    print(
        f"upserted {upserted} chunks; pruned {pruned} stale chunks; "
        f"managed sources: {', '.join(managed_sources)}"
    )
    print("done")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--stub-embeddings",
        action="store_true",
        help="use deterministic local embeddings for offline validation only",
    )
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--chunk-overlap", type=int, default=DEFAULT_CHUNK_OVERLAP)
    args = parser.parse_args()
    asyncio.run(
        main(
            args.dry_run,
            stub_embeddings=args.stub_embeddings,
            chunk_size=args.chunk_size,
            chunk_overlap=args.chunk_overlap,
        )
    )
