"""Dry-run/apply tests for the operational retention purge script.

No database is contacted. ``scripts.purge_retention`` only imports ``asyncpg``
inside ``_run``, so a small async fake connection exercises every safety rule:
dry-run is the default, ``--days`` is validated, DSNs are normalized, and
missing optional tables are skipped rather than crashing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from scripts import purge_retention as pr  # noqa: E402

_ALL_TABLES = {"calls", "handoff_tickets", "confirmation_grants"}


class FakeConnection:
    """Minimal asyncpg-like connection that records every call."""

    def __init__(
        self,
        *,
        existing_tables: set[str] | None = None,
        counts: dict[str, int] | None = None,
        delete_statuses: list[str] | None = None,
    ) -> None:
        self.existing_tables = (
            set(_ALL_TABLES) if existing_tables is None else set(existing_tables)
        )
        self.counts = counts or {}
        self.delete_statuses = list(delete_statuses or [])
        self.fetchval_calls: list[tuple[str, tuple[object, ...]]] = []
        self.execute_calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchval(self, sql: str, *args: object) -> object:
        self.fetchval_calls.append((sql, args))
        if "to_regclass" in sql:
            table = str(args[0]).rsplit(".", 1)[-1]
            return table in self.existing_tables
        table = sql.split("FROM", 1)[1].split()[0]
        return self.counts.get(table, 0)

    async def execute(self, sql: str, *args: object) -> str:
        self.execute_calls.append((sql, args))
        if self.delete_statuses:
            return self.delete_statuses.pop(0)
        return "DELETE 0"


# ---------------------------------------------------------------------------
# DSN normalization
# ---------------------------------------------------------------------------


def test_normalize_dsn_converts_psycopg_scheme() -> None:
    assert (
        pr.normalize_dsn("postgresql+psycopg://user:pw@db:5432/dentora")
        == "postgresql://user:pw@db:5432/dentora"
    )


def test_normalize_dsn_converts_postgres_scheme() -> None:
    assert (
        pr.normalize_dsn("postgres://user:pw@db:5432/dentora")
        == "postgresql://user:pw@db:5432/dentora"
    )


def test_normalize_dsn_leaves_plain_postgresql_untouched() -> None:
    dsn = "postgresql://user:pw@db:5432/dentora"
    assert pr.normalize_dsn(dsn) == dsn


def test_normalize_dsn_strips_surrounding_whitespace() -> None:
    assert pr.normalize_dsn("  postgresql://db/x  ") == "postgresql://db/x"


# ---------------------------------------------------------------------------
# Retention window validation
# ---------------------------------------------------------------------------


def test_resolve_days_accepts_positive_explicit_value() -> None:
    assert pr.resolve_days(30) == 30


def test_resolve_days_explicit_value_overrides_env() -> None:
    assert pr.resolve_days(30, {"CALL_RETENTION_DAYS": "3"}) == 30


def test_resolve_days_reads_env() -> None:
    assert pr.resolve_days(None, {"CALL_RETENTION_DAYS": "3"}) == 3


@pytest.mark.parametrize("env_value", ["", "not-a-number"])
def test_resolve_days_falls_back_to_default_for_bad_env(env_value: str) -> None:
    assert pr.resolve_days(None, {"CALL_RETENTION_DAYS": env_value}) == (
        pr.DEFAULT_RETENTION_DAYS
    )


@pytest.mark.parametrize("days", [0, -1, -30])
def test_resolve_days_rejects_windows_below_one(days: int) -> None:
    with pytest.raises(SystemExit):
        pr.resolve_days(days)


def test_resolve_days_rejects_zero_from_env() -> None:
    with pytest.raises(SystemExit):
        pr.resolve_days(None, {"CALL_RETENTION_DAYS": "0"})


# ---------------------------------------------------------------------------
# DSN resolution / refusal
# ---------------------------------------------------------------------------


def test_resolve_dsn_requires_a_value() -> None:
    with pytest.raises(SystemExit):
        pr.resolve_dsn(None, {})


def test_resolve_dsn_prefers_explicit_value_and_normalizes() -> None:
    dsn = pr.resolve_dsn(
        "postgresql+psycopg://explicit@db/dentora",
        {"DATABASE_URL": "postgresql://env@db/other"},
    )
    assert dsn == "postgresql://explicit@db/dentora"


def test_resolve_dsn_uses_env_and_normalizes() -> None:
    dsn = pr.resolve_dsn(
        None, {"DATABASE_URL": "postgresql+psycopg://env@db/dentora"}
    )
    assert dsn == "postgresql://env@db/dentora"


# ---------------------------------------------------------------------------
# Dry-run vs apply
# ---------------------------------------------------------------------------


async def test_dry_run_counts_but_never_deletes() -> None:
    conn = FakeConnection(
        counts={"calls": 4, "handoff_tickets": 2, "confirmation_grants": 1}
    )

    report = await pr.purge(
        conn, days=30, apply=False, include_handoffs=True, include_grants=True
    )

    assert report["mode"] == "dry-run"
    assert report["days"] == 30
    assert report["cutoff"] == "now() - 30 day(s)"
    assert {entry["table"]: entry for entry in report["tables"]} == {
        "calls": {"table": "calls", "status": "dry-run", "count": 4},
        "handoff_tickets": {
            "table": "handoff_tickets",
            "status": "dry-run",
            "count": 2,
        },
        "confirmation_grants": {
            "table": "confirmation_grants",
            "status": "dry-run",
            "count": 1,
        },
    }
    assert conn.execute_calls == []


async def test_apply_deletes_in_batches_until_empty() -> None:
    conn = FakeConnection(delete_statuses=["DELETE 2", "DELETE 0"])

    report = await pr.purge(conn, days=7, apply=True, batch_size=250)

    calls = report["tables"][0]
    assert calls == {"table": "calls", "status": "deleted", "count": 2}
    assert report["mode"] == "apply"

    # Two batches were requested: the full one and the terminating empty one.
    assert len(conn.execute_calls) == 2
    for sql, args in conn.execute_calls:
        assert "DELETE FROM calls" in sql
        assert args == (7, 250)


async def test_apply_aggregates_multiple_batches() -> None:
    conn = FakeConnection(delete_statuses=["DELETE 3", "DELETE 4", "DELETE 0"])

    report = await pr.purge(conn, days=14, apply=True, batch_size=3)

    assert report["tables"][0]["count"] == 7
    assert len(conn.execute_calls) == 3


async def test_apply_only_purges_requested_optional_tables() -> None:
    conn = FakeConnection(
        delete_statuses=["DELETE 0", "DELETE 1", "DELETE 0", "DELETE 2", "DELETE 0"]
    )

    report = await pr.purge(
        conn, days=7, apply=True, include_handoffs=True, include_grants=False
    )

    tables = [entry["table"] for entry in report["tables"]]
    assert tables == ["calls", "handoff_tickets"]
    assert "DELETE FROM confirmation_grants" not in "\n".join(
        sql for sql, _ in conn.execute_calls
    )


# ---------------------------------------------------------------------------
# Table-existence handling
# ---------------------------------------------------------------------------


async def test_table_existence_is_checked_in_public_schema() -> None:
    conn = FakeConnection()

    await pr.purge(conn, days=7, apply=False)

    regclass_args = [
        args for sql, args in conn.fetchval_calls if "to_regclass" in sql
    ]
    assert regclass_args == [("public.calls",)]


async def test_missing_calls_table_is_reported_not_fatal() -> None:
    conn = FakeConnection(existing_tables=set())

    report = await pr.purge(conn, days=7, apply=True)

    assert report["tables"] == [
        {"table": "calls", "status": "missing", "count": 0}
    ]
    assert conn.execute_calls == []


async def test_missing_optional_tables_are_skipped() -> None:
    conn = FakeConnection(existing_tables={"calls"}, counts={"calls": 5})

    report = await pr.purge(
        conn, days=7, apply=False, include_handoffs=True, include_grants=True
    )

    by_table = {entry["table"]: entry for entry in report["tables"]}
    assert by_table["handoff_tickets"] == {
        "table": "handoff_tickets",
        "status": "missing",
        "count": 0,
    }
    assert by_table["confirmation_grants"] == {
        "table": "confirmation_grants",
        "status": "missing",
        "count": 0,
    }
    assert conn.execute_calls == []


# ---------------------------------------------------------------------------
# Report formatting and CLI guards
# ---------------------------------------------------------------------------


def test_format_report_never_includes_dsn_or_row_contents() -> None:
    report = {
        "mode": "dry-run",
        "days": 7,
        "cutoff": "now() - 7 day(s)",
        "tables": [
            {"table": "calls", "status": "dry-run", "count": 3},
            {"table": "handoff_tickets", "status": "missing", "count": 0},
        ],
    }

    lines = pr.format_report(report)

    assert "mode: dry-run" in lines
    assert "cutoff: now() - 7 day(s)" in lines
    assert "calls: 3 row(s) older than cutoff (dry-run)" in lines
    assert "handoff_tickets: skipped (table not found)" in lines
    assert all("postgres" not in line.lower() for line in lines)


def test_format_report_renders_applied_deletes() -> None:
    report = {
        "mode": "apply",
        "days": 7,
        "cutoff": "now() - 7 day(s)",
        "tables": [{"table": "calls", "status": "deleted", "count": 9}],
    }
    assert "calls: deleted 9 row(s)" in pr.format_report(report)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("DELETE 5", 5),
        ("DELETE 0", 0),
        ("", 0),
        (None, 0),
        ("garbage", 0),
    ],
)
def test_deleted_rows_parses_asyncpg_status(status: str | None, expected: int) -> None:
    assert pr._deleted_rows(status) == expected


def test_main_rejects_days_below_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        pr.main(["--days", "0"])


def test_main_rejects_non_positive_batch_size(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit):
        pr.main(["--batch-size", "0"])


def test_main_refuses_when_no_dsn_is_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CALL_RETENTION_DAYS", raising=False)
    with pytest.raises(SystemExit):
        pr.main([])
