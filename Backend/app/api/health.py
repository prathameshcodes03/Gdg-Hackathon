from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.cache import response_cache
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import enforce_public_rate_limit, shared_limiter

router = APIRouter(
    prefix="/api",
    tags=["Health"],
    dependencies=[Depends(enforce_public_rate_limit)],
)


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db_ok = True
    db_detail = "ok"
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - report, do not leak internals
        db_ok = False
        db_detail = "unavailable"
    status = "ok" if db_ok else "degraded"
    settings = get_settings()
    cache_stats = response_cache.stats()
    limiter_stats = shared_limiter.stats()
    return {
        "status": status,
        "application": "AI Dental Clinic Receptionist",
        "scope": "receptionist-only; no medical diagnosis or treatment advice",
        "database": {"connected": db_ok, "detail": db_detail},
        # Backward-compatible additive field: operational counters only, no
        # request or patient data.
        "resilience": {
            "cache": cache_stats,
            "rate_limiter": limiter_stats,
            "cache_hits": cache_stats["hits"],
            "cache_misses": cache_stats["misses"],
            "rejected_requests": limiter_stats["rejected"],
            "cache_enabled": settings.cache_enabled,
            "rate_limit_enabled": settings.rate_limit_enabled,
        },
    }
