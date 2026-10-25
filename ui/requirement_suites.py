"""Create a requirement test suite for each selected sprint user story."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from config.settings import ConfigError, Settings
from services.azure_devops_client import AzureDevOpsClient, AzureDevOpsError
from services.sprint_url import parse_sprint_url, resolve_sprint
from services.test_suite_create import (
    DEFAULT_AREA_PATH,
    REQUIREMENT_GROUP,
    SuiteLink,
    SuiteReport,
    build_suite_plan,
    execute_suite_plan,
    parse_suite_url,
)
from services.work_item_create import StoryRow, filter_stories, list_sprint_stories, merge_selection


def render_requirement_suites(settings: Settings) -> None:
    st.header("Requirement Suites")
    st.caption(
        "Creates one Requirements test suite for each selected user story, inside the static suite you link. "
        "Existing suites and work items are not modified."
    )
    sprint = _sprint_link()
    if sprint is None:
        st.info("Open Connection, paste the sprint URL, and enter a token before creating requirement suites.")
        return
    try:
        client = _client(settings, sprint.base_url)
    except ConfigError as exc:
        st.error(str(exc))
        return

    suite_url = st.text_input(
        "Static test suite URL",
        key="req_suite_url",
        placeholder="https://dev.azure.com/fabrikam/Fabrikam/_testPlans/define?planId=1&suiteId=2",
    )
    link = _parsed_suite(suite_url)
    if link is not None:
        st.caption(f"Plan {link.plan_id} · parent suite {link.suite_id} · {link.project}")
        if link.project.casefold() != sprint.project.casefold():
            st.warning("The test suite project and the sprint project are different. Select stories from the suite's project.")

    if "req_area_path" not in st.session_state:
        st.session_state["req_area_path"] = DEFAULT_AREA_PATH
    area_path = st.text_input("Area Path", key="req_area_path")

    stories = _stories(client, sprint)
    selected = _story_selector(stories) if stories else []
    _queries_and_send(client, link, selected, area_path)


def _sprint_link():
    raw = _session_text("sprint_url", "saved_sprint_url")
    if not raw:
        return None
    try:
        return parse_sprint_url(raw)
    except ConfigError as exc:
        st.error(str(exc))
        return None


def _parsed_suite(raw: str) -> SuiteLink | None:
    if not raw.strip():
        return None
    try:
        return parse_suite_url(raw)
    except ConfigError as exc:
        st.error(str(exc))
        return None


def _client(settings: Settings, base_url: str) -> AzureDevOpsClient:
    token = settings.require_pat(_session_text("pat_override", "saved_pat"))
    return AzureDevOpsClient(
        base_url,
        token,
        api_version=settings.azdo_api_version,
        timeout=settings.azdo_request_timeout,
        max_retries=settings.azdo_max_retries,
    )


def _session_text(widget_key: str, saved_key: str) -> str:
    if widget_key in st.session_state and st.session_state[widget_key] is not None:
        return str(st.session_state[widget_key]).strip()
    return str(st.session_state.get(saved_key) or "").strip()


def _stories(client, sprint) -> list[StoryRow]:
    cache_key = f"{sprint.base_url}|{sprint.project}|{sprint.team}|{sprint.iteration_path}"
    if st.button("Load user stories") or st.session_state.get("req_stories_for") != cache_key:
        try:
            team, iteration, _iterations = resolve_sprint(client, sprint)
            st.session_state["req_stories"] = list_sprint_stories(
                client, sprint.project, team.name, iteration.path, sprint.base_url
            )
            st.session_state["req_stories_for"] = cache_key
            st.session_state["req_stories_error"] = None
        except (AzureDevOpsError, ConfigError) as exc:
            st.session_state["req_stories"] = []
            st.session_state["req_stories_for"] = cache_key
            st.session_state["req_stories_error"] = str(exc)
    if st.session_state.get("req_stories_error"):
        st.error(st.session_state["req_stories_error"])
        return []
    stories = st.session_state.get("req_stories") or []
    if not stories:
        st.info("This sprint has no User Story, Product Backlog Item, or Requirement items.")
    return stories


def _story_selector(stories: list[StoryRow]) -> list[StoryRow]:
    search = st.text_input("Search stories by ID, title, state, or assignee", key="req_story_search")
    shown = filter_stories(stories, search)
    selected_ids = {int(item) for item in st.session_state.get("req_selected_story_ids") or []}
    controls = st.columns(2)
    if controls[0].button("Select all", key="req_select_all"):
        selected_ids = merge_selection(selected_ids, {story.id for story in shown}, {story.id for story in shown})
        st.session_state["req_selected_story_ids"] = sorted(selected_ids)
        st.session_state["req_editor_nonce"] = int(st.session_state.get("req_editor_nonce") or 0) + 1
        st.rerun()
    if controls[1].button("Deselect all", key="req_deselect_all"):
        st.session_state["req_selected_story_ids"] = []
        st.session_state["req_editor_nonce"] = int(st.session_state.get("req_editor_nonce") or 0) + 1
        st.rerun()
    if not shown:
        st.info("No user stories match the search.")
        return [story for story in stories if story.id in selected_ids]
    frame = pd.DataFrame(
        [
            {
                "Select": story.id in selected_ids,
                "ID": story.id,
                "Title": story.title,
                "State": story.state,
                "Assignee": story.assignee,
            }
            for story in shown
        ]
    )
    nonce = int(st.session_state.get("req_editor_nonce") or 0)
    edited = st.data_editor(
        frame,
        disabled=["ID", "Title", "State", "Assignee"],
        hide_index=True,
        use_container_width=True,
        key=f"req_story_editor_{nonce}",
    )
    checked = {int(row.ID) for row in edited.itertuples() if bool(row.Select)}
    selected_ids = merge_selection(selected_ids, {story.id for story in shown}, checked)
    st.session_state["req_selected_story_ids"] = sorted(selected_ids)
    return [story for story in stories if story.id in selected_ids]


def _queries_and_send(client, link: SuiteLink | None, selected: list[StoryRow], area_path: str) -> None:
    st.subheader("Queries")
    if not selected:
        st.info("Select one or more user stories. Each selected story is sent as its own query, with ID set to that story.")
    else:
        st.caption(
            f"{len(selected)} quer{'y' if len(selected) == 1 else 'ies'}. "
            "Send creates one requirement suite per story and passes that story id as the requirement. "
            "Azure DevOps does not accept a custom query on a requirement suite."
        )
        rows = []
        for story in selected:
            rows.extend(
                [
                    {"Query": story.id, "Story": story.title, "Field": "Work Item Type", "Operator": "In Group", "Value": REQUIREMENT_GROUP},
                    {"Query": story.id, "Story": story.title, "Field": "Area Path", "Operator": "Under", "Value": area_path or "—"},
                    {"Query": story.id, "Story": story.title, "Field": "ID", "Operator": "=", "Value": story.id},
                ]
            )
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    ready = link is not None and bool(selected) and bool(area_path.strip())
    if link is None:
        st.caption("Paste the static test suite URL before sending.")
    st.button("Send", disabled=not ready, on_click=_queue_send)
    if st.session_state.pop("req_send_requested", False) and ready:
        try:
            plan = build_suite_plan(client, link, [(story.id, story.title) for story in selected], area_path)
            st.session_state["req_report"] = execute_suite_plan(client, link, plan, confirmed=True)
        except (AzureDevOpsError, ValueError, ConfigError) as exc:
            st.error(str(exc))
    report = st.session_state.get("req_report")
    if isinstance(report, SuiteReport):
        _results(report)


def _queue_send() -> None:
    st.session_state["req_send_requested"] = True


def _results(report: SuiteReport) -> None:
    st.subheader("Results")
    columns = st.columns(3)
    columns[0].metric("Created", report.created)
    columns[1].metric("Skipped", report.skipped)
    columns[2].metric("Failed", report.failed)
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "User story": result.story_id,
                    "Requirement suite": result.suite_id or "—",
                    "Status": result.status,
                    "Link": result.suite_url or "—",
                    "Detail": result.message,
                }
                for result in report.results
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )
