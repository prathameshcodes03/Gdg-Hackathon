"""Unit tests for the dependency-free response cache.

No PostgreSQL is required. Run without the DB-requiring conftest:

    python -m pytest tests/test_cache.py --noconftest -q
"""
import threading
from types import SimpleNamespace

import pytest

from app.core import cache as cache_module
from app.core.cache import (
    TTLCache,
    cache_control_for_path,
    cached,
    invalidate_availability,
    make_cache_key,
    response_cache,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def clean_global_cache():
    response_cache.clear()
    yield
    response_cache.clear()


def make_cache(max_entries: int = 8, default_ttl: float = 60.0, clock=None) -> TTLCache:
    return TTLCache(max_entries=max_entries, default_ttl=default_ttl, clock=clock)


def test_set_get_and_delete():
    cache = make_cache()
    assert cache.get("business:clinic") is None

    cache.set("business:clinic", {"name": "Test Clinic"})
    assert cache.get("business:clinic") == {"name": "Test Clinic"}
    assert cache.delete("business:clinic") is True
    assert cache.get("business:clinic") is None
    assert cache.delete("business:clinic") is False


def test_entries_expire_after_ttl():
    clock = FakeClock()
    cache = make_cache(clock=clock)
    cache.set("availability:public", {"slots": []}, ttl=5)

    clock.advance(4.9)
    assert cache.get("availability:public") == {"slots": []}

    clock.advance(0.1)
    assert cache.get("availability:public") is None


def test_zero_ttl_is_not_cached():
    cache = make_cache()
    cache.set("k", "v", ttl=0)
    assert cache.get("k") is None


def test_lru_eviction_respects_max_entries():
    cache = make_cache(max_entries=2)
    cache.set("a", 1)
    cache.set("b", 2)

    # Touch "a" so "b" becomes the least recently used entry.
    assert cache.get("a") == 1
    cache.set("c", 3)

    assert cache.get("a") == 1
    assert cache.get("c") == 3
    assert cache.get("b") is None
    assert cache.stats()["entries"] == 2
    assert cache.stats()["evictions"] == 1


def test_hit_and_miss_stats():
    cache = make_cache()
    cache.set("k", "v")

    assert cache.get("k") == "v"
    assert cache.get("missing") is None

    stats = cache.stats()
    assert stats["hits"] == 1
    assert stats["misses"] == 1
    assert stats["hit_rate"] == 0.5


def test_namespace_invalidation_bumps_generation():
    cache = make_cache()
    cache.set("availability:public:x", 1, ttl=60)
    cache.set("business:clinic", 2, ttl=60)
    before = cache.generation("availability")

    removed = cache.invalidate("availability:")

    assert removed == 1
    assert cache.get("availability:public:x") is None
    assert cache.get("business:clinic") == 2
    assert cache.generation("availability") == before + 1


def test_bump_generation_invalidates_existing_entries_without_deleting():
    cache = make_cache()
    cache.set("availability:public:x", 1, ttl=60)

    cache.bump_generation("availability")

    # The stale entry is still present until it expires or is evicted; the
    # version check alone makes it invisible.
    assert cache.stats()["entries"] == 1
    assert cache.get("availability:public:x") is None


def test_global_generation_bump_invalidates_every_namespace():
    cache = make_cache()
    cache.set("availability:public:x", 1)
    cache.set("business:clinic", 2)

    cache.bump_generation()

    assert cache.get("availability:public:x") is None
    assert cache.get("business:clinic") is None


def test_clear_resets_entries_and_stats():
    cache = make_cache()
    cache.set("k", "v")
    assert cache.get("k") == "v"

    cache.clear()

    assert cache.get("k") is None
    stats = cache.stats()
    assert stats["entries"] == 0
    assert stats["hits"] == 0
    assert stats["misses"] == 1  # only the post-clear lookup


def test_thread_safety_under_concurrent_set_get():
    cache = make_cache(max_entries=64, default_ttl=60)
    errors: list[BaseException] = []

    def worker(worker_id: int) -> None:
        try:
            for index in range(250):
                key = f"business:{worker_id}:{index % 20}"
                cache.set(key, index, ttl=60)
                cache.get(key)
                cache.invalidate("availability:")
        except BaseException as exc:  # noqa: BLE001 - recorded for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert cache.stats()["entries"] <= 64


def test_make_cache_key_is_param_order_independent():
    first = make_cache_key(
        "availability", service_id=3, date="2026-01-02", dentist_id=None
    )
    second = make_cache_key(
        "availability", dentist_id=None, date="2026-01-02", service_id=3
    )
    other = make_cache_key(
        "availability", service_id=4, date="2026-01-02", dentist_id=None
    )

    assert first == second
    assert first != other
    assert first.startswith("availability:")


def test_cache_control_policy_matches_endpoint_families():
    assert cache_control_for_path("GET", "/api/clinic") == "private, max-age=300"
    assert (
        cache_control_for_path("GET", "/api/services/3")
        == "private, max-age=300"
    )
    assert (
        cache_control_for_path("GET", "/api/dentists/3/schedule")
        == "private, max-age=300"
    )
    assert (
        cache_control_for_path("GET", "/api/agent/business")
        == "private, max-age=300"
    )
    assert (
        cache_control_for_path("GET", "/api/agent/services")
        == "private, max-age=300"
    )
    assert cache_control_for_path("GET", "/api/availability") == "private, max-age=10"
    assert (
        cache_control_for_path("GET", "/api/agent/availability")
        == "private, max-age=10"
    )
    assert (
        cache_control_for_path("GET", "/api/analytics/summary")
        == "private, max-age=30"
    )

    for path in (
        "/api/auth/login",
        "/api/auth/me",
        "/api/agent/identity/verify",
        "/api/patients/1",
        "/api/appointments/1",
        "/api/agent/appointments/1",
        "/api/handoffs/1",
        "/api/calls",
        "/api/profile",
        "/api/livekit/token",
        "/api/admin/doctors",
        "/api/health",
    ):
        assert cache_control_for_path("GET", path) == "no-store", path

    assert cache_control_for_path("POST", "/api/clinic") == "no-store"
    assert cache_control_for_path("GET", "/api/unknown") is None


def test_cached_honors_cache_enabled_flag(monkeypatch):
    calls = {"count": 0}

    def factory():
        calls["count"] += 1
        return {"value": calls["count"]}

    monkeypatch.setattr(
        cache_module, "get_settings", lambda: SimpleNamespace(cache_enabled=True)
    )
    first = cached("business:test", 60, factory)
    second = cached("business:test", 60, factory)

    assert first == second == {"value": 1}
    assert calls["count"] == 1
    stats = response_cache.stats()
    assert stats["hits"] == 1
    assert stats["misses"] == 1

    monkeypatch.setattr(
        cache_module, "get_settings", lambda: SimpleNamespace(cache_enabled=False)
    )
    assert cached("business:test", 60, factory) == {"value": 2}
    assert cached("business:test", 60, factory) == {"value": 3}
    assert calls["count"] == 3


def test_cached_does_not_store_value_computed_across_an_invalidation(monkeypatch):
    monkeypatch.setattr(
        cache_module, "get_settings", lambda: SimpleNamespace(cache_enabled=True)
    )

    def factory():
        # A booking commits and invalidates availability while the factory is
        # still computing the (now stale) slot list.
        response_cache.invalidate("availability:")
        return {"slots": ["stale"]}

    result = cached("availability:race", 60, factory)

    assert result == {"slots": ["stale"]}  # this response still returns
    assert response_cache.get("availability:race") is None  # but is not cached


def test_invalidate_availability_only_drops_availability_keys():
    response_cache.set("availability:public:x", {"slots": [1]}, ttl=60)
    response_cache.set("availability:agent:y", {"slots": [2]}, ttl=60)
    response_cache.set("business:clinic", {"name": "Clinic"}, ttl=60)

    removed = invalidate_availability()

    assert removed == 2
    assert response_cache.get("availability:public:x") is None
    assert response_cache.get("availability:agent:y") is None
    assert response_cache.get("business:clinic") == {"name": "Clinic"}
