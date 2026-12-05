"""Operational retention purge for agent-owned telemetry.

Repeated calls carry PHI into ``calls``, ``turns`` and ``tool_events``. This
script deletes whole calls whose ``ended_at`` is older than the retention
window; Postgres cascades their turns and tool events. Handoff tickets and
confirmation grants can be swept too, but only when explicitly requested,
because the clinic may still need them.

Safety model:
  * dry-run is the default — nothing is deleted unless ``--apply`` is passed;
  * the window must be at least one day;
  * missing tables are reported and skipped rather than crashing;
  * the DSN and row contents are never printed.

Usage (from ``services/agent``)::

    python scripts/purge_retention.py                 # dry-run, 7 days
    python scripts/purge_retention.py --days 30
    python scripts/purge_retention.py --apply --include-handoffs

``DATABASE_URL`` / ``--database-url`` may use the backend's
``postgresql+psycopg://`` scheme; it is normalized for asyncpg first.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_RETENTION_DAYS = 7
DEFAULT_BATCH_SIZE = 1000

# One cutoff definition, reused by counts and batched deletes so they can never
# drift apart.
_CALL_CUTOFF = "ended_at IS NOT NULL AND ended_at < now() - ($1::int * interval '1 day')"
_CREATED_CUTOFF = "created_at < now() - ($1::int * interval '1 day')"

CALL_COUNT_SQL = f"SELECT count(*) FROM calls WHERE {_CALL_CUTOFF}"
CALL_DELETE_SQL = f"""
    DELETE FROM calls
    WHERE id IN (
        SELECT id FROM calls
        WHERE {_CALL_CUTOFF}
        ORDER BY ended_at
        LIMIT $2
    )
"""

HANDOFF_COUNT_SQL = (
    f"SELECT count(*) FROM handoff_tickets WHERE {_CREATED_CUTOFF}"
)
HANDOFF_DELETE_SQL = f"""
    DELETE FROM handoff_tickets
    WHERE id IN (
        SELECT id FROM handoff_tickets
        WHERE {_CREATED_CUTOFF}
        ORDER BY created_at
        LIMIT $2
    )
"""

GRANT_COUNT_SQL = (
    f"SELECT count(*) FROM confirmation_grants WHERE {_CREATED_CUTOFF}"
)
GRANT_DELETE_SQL = f"""
    DELETE FROM confirmation_grants
    WHERE id IN (
        SELECT id FROM confirmation_grants
        WHERE {_CREATED_CUTOFF}
        ORDER BY created_at
        LIMIT $2
    )
"""


def normalize_dsn(url: str) -> str:
    """Convert SQLAlchemy-style URLs into what asyncpg accepts."""
    dsn = url.strip()
    for prefix in ("postgresql+psycopg://", "postgres+psycopg://", "postgres://"):
        if dsn.startswith(prefix):
            dsn = "postgresql://" + dsn[len(prefix):]
            break
    return dsn


def resolve_days(explicit: int | None, env: dict[str, str] | None = None) -> int:
    """Resolve and validate the retention window, refusing anything below 1."""
    source = os.environ if env is None else env
    if explicit is not None:
        days = explicit
    else:
        raw = source.get("CALL_RETENTION_DAYS", "").strip()
        try:
            days = int(raw) if raw else DEFAULT_RETENTION_DAYS
        except ValueError:
            days = DEFAULT_RETENTION_DAYS
    if days < 1:
        raise SystemExit("refusing to run: --days must be >= 1")
    return days


def resolve_dsn(explicit: str | None, env: dict[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    raw = (explicit or source.get("DATABASE_URL", "") or "").strip()
    dsn = normalize_dsn(raw)
    if not dsn:
        raise SystemExit("DATABASE_URL is required (or pass --database-url)")
    return dsn


async def _table_exists(conn: Any, table: str) -> bool:
    exists = await conn.fetchval(
        "SELECT to_regclass($1) IS NOT NULL", f"public.{table}"
    )
    return bool(exists)


def _deleted_rows(status: str | None) -> int:
    """Parse asyncpg's ``DELETE <n>`` status without trusting it blindly."""
    if not status:
        return 0
    try:
        return int(str(status).rsplit(" ", 1)[-1])
    except (TypeError, ValueError):
        return 0


async def _delete_batched(
    conn: Any, sql: str, days: int, batch_size: int
) -> int:
    """Delete in bounded LIMIT batches so a large backlog cannot lock a table."""
    total = 0
    while True:
        status = await conn.execute(sql, days, batch_size)
        deleted = _deleted_rows(status)
        total += deleted
        if deleted == 0:
            return total


async def _purge_table(
    conn: Any,
    table: str,
    *,
    count_sql: str,
    delete_sql: str,
    days: int,
    apply: bool,
    batch_size: int,
) -> dict[str, Any]:
    if not await _table_exists(conn, table):
        return {"table": table, "status": "missing", "count": 0}
    if not apply:
        count = int(await conn.fetchval(count_sql, days) or 0)
        return {"table": table, "status": "dry-run", "count": count}
    deleted = await _delete_batched(conn, delete_sql, days, batch_size)
    return {"table": table, "status": "deleted", "count": deleted}


async def purge(
    conn: Any,
    *,
    days: int,
    apply: bool,
    include_handoffs: bool = False,
    include_grants: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """Run the retention sweep against an asyncpg-like connection."""
    reports = [
        await _purge_table(
            conn,
            "calls",
            count_sql=CALL_COUNT_SQL,
            delete_sql=CALL_DELETE_SQL,
            days=days,
            apply=apply,
            batch_size=batch_size,
        )
    ]
    if include_handoffs:
        reports.append(
            await _purge_table(
                conn,
                "handoff_tickets",
                count_sql=HANDOFF_COUNT_SQL,
                delete_sql=HANDOFF_DELETE_SQL,
                days=days,
                apply=apply,
                batch_size=batch_size,
            )
        )
    if include_grants:
        reports.append(
            await _purge_table(
                conn,
                "confirmation_grants",
                count_sql=GRANT_COUNT_SQL,
                delete_sql=GRANT_DELETE_SQL,
                days=days,
                apply=apply,
                batch_size=batch_size,
            )
        )
    return {
        "mode": "apply" if apply else "dry-run",
        "days": days,
        "cutoff": f"now() - {days} day(s)",
        "tables": reports,
    }


def format_report(report: dict[str, Any]) -> list[str]:
    """Human-readable lines. Never includes the DSN or any row contents."""
    lines = [
        f"mode: {report['mode']}",
        f"cutoff: {report['cutoff']}",
    ]
    for entry in report["tables"]:
        table = entry["table"]
        if entry["status"] == "missing":
            lines.append(f"{table}: skipped (table not found)")
        elif entry["status"] == "dry-run":
            lines.append(f"{table}: {entry['count']} row(s) older than cutoff (dry-run)")
        else:
            lines.append(f"{table}: deleted {entry['count']} row(s)")
    return lines


async def _run(dsn: str, report_args: dict[str, Any]) -> list[str]:
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        report = await purge(conn, **report_args)
    finally:
        await conn.close()
    return format_report(report)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually delete rows (default: dry-run)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help=(
            "retention window in days "
            f"(default: CALL_RETENTION_DAYS or {DEFAULT_RETENTION_DAYS})"
        ),
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Postgres DSN (default: DATABASE_URL)",
    )
    parser.add_argument(
        "--include-handoffs",
        action="store_true",
        help="also purge handoff_tickets older than the window",
    )
    parser.add_argument(
        "--include-grants",
        action="store_true",
        help="also purge confirmation_grants older than the window",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"rows per delete batch (default: {DEFAULT_BATCH_SIZE})",
    )
    args = parser.parse_args(argv)

    if args.batch_size < 1:
        parser.error("--batch-size must be >= 1")

    days = resolve_days(args.days)
    dsn = resolve_dsn(args.database_url)

    lines = asyncio.run(
        _run(
            dsn,
            {
                "days": days,
                "apply": args.apply,
                "include_handoffs": args.include_handoffs,
                "include_grants": args.include_grants,
                "batch_size": args.batch_size,
            },
        )
    )
    for line in lines:
        print(line)


if __name__ == "__main__":
    main()
