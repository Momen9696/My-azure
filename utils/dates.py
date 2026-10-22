"""UTC storage and display-timezone rendering.

Date-only Azure DevOps fields (iteration dates, due dates, days off) keep the
UTC calendar date. They are not shifted into the display timezone. Timestamps
are stored as aware UTC datetimes and rendered in the configured timezone.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def parse_datetime(value: object) -> datetime | None:
    """Parse an Azure DevOps timestamp into aware UTC.

    The updates API uses year 9999 as a sentinel for the current revision.
    That sentinel is not a real event time.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if not text or text.startswith("9999"):
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_date_only(value: object) -> date | None:
    """Parse a date-only field without converting across timezones."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(timezone.utc).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text or text.startswith("9999"):
            return None
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            parsed = parse_datetime(text)
            return None if parsed is None else parsed.date()
    return None


def require_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown display timezone: {name}") from exc


def today_in_timezone(now: datetime, zone: ZoneInfo) -> date:
    aware = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return aware.astimezone(zone).date()


def format_timestamp(value: datetime | None, zone: ZoneInfo) -> str:
    if value is None:
        return ""
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    rendered = aware.astimezone(zone)
    return rendered.strftime("%Y-%m-%d %H:%M %Z")


def format_date(value: date | None) -> str:
    if value is None:
        return ""
    return value.isoformat()


def format_duration(value: timedelta | None) -> str:
    if value is None:
        return ""
    total_seconds = int(value.total_seconds())
    if total_seconds < 0:
        return ""
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def inclusive_dates(start: date, end: date) -> list[date]:
    if end < start:
        start, end = end, start
    days: list[date] = []
    current = start
    while current <= end:
        days.append(current)
        current += timedelta(days=1)
    return days


def duration_days(value: timedelta | None) -> float | None:
    if value is None:
        return None
    return value.total_seconds() / 86400.0
