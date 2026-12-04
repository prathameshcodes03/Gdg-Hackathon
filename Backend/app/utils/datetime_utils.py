"""Timezone-aware datetime helpers.

Scheduling uses the clinic's configured timezone. Internally we store UTC.
Naive local times are combined with the clinic timezone and converted to UTC;
nonexistent DST local times are rejected. Past appointments are rejected.
"""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.exceptions import ValidationError


def get_tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError(f"Unknown timezone: {name}") from exc


def parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"Invalid date (expected ISO YYYY-MM-DD): {value!r}") from exc


def parse_hhmm(value: str) -> time:
    try:
        parsed = time.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"Invalid time (expected HH:MM): {value!r}") from exc
    if parsed.tzinfo is not None:
        raise ValidationError("Time must not include timezone offset.")
    return parsed.replace(second=0, microsecond=0)


def clinic_today(tz: ZoneInfo) -> date:
    return datetime.now(timezone.utc).astimezone(tz).date()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to aware UTC. Treat naive values as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)




def local_to_utc(day: date, tod: time, tz: ZoneInfo) -> datetime:
    """Combine local clinic date+time -> UTC. Reject nonexistent DST times."""
    naive = datetime.combine(day, tod)
    aware = naive.replace(tzinfo=tz)
    utc = aware.astimezone(timezone.utc)
    # round-trip to detect nonexistent local times (DST gaps)
    back = utc.astimezone(tz).replace(tzinfo=None)
    if back != naive:
        raise ValidationError(
            f"Local time {naive.isoformat()} does not exist in {tz.key} (DST gap)."
        )
    return utc


def fmt_time(t: time) -> str:
    return t.strftime("%H:%M")


def fmt_date(d: date) -> str:
    return d.isoformat()
