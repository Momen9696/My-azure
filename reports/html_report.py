"""Printable HTML sprint report."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from models.sprint import SprintSnapshot
from reports.charts import bar_chart_svg, line_chart_svg
from services.analysis import SprintAnalysis
from services.definitions import LIMITATIONS, METRIC_DEFINITIONS
from utils.dates import format_date, format_duration, format_timestamp
from utils.redaction import sanitize_text

_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def build_html(
    snapshot: SprintSnapshot,
    analysis: SprintAnalysis,
    zone: ZoneInfo,
    secrets: list[str] | None = None,
) -> str:
    hidden = [secret for secret in (secrets or []) if secret]
    environment = Environment(
        loader=FileSystemLoader(_TEMPLATE_DIR),
        autoescape=select_autoescape(["html"]),
    )
    template = environment.get_template("sprint_report.html")
    return template.render(**_context(snapshot, analysis, zone, hidden))


def _text(value: object, secrets: list[str]) -> str:
    if value is None:
        return ""
    return sanitize_text(value, secrets)


def _context(snapshot: SprintSnapshot, analysis: SprintAnalysis, zone: ZoneInfo, secrets: list[str]) -> dict:
    kpis = analysis.kpis
    state_pairs = [(name, float(count)) for name, count in Counter(item.state or "Unknown" for item in analysis.items).most_common()]
    type_pairs = [(name, float(count)) for name, count in Counter(item.work_item_type or "Unknown" for item in analysis.items).most_common()]
    assignee_pairs = [(row.assignee, float(row.completed_count)) for row in analysis.workload if row.assigned_count]
    progress = analysis.progress or []
    return {
        "organization": _text(snapshot.organization, secrets),
        "project": _text(snapshot.project, secrets),
        "team": _text(snapshot.team, secrets),
        "sprint": _text(snapshot.iteration.name, secrets),
        "iteration_path": _text(snapshot.iteration.path, secrets),
        "start_date": format_date(snapshot.iteration.start_date) or "Not set",
        "finish_date": format_date(snapshot.iteration.finish_date) or "Not set",
        "status": snapshot.iteration.status,
        "refreshed": format_timestamp(snapshot.refreshed_at, zone),
        "timezone_name": str(zone),
        "kpis": [
            ("Total items", _num(kpis.total_items)),
            ("Completed items", _num(kpis.completed_items)),
            ("Active items", _num(kpis.active_items)),
            ("New or not started", _num(kpis.new_items)),
            ("Blocked items", _num(kpis.blocked_items)),
            ("Completion percentage", _num(kpis.completion_percentage, suffix="%")),
            ("Remaining work hours", _num(kpis.remaining_work_hours)),
            ("Completed work hours", _num(kpis.completed_work_hours)),
            ("Sprint capacity hours", _num(kpis.total_sprint_capacity_hours)),
            ("Capacity utilization", _num(kpis.capacity_utilization, suffix="%")),
            ("Sprint days remaining", _num(kpis.sprint_days_remaining)),
            ("Average cycle time (days)", _num(None if kpis.average_cycle_time is None else kpis.average_cycle_time.total_seconds() / 86400)),
        ],
        "utilization_note": _text(kpis.capacity_utilization_note, secrets),
        "blocked_rule": _text(kpis.blocked_rule, secrets),
        "state_chart": Markup(bar_chart_svg("Work items by state", state_pairs)),
        "type_chart": Markup(bar_chart_svg("Work items by type", type_pairs)),
        "assignee_chart": Markup(bar_chart_svg("Completed items by assignee", assignee_pairs)),
        "progress_chart": Markup(line_chart_svg("Cumulative completed items in the current iteration membership", progress)),
        "progress_available": bool(progress),
        "workload": [
            {
                "assignee": _text(row.assignee, secrets),
                "assigned": row.assigned_count,
                "completed": row.completed_count,
                "incomplete": row.incomplete_count,
                "original": _num(row.original_estimate),
                "done_hours": _num(row.completed_work),
                "remaining_hours": _num(row.remaining_work),
                "capacity": _num(row.capacity_hours),
                "utilization": _num(row.utilization, suffix="%"),
                "note": _text(row.note, secrets),
            }
            for row in analysis.workload
        ],
        "capacity": [
            {
                "member": _text(member.display_name, secrets),
                "daily": _num(member.daily_hours),
                "activities": _text(
                    "; ".join(f"{activity.name}: {activity.hours_per_day:g} h/day" for activity in member.activities),
                    secrets,
                ),
                "days_off": _text(
                    ", ".join(f"{item.start.isoformat()} to {item.end.isoformat()}" for item in member.days_off) or "None",
                    secrets,
                ),
                "working_days": len(member.working_days),
                "available": _num(member.available_hours),
                "remaining": _num(member.remaining_hours),
            }
            for member in snapshot.members
        ],
        "risks": [
            {
                "rule": finding.rule_id,
                "item": finding.work_item_id or "",
                "title": _text(finding.title, secrets),
                "reason": _text(finding.reason, secrets),
            }
            for finding in analysis.findings
        ],
        "notes": [_text(note, secrets) for note in analysis.notes],
        "items": [
            {
                "id": item.id,
                "title": _text(item.title, secrets),
                "type": _text(item.work_item_type, secrets),
                "state": _text(item.state, secrets),
                "assignee": _text(item.assigned_to or "Unassigned", secrets),
                "priority": "" if item.priority is None else item.priority,
                "remaining": _num(item.remaining_work),
                "first_active": format_timestamp(item.first_active_at, zone),
                "first_resolved": format_timestamp(item.first_resolved_at, zone),
                "first_closed": format_timestamp(item.first_closed_at, zone),
                "duration": format_duration(item.state_duration),
                "reopen_count": item.reopen_count,
                "url": _text(item.url, secrets),
                "history": item.history_status,
            }
            for item in analysis.items
        ],
        "definitions": METRIC_DEFINITIONS,
        "limitations": LIMITATIONS,
        "assumptions": [_text(item, secrets) for item in snapshot.assumptions],
        "wiql": _text(snapshot.wiql, secrets),
    }


def _num(value: float | int | None, suffix: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        rendered = f"{value:.2f}".rstrip("0").rstrip(".")
    else:
        rendered = str(value)
    return f"{rendered}{suffix}"
