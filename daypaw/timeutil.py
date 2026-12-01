"""UTC storage format and local-time helpers.

Times are stored as UTC ISO-8601 strings ("2026-11-30T14:05:00Z") and handled
internally as integer UTC epoch seconds. "Local" means the system time zone,
unless a tzinfo is passed (tests pass zoneinfo zones to make DST explicit).
"""

from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Optional

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).strftime(ISO_FORMAT)


def from_iso(text: str) -> int:
    dt = datetime.strptime(text, ISO_FORMAT).replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def to_local(ts: int, tz: Optional[tzinfo] = None) -> datetime:
    """Aware datetime in local time (system zone when tz is None)."""
    return datetime.fromtimestamp(int(ts), timezone.utc).astimezone(tz)


def local_date(ts: int, tz: Optional[tzinfo] = None) -> date:
    return to_local(ts, tz).date()


def local_midnight(day: date, tz: Optional[tzinfo] = None) -> int:
    """UTC epoch seconds of 00:00 local time on `day`."""
    naive = datetime.combine(day, dtime())
    aware = naive.astimezone() if tz is None else naive.replace(tzinfo=tz)
    return int(aware.timestamp())


def next_local_midnight(ts: int, tz: Optional[tzinfo] = None) -> int:
    """First local midnight strictly after the local day containing `ts` began."""
    return local_midnight(local_date(ts, tz) + timedelta(days=1), tz)


def day_bounds(day: date, tz: Optional[tzinfo] = None) -> tuple[int, int]:
    """[start, end) of a local day as UTC epoch seconds (23h or 25h on DST days)."""
    return local_midnight(day, tz), local_midnight(day + timedelta(days=1), tz)


def next_local_hour(ts: int, tz: Optional[tzinfo] = None) -> int:
    """UTC epoch seconds of the next local hh:00 after ts (works for :30/:45 offsets)."""
    loc = to_local(ts, tz)
    return int(ts) - (loc.minute * 60 + loc.second) + 3600


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"
