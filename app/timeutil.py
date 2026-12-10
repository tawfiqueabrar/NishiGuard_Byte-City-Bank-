"""Timestamp helpers.

All timestamps on the wire are strictly `YYYY-MM-DDTHH:MM:SS+06:00`
(Bangladesh Standard Time). The parsers here are deliberately strict: a regex
plus a real date parse, so `2026-13-45T99:99:99+06:00` is rejected.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

# The only accepted wire format.
TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
# Strict `YYYY-MM-DD`.
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DHAKA = timezone(timedelta(hours=6), "UTC+06:00")


def parse_ts(s: str) -> datetime:
    """Parse a strict `YYYY-MM-DDTHH:MM:SS+06:00` timestamp.

    Returns an aware datetime. Raises ValueError on anything else.
    """
    if not isinstance(s, str) or not TS_PATTERN.match(s):
        raise ValueError(f"not a strict +06:00 timestamp: {s!r}")
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def parse_date(s: str) -> date:
    """Parse a strict `YYYY-MM-DD` date.

    Raises ValueError on anything else.
    """
    if not isinstance(s, str) or not DATE_PATTERN.match(s):
        raise ValueError(f"not a strict YYYY-MM-DD date: {s!r}")
    return date.fromisoformat(s)


def minutes_between(earlier: datetime, later: datetime) -> int:
    """Whole minutes between two instants, floored (never negative).

    The two datetimes may be naive or aware; if their awareness differs the
    naive one is read as Dhaka time.
    """
    earlier = _as_dhaka(earlier)
    later = _as_dhaka(later)
    delta = later - earlier
    return int(delta.total_seconds() // 60)


def dhaka_hour(dt: datetime) -> int:
    """The Dhaka (UTC+6) hour of `dt`, 0..23."""
    return _as_dhaka(dt).hour


def dhaka_date(dt: datetime) -> date:
    """The Dhaka (UTC+6) calendar date of `dt`."""
    return _as_dhaka(dt).date()


def hour_bucket(dt: datetime) -> str:
    """The Dhaka hour bucket of `dt` as `YYYY-MM-DDTHH`."""
    local = _as_dhaka(dt)
    return f"{local.year:04d}-{local.month:02d}-{local.day:02d}T{local.hour:02d}"


def _as_dhaka(dt: datetime) -> datetime:
    """Convert an aware datetime to Dhaka; treat a naive one as Dhaka already."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=DHAKA)
    return dt.astimezone(DHAKA)
