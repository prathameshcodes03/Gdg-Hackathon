#!/usr/bin/env python3
"""Concurrent resilience benchmark for the Dentora FastAPI backend.

This is a read-only load generator. It never creates or mutates clinic data;
the only POST is a deliberately invalid ``/api/auth/login`` used to exercise
the auth rate limiter.

What it exercises, concurrently:

* ``GET /api/clinic``
* ``GET /api/services``
* ``GET /api/agent/availability`` (query parameters discovered from the live
  OpenAPI schema, with a valid service id read from the services endpoint)
* ``POST /api/auth/login`` with bad credentials, to trip the auth limiter
* ``GET /api/analytics/summary`` only when a staff bearer token is supplied

It records status-code counts, 429s and ``Retry-After`` presence, P50/P95
latency, transport errors, any ``resilience`` block the analytics response
exposes (falling back to resilience-related response headers), and — when
``--agent-log`` is given — telemetry-batch flush/drop/queue lines from an agent
worker log. A JSON report and Markdown summary are written next to each other.

Exit codes: 0 all assertions passed, 1 an assertion failed (any 5xx, any 429
without ``Retry-After``, or a transport error), 2 the benchmark could not run.

Usage:
    python scripts/run_workers.py             # in another terminal
    python tests/resilience/load_test.py --concurrency 20 --duration 20

Environment equivalents: LOAD_TEST_BASE_URL, LOAD_TEST_CONCURRENCY,
LOAD_TEST_DURATION, LOAD_TEST_TOKEN, LOAD_TEST_AGENT_LOG, LOAD_TEST_OUTPUT,
LOAD_TEST_TIMEOUT.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT = SCRIPT_DIR / "results" / "load_test_report.json"

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_CONCURRENCY = 20
DEFAULT_DURATION = 20.0
DEFAULT_TIMEOUT = 10.0

# Preferred path first, then contract-fixture fallbacks (the mock mounts the
# same gateway at the root with API_PREFIX empty). The first path present in
# the live OpenAPI document wins.
CLINIC_PATHS = ("/api/clinic", "/business")
SERVICES_PATHS = ("/api/services", "/api/agent/services", "/services")
AVAILABILITY_PATHS = ("/api/agent/availability", "/api/availability", "/availability")
LOGIN_PATHS = ("/api/auth/login",)
ANALYTICS_PATHS = ("/api/analytics/summary",)

BAD_LOGIN = {
    "email": "loadtest-bad@dentora.invalid",
    "password": "WrongPass123",  # deliberately invalid, and long enough to pass shape checks
}

RESILIENCE_HEADER_HINTS = (
    "cache",
    "rate",
    "limit",
    "retry",
    "resilience",
    "throttl",
    "backoff",
)
EXTRA_HEADERS = {"age", "via", "server-timing"}


# ── CLI / environment ─────────────────────────────────────────────
def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be a number, got {raw!r}") from exc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Concurrent resilience benchmark for the Dentora backend.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("LOAD_TEST_BASE_URL", DEFAULT_BASE_URL),
        help="backend base URL (env: LOAD_TEST_BASE_URL)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=_env_int("LOAD_TEST_CONCURRENCY", DEFAULT_CONCURRENCY),
        help="simultaneous clients (env: LOAD_TEST_CONCURRENCY)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=_env_float("LOAD_TEST_DURATION", DEFAULT_DURATION),
        help="seconds of measured load (env: LOAD_TEST_DURATION)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("LOAD_TEST_TOKEN", ""),
        help="optional staff (DOCTOR/ADMIN) bearer token (env: LOAD_TEST_TOKEN)",
    )
    parser.add_argument(
        "--agent-log",
        default=os.environ.get("LOAD_TEST_AGENT_LOG", ""),
        help="optional agent worker log to scan for telemetry lines "
        "(env: LOAD_TEST_AGENT_LOG)",
    )
    parser.add_argument(
        "--output",
        default=os.environ.get("LOAD_TEST_OUTPUT", ""),
        help="JSON report path, or a directory (env: LOAD_TEST_OUTPUT)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=_env_float("LOAD_TEST_TIMEOUT", DEFAULT_TIMEOUT),
        help="per-request timeout in seconds (env: LOAD_TEST_TIMEOUT)",
    )
    args = parser.parse_args(argv)
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")
    if args.duration <= 0:
        parser.error("--duration must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return args


# ── OpenAPI discovery ─────────────────────────────────────────────
def _resolve_ref(spec: dict[str, Any], node: Any) -> Any:
    if not isinstance(node, dict) or "$ref" not in node:
        return node
    ref = str(node["$ref"])
    if not ref.startswith("#/"):
        return node
    target: Any = spec
    for part in ref[2:].split("/"):
        if not isinstance(target, dict):
            return node
        target = target.get(part)
    return target if isinstance(target, dict) else node


def _operation(spec: dict[str, Any], path: str, method: str) -> dict[str, Any] | None:
    path_item = (spec.get("paths") or {}).get(path)
    if not isinstance(path_item, dict):
        return None
    op = path_item.get(method.lower())
    return op if isinstance(op, dict) else None


def _pick_path(spec: dict[str, Any], candidates: tuple[str, ...], method: str) -> str | None:
    for path in candidates:
        if _operation(spec, path, method) is not None:
            return path
    return None


def _parameters(spec: dict[str, Any], path: str, method: str) -> list[dict[str, Any]]:
    path_item = (spec.get("paths") or {}).get(path) or {}
    op = _operation(spec, path, method) or {}
    merged: list[dict[str, Any]] = []
    for raw in list(path_item.get("parameters") or []) + list(op.get("parameters") or []):
        resolved = _resolve_ref(spec, raw)
        if isinstance(resolved, dict):
            merged.append(resolved)
    return merged


def _query_params(
    spec: dict[str, Any], path: str, method: str, service_id: str, today: date
) -> dict[str, Any]:
    """Build valid query parameters from the endpoint's OpenAPI definition."""
    params: dict[str, Any] = {}
    for parameter in _parameters(spec, path, method):
        if parameter.get("in") != "query":
            continue
        name = str(parameter.get("name", ""))
        if not name:
            continue
        schema = _resolve_ref(spec, parameter.get("schema") or {})
        required = bool(parameter.get("required"))
        if name == "service_id":
            params[name] = service_id
        elif name == "date":
            params[name] = today.isoformat()
        elif name == "date_from":
            params[name] = today.isoformat()
        elif name == "date_to":
            params[name] = (today + timedelta(days=7)).isoformat()
        elif name == "dentist_id":
            if required:
                params[name] = 1
        elif required:
            if "default" in schema:
                params[name] = schema["default"]
            elif schema.get("enum"):
                params[name] = schema["enum"][0]
            elif schema.get("type") == "integer":
                params[name] = 1
            elif schema.get("type") == "boolean":
                params[name] = True
            elif schema.get("format") == "date":
                params[name] = today.isoformat()
            else:
                params[name] = "1"
        # Optional parameters we do not know are left out; the server default
        # (or its 404/422) is the honest result then.
    return params


async def discover_service_id(
    client: httpx.AsyncClient, spec: dict[str, Any]
) -> tuple[str, str | None]:
    """Return a real active service id (as a string) for the availability call."""
    for path in SERVICES_PATHS:
        if _operation(spec, path, "get") is None:
            continue
        try:
            response = await client.get(path)
        except httpx.HTTPError:
            continue
        if response.status_code != 200:
            continue
        try:
            payload = response.json()
        except ValueError:
            continue
        items: Any = payload
        if isinstance(payload, dict):
            items = payload.get("services")
        if not isinstance(items, list) or not items:
            continue
        first = items[0]
        service_id = first.get("id") if isinstance(first, dict) else first
        if service_id is not None and str(service_id).strip():
            return str(service_id), path
    return "1", None


# ── Benchmark state ───────────────────────────────────────────────
@dataclass
class Endpoint:
    key: str
    method: str
    path: str
    params: dict[str, Any] | None = None
    json_body: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    latencies_ms: list[float] = field(default_factory=list)
    status_counts: Counter = field(default_factory=Counter)
    transport_errors: int = 0
    error_samples: list[str] = field(default_factory=list)
    retry_after_429: int = 0
    missing_retry_after: int = 0
    five_xx_samples: list[dict[str, Any]] = field(default_factory=list)

    @property
    def requests(self) -> int:
        return sum(self.status_counts.values()) + self.transport_errors

    def p50(self) -> float | None:
        return percentile(self.latencies_ms, 50)

    def p95(self) -> float | None:
        return percentile(self.latencies_ms, 95)


@dataclass
class HeaderStat:
    count: int = 0
    first: str = ""
    last: str = ""
    values: Counter = field(default_factory=Counter)


@dataclass
class RunState:
    base_url: str
    endpoints: list[Endpoint]
    token_supplied: bool
    header_stats: dict[str, HeaderStat] = field(default_factory=dict)
    transport_errors: int = 0
    analytics_samples: int = 0
    analytics_blocks: int = 0
    resilience_first: dict[str, float] = field(default_factory=dict)
    resilience_last: dict[str, float] = field(default_factory=dict)
    analytics_errors: int = 0
    health_path: str | None = None
    health_before: dict[str, float] | None = None
    health_after: dict[str, float] | None = None
    health_error: str | None = None


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile over the collected request latencies."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil((pct / 100.0) * len(ordered)))
    return round(ordered[rank - 1], 2)


def _flatten_numeric(prefix: str, value: Any, out: dict[str, float]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            _flatten_numeric(child, item, out)
    elif isinstance(value, bool):
        return
    elif isinstance(value, (int, float)):
        out[prefix] = float(value)


def _flatten_dict(value: Any) -> dict[str, float]:
    flattened: dict[str, float] = {}
    _flatten_numeric("", value, flattened)
    return flattened


def _is_non_additive(key: str) -> bool:
    """Ratios and generation counters cannot be meaningfully differenced."""
    lower = key.lower()
    return "hit_rate" in lower or "generation" in lower


def _extract_resilience(payload: Any) -> dict[str, Any] | None:
    """Find a resilience block in the analytics response, wherever it is nested."""
    if not isinstance(payload, dict):
        return None
    direct = payload.get("resilience")
    if isinstance(direct, dict) and direct:
        return direct
    for key, value in payload.items():
        if "resilience" in str(key).lower() and isinstance(value, dict) and value:
            return value
    for wrapper in ("metrics", "observability", "stats"):
        nested = payload.get(wrapper)
        if isinstance(nested, dict):
            block = nested.get("resilience")
            if isinstance(block, dict) and block:
                return block
    return None


def _note_headers(state: RunState, response: httpx.Response) -> None:
    for name, value in response.headers.items():
        lower = name.lower()
        if lower not in EXTRA_HEADERS and not any(
            hint in lower for hint in RESILIENCE_HEADER_HINTS
        ):
            continue
        stat = state.header_stats.setdefault(lower, HeaderStat())
        stat.count += 1
        if not stat.first:
            stat.first = value
        stat.last = value
        if value in stat.values or len(stat.values) < 50:
            stat.values[value] += 1


def _note_analytics(state: RunState, response: httpx.Response) -> None:
    state.analytics_samples += 1
    try:
        payload = response.json()
    except ValueError:
        state.analytics_errors += 1
        return
    block = _extract_resilience(payload)
    if block is None:
        return
    state.analytics_blocks += 1
    flat = _flatten_dict(block)
    for key, value in flat.items():
        state.resilience_first.setdefault(key, value)
        state.resilience_last[key] = value


async def probe_health(
    client: httpx.AsyncClient,
    path: str | None,
    *,
    retries: int = 0,
) -> tuple[dict[str, float] | None, str | None]:
    """Read the backend's operational counters from its health endpoint.

    The health route shares the public per-IP bucket, so after a burst of
    discovery reads it can itself return 429. When ``retries`` is set we honor
    Retry-After (bounded) and try again; these probes are outside the measured
    request statistics.
    """
    if path is None:
        return None, "health endpoint not present in OpenAPI"
    last_error = "no response"
    for attempt in range(retries + 1):
        try:
            response = await client.get(path)
        except httpx.HTTPError as exc:
            return None, f"{type(exc).__name__}: {exc}"
        if response.status_code == 200:
            try:
                block = _extract_resilience(response.json())
            except ValueError:
                return None, "health response was not JSON"
            if block is None:
                return None, "health response had no resilience block"
            return _flatten_dict(block), None
        last_error = f"HTTP {response.status_code}"
        if response.status_code != 429 or attempt >= retries:
            break
        try:
            wait = float((response.headers.get("Retry-After") or "1").strip())
        except ValueError:
            wait = 1.0
        await asyncio.sleep(max(0.25, min(wait, 10.0)))
    return None, last_error


async def hit(
    client: httpx.AsyncClient, state: RunState, endpoint: Endpoint
) -> None:
    started = time.perf_counter()
    try:
        response = await client.request(
            endpoint.method,
            endpoint.path,
            params=endpoint.params,
            json=endpoint.json_body,
            headers=endpoint.headers,
        )
    except httpx.HTTPError as exc:
        endpoint.transport_errors += 1
        state.transport_errors += 1
        if len(endpoint.error_samples) < 5:
            endpoint.error_samples.append(f"{type(exc).__name__}: {exc}"[:300])
        return

    endpoint.latencies_ms.append(round((time.perf_counter() - started) * 1000.0, 3))
    endpoint.status_counts[response.status_code] += 1
    _note_headers(state, response)

    if response.status_code == 429:
        retry_after = (response.headers.get("Retry-After") or "").strip()
        if retry_after:
            endpoint.retry_after_429 += 1
        else:
            endpoint.missing_retry_after += 1
    elif response.status_code >= 500 and len(endpoint.five_xx_samples) < 10:
        endpoint.five_xx_samples.append(
            {
                "status": response.status_code,
                "body": response.text[:300],
            }
        )

    if endpoint.key == "analytics" and response.status_code == 200:
        _note_analytics(state, response)


async def _worker(
    client: httpx.AsyncClient,
    state: RunState,
    deadline: float,
    worker_index: int,
) -> None:
    endpoints = state.endpoints
    count = len(endpoints)
    cursor = worker_index % count
    while time.monotonic() < deadline:
        endpoint = endpoints[cursor % count]
        cursor += 1
        await hit(client, state, endpoint)


# ── Agent telemetry log ───────────────────────────────────────────
_TOKEN_RE = re.compile(r"([A-Za-z_][\w.\-]*)\s*[=:]\s*(-?\d+(?:\.\d+)?)")


def parse_agent_log(raw_path: str) -> dict[str, Any]:
    """Best-effort scan for telemetry batch flush/drop/queue counters.

    The telemetry workstream may log this as text ``key=value`` pairs or as a
    JSON object; both are accepted. Unknown field names are reported as-is so
    a format change never crashes the benchmark.
    """
    if not raw_path:
        return {"provided": False, "available": False}
    path = Path(raw_path).expanduser()
    result: dict[str, Any] = {
        "provided": True,
        "available": False,
        "path": str(path),
    }
    if not path.exists():
        result["error"] = "file not found"
        return result
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    matched_count = 0
    sample_lines: list[str] = []
    field_stats: dict[str, dict[str, float]] = {}

    def add_field(key: str, value: float) -> None:
        stats = field_stats.setdefault(key, {"count": 0, "sum": 0.0, "max": value, "last": value})
        stats["count"] += 1
        stats["sum"] += value
        stats["max"] = max(stats["max"], value)
        stats["last"] = value

    for line in lines:
        lower = line.lower()
        is_batch = "batch" in lower and any(
            word in lower for word in ("flush", "drop", "queue", "telemetry")
        )
        if "telemetry" not in lower and not is_batch:
            continue
        matched_count += 1
        if len(sample_lines) < 5:
            sample_lines.append(line[:500])
        fields: dict[str, float] = {}
        brace = line.find("{")
        if brace != -1:
            try:
                fields.update(_flatten_dict(json.loads(line[brace:])))
            except (ValueError, TypeError):
                pass
        for match in _TOKEN_RE.finditer(line):
            fields.setdefault(match.group(1).lower(), float(match.group(2)))
        for key, value in fields.items():
            add_field(key, value)

    result.update(
        {
            "available": True,
            "line_count": matched_count,
            "sample_lines": sample_lines,
            "fields": {
                key: {
                    "count": int(stats["count"]),
                    "sum": round(stats["sum"], 3),
                    "max": round(stats["max"], 3),
                    "last": round(stats["last"], 3),
                }
                for key, stats in field_stats.items()
            },
        }
    )
    return result


def summarize_telemetry(telemetry: dict[str, Any]) -> dict[str, Any]:
    """Derive flush/drop/queue headline numbers from whatever fields appeared."""
    fields = telemetry.get("fields") or {}
    summary: dict[str, float] = defaultdict(float)
    for key, stats in fields.items():
        lower = key.lower()
        value = stats.get("sum", 0)
        if "queue" in lower or "pending" in lower or "backlog" in lower:
            summary["max_queue"] = max(summary["max_queue"], stats.get("max", 0))
        elif any(word in lower for word in ("drop", "loss", "failed", "error")):
            summary["dropped"] += value
        elif any(word in lower for word in ("flush", "sent", "written", "exported")):
            summary["flushed"] += value
    return {key: round(value, 3) for key, value in summary.items()}


# ── Report rendering ──────────────────────────────────────────────
def _report_paths(raw_output: str) -> tuple[Path, Path]:
    if not raw_output:
        json_path = DEFAULT_OUTPUT
    else:
        candidate = Path(raw_output).expanduser()
        if candidate.exists() and candidate.is_dir():
            json_path = candidate / "load_test_report.json"
        elif candidate.suffix.lower() == ".json":
            json_path = candidate
        else:
            json_path = candidate / "load_test_report.json"
    json_path = json_path.resolve()
    return json_path, json_path.with_suffix(".md")


def _normalize_flat(flat: dict[str, float]) -> dict[str, float]:
    """Map aliases in one flattened resilience source to the three asked-for counters."""
    normalized: dict[str, float] = {}
    for key, value in flat.items():
        lower = key.lower()
        if "cache" in lower and "hit" in lower:
            normalized["cache_hits"] = value
        elif "cache" in lower and "miss" in lower:
            normalized["cache_misses"] = value
        elif any(word in lower for word in ("reject", "denied", "throttl", "blocked")):
            normalized["limiter_rejections"] = value
        elif "429" in lower:
            normalized.setdefault("limiter_rejections", value)
    return normalized


def _normalized_resilience(state: RunState) -> dict[str, float]:
    """Merge the three counter sources, with analytics overriding health.

    Precedence: header-derived fallback, then the /api/health block (delta over
    the measured run when both probes succeeded), then an analytics-body block
    (the source the benchmark spec asks for, when the backend exposes one).
    """
    sources: list[dict[str, float]] = []

    header_flat: dict[str, float] = {}
    for stat_name, stat in state.header_stats.items():
        if stat_name == "x-cache":
            for value, count in stat.values.items():
                upper = value.strip().upper()
                if upper == "HIT":
                    header_flat["header.cache_hits"] = float(count)
                elif upper == "MISS":
                    header_flat["header.cache_misses"] = float(count)
    if header_flat:
        sources.append(header_flat)

    if state.health_after is not None:
        if state.health_before is not None:
            health_flat = {
                f"health.{key}": state.health_after.get(key, 0.0) - state.health_before.get(key, 0.0)
                for key in state.health_after
            }
        else:
            health_flat = {f"health.{key}": value for key, value in state.health_after.items()}
        sources.append(health_flat)

    if state.resilience_last:
        sources.append(
            {f"analytics.{key}": value for key, value in state.resilience_last.items()}
        )

    normalized: dict[str, float] = {}
    for source in sources:
        normalized.update(_normalize_flat(source))
    return normalized


def _endpoint_row(endpoint: Endpoint) -> dict[str, Any]:
    statuses = ", ".join(
        f"{status}: {count}" for status, count in sorted(endpoint.status_counts.items())
    ) or "none"
    return {
        "key": endpoint.key,
        "method": endpoint.method,
        "path": endpoint.path,
        "params": endpoint.params or {},
        "requests": endpoint.requests,
        "status_counts": {str(k): v for k, v in sorted(endpoint.status_counts.items())},
        "status_summary": statuses,
        "p50_ms": endpoint.p50(),
        "p95_ms": endpoint.p95(),
        "transport_errors": endpoint.transport_errors,
        "error_samples": endpoint.error_samples,
        "retry_after_429": endpoint.retry_after_429,
        "missing_retry_after": endpoint.missing_retry_after,
        "five_xx_samples": endpoint.five_xx_samples,
    }


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Dentora resilience benchmark",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Base URL: {report['config']['base_url']}",
        f"- Concurrency: {report['config']['concurrency']}; "
        f"duration: {report['config']['duration_seconds']} s",
        f"- Requests: {summary['requests']} "
        f"({summary['throughput_rps']} req/s)",
        f"- Result: **{'PASS' if report['passed'] else 'FAIL'}**",
        "",
        "## Latency and status codes",
        "",
        "| Endpoint | Requests | Statuses | P50 ms | P95 ms | 429s | Errors |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    for endpoint in report["endpoints"]:
        lines.append(
            "| {method} {path} | {requests} | {status_summary} | {p50} | {p95} | "
            "{retry}/{total429} | {errors} |".format(
                method=endpoint["method"],
                path=endpoint["path"],
                requests=endpoint["requests"],
                status_summary=endpoint["status_summary"],
                p50=endpoint["p50_ms"] if endpoint["p50_ms"] is not None else "—",
                p95=endpoint["p95_ms"] if endpoint["p95_ms"] is not None else "—",
                retry=endpoint["retry_after_429"],
                total429=endpoint["retry_after_429"] + endpoint["missing_retry_after"],
                errors=endpoint["transport_errors"],
            )
        )
    lines += [
        "",
        f"Overall: P50 {summary['p50_ms']} ms, P95 {summary['p95_ms']} ms, "
        f"P99 {summary['p99_ms']} ms; 5xx: {summary['five_xx']}; "
        f"429s: {summary['four_29']} "
        f"(with Retry-After: {summary['retry_after_429']}, "
        f"missing: {summary['missing_retry_after']}); "
        f"transport errors: {summary['transport_errors']}.",
        "",
        "## Assertions",
        "",
    ]
    for check in report["assertions"]:
        lines.append(
            f"- {'PASS' if check['passed'] else 'FAIL'} — {check['name']}: "
            f"{check['detail']}"
        )
    if report["warnings"]:
        lines += ["", "## Warnings", ""]
        lines += [f"- {warning}" for warning in report["warnings"]]

    resilience = report["resilience"]
    lines += [
        "",
        "## Resilience counters",
        "",
        f"- Source: {resilience['source']}",
    ]
    if resilience.get("normalized"):
        lines.append(
            "- Normalized: "
            + ", ".join(
                f"`{key}`={value}" for key, value in resilience["normalized"].items()
            )
        )
    if resilience.get("analytics_last"):
        lines.append(
            "- Analytics block (last sample): `"
            + json.dumps(resilience["analytics_last"], sort_keys=True)
            + "`"
        )
        if resilience.get("analytics_delta"):
            lines.append(
                "- Analytics block delta (first → last): `"
                + json.dumps(resilience["analytics_delta"], sort_keys=True)
                + "`"
            )
    health = resilience.get("health")
    if health:
        lines.append(f"- Health block source: `{health['path']}`")
        if health.get("delta"):
            lines.append(
                "- Health delta over the run: `"
                + json.dumps(health["delta"], sort_keys=True)
                + "`"
            )
        if health.get("after"):
            lines.append(
                "- Health after the run: `"
                + json.dumps(health["after"], sort_keys=True)
                + "`"
            )
        if health.get("error"):
            lines.append(f"- Health probe note: {health['error']}")
    if resilience.get("headers"):
        lines.append("")
        lines.append("| Header | Count | First | Last | Values |")
        lines.append("|---|---:|---|---|---|")
        for name, stat in resilience["headers"].items():
            values = ", ".join(
                f"{item['value']}×{item['count']}" for item in stat["values"][:5]
            )
            lines.append(
                f"| `{name}` | {stat['count']} | {stat['first']} | "
                f"{stat['last']} | {values} |"
            )
    if not resilience.get("normalized") and not resilience.get("headers"):
        lines.append(
            "- No resilience counters were exposed in the analytics body, "
            "/api/health, or response headers."
        )

    telemetry = report["agent_telemetry"]
    lines += ["", "## Agent telemetry", ""]
    if not telemetry.get("provided"):
        lines.append("- No agent log was supplied (`--agent-log`).")
    elif not telemetry.get("available"):
        lines.append(f"- Agent log unavailable: {telemetry.get('error', 'unknown')}.")
    else:
        lines.append(
            f"- Matched {telemetry['line_count']} telemetry-batch line(s) in "
            f"`{telemetry['path']}`."
        )
        if telemetry.get("summary"):
            lines.append(
                "- Headline: "
                + ", ".join(
                    f"`{key}`={value}" for key, value in telemetry["summary"].items()
                )
            )
        if telemetry.get("fields"):
            lines.append("")
            lines.append("| Field | Count | Sum | Max | Last |")
            lines.append("|---|---:|---:|---:|---:|")
            for key, stats in telemetry["fields"].items():
                lines.append(
                    f"| `{key}` | {stats['count']} | {stats['sum']} | "
                    f"{stats['max']} | {stats['last']} |"
                )
        if telemetry.get("sample_lines"):
            lines += ["", "Sample lines:", "", "```"]
            lines += telemetry["sample_lines"]
            lines += ["```"]

    if report.get("skipped_endpoints"):
        lines += ["", "## Endpoints not exercised", ""]
        lines += [f"- {item}" for item in report["skipped_endpoints"]]

    lines += ["", "## Assumptions", ""]
    lines += [f"- {item}" for item in report["assumptions"]]
    lines.append("")
    return "\n".join(lines)


def build_report(
    args: argparse.Namespace,
    state: RunState,
    skipped: list[str],
    service_id: str,
    service_source: str | None,
    measured_seconds: float,
    telemetry: dict[str, Any],
    assumptions: list[str],
) -> dict[str, Any]:
    endpoint_rows = [_endpoint_row(endpoint) for endpoint in state.endpoints]
    status_counts: Counter = Counter()
    all_latencies: list[float] = []
    for endpoint in state.endpoints:
        status_counts.update(endpoint.status_counts)
        all_latencies.extend(endpoint.latencies_ms)
    total_requests = sum(endpoint.requests for endpoint in state.endpoints)
    five_xx = sum(count for status, count in status_counts.items() if status >= 500)
    four_29 = status_counts.get(429, 0)
    retry_after_429 = sum(ep.retry_after_429 for ep in state.endpoints)
    missing_retry_after = sum(ep.missing_retry_after for ep in state.endpoints)

    assertions = [
        {
            "name": "no_5xx",
            "passed": five_xx == 0,
            "detail": f"{five_xx} 5xx response(s)",
        },
        {
            "name": "retry_after_on_429",
            "passed": missing_retry_after == 0,
            "detail": (
                f"{retry_after_429} 429(s) with Retry-After, "
                f"{missing_retry_after} without"
            ),
        },
        {
            "name": "no_transport_errors",
            "passed": state.transport_errors == 0,
            "detail": f"{state.transport_errors} connection/timeout error(s)",
        },
    ]
    warnings: list[str] = []
    if four_29 == 0:
        warnings.append(
            "The auth limiter did not return 429 during this run; the backend may "
            "not rate-limit /api/auth/login, the limit may exceed the generated "
            "load, or the duration was too short."
        )
    if state.token_supplied and state.analytics_samples == 0:
        warnings.append(
            "/api/analytics/summary returned no 200 response; a staff token is "
            "required to read the resilience block."
        )
    if any("POST login" in item for item in skipped):
        warnings.append("The login endpoint was not present in the OpenAPI schema.")
    if not args.token:
        warnings.append(
            "No staff token was supplied, so /api/analytics/summary was not called."
        )
    if state.health_path and state.health_after is None:
        warnings.append(
            f"/api/health resilience probe failed: {state.health_error or 'unknown'}"
        )

    resilience_source = "not exposed"
    normalized = _normalized_resilience(state)
    if state.analytics_blocks:
        resilience_source = "analytics response body"
    elif state.health_after is not None:
        resilience_source = f"{state.health_path} resilience block"
    elif state.header_stats:
        resilience_source = "response headers (no resilience block found)"

    health_report: dict[str, Any] | None = None
    if state.health_path:
        health_delta: dict[str, float] = {}
        if state.health_before is not None and state.health_after is not None:
            health_delta = {
                key: round(value - state.health_before.get(key, 0.0), 3)
                for key, value in state.health_after.items()
                if not _is_non_additive(key)
            }

        def _numbers(block: dict[str, float] | None) -> dict[str, Any] | None:
            if block is None:
                return None
            return {
                key: int(value) if float(value).is_integer() else value
                for key, value in block.items()
            }

        health_report = {
            "path": state.health_path,
            "before": _numbers(state.health_before),
            "after": _numbers(state.health_after),
            "delta": _numbers(health_delta) if health_delta else None,
            "error": state.health_error,
        }

    delta: dict[str, float] = {}
    for key, last in state.resilience_last.items():
        first = state.resilience_first.get(key)
        if first is not None and isinstance(first, (int, float)):
            if _is_non_additive(key):
                continue
            delta[key] = round(last - first, 3)

    headers_report = {}
    for name, stat in sorted(state.header_stats.items()):
        headers_report[name] = {
            "count": stat.count,
            "first": stat.first,
            "last": stat.last,
            "values": [
                {"value": value, "count": count}
                for value, count in stat.values.most_common(10)
            ],
        }

    telemetry_summary = summarize_telemetry(telemetry) if telemetry.get("available") else {}
    if telemetry_summary:
        telemetry["summary"] = telemetry_summary

    passed = all(check["passed"] for check in assertions)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "base_url": args.base_url.rstrip("/"),
            "concurrency": args.concurrency,
            "duration_seconds": args.duration,
            "token_supplied": bool(args.token),
            "agent_log": args.agent_log or None,
            "timeout_seconds": args.timeout,
            "service_id": service_id,
            "service_id_source": service_source,
            "health_path": state.health_path,
            "python": sys.version.split()[0],
            "httpx": httpx.__version__,
        },
        "summary": {
            "requests": total_requests,
            "measured_seconds": round(measured_seconds, 3),
            "throughput_rps": (
                round(total_requests / measured_seconds, 1)
                if measured_seconds > 0
                else 0.0
            ),
            "status_counts": {str(k): v for k, v in sorted(status_counts.items())},
            "five_xx": five_xx,
            "four_29": four_29,
            "retry_after_429": retry_after_429,
            "missing_retry_after": missing_retry_after,
            "transport_errors": state.transport_errors,
            "p50_ms": percentile(all_latencies, 50),
            "p95_ms": percentile(all_latencies, 95),
            "p99_ms": percentile(all_latencies, 99),
        },
        "endpoints": endpoint_rows,
        "skipped_endpoints": skipped,
        "resilience": {
            "source": resilience_source,
            "normalized": normalized,
            "analytics_samples": state.analytics_samples,
            "analytics_blocks": state.analytics_blocks,
            "analytics_errors": state.analytics_errors,
            "analytics_last": {
                key: int(value) if value.is_integer() else value
                for key, value in state.resilience_last.items()
            },
            "analytics_delta": {
                key: int(value) if value.is_integer() else value
                for key, value in delta.items()
            },
            "health": health_report,
            "headers": headers_report,
        },
        "agent_telemetry": telemetry,
        "assertions": assertions,
        "warnings": warnings,
        "passed": passed,
        "assumptions": assumptions,
    }


# ── Main ──────────────────────────────────────────────────────────
async def run(args: argparse.Namespace) -> int:
    base_url = args.base_url.rstrip("/")
    limits = httpx.Limits(
        max_connections=max(10, args.concurrency * 2),
        max_keepalive_connections=max(10, args.concurrency),
    )
    assumptions: list[str] = [
        "Availability query parameters come from /openapi.json; required "
        "parameters are filled with a discovered service id and today's date "
        "(the benchmark host's local date, matching the clinic timezone in "
        "the normal deployment).",
        "The only mutating request is a deliberately invalid login; no clinic "
        "records are created or changed.",
        "A resilience block is read from /api/analytics/summary when the staff "
        "token is accepted; otherwise resilience-related headers are reported.",
        "The backend's /api/health resilience block is snapshotted before and "
        "after the measured run, and its delta is reported as an additional "
        "source for cache hits/misses and limiter rejections.",
        "429 Retry-After presence is checked on every 429, regardless of endpoint.",
    ]

    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(args.timeout),
        limits=limits,
        headers={"User-Agent": "dentora-resilience-benchmark/1.0"},
    ) as client:
        try:
            response = await client.get("/openapi.json")
            response.raise_for_status()
            spec = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            print(
                f"Could not read {base_url}/openapi.json: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            print(
                "Start the backend first (see services/agent/tests/resilience/README.md).",
                file=sys.stderr,
            )
            return 2
        if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
            print("The OpenAPI document has no paths; cannot benchmark.", file=sys.stderr)
            return 2

        service_id, service_source = await discover_service_id(client, spec)
        if service_source is None:
            assumptions.append(
                "No service list could be read; availability used service_id=1, "
                "so 404 responses there are expected."
            )

        health_path = _pick_path(spec, ("/api/health",), "get")
        health_before, health_error_before = await probe_health(
            client, health_path, retries=2
        )

        today = date.today()
        endpoints: list[Endpoint] = []
        skipped: list[str] = []

        clinic_path = _pick_path(spec, CLINIC_PATHS, "get")
        if clinic_path:
            endpoints.append(Endpoint("clinic", "GET", clinic_path))
        else:
            skipped.append("GET clinic: no candidate path in OpenAPI")

        services_path = _pick_path(spec, SERVICES_PATHS, "get")
        if services_path:
            endpoints.append(Endpoint("services", "GET", services_path))
        else:
            skipped.append("GET services: no candidate path in OpenAPI")

        availability_path = _pick_path(spec, AVAILABILITY_PATHS, "get")
        if availability_path:
            params = _query_params(spec, availability_path, "get", service_id, today)
            endpoints.append(
                Endpoint("availability", "GET", availability_path, params=params)
            )
            assumptions.append(
                f"Availability request: GET {availability_path} "
                f"with {json.dumps(params, sort_keys=True)}."
            )
        else:
            skipped.append("GET availability: no candidate path in OpenAPI")

        login_path = _pick_path(spec, LOGIN_PATHS, "post")
        if login_path:
            endpoints.append(
                Endpoint("login", "POST", login_path, json_body=dict(BAD_LOGIN))
            )
        else:
            skipped.append("POST login: no candidate path in OpenAPI")

        if args.token:
            analytics_path = _pick_path(spec, ANALYTICS_PATHS, "get")
            if analytics_path:
                endpoints.append(
                    Endpoint(
                        "analytics",
                        "GET",
                        analytics_path,
                        headers={"Authorization": f"Bearer {args.token}"},
                    )
                )
            else:
                skipped.append("GET analytics: no candidate path in OpenAPI")
        else:
            skipped.append(
                "GET analytics: skipped because no --token / LOAD_TEST_TOKEN was supplied"
            )

        if not endpoints:
            print("No benchmark endpoints were found in the OpenAPI document.", file=sys.stderr)
            for item in skipped:
                print(f"  - {item}", file=sys.stderr)
            return 2

        state = RunState(
            base_url=base_url,
            endpoints=endpoints,
            token_supplied=bool(args.token),
            health_path=health_path,
            health_before=health_before,
            health_error=health_error_before if health_before is None else None,
        )
        print(
            f"Benchmarking {base_url} with {args.concurrency} clients for "
            f"{args.duration:g}s across "
            + ", ".join(f"{ep.method} {ep.path}" for ep in endpoints)
        )
        started = time.monotonic()
        deadline = started + args.duration
        await asyncio.gather(
            *(
                _worker(client, state, deadline, index)
                for index in range(args.concurrency)
            )
        )
        measured_seconds = time.monotonic() - started

        # The health route shares the public per-IP bucket, which the benchmark
        # just exhausted; honor its Retry-After for a bounded number of tries.
        health_after, health_error_after = await probe_health(
            client, health_path, retries=4
        )
        state.health_after = health_after
        if health_after is None:
            state.health_error = health_error_after or state.health_error
        else:
            state.health_error = None

    telemetry = parse_agent_log(args.agent_log)
    report = build_report(
        args,
        state,
        skipped,
        service_id,
        service_source,
        measured_seconds,
        telemetry,
        assumptions,
    )

    json_path, markdown_path = _report_paths(args.output)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    markdown_path.write_text(render_markdown(report) + "\n", encoding="utf-8")

    summary = report["summary"]
    print(
        f"Requests: {summary['requests']} | "
        f"throughput: {summary['throughput_rps']} req/s | "
        f"P50: {summary['p50_ms']} ms | P95: {summary['p95_ms']} ms"
    )
    print(
        "Statuses: "
        + (", ".join(f"{k}: {v}" for k, v in summary["status_counts"].items()) or "none")
    )
    print(
        f"429 with Retry-After: {summary['retry_after_429']}; "
        f"missing: {summary['missing_retry_after']}; "
        f"5xx: {summary['five_xx']}; "
        f"transport errors: {summary['transport_errors']}"
    )
    for check in report["assertions"]:
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['name']}: {check['detail']}")
    for warning in report["warnings"]:
        print(f"  warning: {warning}")
    print(f"Result: {'PASS' if report['passed'] else 'FAIL'}")
    print(f"JSON report: {json_path}")
    print(f"Markdown summary: {markdown_path}")
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
