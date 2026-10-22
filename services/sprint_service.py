"""Load one sprint without mutating Azure DevOps."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timezone

from config.settings import Settings
from models.sprint import Iteration, SprintSnapshot
from services.azure_devops_client import AzureDevOpsError
from services.capacity_service import (
    normalize_working_days,
    parse_capacity_payload,
    parse_team_days_off,
)
from services.history_service import apply_history, list_updates, mark_history_unavailable, parse_state_events
from services.iteration_service import get_team_area_clauses, get_team_settings, working_day_names
from services.work_item_service import (
    build_sprint_wiql,
    classify_items,
    fetch_state_catalog,
    fetch_work_items,
    query_work_item_ids,
)

Progress = Callable[[float, str], None]

BLOCKED_RULE = (
    "An item is blocked only when Microsoft.VSTS.CMMI.Blocked is Yes, its state is listed in "
    "AZDO_BLOCKED_STATES, or it has the configured AZDO_BLOCKED_TAG. The title is not scanned."
)


def load_sprint_snapshot(
    client,
    settings: Settings,
    *,
    organization: str,
    project: str,
    team: str,
    iteration: Iteration,
    today: date,
    now: datetime | None = None,
    progress: Progress | None = None,
) -> SprintSnapshot:
    moment = now or datetime.now(timezone.utc)
    assumptions: list[str] = []
    warnings: list[str] = []

    def report(fraction: float, message: str) -> None:
        if progress:
            progress(fraction, message)

    report(0.05, "Reading team settings")
    try:
        team_settings = get_team_settings(client, project, team)
    except AzureDevOpsError:
        team_settings = {}
        warnings.append("Team settings could not be read. Monday–Friday was used for capacity.")
    day_names, assumed = normalize_working_days(working_day_names(team_settings))
    if assumed:
        assumptions.append("Working days were not available, so Monday–Friday was used.")
    else:
        assumptions.append("Working days come from the team settings: " + ", ".join(day_names) + ".")

    area_clauses: list[tuple[str, bool]] | None = None
    area_applied = False
    if settings.azdo_scope_team_areas:
        report(0.12, "Reading team area paths")
        try:
            area_clauses = get_team_area_clauses(client, project, team)
            area_applied = bool(area_clauses)
            if area_applied:
                assumptions.append("The query includes the team's configured area paths.")
            else:
                assumptions.append("The team has no area-path values, so the query is limited to the iteration only.")
        except AzureDevOpsError:
            area_clauses = None
            warnings.append("Team area paths could not be read. The query is limited to the iteration only.")
    else:
        assumptions.append("Team area filtering is turned off. Every work item in the iteration path is eligible.")

    if settings.azdo_iteration_scope == "under":
        assumptions.append("Iteration matching uses UNDER, so child iterations are included.")
    else:
        assumptions.append("Iteration matching is an exact path comparison.")
    assumptions.append(
        "Completed states come from workflow categories "
        + ", ".join(sorted(settings.complete_categories))
        + ". Resolved is included by default because its category is usually Resolved."
    )
    assumptions.append(BLOCKED_RULE)
    assumptions.append(
        "Completed Work is the recorded field only. Closing a work item does not count its Original Estimate as hours worked."
    )
    assumptions.append(
        "A daily progress line, when shown, counts items currently in this iteration. It is not an official burndown "
        "and it cannot see items removed from the sprint."
    )

    wiql = build_sprint_wiql(
        project=project,
        iteration_path=iteration.path,
        settings=settings,
        area_clauses=area_clauses if area_applied else None,
    )
    report(0.25, "Querying work items")
    identifiers, truncation = query_work_item_ids(client, project, team, wiql)
    if truncation:
        warnings.append(truncation)

    report(0.4, "Reading work item fields")
    items, duplicates = fetch_work_items(client, project, identifiers, client.base_url, settings)
    if duplicates:
        warnings.append(f"{duplicates} duplicate work item id(s) were ignored.")

    type_names = sorted({item.work_item_type for item in items})
    report(0.55, "Reading workflow states")
    catalog, catalog_warnings = fetch_state_catalog(client, project, type_names)
    warnings.extend(catalog_warnings)
    classify_items(items, catalog, settings)
    if any(item.used_name_fallback for item in items):
        assumptions.append("Some states were missing from workflow metadata and were classified by configured state names.")

    report(0.7, "Reading state history")
    failures = 0
    for index, item in enumerate(items):
        try:
            updates = list_updates(client, project, item.id)
            apply_history(item, parse_state_events(item.id, updates), catalog, settings, moment)
        except AzureDevOpsError:
            failures += 1
            mark_history_unavailable(item, "Update history could not be retrieved. Transition dates were not inferred.")
        if items:
            report(0.7 + 0.2 * ((index + 1) / len(items)), f"Reading history {index + 1} of {len(items)}")
    if failures:
        warnings.append(
            f"Update history could not be retrieved for {failures} work item(s). "
            "Their transition dates are empty, and they are excluded from cycle time."
        )
    if not items:
        warnings.append("No work items matched this sprint and the current inclusion rules.")

    report(0.92, "Reading capacity")
    team_off, members, capacity_warnings = _load_capacity(
        client, project, team, iteration, day_names, today
    )
    warnings.extend(capacity_warnings)
    if iteration.start_date is None or iteration.finish_date is None:
        warnings.append("This sprint has no start or finish date, so capacity hours were not calculated.")

    report(1.0, "Ready")
    return SprintSnapshot(
        organization=organization,
        project=project,
        team=team,
        iteration=iteration,
        items=items,
        members=members,
        team_days_off=team_off,
        working_day_names=day_names,
        working_days_assumed=assumed,
        area_filter_applied=area_applied,
        assumptions=assumptions,
        warnings=warnings,
        refreshed_at=moment,
        duplicate_items_dropped=duplicates,
        wiql=wiql,
        state_catalog_types=sorted(catalog.keys()),
    )


def _load_capacity(client, project: str, team: str, iteration: Iteration, day_names: list[str], today: date):
    warnings: list[str] = []
    team_off = []
    try:
        result = client.get(
            project,
            team,
            "_apis",
            "work",
            "teamsettings",
            "iterations",
            iteration.id,
            "teamdaysoff",
        )
        team_off, skipped = parse_team_days_off(result.body)
        if skipped:
            warnings.append("Some team days off could not be read and were ignored.")
    except AzureDevOpsError:
        warnings.append("Team days off could not be read. Member days off are still applied when capacity is available.")
    try:
        result = client.get(
            project,
            team,
            "_apis",
            "work",
            "teamsettings",
            "iterations",
            iteration.id,
            "capacities",
        )
        members, capacity_warnings = parse_capacity_payload(
            result.body,
            sprint_start=iteration.start_date,
            sprint_finish=iteration.finish_date,
            working_day_names=day_names,
            team_days_off=team_off,
            today=today,
        )
        warnings.extend(capacity_warnings)
    except AzureDevOpsError:
        members = []
        warnings.append("Team capacity could not be read. Capacity and utilization are unavailable.")
    unconfigured = [member.display_name for member in members if not member.capacity_configured]
    if unconfigured:
        warnings.append(
            "Capacity hours are incomplete for: "
            + ", ".join(unconfigured)
            + ". Team utilization is hidden until every returned member has activity capacity and sprint dates."
        )
    return team_off, members, warnings
