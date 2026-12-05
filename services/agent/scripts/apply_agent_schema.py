"""Apply the agent-owned pgvector schema (db/migrations/0002_agent.sql).

This is a Windows-friendly alternative to `psql "$DATABASE_URL" -f ...`; it is
idempotent because the SQL uses IF NOT EXISTS / ON CONFLICT. Run it after the
backend's Alembic chain (the business schema) and before `ingest_kb.py`.

Usage (from services/agent, or from the repo root):
    python scripts/apply_agent_schema.py --dry-run
    python scripts/apply_agent_schema.py
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import get_settings  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SQL = _REPO_ROOT / "db" / "migrations" / "0002_agent.sql"


async def apply_schema(sql_path: Path, dsn: str, timeout: float) -> None:
    import asyncpg

    sql = sql_path.read_text(encoding="utf-8")
    connection = await asyncio.wait_for(
        asyncpg.connect(dsn, timeout=timeout, command_timeout=timeout),
        timeout=timeout + 1,
    )
    try:
        await connection.execute(
            f"SET statement_timeout = {max(1, int(timeout * 1000))}"
        )
        # asyncpg uses the simple query protocol when no arguments are passed,
        # so the migration's multiple statements are accepted.
        await connection.execute(sql)
        extension = await connection.fetchval(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        embedding_type = await connection.fetchval(
            "SELECT format_type(a.atttypid, a.atttypmod) "
            "FROM pg_attribute a "
            "WHERE a.attrelid = to_regclass('public.kb_chunks') "
            "AND a.attname = 'embedding'"
        )
        print(
            f"ok applied {sql_path.name}; pgvector={extension}; "
            f"embedding={embedding_type}"
        )
    finally:
        await connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sql",
        type=Path,
        default=DEFAULT_SQL,
        help=f"migration file (default: {DEFAULT_SQL})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the SQL without connecting to the database",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="connect/command timeout in seconds (default: 15)",
    )
    args = parser.parse_args()

    if not args.sql.is_file():
        raise SystemExit(f"migration file not found: {args.sql}")
    sql = args.sql.read_text(encoding="utf-8")

    if args.dry_run:
        print(sql)
        return

    settings = get_settings()
    if not settings.database_url:
        raise SystemExit(
            "DATABASE_URL is required; add it to the repo-root .env "
            "(see .env.example)"
        )

    # Prefer the direct Neon URL for DDL when the backend's .env provides one.
    asyncio.run(apply_schema(args.sql, settings.asyncpg_direct_dsn, args.timeout))


if __name__ == "__main__":
    main()
