"""Rule-based sprint risks.

Every finding includes the rule and the values that triggered it. An item is
not called blocked here; blocked is a separate explicit-field indicator.
Capacity overload is raised only for a current or future sprint when remaining
work hours and remaining capacity hours are both present.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from config.settings import Settings
from models.capacity import MemberCapacity
from models.work_item import WorkItem
from services.capacity_service import total_remaining_capacity_hours
from services.classification import normalize
from services.metrics_service import sum_optional
from services.workload_service import WorkloadRow
from utils.dates import duration_days


@dataclass(frozen=True)
class RiskFinding:
    rule_id: str
    work_item_id: int | None
    title: str
    reason: str


def evaluate_risks(
    items: list[WorkItem],
    members: list[MemberCapacity],
    workload: list[WorkloadRow],
    *,
    settings: Settings,
    today: date,
    sprint_status: str,
) -> tuple[list[RiskFinding], list[str]]:
    findings: list[RiskFinding] = []
    notes: list[str] = []
    stale_skipped = 0
    bugs_missing_priority = 0
    for item in items:
        if item.state_category == "active":
            if item.history_status != "loaded" or item.history_inconsistent or item.state_duration is None:
                stale_skipped += 1
            else:
                days = duration_days(item.state_duration) or 0
                if days >= settings.azdo_risk_stale_active_days:
                    findings.append(
                        RiskFinding(
                            rule_id="stale_active",
                            work_item_id=item.id,
                            title=item.title,
                            reason=(
                                f"The item has stayed in {item.state} for {days:.1f} days since its last "
                                f"recorded transition, which meets the threshold of "
                                f"{settings.azdo_risk_stale_active_days:g} days."
                            ),
                        )
                    )
        if item.due_date is not None and item.due_date < today and item.state_category != "completed":
            source = item.due_date_source or "due date"
            findings.append(
                RiskFinding(
                    rule_id="overdue",
                    work_item_id=item.id,
                    title=item.title,
                    reason=f"The {source} {item.due_date.isoformat()} is before {today.isoformat()}, and the item is not completed.",
                )
            )
        if normalize(item.work_item_type) in settings.bug_types and item.state_category != "completed":
            if item.priority is None:
                bugs_missing_priority += 1
            elif item.priority <= settings.azdo_risk_high_priority_max:
                findings.append(
                    RiskFinding(
                        rule_id="high_priority_bug",
                        work_item_id=item.id,
                        title=item.title,
                        reason=(
                            f"Open {item.work_item_type} has priority {item.priority}. "
                            f"Priorities at or below {settings.azdo_risk_high_priority_max} are treated as high "
                            "(a lower number is more urgent)."
                        ),
                    )
                )
        if item.reopen_count >= settings.azdo_risk_reopen_threshold and settings.azdo_risk_reopen_threshold > 0:
            findings.append(
                RiskFinding(
                    rule_id="reopened",
                    work_item_id=item.id,
                    title=item.title,
                    reason=(
                        f"History shows {item.reopen_count} transition(s) from a completed state back to "
                        f"a working state. The threshold is {settings.azdo_risk_reopen_threshold}."
                    ),
                )
            )
        elif item.history_status != "loaded" and settings.azdo_risk_reopen_threshold > 0:
            pass
        if not item.assigned_to:
            findings.append(
                RiskFinding(
                    rule_id="missing_assignee",
                    work_item_id=item.id,
                    title=item.title,
                    reason="Assigned To is empty.",
                )
            )
        if normalize(item.work_item_type) in settings.estimate_types and item.state_category != "completed":
            if item.original_estimate is None:
                findings.append(
                    RiskFinding(
                        rule_id="incomplete_estimate",
                        work_item_id=item.id,
                        title=item.title,
                        reason=f"Original Estimate is empty for work item type {item.work_item_type}.",
                    )
                )
            if item.remaining_work is None:
                findings.append(
                    RiskFinding(
                        rule_id="incomplete_estimate",
                        work_item_id=item.id,
                        title=item.title,
                        reason=f"Remaining Work is empty for work item type {item.work_item_type}.",
                    )
                )
    if stale_skipped:
        notes.append(
            f"{stale_skipped} active item(s) were not checked for time-in-state because their update history "
            "was missing, inconsistent, or had no transition timestamp. Changed Date was not used as a substitute."
        )
    if bugs_missing_priority:
        notes.append(
            f"{bugs_missing_priority} open bug(s) have no priority, so the high-priority bug rule did not include them."
        )
    if not any(item.due_date is not None for item in items):
        notes.append("No due date or target date was recorded on the selected items, so the overdue rule found nothing to compare.")

    _capacity_findings(findings, items, members, workload, sprint_status)
    return findings, notes


def _capacity_findings(
    findings: list[RiskFinding],
    items: list[WorkItem],
    members: list[MemberCapacity],
    workload: list[WorkloadRow],
    sprint_status: str,
) -> None:
    if sprint_status not in {"current", "future"}:
        return
    for row in workload:
        if row.over_allocated and row.remaining_work is not None and row.remaining_capacity_hours is not None:
            findings.append(
                RiskFinding(
                    rule_id="capacity_overload",
                    work_item_id=None,
                    title=row.assignee,
                    reason=(
                        f"{row.assignee} has {row.remaining_work:.2f} h of Remaining Work and "
                        f"{row.remaining_capacity_hours:.2f} h of remaining capacity. "
                        "Both values are hours and the sprint is still open."
                    ),
                )
            )
    remaining = sum_optional([item.remaining_work for item in items])
    capacity = total_remaining_capacity_hours(members)
    if remaining is None or capacity is None:
        return
    if remaining > capacity:
        findings.append(
            RiskFinding(
                rule_id="capacity_overload",
                work_item_id=None,
                title="Team",
                reason=(
                    f"Team Remaining Work is {remaining:.2f} h and remaining sprint capacity is "
                    f"{capacity:.2f} h. Unassigned remaining work is included. The sprint status is {sprint_status}."
                ),
            )
        )
