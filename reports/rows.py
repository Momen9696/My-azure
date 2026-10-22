"""Tabular rows shared by Excel, HTML, and the dashboard."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from models.capacity import MemberCapacity
from models.sprint import SprintSnapshot
from models.work_item import WorkItem
from services.analysis import SprintAnalysis
from services.constants import UNASSIGNED
from services.definitions import METRIC_DEFINITIONS
from utils.dates import format_date, format_duration, format_timestamp
from utils.redaction import excel_safe, sanitize_text


def _clean(value: object, secrets: list[str], *, escape_formulas: bool) -> object:
    if isinstance(value, str):
        text = sanitize_text(value, secrets)
        return excel_safe(text) if escape_formulas else text
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def clean_row(row: dict[str, object], secrets: list[str], *, escape_formulas: bool = True) -> dict[str, object]:
    return {key: _clean(value, secrets, escape_formulas=escape_formulas) for key, value in row.items()}


def executive_rows(
    snapshot: SprintSnapshot, analysis: SprintAnalysis, zone: ZoneInfo, secrets: list[str]
) -> list[tuple[str, object]]:
    kpis = analysis.kpis
    iteration = snapshot.iteration
    rows: list[tuple[str, object]] = [
        ("Organization", snapshot.organization),
        ("Project", snapshot.project),
        ("Team", snapshot.team),
        ("Sprint", iteration.name),
        ("Iteration path", iteration.path),
        ("Start date", format_date(iteration.start_date)),
        ("Finish date", format_date(iteration.finish_date)),
        ("Sprint status", iteration.status),
        ("Data refreshed", format_timestamp(snapshot.refreshed_at, zone)),
        ("Display timezone", str(zone)),
        ("Total items", kpis.total_items),
        ("Completed items", kpis.completed_items),
        ("Active items", kpis.active_items),
        ("New or not started", kpis.new_items),
        ("Removed items", kpis.removed_items),
        ("Unknown state items", kpis.unknown_state_items),
        ("Blocked items", kpis.blocked_items),
        ("Completion percentage", None if kpis.completion_percentage is None else round(kpis.completion_percentage, 2)),
        ("Remaining work hours", kpis.remaining_work_hours),
        ("Completed work hours", kpis.completed_work_hours),
        ("Original estimate hours", kpis.original_estimate_hours),
        ("Sprint days remaining", kpis.sprint_days_remaining),
        ("Average cycle time days", None if kpis.average_cycle_time is None else round(kpis.average_cycle_time.total_seconds() / 86400, 2)),
        ("Cycle time sample size", kpis.cycle_time_sample_size),
        ("Total sprint capacity hours", kpis.total_sprint_capacity_hours),
        ("Capacity utilization percentage", None if kpis.capacity_utilization is None else round(kpis.capacity_utilization, 2)),
        ("Utilization note", kpis.capacity_utilization_note),
        ("Blocked rule", kpis.blocked_rule),
        ("Items with history", kpis.items_with_history),
        ("Items missing history", kpis.items_missing_history),
    ]
    return [(label, _clean(value, secrets, escape_formulas=True)) for label, value in rows]


def work_item_rows(
    items: list[WorkItem], zone: ZoneInfo, secrets: list[str], *, escape_formulas: bool = True
) -> list[dict[str, object]]:
    rows = []
    for item in items:
        rows.append(
            clean_row(
                {
                    "Work item ID": item.id,
                    "Title": item.title,
                    "Type": item.work_item_type,
                    "Current state": item.state,
                    "State category": item.state_category,
                    "Assigned to": item.assigned_to or UNASSIGNED,
                    "Created": format_timestamp(item.created_at, zone),
                    "Changed": format_timestamp(item.changed_at, zone),
                    "Iteration": item.iteration_path or "",
                    "Priority": item.priority,
                    "Original estimate": item.original_estimate,
                    "Completed work": item.completed_work,
                    "Remaining work": item.remaining_work,
                    "Due date": format_date(item.due_date),
                    "Due date source": item.due_date_source or "",
                    "First active": format_timestamp(item.first_active_at, zone),
                    "First resolved": format_timestamp(item.first_resolved_at, zone),
                    "First closed": format_timestamp(item.first_closed_at, zone),
                    "State duration": format_duration(item.state_duration),
                    "Reopened": "Yes" if item.reopened else "No",
                    "Reopen count": item.reopen_count,
                    "History": item.history_status,
                    "Blocked": "Yes" if item.blocked else "No",
                    "Blocked reason": item.blocked_reason or "",
                    "URL": item.url,
                },
                secrets,
                escape_formulas=escape_formulas,
            )
        )
    return rows


def workload_rows(analysis: SprintAnalysis, secrets: list[str]) -> list[dict[str, object]]:
    rows = []
    for row in analysis.workload:
        rows.append(
            clean_row(
                {
                    "Assignee": row.assignee,
                    "Assigned items": row.assigned_count,
                    "Completed items": row.completed_count,
                    "Incomplete items": row.incomplete_count,
                    "Original estimate hours": row.original_estimate,
                    "Completed work hours": row.completed_work,
                    "Remaining work hours": row.remaining_work,
                    "Sprint capacity hours": row.capacity_hours,
                    "Remaining capacity hours": row.remaining_capacity_hours,
                    "Utilization percentage": None if row.utilization is None else round(row.utilization, 2),
                    "Over-allocated": "" if row.over_allocated is None else ("Yes" if row.over_allocated else "No"),
                    "Note": row.note,
                },
                secrets,
            )
        )
    return rows


def capacity_rows(members: list[MemberCapacity], secrets: list[str]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for member in members:
        activity_text = "; ".join(f"{activity.name}: {activity.hours_per_day:g} h/day" for activity in member.activities)
        day_off_text = ", ".join(f"{item.start.isoformat()} to {item.end.isoformat()}" for item in member.days_off)
        rows.append(
            clean_row(
                {
                    "Row type": "member-total",
                    "Member": member.display_name,
                    "Activity": activity_text,
                    "Hours per day": member.daily_hours,
                    "Days off": day_off_text,
                    "Working days in sprint": len(member.working_days),
                    "Available hours": member.available_hours,
                    "Remaining working days": len(member.remaining_working_days),
                    "Remaining hours": member.remaining_hours,
                    "Note": "Sum available hours from member-total rows only. Activity rows are the parts of that daily total.",
                },
                secrets,
            )
        )
        for activity in member.activities:
            rows.append(
                clean_row(
                    {
                        "Row type": "activity",
                        "Member": member.display_name,
                        "Activity": activity.name,
                        "Hours per day": activity.hours_per_day,
                        "Days off": "",
                        "Working days in sprint": None,
                        "Available hours": None,
                        "Remaining working days": None,
                        "Remaining hours": None,
                        "Note": "Component of the member daily total. Do not add this row to the member total.",
                    },
                    secrets,
                )
            )
    return rows


def history_rows(items: list[WorkItem], zone: ZoneInfo, secrets: list[str]) -> list[dict[str, object]]:
    rows = []
    for item in items:
        if item.history_status != "loaded":
            rows.append(
                clean_row(
                    {
                        "Work item ID": item.id,
                        "Title": item.title,
                        "Revision": None,
                        "Changed": "",
                        "Old state": "",
                        "New state": "",
                        "Changed by": "",
                        "Reopen": "",
                        "Note": item.history_note or "History was not retrieved.",
                    },
                    secrets,
                )
            )
            continue
        if not item.events:
            rows.append(
                clean_row(
                    {
                        "Work item ID": item.id,
                        "Title": item.title,
                        "Revision": None,
                        "Changed": "",
                        "Old state": "",
                        "New state": "",
                        "Changed by": "",
                        "Reopen": "",
                        "Note": item.history_note or "No state transitions were recorded.",
                    },
                    secrets,
                )
            )
            continue
        for event in item.events:
            rows.append(
                clean_row(
                    {
                        "Work item ID": item.id,
                        "Title": item.title,
                        "Revision": event.revision,
                        "Changed": format_timestamp(event.changed_at, zone),
                        "Old state": event.old_state or "",
                        "New state": event.new_state or "",
                        "Changed by": event.changed_by or "",
                        "Reopen": "Yes" if event.is_reopen else "No",
                        "Note": "Events stay in revision order. First dates use the earliest matching event; repeats stay in this list.",
                    },
                    secrets,
                )
            )
    return rows


def risk_rows(analysis: SprintAnalysis, secrets: list[str]) -> list[dict[str, object]]:
    rows = [
        clean_row(
            {
                "Kind": "Risk",
                "Rule": finding.rule_id,
                "Work item ID": finding.work_item_id,
                "Title": finding.title,
                "Reason": finding.reason,
            },
            secrets,
        )
        for finding in analysis.findings
    ]
    rows.extend(
        clean_row({"Kind": "Data quality", "Rule": "data_quality", "Work item ID": None, "Title": "", "Reason": note}, secrets)
        for note in analysis.notes
    )
    return rows


def definition_rows() -> list[tuple[str, str]]:
    return list(METRIC_DEFINITIONS)
