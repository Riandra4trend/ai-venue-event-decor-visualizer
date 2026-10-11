"""UTC time helpers.

All timestamps are stored and handled in UTC. SQLite drops tzinfo on read, so every datetime coming
from the database or from user input must pass through :func:`ensure_utc` before comparisons or
arithmetic with :func:`utcnow` (the ORM column type ``UTCDateTime`` already does this for foundation
models).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utcnow() -> datetime:
    """Current time as an aware UTC datetime."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Return *dt* as an aware UTC datetime.

    Naive datetimes are interpreted as UTC (that is how they are stored); aware datetimes are converted.
    ``None`` passes through.
    """
    if dt is None:
        return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_iso(dt: datetime | None) -> str | None:
    """ISO-8601 string in UTC with a ``Z`` suffix (``None`` passes through)."""
    if dt is None:
        return None
    return ensure_utc(dt).isoformat().replace("+00:00", "Z")  # type: ignore[union-attr]


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp (``Z`` suffix accepted) into an aware UTC datetime."""
    if not value:
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    return ensure_utc(datetime.fromisoformat(text))


def from_timestamp(ts: float) -> datetime:
    """Unix timestamp → aware UTC datetime."""
    return datetime.fromtimestamp(ts, UTC)


def unix_now() -> int:
    """Current Unix time in whole seconds."""
    return int(utcnow().timestamp())


def get_zone(tz_name: str | None, default: str = "Asia/Jakarta") -> ZoneInfo:
    """Return a ``ZoneInfo`` for *tz_name*, falling back to *default* for unknown/empty names."""
    for name in (tz_name, default, "UTC"):
        if not name:
            continue
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return ZoneInfo("UTC")


def is_valid_timezone(tz_name: str | None) -> bool:
    """True when *tz_name* is a known IANA time-zone name."""
    if not tz_name:
        return False
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def today_in(tz_name: str | None) -> date:
    """Today's date in the given time zone (organizations default to Asia/Jakarta)."""
    return utcnow().astimezone(get_zone(tz_name)).date()


def seconds_until(dt: datetime | None) -> float | None:
    """Seconds from now until *dt* (negative when in the past); ``None`` passes through."""
    if dt is None:
        return None
    return (ensure_utc(dt) - utcnow()).total_seconds()  # type: ignore[operator]


__all__ = [
    "UTC",
    "ensure_utc",
    "from_timestamp",
    "get_zone",
    "is_valid_timezone",
    "parse_iso",
    "seconds_until",
    "timedelta",
    "to_iso",
    "today_in",
    "unix_now",
    "utcnow",
]
