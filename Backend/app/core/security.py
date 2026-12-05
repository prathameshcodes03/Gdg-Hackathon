"""MVP security helpers.

NOT production-grade. Patient records are protected by an explicitly documented
basic verification mechanism (a per-patient access token, stored hashed, issued
once). No public patient ID alone grants access. No API keys are used here.

Rate limiting is one shared in-process token bucket. The deployment runs a
single uvicorn process, so exact per-process accounting is sufficient and no
Redis/new service is introduced. Buckets are keyed by policy-scoped identity
(IP, agent call id, or authenticated user id); raw bearer tokens are never used
as keys or logged.
"""
import hashlib
import hmac
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass

from fastapi import Request

from app.core.auth import decode_access_token
from app.core.config import get_settings
from app.core.exceptions import RateLimitedError, UnauthorizedError

ACCESS_TOKEN_HEADER = "X-Patient-Token"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CALL_ID_HEADER = "x-call-id"
_MAX_CALL_ID_LEN = 200


def generate_access_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token(provided: str | None, stored_hash: str) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(hash_token(provided), stored_hash)


def require_patient_access(provided: str | None, stored_hash: str) -> None:
    if not verify_token(provided, stored_hash):
        raise UnauthorizedError(
            "Valid patient access token required.", details={"header": ACCESS_TOKEN_HEADER}
        )


def normalize_contact_number(raw: str) -> str:
    """Normalize a phone number; NOT a full libphonenumber validation."""
    keep = [c for c in raw.strip() if c.isdigit() or c == "+"]
    normalized = "".join(keep)
    # reject spaces/dashes removal artifacts and obvious junk
    digits = [c for c in normalized if c.isdigit()]
    if len(digits) < 6 or len(digits) > 15:
        raise ValueError("Contact number must contain 6-15 digits.")
    if normalized.count("+") > 1 or ("+" in normalized and not normalized.startswith("+")):
        raise ValueError("Invalid contact number format.")
    return normalized


@dataclass
class _Bucket:
    tokens: float
    updated_at: float
    capacity: int
    refill_per_second: float


class RateLimiter:
    """In-process token bucket keyed by caller identity.

    Each key holds ``burst`` tokens and refills at ``per_minute / 60`` tokens per
    second. A request spends one token. This preserves the old ``allow`` API
    while exposing the retry delay needed for a ``Retry-After`` header.
    """

    def __init__(
        self,
        per_minute: int = 120,
        burst: int | None = None,
        *,
        clock=None,
    ) -> None:
        self.per_minute = max(1, int(per_minute))
        self.burst = max(1, int(burst if burst is not None else self.per_minute))
        self._clock = clock or time.monotonic
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()
        self._allowed = 0
        self._rejected = 0
        self._last_prune = 0.0
        self._prune_threshold = 1024

    def consume(
        self,
        key: str,
        *,
        limit: int | None = None,
        burst: int | None = None,
    ) -> tuple[bool, int]:
        """Spend one token. Returns ``(allowed, retry_after_seconds)``."""
        capacity = max(
            1,
            int(
                burst
                if burst is not None
                else (limit if limit is not None else self.burst)
            ),
        )
        per_minute = max(1, int(limit if limit is not None else self.per_minute))
        refill = per_minute / 60.0
        now = self._clock()

        with self._lock:
            bucket = self._buckets.get(key)
            if (
                bucket is None
                or bucket.capacity != capacity
                or bucket.refill_per_second != refill
            ):
                # A policy change starts a fresh full bucket so a tightened
                # limit is never bypassed by stale accrued tokens.
                bucket = _Bucket(
                    tokens=float(capacity),
                    updated_at=now,
                    capacity=capacity,
                    refill_per_second=refill,
                )
                self._buckets[key] = bucket
            else:
                elapsed = max(0.0, now - bucket.updated_at)
                bucket.tokens = min(capacity, bucket.tokens + elapsed * refill)
                bucket.updated_at = now

            self._prune_locked(now)
            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                self._allowed += 1
                return True, 0

            self._rejected += 1
            # Compute from whole tokens-per-minute to avoid float drift
            # (1/(1/60) is 60.00000000000001, which would ceil to 61).
            retry = math.ceil((1.0 - bucket.tokens) * 60.0 / per_minute)
            return False, max(1, min(int(retry), 3600))

    def allow(self, key: str, limit: int | None = None, burst: int | None = None) -> bool:
        return self.consume(key, limit=limit, burst=burst)[0]

    def reset(self) -> None:
        """Clear buckets and counters (tests / process-level reset)."""
        with self._lock:
            self._buckets.clear()
            self._allowed = 0
            self._rejected = 0
            self._last_prune = 0.0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "allowed": self._allowed,
                "rejected": self._rejected,
                "tracked_keys": len(self._buckets),
            }

    def _prune_locked(self, now: float) -> None:
        """Drop idle, fully-refilled buckets so keys cannot grow forever."""
        if (
            len(self._buckets) <= self._prune_threshold
            and now - self._last_prune < 60.0
        ):
            return
        self._last_prune = now
        stale: list[str] = []
        for key, bucket in self._buckets.items():
            refill_seconds = (
                bucket.capacity / bucket.refill_per_second
                if bucket.refill_per_second > 0
                else 0.0
            )
            idle_for = now - bucket.updated_at
            if idle_for >= max(60.0, refill_seconds) and bucket.tokens >= bucket.capacity - 0.001:
                stale.append(key)
        for key in stale:
            del self._buckets[key]


# The one limiter every route module shares.
shared_limiter = RateLimiter()


def _client_ip(request: Request) -> str:
    """Use the direct peer address.

    ``X-Forwarded-For`` is deliberately not trusted: it is caller-controlled
    unless a known proxy is configured, which this deployment does not have.
    """
    host = request.client.host if request.client else ""
    return host.strip() or "unknown"


def _bearer_subject(request: Request) -> str | None:
    authorization = request.headers.get("authorization") or ""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    try:
        payload = decode_access_token(token.strip())
    except UnauthorizedError:
        # The route's auth dependency will reject the request; rate limit by IP
        # so an attacker cannot hammer protected routes with junk tokens for
        # free.
        return None
    subject = payload.get("sub")
    if subject is None or isinstance(subject, bool):
        return None
    subject = str(subject).strip()
    return subject or None


def _raise_rate_limited(retry_after: int) -> None:
    retry_after = max(1, int(retry_after))
    raise RateLimitedError(details={"retry_after_seconds": retry_after})


def enforce_auth_rate_limit(request: Request) -> None:
    """POST /api/auth/login and /register: per-IP credential guessing budget."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    allowed, retry_after = shared_limiter.consume(
        f"auth:ip:{_client_ip(request)}",
        limit=settings.rate_limit_auth_per_minute,
        burst=settings.rate_limit_auth_burst,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


def enforce_agent_rate_limits(request: Request) -> None:
    """Agent tool gateway: per-call budget plus a per-IP safety ceiling."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    ip = _client_ip(request)
    call_id = (request.headers.get(_CALL_ID_HEADER) or "").strip()
    if call_id:
        # Bound the key: the header is caller-controlled.
        scoped_key = f"agent:call:{call_id[:_MAX_CALL_ID_LEN]}"
    else:
        # Distinct from the per-IP ceiling key so both buckets stay independent.
        scoped_key = f"agent:anon:{ip}"

    # The per-IP ceiling counts every request first; then the call-scoped
    # budget. A request rejected by the ceiling never spends a call token.
    allowed_ip, retry_after_ip = shared_limiter.consume(
        f"agent:ip:{ip}",
        limit=settings.rate_limit_agent_ip_per_minute,
        burst=settings.rate_limit_agent_ip_burst,
    )
    if not allowed_ip:
        _raise_rate_limited(retry_after_ip)

    allowed, retry_after = shared_limiter.consume(
        scoped_key,
        limit=settings.rate_limit_agent_per_minute,
        burst=settings.rate_limit_agent_burst,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


def enforce_staff_rate_limit(request: Request) -> None:
    """Authenticated APIs: stable per-user key derived from the JWT subject.

    Falls back to the caller IP when no valid bearer token is present, so
    unauthenticated probing cannot bypass the limiter. The raw token never leaves
    this function and is never stored in a bucket key.
    """
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    subject = _bearer_subject(request)
    key = f"staff:user:{subject}" if subject else f"staff:ip:{_client_ip(request)}"
    allowed, retry_after = shared_limiter.consume(
        key,
        limit=settings.rate_limit_staff_per_minute,
        burst=settings.rate_limit_staff_burst,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


def enforce_public_rate_limit(request: Request) -> None:
    """Public discovery reads: per-IP budget."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    allowed, retry_after = shared_limiter.consume(
        f"public:ip:{_client_ip(request)}",
        limit=settings.rate_limit_public_per_minute,
        burst=settings.rate_limit_public_burst,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


def enforce_rate_limit(request: Request, limiter: RateLimiter | None = None) -> None:
    """Backward-compatible generic per-IP limiter (RATE_LIMIT_PER_MINUTE).

    New code should use one of the policy-specific helpers above; they all share
    ``shared_limiter``.
    """
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    active = limiter or shared_limiter
    allowed, retry_after = active.consume(
        f"legacy:ip:{_client_ip(request)}",
        limit=settings.rate_limit_per_minute,
        burst=settings.rate_limit_per_minute,
    )
    if not allowed:
        _raise_rate_limited(retry_after)
