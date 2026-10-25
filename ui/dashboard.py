"""myAzure dashboard."""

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
from services.selection import selection_key, snapshot_for_selection
from services.sprint_service import load_sprint_snapshot
from services.sprint_url import SprintLink, parse_sprint_url, resolve_sprint
from ui.add_work_items import render_add_work_items
from ui.requirement_suites import render_requirement_suites
from ui.charts import completion_by_assignee, distribution_chart, effort_cycle, progress_chart, status_cycle, user_stories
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
    "Add Work Items",
    "Requirement Suites",
    "Sprint Risks",
    "Export",
)


def main() -> None:
    configure_logging()
    st.set_page_config(page_title="myAzure", layout="wide")
    st.markdown(
        """
        <style>
        html, body, [data-testid="stAppViewContainer"] {
            line-height: 1.55;
        }
        h1, h2, h3, h4 {
            letter-spacing: -0.015em;
        }
        div[data-testid="stMetric"] {
            background: #121A2B;
            border: 1px solid #243049;
            padding: 12px 16px;
            border-radius: 12px;
        }
        div[data-testid="stMetricLabel"],
        div[data-testid="stCaptionContainer"] {
            color: #B7C6DC;
        }
        [data-testid="stDataFrame"] {
            border-radius: 12px;
        }
        [data-testid="stStatusWidget"] {
            background: #121A2B !important;
            border: 1px solid #243049 !important;
            border-radius: 999px !important;
            color: #E7EEF8 !important;
        }
        [data-testid="stStatusWidgetRunningManIcon"] {
            display: none !important;
        }
        [data-testid="stStatusWidgetRunningIcon"] {
            width: 18px !important;
            height: 18px !important;
        }
        [data-testid="stStatusWidgetRunningIcon"]::after {
            content: "";
            display: block;
            width: 16px;
            height: 16px;
            box-sizing: border-box;
            border-radius: 50%;
            border: 2px solid #243049;
            border-top-color: #6EA8FF;
            border-right-color: #9CC4FF;
            animation: myazure-spin 0.7s linear infinite;
        }
        @keyframes myazure-spin {
            to { transform: rotate(360deg); }
        }
        [data-testid="stProgress"] > div {
            background: #162033;
            border-radius: 999px;
        }
        [data-testid="stProgress"] > div > div {
            background: linear-gradient(90deg, #3D6FBF, #6EA8FF);
        }
        .myazure-brand {
            display: flex;
            align-items: center;
            gap: 14px;
            margin: 0 0 1.25rem;
            padding: 14px 16px;
            border: 1px solid #243049;
            border-radius: 16px;
            background:
                radial-gradient(120% 140% at 0% 0%, rgba(110, 168, 255, 0.18), transparent 46%),
                linear-gradient(180deg, #162033 0%, #0E1626 100%);
            box-shadow: inset 0 1px 0 rgba(156, 196, 255, 0.16);
        }
        .myazure-brand.compact {
            gap: 10px;
            margin: 0 0 0.85rem;
            padding: 10px 12px;
            border-radius: 12px;
        }
        .myazure-mark {
            width: 42px;
            height: 42px;
            flex: 0 0 42px;
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 4px;
            padding: 7px;
            border-radius: 12px;
            background: #0B1220;
            border: 1px solid #2C4066;
            box-shadow: 0 0 16px rgba(110, 168, 255, 0.22);
        }
        .myazure-brand.compact .myazure-mark {
            width: 32px;
            height: 32px;
            flex-basis: 32px;
            gap: 3px;
            padding: 5px;
            border-radius: 9px;
        }
        .myazure-mark span {
            display: block;
            border-radius: 3px;
            background: #6EA8FF;
        }
        .myazure-mark span:nth-child(2) { background: #9CC4FF; }
        .myazure-mark span:nth-child(3) { background: #3D6FBF; }
        .myazure-mark span:nth-child(4) { background: #E7EEF8; }
        .myazure-name {
            font-family: "Source Sans 3", "Segoe UI", sans-serif;
            font-size: 1.85rem;
            font-weight: 600;
            letter-spacing: -0.04em;
            line-height: 1;
            color: #E7EEF8;
        }
        .myazure-brand.compact .myazure-name { font-size: 1.25rem; }
        .myazure-name span { color: #6EA8FF; }
        .myazure-tag {
            margin-top: 5px;
            font-family: "Source Sans 3", "Segoe UI", sans-serif;
            font-size: 0.72rem;
            letter-spacing: 0.16em;
            text-transform: uppercase;
            color: #8EA4C4;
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
    _render_brand(st.sidebar, compact=True)
    st.sidebar.radio("Navigate", PAGES, key="page")
    _sidebar_thresholds()
    page = st.session_state["page"]
    _render_brand(st)
    if page == "Connection":
        _render_connection(settings, zone)
    elif page == "Add Work Items":
        render_add_work_items(settings)
    elif page == "Requirement Suites":
        render_requirement_suites(settings)
    else:
        _render_analysis_page(page, settings, zone)


def _init_state(settings: Settings) -> None:
    st.session_state.setdefault("saved_sprint_url", "")
    st.session_state.setdefault("saved_pat", "")
    _keep_field("sprint_url", "saved_sprint_url")
    _keep_field("pat_override", "saved_pat")
    st.session_state.setdefault("stale_days", float(settings.azdo_risk_stale_active_days))
    st.session_state.setdefault("reopen_threshold", int(settings.azdo_risk_reopen_threshold))
    st.session_state.setdefault("priority_max", int(settings.azdo_risk_high_priority_max))


def _keep_field(widget_key: str, saved_key: str) -> None:
    """Copy a Connection widget into durable session state, or restore it.

    Streamlit drops a widget key when that widget is not on the current page.
    The saved_* keys are not widgets, so the token and selection survive navigation.
    """
    if widget_key in st.session_state:
        st.session_state[saved_key] = st.session_state[widget_key]
    elif saved_key in st.session_state:
        st.session_state[widget_key] = st.session_state[saved_key]


def _field(widget_key: str, saved_key: str) -> str:
    if widget_key in st.session_state and st.session_state[widget_key] is not None:
        return str(st.session_state[widget_key])
    return str(st.session_state.get(saved_key) or "")


def _sidebar_thresholds() -> None:
    st.sidebar.divider()
    st.sidebar.caption("Risk thresholds")
    st.sidebar.number_input("Days in the current active state", min_value=0.0, step=1.0, key="stale_days")
    st.sidebar.number_input("Reopen count", min_value=0, step=1, key="reopen_threshold")
    st.sidebar.number_input("High-priority number (lower is more urgent)", min_value=0, step=1, key="priority_max")
    if st.sidebar.button("Refresh data", disabled=not _can_refresh()):
        _load_selected()


def _sprint_url() -> str:
    return _field("sprint_url", "saved_sprint_url").strip()


def _token(settings: Settings) -> str:
    override = _field("pat_override", "saved_pat").strip()
    if override:
        return override
    return settings.azdo_pat.get_secret_value().strip()


def _render_brand(target, *, compact: bool = False) -> None:
    kind = "myazure-brand compact" if compact else "myazure-brand"
    target.markdown(
        f"""
        <div class="{kind}">
            <div class="myazure-mark" aria-hidden="true"><span></span><span></span><span></span><span></span></div>
            <div>
                <div class="myazure-name">my<span>Azure</span></div>
                <div class="myazure-tag">Sprint workspace</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _client_for(settings: Settings, link: SprintLink) -> AzureDevOpsClient:
    token = settings.require_pat(_token(settings))
    return AzureDevOpsClient(
        link.base_url,
        token,
        api_version=settings.azdo_api_version,
        timeout=settings.azdo_request_timeout,
        max_retries=settings.azdo_max_retries,
    )


def _render_connection(settings: Settings, zone) -> None:
    st.header("Connection and sprint")
    st.caption("Read-only. Paste the sprint page URL. The token is sent as HTTPS Basic authentication and is never written into reports.")
    sprint_url = st.text_input(
        "Sprint URL",
        key="sprint_url",
        placeholder="https://dev.azure.com/fabrikam/Fabrikam%20Fiber/_sprints/taskboard/Fabrikam%20Team/Fabrikam%20Fiber/Sprint%201",
    )
    st.text_input(
        "Personal access token",
        type="password",
        key="pat_override",
        placeholder="Paste a Work Items (Read) personal access token",
        help="Kept for this app session when you open other pages. It is not written to .env or to reports.",
    )
    _keep_field("sprint_url", "saved_sprint_url")
    _keep_field("pat_override", "saved_pat")
    if _field("pat_override", "saved_pat").strip():
        st.caption("The token is saved for this session and stays available on the other pages.")
    elif settings.azdo_pat.get_secret_value().strip():
        st.caption("A personal access token is loaded from the environment and is not shown.")
    else:
        st.caption("No token is configured yet. Paste one above, then load the sprint.")
    link = _parsed_link(sprint_url)
    if link is not None:
        st.caption(
            f"{link.organization} / {link.project} / {link.team} / {link.iteration_path.replace(chr(92), ' / ')}"
        )
    if st.button("Load sprint data", disabled=link is None):
        _load_selected()
    iteration = _selected_iteration() if st.session_state.get("validated_sprint_url") == sprint_url.strip() else None
    if iteration is not None:
        _sprint_summary(iteration)
        _show_loaded_banner(
            str(st.session_state.get("sprint_organization") or ""),
            str(st.session_state.get("sprint_project") or ""),
            str(st.session_state.get("sprint_team") or ""),
            iteration,
            zone,
        )
    elif link is not None:
        st.info("Load the sprint to fetch work items, capacity, and history for this URL.")
    _freshness(zone)


def _parsed_link(sprint_url: str) -> SprintLink | None:
    if not sprint_url.strip():
        return None
    try:
        return parse_sprint_url(sprint_url)
    except ConfigError as exc:
        st.error(str(exc))
        return None


def _can_refresh() -> bool:
    return bool(
        _sprint_url()
        and st.session_state.get("validated_sprint_url") == _sprint_url()
        and st.session_state.get("sprint_project")
        and st.session_state.get("sprint_team")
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
    sprint_url = _sprint_url()
    try:
        link = parse_sprint_url(sprint_url)
    except ConfigError as exc:
        st.warning(str(exc))
        return
    progress = st.progress(0.0, text="Starting")
    try:
        client = _client_for(settings, link)
        team, iteration, iterations = resolve_sprint(client, link)
        snapshot = load_sprint_snapshot(
            client,
            settings,
            organization=link.organization,
            project=link.project,
            team=team.name,
            iteration=iteration,
            today=today_in_timezone(datetime.now(timezone.utc), zone),
            now=datetime.now(timezone.utc),
            progress=lambda fraction, message: progress.progress(min(1.0, fraction), text=message),
        )
        st.session_state["iterations"] = iterations
        st.session_state["selected_iteration_id"] = iteration.id
        st.session_state["sprint_organization"] = link.organization
        st.session_state["sprint_project"] = link.project
        st.session_state["sprint_team"] = team.name
        st.session_state["validated_sprint_url"] = sprint_url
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
    key = selection_key(link.organization, link.project, team.name, iteration.id)
    st.session_state["snapshot"] = snapshot
    st.session_state["loaded_key"] = key
    st.success(f"Loaded {snapshot.iteration.name}.")


def _current_snapshot(zone):
    if st.session_state.get("validated_sprint_url") != _sprint_url():
        return None, ""
    organization = str(st.session_state.get("sprint_organization") or "")
    project_name = str(st.session_state.get("sprint_project") or "")
    team_name = str(st.session_state.get("sprint_team") or "")
    iteration = _selected_iteration()
    if iteration is None:
        return None, ""
    key = selection_key(organization, project_name, team_name, iteration.id)
    return snapshot_for_selection(st.session_state.get("snapshot"), st.session_state.get("loaded_key"), key), key


def _render_analysis_page(page: str, settings: Settings, zone) -> None:
    snapshot, key = _current_snapshot(zone)
    if snapshot is None:
        st.info("No sprint data is loaded for this URL. Open Connection, paste the sprint URL, and load it.")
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
    _render_cycles(analysis)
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


def _render_cycles(analysis) -> None:
    st.subheader("Cycles")
    stories = user_stories(analysis.items)
    st.markdown("**User stories**")
    chart = status_cycle(analysis.items)
    if chart:
        st.plotly_chart(chart, use_container_width=True)
    if stories:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ID": item.id,
                        "Title": item.title,
                        "Status": item.state or "Unknown",
                        "Assignee": item.assigned_to or "Unassigned",
                    }
                    for item in sorted(stories, key=lambda item: (item.state.casefold(), item.id))
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("This sprint has no User Story, Product Backlog Item, or Requirement work items.")
    st.markdown("**Resources**")
    chart = effort_cycle(analysis.workload)
    if chart:
        st.plotly_chart(chart, use_container_width=True)
    elif analysis.workload:
        st.info("No Original Estimate is recorded, so the effort cycle has no hours to show.")
    if analysis.workload:
        st.caption("Estimated effort is the recorded Original Estimate. A blank value was not recorded and is not treated as zero.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Resource": row.assignee,
                        "Estimated effort (hours)": row.original_estimate,
                    }
                    for row in analysis.workload
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No team members or assigned work items were returned.")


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
    token = _field("pat_override", "saved_pat").strip()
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


def _percent(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}%"


def _hours(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}"
