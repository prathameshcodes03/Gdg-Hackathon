"""Dependency-free in-process response cache with TTL + version invalidation.

The deployment is one uvicorn backend process, so an in-process cache is exact
and avoids adding Redis. Only serialized response payloads (plain dicts/lists of
primitives) are stored here — never SQLAlchemy ORM instances, which are bound to
the Session that loaded them.

Invalidation has two levels:

* ``cache.invalidate(prefix)`` drops matching keys **and** bumps the version of
  that key namespace, so an entry inserted concurrently by another thread while
  the invalidation runs is still treated as stale.
* ``cache.bump_generation()`` invalidates everything at once.

The cache also owns the ``Cache-Control`` policy for read endpoints so the
header mapping lives in one place.
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

from app.core.config import get_settings

# Availability is the only cached namespace that mutations invalidate.
AVAILABILITY_CACHE_PREFIX = "availability:"
BUSINESS_CACHE_PREFIX = "business:"
ANALYTICS_CACHE_PREFIX = "analytics:"


@dataclass
class _Entry:
    value: Any
    expires_at: float
    epoch: int
    version: int


class TTLCache:
    """Small thread-safe TTL cache with LRU eviction and version generations."""

    def __init__(
        self,
        max_entries: int = 2048,
        default_ttl: float = 300.0,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.default_ttl = max(0.0, float(default_ttl))
        self._clock = clock or time.monotonic
        self._entries: "OrderedDict[str, _Entry]" = OrderedDict()
        self._lock = threading.RLock()
        self._epoch = 0
        self._versions: dict[str, int] = {}
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expired = 0

    @staticmethod
    def _namespace(key: str) -> str:
        return key.split(":", 1)[0] if ":" in key else key

    def configure(
        self, *, max_entries: int | None = None, default_ttl: float | None = None
    ) -> None:
        with self._lock:
            if max_entries is not None:
                self.max_entries = max(1, int(max_entries))
                self._evict_locked()
            if default_ttl is not None:
                self.default_ttl = max(0.0, float(default_ttl))

    def get(self, key: str) -> Any | None:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            namespace = self._namespace(key)
            if (
                entry.expires_at <= now
                or entry.epoch != self._epoch
                or entry.version != self._versions.get(namespace, 0)
            ):
                self._entries.pop(key, None)
                self._expired += 1
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return entry.value

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        effective_ttl = self.default_ttl if ttl is None else float(ttl)
        if effective_ttl <= 0:
            return
        now = self._clock()
        namespace = self._namespace(key)
        with self._lock:
            self._store_locked(
                key,
                value,
                effective_ttl,
                now=now,
                epoch=self._epoch,
                version=self._versions.get(namespace, 0),
            )

    def _store_if_current(
        self,
        key: str,
        value: Any,
        ttl: float | None,
        *,
        epoch: int,
        version: int,
    ) -> bool:
        """Store only if no invalidation happened while the value was computed."""
        effective_ttl = self.default_ttl if ttl is None else float(ttl)
        if effective_ttl <= 0:
            return False
        now = self._clock()
        namespace = self._namespace(key)
        with self._lock:
            if (
                epoch != self._epoch
                or version != self._versions.get(namespace, 0)
            ):
                return False
            self._store_locked(
                key,
                value,
                effective_ttl,
                now=now,
                epoch=epoch,
                version=version,
            )
            return True

    def _store_locked(
        self,
        key: str,
        value: Any,
        ttl: float,
        *,
        now: float,
        epoch: int,
        version: int,
    ) -> None:
        self._entries[key] = _Entry(
            value=value,
            expires_at=now + ttl,
            epoch=epoch,
            version=version,
        )
        self._entries.move_to_end(key)
        self._evict_locked()

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._entries.pop(key, None) is not None

    def get_or_set(
        self, key: str, factory: Callable[[], Any], ttl: float | None = None
    ) -> Any:
        # Capture the generation BEFORE reading/computing. If a mutation
        # invalidates this namespace while the factory is running (for example a
        # booking committing during an availability query), the computed value
        # must not be stored under the new generation.
        namespace = self._namespace(key)
        with self._lock:
            epoch = self._epoch
            version = self._versions.get(namespace, 0)

        value = self.get(key)
        if value is not None:
            return value
        # The factory runs outside the lock: it may perform a DB query and must
        # not serialize unrelated cache users behind it.
        value = factory()
        if value is not None:
            self._store_if_current(
                key, value, ttl, epoch=epoch, version=version
            )
        return value

    def invalidate(self, prefix: str = "") -> int:
        """Drop keys matching ``prefix`` (or all) and bump their generation."""
        with self._lock:
            if not prefix:
                self._epoch += 1
                removed = len(self._entries)
                self._entries.clear()
                return removed
            removed_keys = [key for key in self._entries if key.startswith(prefix)]
            for key in removed_keys:
                del self._entries[key]
            namespace = self._namespace(prefix)
            self._versions[namespace] = self._versions.get(namespace, 0) + 1
            return len(removed_keys)

    def bump_generation(self, namespace: str | None = None) -> int:
        with self._lock:
            if namespace is None:
                self._epoch += 1
                return self._epoch
            self._versions[namespace] = self._versions.get(namespace, 0) + 1
            return self._versions[namespace]

    def generation(self, namespace: str | None = None) -> int:
        with self._lock:
            if namespace is None:
                return self._epoch
            return self._versions.get(namespace, 0)

    def clear(self) -> None:
        with self._lock:
            self._epoch += 1
            self._entries.clear()
            self._versions.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0
            self._expired = 0

    def stats(self) -> dict[str, int | float]:
        with self._lock:
            total = self._hits + self._misses
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": len(self._entries),
                "evictions": self._evictions,
                "expired": self._expired,
                "hit_rate": round(self._hits / total, 3) if total else 0.0,
                "generation": self._epoch,
            }

    def _evict_locked(self) -> None:
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
            self._evictions += 1


# One cache for the whole process. Payloads are plain serializable values.
response_cache = TTLCache()


def make_cache_key(namespace: str, **params: Any) -> str:
    """Build a collision-free key from a namespace and query parameters.

    Parameters are canonicalized (sorted JSON) so the same query always maps to
    the same key regardless of argument order.
    """
    if not params:
        return f"{namespace}:"
    encoded = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return f"{namespace}:{encoded}"


def caching_enabled() -> bool:
    return get_settings().cache_enabled


def cached(key: str, ttl: float, factory: Callable[[], Any]) -> Any:
    """Return a cached value or compute and store it (honoring CACHE_ENABLED)."""
    if not caching_enabled():
        return factory()
    return response_cache.get_or_set(key, factory, ttl)


def invalidate_availability() -> int:
    """Invalidate every availability payload after an appointment mutation."""
    return response_cache.invalidate(AVAILABILITY_CACHE_PREFIX)


_NO_STORE_PREFIXES = (
    "/api/auth",
    "/api/agent/identity",
    "/api/agent/appointments",
    "/api/agent/handoffs",
    "/api/patients",
    "/api/appointments",
    "/api/handoffs",
    "/api/calls",
    "/api/admin",
    "/api/livekit",
    "/api/profile",
)


def cache_control_for_path(method: str, path: str) -> str | None:
    """Return the Cache-Control header value for a request path.

    Business/discovery reads cache for 5 minutes, availability for 10 seconds
    (it is invalidated on booking writes), and the analytics summary for 30
    seconds. Identity, patient, appointment, and auth reads must never be
    stored by a proxy or browser.
    """
    if method.upper() not in {"GET", "HEAD"}:
        return "no-store"
    normalized = path.rstrip("/") or "/"
    if normalized in {"/api/health", "/api/agent/health"}:
        return "no-store"
    if normalized.startswith(_NO_STORE_PREFIXES):
        return "no-store"
    if normalized == "/api/analytics/summary":
        return "private, max-age=30"
    if normalized in {"/api/availability", "/api/agent/availability"}:
        return "private, max-age=10"
    if normalized in {"/api/clinic", "/api/agent/business"}:
        return "private, max-age=300"
    if normalized == "/api/services" or normalized.startswith("/api/services/"):
        return "private, max-age=300"
    if normalized == "/api/dentists" or normalized.startswith("/api/dentists/"):
        return "private, max-age=300"
    if normalized == "/api/agent/services":
        return "private, max-age=300"
    if normalized.startswith("/api/agent"):
        return "no-store"
    return None
