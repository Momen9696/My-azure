"""Team workload rows.

Hours are summed with pandas `min_count=1`, so a person with no recorded
values stays blank instead of becoming zero. Item counts are never converted
into hours. Closed tasks contribute Completed Work only when that field has a
recorded number.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from models.capacity import MemberCapacity
from models.work_item import WorkItem
from services.classification import normalize
from services.constants import UNASSIGNED


@dataclass
class WorkloadRow:
    assignee: str
    assigned_count: int
    completed_count: int
    incomplete_count: int
    original_estimate: float | None
    completed_work: float | None
    remaining_work: float | None
    capacity_hours: float | None
    remaining_capacity_hours: float | None
    utilization: float | None
    note: str
    over_allocated: bool | None


def build_workload(
    items: list[WorkItem],
    members: list[MemberCapacity],
    *,
    sprint_is_open: bool,
) -> list[WorkloadRow]:
    index = _member_index(members)
    labels: list[str] = []
    records: list[dict] = []
    for item in items:
        member = _match_member(item, index)
        label = member.display_name if member is not None else (item.assigned_to or UNASSIGNED)
        labels.append(label)
        records.append(
            {
                "assignee_label": label,
                "is_completed": 1 if item.state_category == "completed" else 0,
                "original_estimate": item.original_estimate,
                "completed_work": item.completed_work,
                "remaining_work": item.remaining_work,
            }
        )
    grouped_counts: dict[str, int] = {}
    grouped_completed: dict[str, int] = {}
    grouped_hours: dict[str, dict[str, float | None]] = {}
    if records:
        frame = pd.DataFrame(records)
        grouped = frame.groupby("assignee_label", dropna=False)
        grouped_counts = grouped.size().astype(int).to_dict()
        grouped_completed = grouped["is_completed"].sum().astype(int).to_dict()
        hour_frame = grouped[["original_estimate", "completed_work", "remaining_work"]].sum(min_count=1)
        for label, row in hour_frame.iterrows():
            grouped_hours[str(label)] = {
                "original_estimate": _none_if_nan(row["original_estimate"]),
                "completed_work": _none_if_nan(row["completed_work"]),
                "remaining_work": _none_if_nan(row["remaining_work"]),
            }

    order: list[str] = []
    for member in members:
        if member.display_name not in order:
            order.append(member.display_name)
    for label in labels:
        if label not in order:
            order.append(label)

    capacity_by_label = {member.display_name: member for member in members}
    rows: list[WorkloadRow] = []
    for label in order:
        member = capacity_by_label.get(label)
        assigned = int(grouped_counts.get(label, 0))
        completed = int(grouped_completed.get(label, 0))
        hours = grouped_hours.get(label, {})
        capacity_hours = member.available_hours if member and member.capacity_configured else None
        remaining_capacity = member.remaining_hours if member and member.capacity_configured else None
        completed_work = hours.get("completed_work")
        remaining_work = hours.get("remaining_work")
        utilization, note = _utilization(label, member, completed_work, capacity_hours)
        over_allocated = _over_allocated(remaining_work, remaining_capacity, sprint_is_open, label == UNASSIGNED)
        if over_allocated and remaining_work is not None and remaining_capacity is not None:
            note = (
                f"{note} Remaining work ({remaining_work:.2f} h) exceeds remaining capacity "
                f"({remaining_capacity:.2f} h)."
            )
        rows.append(
            WorkloadRow(
                assignee=label,
                assigned_count=assigned,
                completed_count=completed,
                incomplete_count=assigned - completed,
                original_estimate=hours.get("original_estimate"),
                completed_work=completed_work,
                remaining_work=remaining_work,
                capacity_hours=capacity_hours,
                remaining_capacity_hours=remaining_capacity,
                utilization=utilization,
                note=note,
                over_allocated=over_allocated,
            )
        )
    return rows


def _member_index(members: list[MemberCapacity]) -> dict[str, MemberCapacity]:
    index: dict[str, MemberCapacity] = {}
    for member in members:
        for key in (member.display_name, member.unique_name):
            if key:
                index.setdefault(normalize(key), member)
    return index


def _match_member(item: WorkItem, index: dict[str, MemberCapacity]) -> MemberCapacity | None:
    for key in (item.assigned_to, item.assigned_to_unique):
        if key and normalize(key) in index:
            return index[normalize(key)]
    return None


def _utilization(
    label: str,
    member: MemberCapacity | None,
    completed_work: float | None,
    capacity_hours: float | None,
) -> tuple[float | None, str]:
    if label == UNASSIGNED:
        return None, "Unassigned work has no personal capacity."
    if member is None or not member.capacity_configured or capacity_hours is None:
        return None, "No comparable capacity record for this assignee."
    if completed_work is None:
        return None, "No Completed Work recorded for this assignee."
    if capacity_hours == 0:
        return None, "Capacity is 0 hours, so utilization is undefined."
    return completed_work / capacity_hours * 100, "Completed Work divided by this member's sprint capacity."


def _over_allocated(
    remaining_work: float | None,
    remaining_capacity: float | None,
    sprint_is_open: bool,
    unassigned: bool,
) -> bool | None:
    if unassigned or not sprint_is_open:
        return None
    if remaining_work is None or remaining_capacity is None:
        return None
    return remaining_work > remaining_capacity


def _none_if_nan(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    return float(value)
