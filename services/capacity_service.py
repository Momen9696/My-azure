"""Team capacity hours from configured daily capacity, working days, and days off.

A team member's daily capacity is the sum of that member's activity capacities.
Activity rows are not added a second time, and the payload's team-level
`totalCapacityPerDay` is ignored so it cannot be double-counted.

Days off are inclusive calendar dates. A day that is both a team day off and a
member day off is removed once. Days off that fall on a non-working day do not
reduce capacity further. No default of 8 hours is invented when activities are
missing.
"""

from __future__ import annotations

from datetime import date

from models.capacity import ActivityCapacity, DateRange, MemberCapacity
from services.constants import DEFAULT_WORKING_DAYS, WEEKDAYS
from utils.dates import inclusive_dates, parse_date_only


def normalize_working_days(names: list[str] | None) -> tuple[list[str], bool]:
    recognized = []
    for name in names or []:
        folded = name.strip().casefold()
        if folded in WEEKDAYS and folded not in recognized:
            recognized.append(folded)
    if recognized:
        return recognized, False
    return list(DEFAULT_WORKING_DAYS), True


def working_dates(start: date, finish: date, working_day_names: list[str]) -> list[date]:
    allowed = {WEEKDAYS.index(name) for name in working_day_names if name in WEEKDAYS}
    return [day for day in inclusive_dates(start, finish) if day.weekday() in allowed]


def days_off_dates(ranges: list[DateRange]) -> set[date]:
    days: set[date] = set()
    for item in ranges:
        days.update(inclusive_dates(item.start, item.end))
    return days


def calculate_member_capacity(
    *,
    member_id: str | None,
    display_name: str,
    unique_name: str | None,
    activities: list[ActivityCapacity],
    member_days_off: list[DateRange],
    sprint_start: date | None,
    sprint_finish: date | None,
    working_day_names: list[str],
    team_days_off: list[DateRange],
    today: date,
) -> MemberCapacity:
    configured = bool(activities)
    daily = sum(activity.hours_per_day for activity in activities) if configured else None
    available_days: list[date] = []
    if configured and sprint_start is not None and sprint_finish is not None and daily is not None:
        off = days_off_dates(team_days_off) | days_off_dates(member_days_off)
        available_days = [
            day for day in working_dates(sprint_start, sprint_finish, working_day_names) if day not in off
        ]
    remaining_days = [day for day in available_days if day >= today]
    available_hours = None if daily is None else daily * len(available_days)
    remaining_hours = None if daily is None else daily * len(remaining_days)
    return MemberCapacity(
        member_id=member_id,
        display_name=display_name,
        unique_name=unique_name,
        activities=list(activities),
        days_off=list(member_days_off),
        daily_hours=daily,
        working_days=available_days,
        available_hours=available_hours,
        remaining_working_days=remaining_days,
        remaining_hours=remaining_hours,
        capacity_configured=configured and available_hours is not None,
    )


def parse_date_ranges(raw_ranges: object) -> tuple[list[DateRange], int]:
    ranges: list[DateRange] = []
    skipped = 0
    if not isinstance(raw_ranges, list):
        return ranges, skipped
    for entry in raw_ranges:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        start = parse_date_only(entry.get("start"))
        end = parse_date_only(entry.get("end"))
        if start is None or end is None:
            skipped += 1
            continue
        ranges.append(DateRange(start=start, end=end))
    return ranges, skipped


def parse_team_days_off(payload: object) -> tuple[list[DateRange], int]:
    if not isinstance(payload, dict):
        return [], 0
    return parse_date_ranges(payload.get("daysOff"))


def parse_capacity_payload(
    payload: object,
    *,
    sprint_start: date | None,
    sprint_finish: date | None,
    working_day_names: list[str],
    team_days_off: list[DateRange],
    today: date,
) -> tuple[list[MemberCapacity], list[str]]:
    warnings: list[str] = []
    if not isinstance(payload, dict):
        return [], ["Capacity response was empty."]
    members_raw = payload.get("teamMembers")
    if not isinstance(members_raw, list):
        return [], ["Capacity response did not include team members."]
    members: list[MemberCapacity] = []
    for entry in members_raw:
        if not isinstance(entry, dict):
            continue
        identity = entry.get("teamMember") if isinstance(entry.get("teamMember"), dict) else {}
        activities: list[ActivityCapacity] = []
        for activity in entry.get("activities") or []:
            if not isinstance(activity, dict):
                continue
            hours = activity.get("capacityPerDay")
            try:
                hours_value = float(hours)
            except (TypeError, ValueError):
                warnings.append(f"Skipped an activity with no daily capacity for {identity.get('displayName') or 'a member'}.")
                continue
            activities.append(ActivityCapacity(name=str(activity.get("name") or "Activity"), hours_per_day=hours_value))
        member_off, skipped = parse_date_ranges(entry.get("daysOff"))
        if skipped:
            warnings.append("Some member days off could not be read and were ignored.")
        display = str(identity.get("displayName") or identity.get("uniqueName") or "Unknown member")
        members.append(
            calculate_member_capacity(
                member_id=identity.get("id") if isinstance(identity.get("id"), str) else None,
                display_name=display,
                unique_name=identity.get("uniqueName") if isinstance(identity.get("uniqueName"), str) else None,
                activities=activities,
                member_days_off=member_off,
                sprint_start=sprint_start,
                sprint_finish=sprint_finish,
                working_day_names=working_day_names,
                team_days_off=team_days_off,
                today=today,
            )
        )
    return members, warnings


def total_capacity_hours(members: list[MemberCapacity]) -> float | None:
    if not members:
        return None
    if any(not member.capacity_configured or member.available_hours is None for member in members):
        return None
    return float(sum(member.available_hours or 0.0 for member in members))


def total_remaining_capacity_hours(members: list[MemberCapacity]) -> float | None:
    if not members or any(not member.capacity_configured or member.remaining_hours is None for member in members):
        return None
    return float(sum(member.remaining_hours or 0 for member in members))
