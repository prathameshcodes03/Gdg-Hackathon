"""MVP security helpers.

NOT production-grade. Patient records are protected by an explicitly documented
basic verification mechanism (a per-patient access token, stored hashed, issued
once). No public patient ID alone grants access. No API keys are used here.
"""
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import get_settings
from app.core.exceptions import RateLimitedError, UnauthorizedError

ACCESS_TOKEN_HEADER = "X-Patient-Token"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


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


class RateLimiter:
    """Simple in-memory sliding-window limiter per key. MVP only; not distributed."""

    def __init__(self, per_minute: int = 120):
        self.per_minute = max(1, per_minute)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int | None = None) -> bool:
        max_hits = max(1, limit if limit is not None else self.per_minute)
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            window = self._hits[key]
            while window and window[0] < cutoff:
                window.popleft()
            if len(window) >= max_hits:
                return False
            window.append(now)
            # Periodically prune stale empty buckets to avoid unbounded growth.
            if len(self._hits) > 1000:
                stale = [k for k, q in self._hits.items() if not q or q[-1] < cutoff]
                for k in stale:
                    del self._hits[k]
            return True


def enforce_rate_limit(request: Request, limiter: RateLimiter) -> None:
    """Apply configured per-IP rate limiting for an endpoint."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    key = request.client.host if request.client else "unknown"
    if not limiter.allow(key, limit=settings.rate_limit_per_minute):
        raise RateLimitedError(details={"retry_after_seconds": 60})
