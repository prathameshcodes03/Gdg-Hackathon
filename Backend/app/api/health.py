from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db

router = APIRouter(prefix="/api", tags=["Health"])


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
    return {
        "status": status,
        "application": "AI Dental Clinic Receptionist",
        "scope": "receptionist-only; no medical diagnosis or treatment advice",
        "database": {"connected": db_ok, "detail": db_detail},
    }
