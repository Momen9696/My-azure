"""Filtered view used by the dashboard and both report formats."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from config.settings import Settings
from models.sprint import SprintSnapshot
from models.work_item import WorkItem
from services.definitions import LIMITATIONS
from services.filters import filter_work_items
from services.metrics_service import SprintKpis, build_kpis, cumulative_completed_series
from services.risk_service import RiskFinding, evaluate_risks
from services.sprint_service import BLOCKED_RULE
from services.workload_service import WorkloadRow, build_workload


@dataclass
class SprintAnalysis:
    items: list[WorkItem]
    kpis: SprintKpis
    workload: list[WorkloadRow]
    findings: list[RiskFinding]
    notes: list[str]
    progress: list[tuple[date, int]] | None
    limitations: list[str]


def analyze_sprint(
    snapshot: SprintSnapshot,
    settings: Settings,
    *,
    today: date,
    types: list[str] | None = None,
    states: list[str] | None = None,
    assignees: list[str] | None = None,
    search: str = "",
    workload_matches_capacity: bool = True,
    stale_days: float | None = None,
    reopen_threshold: int | None = None,
    high_priority_max: int | None = None,
) -> SprintAnalysis:
    items = filter_work_items(
        snapshot.items,
        types=types,
        states=states,
        assignees=assignees,
        search=search,
    )
    tuned = settings.model_copy(
        update={
            "azdo_risk_stale_active_days": settings.azdo_risk_stale_active_days if stale_days is None else stale_days,
            "azdo_risk_reopen_threshold": settings.azdo_risk_reopen_threshold if reopen_threshold is None else reopen_threshold,
            "azdo_risk_high_priority_max": settings.azdo_risk_high_priority_max
            if high_priority_max is None
            else high_priority_max,
        }
    )
    sprint_open = snapshot.iteration.status in {"current", "future"}
    workload = build_workload(items, snapshot.members, sprint_is_open=sprint_open)
    kpis = build_kpis(
        items,
        snapshot.members,
        finish_date=snapshot.iteration.finish_date,
        today=today,
        workload_matches_capacity=workload_matches_capacity,
        blocked_rule=BLOCKED_RULE,
    )
    findings, notes = evaluate_risks(
        items,
        snapshot.members,
        workload,
        settings=tuned,
        today=today,
        sprint_status=snapshot.iteration.status,
    )
    notes.extend(snapshot.warnings)
    return SprintAnalysis(
        items=items,
        kpis=kpis,
        workload=workload,
        findings=findings,
        notes=notes,
        progress=cumulative_completed_series(items, snapshot.iteration.start_date, snapshot.iteration.finish_date),
        limitations=list(LIMITATIONS),
    )
