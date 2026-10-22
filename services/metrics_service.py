"""Sprint metrics.

Definitions
-----------
Total Items
    Count of work items in the selected sprint after filters and de-duplication.
Completed Items
    Count whose workflow bucket is `completed`.
Completion Percentage
    Completed Items / Total Items × 100. None when Total Items is 0.
Average Cycle Time
    Mean elapsed time from the first transition into an active state to the
    first later transition into a completed state. Items missing either date
    are excluded. Closed state alone is not used when the history is absent.
Total Sprint Capacity
    Sum of effective available hours for members with configured capacity.
    None when any returned member has no configured capacity, because a partial
    total is not comparable to team-wide completed work.
Completed Work Hours / Remaining Work Hours
    Sums of recorded field values. Missing values are skipped, not treated as
    zero. Closing a task does not copy Original Estimate into Completed Work.
Capacity Utilization
    Completed Work Hours / Total Sprint Capacity × 100, only when both numbers
    exist, capacity is greater than zero, and the caller says the work-item set
    is the full comparable set (no dashboard filters).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta, timezone

from models.capacity import MemberCapacity
from models.work_item import WorkItem
from services.capacity_service import total_capacity_hours
from utils.dates import inclusive_dates


@dataclass
class SprintKpis:
    total_items: int
    completed_items: int
    active_items: int
    new_items: int
    removed_items: int
    unknown_state_items: int
    blocked_items: int
    blocked_rule: str
    completion_percentage: float | None
    remaining_work_hours: float | None
    completed_work_hours: float | None
    original_estimate_hours: float | None
    sprint_days_remaining: int | None
    average_cycle_time: timedelta | None
    cycle_time_sample_size: int
    total_sprint_capacity_hours: float | None
    capacity_utilization: float | None
    capacity_utilization_note: str
    items_with_history: int
    items_missing_history: int


def sum_optional(values: list[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return float(sum(present))


def completion_percentage(completed: int, total: int) -> float | None:
    if total <= 0:
        return None
    return completed / total * 100


def average_cycle_time(items: list[WorkItem]) -> tuple[timedelta | None, int]:
    samples = [item.cycle_time for item in items if item.cycle_time is not None]
    if not samples:
        return None, 0
    total = sum(samples, timedelta())
    return total / len(samples), len(samples)


def capacity_utilization(completed_hours: float | None, capacity_hours: float | None, *, comparable: bool) -> tuple[float | None, str]:
    if not comparable:
        return None, (
            "Utilization is not shown while filters are active, because filtered completed "
            "hours are not comparable to the full team capacity."
        )
    if completed_hours is None:
        return None, "Utilization is not shown because no Completed Work values are recorded."
    if capacity_hours is None:
        return None, (
            "Utilization is not shown because sprint capacity is missing or only partially configured."
        )
    if capacity_hours == 0:
        return None, "Utilization is not shown because total sprint capacity is 0 hours."
    return completed_hours / capacity_hours * 100, "Completed Work hours divided by configured sprint capacity."


def sprint_days_remaining(finish: date | None, today: date) -> int | None:
    if finish is None:
        return None
    return max(0, (finish - today).days)


def build_kpis(
    items: list[WorkItem],
    members: list[MemberCapacity],
    *,
    finish_date: date | None,
    today: date,
    workload_matches_capacity: bool,
    blocked_rule: str,
) -> SprintKpis:
    completed_hours = sum_optional([item.completed_work for item in items])
    capacity_hours = total_capacity_hours(members)
    utilization, note = capacity_utilization(
        completed_hours,
        capacity_hours,
        comparable=workload_matches_capacity,
    )
    cycle, sample_size = average_cycle_time(items)
    return SprintKpis(
        total_items=len(items),
        completed_items=sum(1 for item in items if item.state_category == "completed"),
        active_items=sum(1 for item in items if item.state_category == "active"),
        new_items=sum(1 for item in items if item.state_category == "new"),
        removed_items=sum(1 for item in items if item.state_category == "removed"),
        unknown_state_items=sum(1 for item in items if item.state_category == "unknown"),
        blocked_items=sum(1 for item in items if item.blocked),
        blocked_rule=blocked_rule,
        completion_percentage=completion_percentage(
            sum(1 for item in items if item.state_category == "completed"),
            len(items),
        ),
        remaining_work_hours=sum_optional([item.remaining_work for item in items]),
        completed_work_hours=completed_hours,
        original_estimate_hours=sum_optional([item.original_estimate for item in items]),
        sprint_days_remaining=sprint_days_remaining(finish_date, today),
        average_cycle_time=cycle,
        cycle_time_sample_size=sample_size,
        total_sprint_capacity_hours=capacity_hours,
        capacity_utilization=utilization,
        capacity_utilization_note=note,
        items_with_history=sum(1 for item in items if item.history_status == "loaded"),
        items_missing_history=sum(1 for item in items if item.history_status != "loaded"),
    )


def cumulative_completed_series(
    items: list[WorkItem],
    start: date | None,
    finish: date | None,
) -> list[tuple[date, int]] | None:
    """Cumulative completed count for items currently in the iteration.

    Reconstructed from update history. This is not a remaining-work burndown,
    and it cannot see work items that have left the sprint. Returns None when
    no history was retrieved or the sprint has no dates.
    """
    if start is None or finish is None:
        return None
    if not any(item.history_status == "loaded" for item in items):
        return None
    early = 0
    counts: Counter[date] = Counter()
    for item in items:
        if item.history_status != "loaded" or item.first_completed_at is None:
            continue
        moment = item.first_completed_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        completed_day = moment.astimezone(timezone.utc).date()
        if completed_day <= start:
            early += 1
        elif completed_day <= finish:
            counts[completed_day] += 1
    running = early
    series: list[tuple[date, int]] = []
    for day in inclusive_dates(start, finish):
        running += counts.get(day, 0)
        series.append((day, running))
    return series
