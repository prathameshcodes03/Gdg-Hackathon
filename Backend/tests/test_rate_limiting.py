"""Unit tests for the shared in-process rate limiter.

These tests do not touch PostgreSQL: they exercise the token bucket directly
and call the policy helpers with a stub Settings object. Run them without the
DB-requiring conftest with:

    python -m pytest tests/test_rate_limiting.py --noconftest -q
"""
import os
from types import SimpleNamespace

# Importing app.main constructs the app (but does not connect to a database).
# A dummy URL keeps Settings constructible for the router-level integration test.
os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/testdb")
os.environ.setdefault("CACHE_ENABLED", "false")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.core import agent_gateway_auth, security
from app.core.exceptions import (
    AppError,
    RateLimitedError,
    UnauthorizedError,
    app_error_handler,
)
from app.core.security import (
    RateLimiter,
    enforce_agent_rate_limits,
    enforce_auth_rate_limit,
    enforce_public_rate_limit,
    enforce_staff_rate_limit,
    shared_limiter,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_request(*, ip: str = "203.0.113.10", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": raw_headers,
        "client": (ip, 50000),
        "scheme": "http",
        "query_string": b"",
        "server": ("testserver", 80),
        "root_path": "",
    }
    return Request(scope)


def settings_stub(**overrides) -> SimpleNamespace:
    values = {
        "rate_limit_enabled": True,
        "rate_limit_per_minute": 120,
        "rate_limit_auth_per_minute": 5,
        "rate_limit_auth_burst": 10,
        "rate_limit_agent_per_minute": 60,
        "rate_limit_agent_burst": 60,
        "rate_limit_agent_ip_per_minute": 120,
        "rate_limit_agent_ip_burst": 120,
        "rate_limit_staff_per_minute": 120,
        "rate_limit_staff_burst": 120,
        "rate_limit_public_per_minute": 60,
        "rate_limit_public_burst": 60,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture(autouse=True)
def reset_shared_limiter(monkeypatch):
    # Freeze time for the shared limiter: policy tests must not depend on how
    # fast the machine runs the request loop (tokens refill continuously).
    monkeypatch.setattr(shared_limiter, "_clock", lambda: 0.0)
    shared_limiter.reset()
    yield
    shared_limiter.reset()


def test_token_bucket_allows_burst_then_refills():
    clock = FakeClock()
    limiter = RateLimiter(per_minute=60, burst=3, clock=clock)

    assert [limiter.consume("k")[0] for _ in range(3)] == [True, True, True]

    allowed, retry_after = limiter.consume("k")
    assert allowed is False
    assert retry_after == 1  # 60/min == one token per second

    clock.advance(1.0)
    allowed, retry_after = limiter.consume("k")
    assert allowed is True
    assert retry_after == 0


def test_token_bucket_keys_and_stats_are_independent():
    clock = FakeClock()
    limiter = RateLimiter(per_minute=60, burst=1, clock=clock)

    assert limiter.allow("call-a") is True
    assert limiter.allow("call-a") is False
    assert limiter.allow("call-b") is True

    stats = limiter.stats()
    assert stats["allowed"] == 2
    assert stats["rejected"] == 1
    assert stats["tracked_keys"] == 2


def test_retry_after_is_positive_and_bounded_for_slow_refill():
    clock = FakeClock()
    limiter = RateLimiter(per_minute=1, burst=1, clock=clock)

    assert limiter.allow("slow") is True
    allowed, retry_after = limiter.consume("slow")
    assert allowed is False
    assert retry_after == 60


def test_auth_policy_burst_then_reject_per_ip(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())

    # Loopback is NOT exempt while rate limiting is enabled.
    request = make_request(ip="127.0.0.1")
    for _ in range(10):
        enforce_auth_rate_limit(request)

    with pytest.raises(RateLimitedError) as exc:
        enforce_auth_rate_limit(request)
    assert exc.value.code == "RATE_LIMITED"
    assert exc.value.details["retry_after_seconds"] >= 1

    # A different IP has its own bucket.
    enforce_auth_rate_limit(make_request(ip="198.51.100.9"))


def test_agent_policy_per_call_id(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())

    request = make_request(
        ip="198.51.100.20", headers={"X-Call-Id": "call-budget-a"}
    )
    for _ in range(60):
        enforce_agent_rate_limits(request)

    with pytest.raises(RateLimitedError) as exc:
        enforce_agent_rate_limits(request)
    assert exc.value.details["retry_after_seconds"] >= 1

    # Another call id from another IP is independent.
    other = make_request(
        ip="198.51.100.21", headers={"X-Call-Id": "call-budget-b"}
    )
    enforce_agent_rate_limits(other)


def test_agent_policy_per_ip_ceiling_across_call_ids(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())
    ip = "198.51.100.30"
    for call_index in range(3):
        request = make_request(ip=ip, headers={"X-Call-Id": f"call-{call_index}"})
        for _ in range(40):
            enforce_agent_rate_limits(request)

    with pytest.raises(RateLimitedError):
        enforce_agent_rate_limits(
            make_request(ip=ip, headers={"X-Call-Id": "call-over-ceiling"})
        )


def test_agent_policy_falls_back_to_ip_without_call_id(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())
    request = make_request(ip="198.51.100.40")
    for _ in range(60):
        enforce_agent_rate_limits(request)
    with pytest.raises(RateLimitedError):
        enforce_agent_rate_limits(request)


def test_staff_policy_keys_by_jwt_subject_not_raw_token(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())

    def fake_decode(token: str) -> dict:
        if token in {"raw-token-a", "raw-token-b"}:
            return {"sub": "42"}
        raise UnauthorizedError("invalid token")

    monkeypatch.setattr(security, "decode_access_token", fake_decode)

    request_a = make_request(headers={"Authorization": "Bearer raw-token-a"})
    request_b = make_request(headers={"Authorization": "Bearer raw-token-b"})
    for index in range(120):
        enforce_staff_rate_limit(request_a if index % 2 else request_b)

    with pytest.raises(RateLimitedError):
        enforce_staff_rate_limit(request_a)

    # A different subject gets a fresh bucket even from the same IP.
    monkeypatch.setattr(
        security, "decode_access_token", lambda token: {"sub": "43"}
    )
    enforce_staff_rate_limit(
        make_request(headers={"Authorization": "Bearer raw-token-c"})
    )


def test_staff_policy_invalid_token_falls_back_to_ip(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())

    def bad_token(_token: str) -> dict:
        raise UnauthorizedError("invalid token")

    monkeypatch.setattr(security, "decode_access_token", bad_token)
    request = make_request(
        ip="198.51.100.50", headers={"Authorization": "Bearer junk"}
    )
    for _ in range(120):
        enforce_staff_rate_limit(request)
    with pytest.raises(RateLimitedError):
        enforce_staff_rate_limit(request)


def test_public_policy_limits_per_ip(monkeypatch):
    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())
    request = make_request(ip="198.51.100.60")
    for _ in range(60):
        enforce_public_rate_limit(request)
    with pytest.raises(RateLimitedError):
        enforce_public_rate_limit(request)
    enforce_public_rate_limit(make_request(ip="198.51.100.61"))


def test_disabled_setting_bypasses_every_policy(monkeypatch):
    monkeypatch.setattr(
        security, "get_settings", lambda: settings_stub(rate_limit_enabled=False)
    )
    request = make_request(
        ip="198.51.100.70", headers={"X-Call-Id": "disabled-call"}
    )
    for _ in range(500):
        enforce_auth_rate_limit(request)
        enforce_agent_rate_limits(request)
        enforce_staff_rate_limit(request)
        enforce_public_rate_limit(request)

    assert shared_limiter.stats()["rejected"] == 0


def test_agent_router_dependency_returns_429_with_retry_after(monkeypatch):
    """The real app wires the limiter as an /api/agent router dependency."""
    import app.main as main_module

    monkeypatch.setattr(security, "get_settings", lambda: settings_stub())
    monkeypatch.delenv("AGENT_GATEWAY_API_KEY", raising=False)
    monkeypatch.setattr(
        agent_gateway_auth,
        "get_settings",
        lambda: SimpleNamespace(environment="test", agent_gateway_api_key=""),
    )
    client = TestClient(main_module.app, raise_server_exceptions=False)
    headers = {"X-Call-Id": "route-level-call"}

    for _ in range(60):
        assert client.get("/api/agent/health", headers=headers).status_code == 200

    response = client.get("/api/agent/health", headers=headers)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "1"  # 60/min == 1 second/token
    body = response.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["details"]["retry_after_seconds"] == 1


def test_rate_limited_error_handler_sets_retry_after_header():
    app = FastAPI()
    app.add_exception_handler(AppError, app_error_handler)

    @app.get("/limited")
    def limited():
        raise RateLimitedError(details={"retry_after_seconds": 7})

    @app.get("/limited-default")
    def limited_default():
        raise RateLimitedError()

    client = TestClient(app)

    response = client.get("/limited")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "7"
    body = response.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["details"]["retry_after_seconds"] == 7

    default_response = client.get("/limited-default")
    assert default_response.status_code == 429
    assert default_response.headers["Retry-After"] == "60"
    assert (
        default_response.json()["error"]["details"]["retry_after_seconds"] == 60
    )
