"""Chunk the approved KB, embed it with Gemini, and upsert into Neon pgvector.

Usage (from services/agent):
    python scripts/ingest_kb.py --dry-run
    python scripts/ingest_kb.py
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import asyncpg
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import get_settings  # noqa: E402


def chunk_text(text: str, size: int = 600, overlap: int = 80) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) + 2 <= size:
            current = f"{current}\n\n{paragraph}".strip()
            continue
        if current:
            chunks.append(current)
        if len(paragraph) <= size:
            current = paragraph
        else:
            start = 0
            while start < len(paragraph):
                end = min(start + size, len(paragraph))
                chunks.append(paragraph[start:end])
                start = end - overlap
    if current:
        chunks.append(current)
    return chunks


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
    return response.json()["embedding"]["values"]


async def main(dry_run: bool) -> None:
    settings = get_settings()
    kb_dir = Path(__file__).resolve().parents[1] / "kb"
    files = sorted(kb_dir.glob("*.md"))
    if not files:
        raise SystemExit(f"no markdown files in {kb_dir}")

    rows: list[tuple[str, int, str, list[float]]] = []
    for path in files:
        chunks = chunk_text(path.read_text(encoding="utf-8"))
        for index, content in enumerate(chunks):
            rows.append((path.name, index, content, []))

    print(f"{len(rows)} chunks from {len(files)} files")
    if dry_run:
        for source, index, content, _ in rows:
            print(f"\n--- {source} #{index} ({len(content)} chars)\n{content[:160]}...")
        return

    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required")

    pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=2)
    assert pool is not None
    try:
        for source, index, content, _ in rows:
            vector = await embed(content)
            if vector is None:
                raise SystemExit("embedding failed; check GOOGLE_API_KEY")
            literal = "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
            await pool.execute(
                """
                INSERT INTO kb_chunks (source, chunk_index, content, embedding)
                VALUES ($1, $2, $3, $4::vector)
                ON CONFLICT (source, chunk_index) DO UPDATE SET
                    content = EXCLUDED.content,
                    embedding = EXCLUDED.embedding,
                    updated_at = now()
                """,
                source,
                index,
                content,
                literal,
            )
            print(f"upserted {source} #{index}")
    finally:
        await pool.close()
    print("done")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.dry_run))
