"""Capacity and days-off models.

Activity hours are components of one person's daily capacity. Callers sum
activity hours once. The team totalCapacityPerDay value from the API is not
added again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date


@dataclass(frozen=True)
class ActivityCapacity:
    name: str
    hours_per_day: float


@dataclass
class MemberCapacity:
    member_id: str | None
    display_name: str
    unique_name: str | None
    activities: list[ActivityCapacity] = field(default_factory=list)
    days_off: list[DateRange] = field(default_factory=list)
    daily_hours: float | None = None
    working_days: list[date] = field(default_factory=list)
    available_hours: float | None = None
    remaining_working_days: list[date] = field(default_factory=list)
    remaining_hours: float | None = None
    capacity_configured: bool = False
