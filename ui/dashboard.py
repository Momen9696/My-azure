"""Sprint Intelligence dashboard."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from config.settings import ConfigError, Settings, load_settings
from models.sprint import Iteration
from reports.excel_report import build_excel
from reports.html_report import build_html
from reports.rows import work_item_rows
from services.analysis import analyze_sprint
from services.azure_devops_client import AzureDevOpsClient, AzureDevOpsError
from services.filters import filters_are_active
from services.iteration_service import list_iterations
from services.project_service import list_projects, list_teams
from services.selection import selection_key, snapshot_for_selection
from services.sprint_service import load_sprint_snapshot
from ui.charts import completion_by_assignee, distribution_chart, progress_chart
from utils.dates import format_date, format_timestamp, require_timezone, today_in_timezone
from utils.logging_config import configure_logging, get_logger
from utils.redaction import sanitize_text
from utils.urls import report_filename

logger = get_logger("ui")

PAGES = (
    "Connection",
    "Sprint Overview",
    "Team Workload",
    "Work Items",
    "Sprint Risks",
    "Export",
)


def main() -> None:
    configure_logging()
    st.set_page_config(page_title="Sprint Intelligence", layout="wide")
    st.markdown(
        """
        <style>
        div[data-testid="stMetric"] {
            background: #ffffff;
            border: 1px solid #e1e6ef;
            padding: 8px 12px;
            border-radius: 8px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    try:
        settings = load_settings()
    except ValidationError as exc:
        st.error("The configuration in .env is invalid. " + sanitize_text(str(exc)))
        return
    try:
        zone = require_timezone(settings.azdo_display_timezone)
    except ValueError as exc:
        st.error(str(exc))
        return
    _init_state(settings)
    st.sidebar.radio("Navigate", PAGES, key="page")
    _sidebar_thresholds()
    page = st.session_state["page"]
    if page == "Connection":
        _render_connection(settings, zone)
    else:
        _render_analysis_page(page, settings, zone)


def _init_state(settings: Settings) -> None:
    st.session_state.setdefault("organization", settings.azdo_organization)
    st.session_state.setdefault("stale_days", float(settings.azdo_risk_stale_active_days))
    st.session_state.setdefault("reopen_threshold", int(settings.azdo_risk_reopen_threshold))
    st.session_state.setdefault("priority_max", int(settings.azdo_risk_high_priority_max))
    st.session_state.setdefault("pat_override", "")


def _sidebar_thresholds() -> None:
    st.sidebar.divider()
    st.sidebar.caption("Risk thresholds")
    st.sidebar.number_input("Days in the current active state", min_value=0.0, step=1.0, key="stale_days")
    st.sidebar.number_input("Reopen count", min_value=0, step=1, key="reopen_threshold")
    st.sidebar.number_input("High-priority number (lower is more urgent)", min_value=0, step=1, key="priority_max")
    if st.sidebar.button("Refresh data", disabled=not _can_refresh()):
        _load_selected()


def _token(settings: Settings) -> str:
    override = (st.session_state.get("pat_override") or "").strip()
    if override:
        return override
    return settings.azdo_pat.get_secret_value().strip()


def _client(settings: Settings, organization: str) -> AzureDevOpsClient:
    target = settings.connection_for(organization)
    token = settings.require_pat(_token(settings))
    return AzureDevOpsClient(
        target.base_url,
        token,
        api_version=settings.azdo_api_version,
        timeout=settings.azdo_request_timeout,
        max_retries=settings.azdo_max_retries,
    )


def _render_connection(settings: Settings, zone) -> None:
    st.header("Connection and sprint")
    st.caption("Read-only. The token is sent as HTTPS Basic authentication and is never written into reports.")
    organization = st.text_input("Organization name or HTTPS URL", key="organization")
    if settings.azdo_pat.get_secret_value().strip():
        st.caption("A personal access token is loaded from the environment and is not shown.")
    else:
        st.caption("No token is configured in the environment.")
    st.text_input(
        "Session token",
        type="password",
        key="pat_override",
        help="Optional override for this browser session. It is not saved to disk.",
    )
    try:
        target = settings.connection_for(organization) if organization.strip() else None
    except ConfigError as exc:
        st.error(str(exc))
        target = None
    if target is not None:
        st.caption(f"Service: {target.base_url}")
        if target.ignored_path:
            st.info("A project segment in the organization URL was ignored. Choose the project below.")

    if st.button("Validate connection"):
        _validate(settings, organization)
    if st.button("Reload teams and sprints"):
        st.session_state["teams_for"] = None
        st.session_state["iterations_for"] = None
        st.rerun()

    projects = st.session_state.get("projects") if st.session_state.get("validated_org") == organization.strip() else None
    if not projects:
        st.info("Validate the connection to load projects, teams, and sprints.")
        _freshness(zone)
        return

    names = [project.name for project in projects]
    if st.session_state.get("project_choice") not in names:
        preferred = settings.azdo_project if settings.azdo_project in names else names[0]
        st.session_state["project_choice"] = preferred
    st.selectbox("Project", names, key="project_choice")
    project_name = st.session_state["project_choice"]
    _ensure_teams(settings, organization, project_name)
    teams = st.session_state.get("teams") if st.session_state.get("teams_for") == project_name else []
    if not teams:
        st.info("No teams were returned for this project.")
        _freshness(zone)
        return
    team_names = [team.name for team in teams]
    if st.session_state.get("team_choice") not in team_names:
        preferred = settings.azdo_team if settings.azdo_team in team_names else team_names[0]
        st.session_state["team_choice"] = preferred
    st.selectbox("Team", team_names, key="team_choice")
    team_name = st.session_state["team_choice"]
    _ensure_iterations(settings, organization, project_name, team_name)
    iterations = st.session_state.get("iterations") if st.session_state.get("iterations_for") == f"{project_name}|{team_name}" else []
    if not iterations:
        st.info("This team has no iterations. Sprint data is unavailable until an iteration exists.")
        _freshness(zone)
        return
    labels = [_iteration_label(item) for item in iterations]
    if st.session_state.get("iteration_label") not in labels:
        st.session_state["iteration_label"] = labels[0]
    st.selectbox("Sprint", labels, key="iteration_label")
    iteration = iterations[labels.index(st.session_state["iteration_label"])]
    st.session_state["selected_iteration_id"] = iteration.id
    _sprint_summary(iteration)
    if st.button("Load sprint data"):
        _load_selected()
    _show_loaded_banner(organization, project_name, team_name, iteration, zone)
    _freshness(zone)


def _validate(settings: Settings, organization: str) -> None:
    try:
        client = _client(settings, organization)
        projects = list_projects(client)
    except (ConfigError, AzureDevOpsError) as exc:
        st.error(str(exc))
        return
    except Exception:
        logger.error("connection validation failed")
        st.error("The connection could not be validated.")
        return
    st.session_state["projects"] = projects
    st.session_state["validated_org"] = organization.strip()
    st.session_state["teams_for"] = None
    st.session_state["iterations_for"] = None
    if projects:
        st.success(f"Connection succeeded. {len(projects)} project(s) are visible to this token.")
    else:
        st.warning("The connection succeeded, but the token cannot see any projects.")


def _ensure_teams(settings: Settings, organization: str, project_name: str) -> None:
    if st.session_state.get("teams_for") == project_name:
        return
    try:
        teams = list_teams(_client(settings, organization), project_name)
    except (ConfigError, AzureDevOpsError) as exc:
        st.session_state["teams"] = []
        st.session_state["teams_for"] = project_name
        st.error(str(exc))
        return
    st.session_state["teams"] = teams
    st.session_state["teams_for"] = project_name
    st.session_state["iterations_for"] = None


def _ensure_iterations(settings: Settings, organization: str, project_name: str, team_name: str) -> None:
    key = f"{project_name}|{team_name}"
    if st.session_state.get("iterations_for") == key:
        return
    try:
        iterations = list_iterations(_client(settings, organization), project_name, team_name)
    except (ConfigError, AzureDevOpsError) as exc:
        st.session_state["iterations"] = []
        st.session_state["iterations_for"] = key
        st.error(str(exc))
        return
    st.session_state["iterations"] = iterations
    st.session_state["iterations_for"] = key


def _can_refresh() -> bool:
    organization = (st.session_state.get("organization") or "").strip()
    return bool(
        organization
        and st.session_state.get("validated_org") == organization
        and st.session_state.get("project_choice")
        and st.session_state.get("team_choice")
        and st.session_state.get("selected_iteration_id")
        and st.session_state.get("iterations")
    )


def _selected_iteration() -> Iteration | None:
    iterations = st.session_state.get("iterations") or []
    selected = st.session_state.get("selected_iteration_id")
    for iteration in iterations:
        if iteration.id == selected:
            return iteration
    return None


def _load_selected() -> None:
    settings = load_settings()
    zone = require_timezone(settings.azdo_display_timezone)
    organization = (st.session_state.get("organization") or "").strip()
    project_name = st.session_state.get("project_choice")
    team_name = st.session_state.get("team_choice")
    iteration = _selected_iteration()
    if not organization or not project_name or not team_name or iteration is None:
        st.warning("Choose an organization, project, team, and sprint before loading data.")
        return
    progress = st.progress(0.0, text="Starting")
    try:
        target = settings.connection_for(organization)
        client = _client(settings, organization)
        snapshot = load_sprint_snapshot(
            client,
            settings,
            organization=target.organization,
            project=project_name,
            team=team_name,
            iteration=iteration,
            today=today_in_timezone(datetime.now(timezone.utc), zone),
            now=datetime.now(timezone.utc),
            progress=lambda fraction, message: progress.progress(min(1.0, fraction), text=message),
        )
    except (ConfigError, AzureDevOpsError) as exc:
        progress.empty()
        st.error(str(exc))
        return
    except Exception:
        progress.empty()
        logger.error("sprint load failed")
        st.error("The sprint could not be loaded.")
        return
    progress.empty()
    key = selection_key(organization, project_name, team_name, iteration.id)
    st.session_state["snapshot"] = snapshot
    st.session_state["loaded_key"] = key
    st.success(f"Loaded {snapshot.iteration.name}.")


def _current_snapshot(zone):
    organization = (st.session_state.get("organization") or "").strip()
    project_name = st.session_state.get("project_choice") or ""
    team_name = st.session_state.get("team_choice") or ""
    iteration = _selected_iteration()
    if iteration is None:
        return None, ""
    key = selection_key(organization, project_name, team_name, iteration.id)
    return snapshot_for_selection(st.session_state.get("snapshot"), st.session_state.get("loaded_key"), key), key


def _render_analysis_page(page: str, settings: Settings, zone) -> None:
    snapshot, key = _current_snapshot(zone)
    if snapshot is None:
        st.info("No sprint data is loaded for the current selection. Open Connection, choose a sprint, and load it.")
        _freshness(zone)
        return
    _prepare_filters(snapshot, key)
    active = filters_are_active(
        types=st.session_state["filter_types"],
        states=st.session_state["filter_states"],
        assignees=st.session_state["filter_assignees"],
        search=st.session_state.get("filter_search", ""),
        available_types=st.session_state["available_types"],
        available_states=st.session_state["available_states"],
        available_assignees=st.session_state["available_assignees"],
    )
    analysis = analyze_sprint(
        snapshot,
        settings,
        today=today_in_timezone(datetime.now(timezone.utc), zone),
        types=None if not active else st.session_state["filter_types"],
        states=None if not active else st.session_state["filter_states"],
        assignees=None if not active else st.session_state["filter_assignees"],
        search=st.session_state.get("filter_search", "") if active else "",
        workload_matches_capacity=not active,
        stale_days=float(st.session_state["stale_days"]),
        reopen_threshold=int(st.session_state["reopen_threshold"]),
        high_priority_max=int(st.session_state["priority_max"]),
    )
    if page == "Sprint Overview":
        _render_overview(snapshot, analysis)
    elif page == "Team Workload":
        _render_workload(snapshot, analysis)
    elif page == "Work Items":
        _render_items(analysis, zone)
    elif page == "Sprint Risks":
        _render_risks(analysis)
    elif page == "Export":
        _render_export(snapshot, analysis, zone, settings)
    _freshness(zone)


def _prepare_filters(snapshot, key: str) -> None:
    types = sorted({item.work_item_type for item in snapshot.items})
    states = sorted({item.state for item in snapshot.items})
    assignees = sorted({item.assigned_to or "Unassigned" for item in snapshot.items})
    st.session_state["available_types"] = types
    st.session_state["available_states"] = states
    st.session_state["available_assignees"] = assignees
    if st.session_state.get("filters_for") != key:
        st.session_state["filter_types"] = types
        st.session_state["filter_states"] = states
        st.session_state["filter_assignees"] = assignees
        st.session_state["filter_search"] = ""
        st.session_state["filters_for"] = key
    st.sidebar.divider()
    st.sidebar.caption("Filters apply to the loaded sprint. Capacity stays the full team capacity.")
    st.sidebar.multiselect("Types", types, key="filter_types")
    st.sidebar.multiselect("States", states, key="filter_states")
    st.sidebar.multiselect("Assignees", assignees, key="filter_assignees")
    st.sidebar.text_input("Search title or ID", key="filter_search")


def _render_overview(snapshot, analysis) -> None:
    st.header(snapshot.iteration.name)
    st.caption(
        f"{snapshot.project} · {snapshot.team} · {format_date(snapshot.iteration.start_date) or 'no start'} "
        f"to {format_date(snapshot.iteration.finish_date) or 'no finish'} · {snapshot.iteration.status}"
    )
    if not analysis.items and not snapshot.items:
        st.info("No work items matched this sprint.")
    elif not analysis.items:
        st.info("No work items match the current filters.")
    kpis = analysis.kpis
    columns = st.columns(4)
    values = [
        ("Total items", kpis.total_items),
        ("Completed", kpis.completed_items),
        ("Active", kpis.active_items),
        ("New / not started", kpis.new_items),
        ("Blocked", kpis.blocked_items),
        ("Completion", _percent(kpis.completion_percentage)),
        ("Remaining hours", _hours(kpis.remaining_work_hours)),
        ("Days remaining", "—" if kpis.sprint_days_remaining is None else kpis.sprint_days_remaining),
    ]
    for index, (label, value) in enumerate(values):
        columns[index % 4].metric(label, value)
    st.caption(kpis.blocked_rule)
    st.caption(kpis.capacity_utilization_note)
    left, right = st.columns(2)
    state_chart = distribution_chart(analysis.items, "state", "Work items by state")
    type_chart = distribution_chart(analysis.items, "work_item_type", "Work items by type")
    if state_chart:
        left.plotly_chart(state_chart, use_container_width=True)
    if type_chart:
        right.plotly_chart(type_chart, use_container_width=True)
    assignee_chart = completion_by_assignee(analysis.workload)
    if assignee_chart:
        st.plotly_chart(assignee_chart, use_container_width=True)
    progress = progress_chart(analysis.progress)
    if progress:
        st.plotly_chart(progress, use_container_width=True)
        st.caption(
            "Cumulative completed items among work items currently in this iteration. "
            "This is not a remaining-hours burndown and does not include items that left the sprint."
        )
    else:
        st.info("Sprint progress over time is unavailable. Update history or sprint dates were not usable.")
    with st.expander("How these numbers are calculated"):
        from services.definitions import LIMITATIONS, METRIC_DEFINITIONS

        for name, meaning in METRIC_DEFINITIONS:
            st.markdown(f"**{name}.** {meaning}")
        st.markdown("**Limitations**")
        for item in LIMITATIONS:
            st.markdown(f"- {item}")
    with st.expander("Query and assumptions"):
        st.code(snapshot.wiql or "No query recorded.", language="sql")
        for item in snapshot.assumptions:
            st.markdown(f"- {item}")
        for item in snapshot.warnings:
            st.markdown(f"- {item}")


def _render_workload(snapshot, analysis) -> None:
    st.header("Team workload and capacity")
    st.caption("Capacity is configured hours. Original Estimate, Completed Work, and Remaining Work stay separate.")
    if analysis.workload:
        st.dataframe(pd.DataFrame([row.__dict__ for row in analysis.workload]), use_container_width=True, hide_index=True)
    else:
        st.info("No team members or assigned work items were returned.")
    if snapshot.members:
        capacity = pd.DataFrame(
            [
                {
                    "Member": member.display_name,
                    "Daily hours": member.daily_hours,
                    "Activities": "; ".join(f"{activity.name}: {activity.hours_per_day:g}" for activity in member.activities),
                    "Working days": len(member.working_days),
                    "Available hours": member.available_hours,
                    "Remaining hours": member.remaining_hours,
                    "Days off": ", ".join(f"{item.start.isoformat()} to {item.end.isoformat()}" for item in member.days_off) or "None",
                }
                for member in snapshot.members
            ]
        )
        st.subheader("Capacity")
        st.dataframe(capacity, use_container_width=True, hide_index=True)
        st.caption("Daily hours are the sum of activity rows. Those activities are not added a second time.")
    else:
        st.info("Team capacity was not available for this sprint.")
    if snapshot.working_days_assumed:
        st.caption("Working days were assumed to be Monday–Friday because team settings did not provide them.")


def _render_items(analysis, zone) -> None:
    st.header("Work items and lifecycle")
    st.caption("Transition dates come from work item updates. Changed Date is the current field, not a reconstructed transition.")
    if not analysis.items:
        st.info("No work items match the current sprint and filters.")
        return
    frame = pd.DataFrame(work_item_rows(analysis.items, zone, _secret_list(), escape_formulas=False))
    st.dataframe(
        frame,
        use_container_width=True,
        hide_index=True,
        column_config={"URL": st.column_config.LinkColumn("Work item")},
    )


def _render_risks(analysis) -> None:
    st.header("Sprint risks")
    st.caption("Each row states the rule and the values that triggered it.")
    if analysis.findings:
        st.dataframe(pd.DataFrame([finding.__dict__ for finding in analysis.findings]), use_container_width=True, hide_index=True)
    else:
        st.info("No risk rule fired for the current thresholds and selection.")
    if analysis.notes:
        st.subheader("Data quality")
        for note in analysis.notes:
            st.markdown(f"- {note}")


def _render_export(snapshot, analysis, zone, settings: Settings) -> None:
    st.header("Export")
    st.caption("Exports use the sprint and filters currently selected. Open the HTML report and use the browser print dialog for PDF.")
    generated = datetime.now(timezone.utc)
    secrets = _secret_list()
    excel_name = report_filename(snapshot.iteration.name, generated, "xlsx")
    html_name = report_filename(snapshot.iteration.name, generated, "html")
    excel_bytes = build_excel(snapshot, analysis, zone, secrets)
    html_text = build_html(snapshot, analysis, zone, secrets)
    st.download_button(
        "Download Excel",
        data=excel_bytes,
        file_name=excel_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    st.download_button("Download HTML", data=html_text, file_name=html_name, mime="text/html")


def _secret_list() -> list[str]:
    values = []
    token = (st.session_state.get("pat_override") or "").strip()
    if token:
        values.append(token)
    try:
        env_token = load_settings().azdo_pat.get_secret_value().strip()
    except ValidationError:
        env_token = ""
    if env_token:
        values.append(env_token)
    return values


def _show_loaded_banner(organization: str, project_name: str, team_name: str, iteration: Iteration, zone) -> None:
    key = selection_key(organization.strip(), project_name, team_name, iteration.id)
    snapshot = snapshot_for_selection(st.session_state.get("snapshot"), st.session_state.get("loaded_key"), key)
    if snapshot is None:
        st.info("This sprint has not been loaded yet.")
        return
    if snapshot.warnings:
        for warning in snapshot.warnings:
            st.warning(warning)


def _sprint_summary(iteration: Iteration) -> None:
    st.subheader(iteration.name)
    columns = st.columns(3)
    columns[0].metric("Start", format_date(iteration.start_date) or "Not set")
    columns[1].metric("Finish", format_date(iteration.finish_date) or "Not set")
    columns[2].metric("Status", iteration.status)


def _freshness(zone) -> None:
    snapshot = st.session_state.get("snapshot")
    loaded_key = st.session_state.get("loaded_key")
    current, key = _current_snapshot(zone)
    if current is not None:
        st.caption("Last successful refresh: " + format_timestamp(current.refreshed_at, zone))
    elif snapshot is not None and loaded_key:
        st.caption("The previous sprint remains stored, but it is hidden because the selection changed. Load the selected sprint to refresh.")
    else:
        st.caption("No successful refresh yet.")


def _iteration_label(iteration: Iteration) -> str:
    return (
        f"{iteration.name} · {format_date(iteration.start_date) or 'no start'} to "
        f"{format_date(iteration.finish_date) or 'no finish'} · {iteration.status}"
    )


def _percent(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}%"


def _hours(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}"
