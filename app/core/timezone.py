"""Canonical timezone helpers for the Lumina platform.

All application-created datetimes are timezone-aware and use SAST.
PostgreSQL TIMESTAMPTZ stores absolute instants; database sessions are
configured to display and interpret those instants in Africa/Johannesburg.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

SAST = ZoneInfo("Africa/Johannesburg")
SYSTEM_TIMEZONE = "Africa/Johannesburg"


def now_sast() -> datetime:
    """Return the current timezone-aware South African Standard Time."""
    return datetime.now(SAST)


def today_sast() -> date:
    """Return the current calendar date in South Africa."""
    return now_sast().date()


def to_sast(value: datetime | None) -> datetime | None:
    """Convert an aware datetime to SAST without changing its instant."""
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required.")
    return value.astimezone(SAST)
