"""Clocks.

Two wall clocks are in use: UTC for anything that crosses a boundary, and the
deployment region's wall clock for what the ops dashboards and the on-call
runbooks show. The monotonic clock is for intervals.
"""

import time
from datetime import datetime, timedelta, timezone

from ..config import settings

try:  # Python 3.9+
    from zoneinfo import ZoneInfo

    REGION_TZ = ZoneInfo(settings.app.timezone)
except Exception:  # pragma: no cover - older interpreters / missing tzdata
    REGION_TZ = timezone(timedelta(hours=-6), "CST")


def utc_now():
    return datetime.now(timezone.utc)


def wall_now():
    """Current wall-clock time in the deployment region, naive."""
    return datetime.now(REGION_TZ).replace(tzinfo=None)


def stamp():
    """Timestamp string with an explicit UTC offset for stored rows."""
    return utc_now().isoformat(timespec="seconds")


def parse_stamp(stamp):
    """Read a stored timestamp as UTC, including legacy regional wall time."""
    if stamp.endswith("Z"):
        stamp = stamp[:-1] + "+00:00"
    value = datetime.fromisoformat(stamp)
    if value.tzinfo is None:
        value = value.replace(tzinfo=REGION_TZ)
    return value.astimezone(timezone.utc)


def monotonic():
    return time.monotonic()
