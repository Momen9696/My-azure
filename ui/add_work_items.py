"""Add Tasks or Bugs under the user stories in a selected sprint."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from config.settings import ConfigError, Settings
from models.sprint import Iteration
from services.azure_devops_client import AzureDevOpsClient, AzureDevOpsError
from services.iteration_service import list_iterations
from services.project_service import list_projects, list_teams
from services.sprint_url import parse_sprint_url
from services.story_context import (
    load_story_context,
    resolve_context_fields,
    story_context_document,
    story_context_json,
    story_context_pdf,
    user_stories_only,
)
from services.work_item_create import (
    ACTIVITY_FIELD,
    DUPLICATE_POLICY,
    ESTIMATE_FIELD,
    PRIORITY_FIELD,
    SEVERITY_FIELD,
    CreationPlan,
    FieldChoices,
    IdentityOption,
    NewWorkItemSpec,
    PlannedItem,
    StoryRow,
    build_plan_for_titles,
    execute_plan,
    field_choices,
    filter_stories,
    list_sprint_stories,
    load_assignees,
    matching_labels,
    merge_selection,
)


def render_add_work_items(settings: Settings) -> None:
    st.header("Add Work Items")
    st.caption(
        "Creates new Tasks or Bugs and links them to user stories. "
        "Existing stories and work items are not modified."
    )
    link = _connection_link()
    if link is None:
        st.info("Open Connection, paste the sprint URL, and enter a token before adding work items.")
        return
    try:
        client = _client(settings, link.base_url)
    except ConfigError as exc:
        st.error(str(exc))
        return

    project_name, team_name, team_id, iteration = _selection(client, settings)
    if project_name is None or team_name is None or team_id is None or iteration is None:
        return
    stories = _stories(client, project_name, team_name, iteration, link.base_url)
    if stories is None:
        return
    selected = _story_selector(stories)
    st.caption(f"{len(selected)} user story(s) selected.")
    source = _context_source(selected)
    if selected:
        assignees, current = _assignees(client, project_name, team_name, team_id, iteration.id)
        _configuration(client, project_name, link.base_url, selected, assignees, current)
    targets = user_stories_only(stories) if source == "sprint" else selected
    if targets:
        _download_story_context(client, project_name, team_name, iteration, targets, source)
    elif source == "sprint":
        st.info("This sprint has no work items of type User Story.")
    if not selected:
        st.info("Select at least one user story, or use extract the sprint.")
        return


def _connection_link():
    raw = _session_text("sprint_url", "saved_sprint_url")
    if not raw:
        return None
    try:
        return parse_sprint_url(raw)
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


def _selection(client, settings: Settings):
    try:
        if st.session_state.get("add_projects_for") != client.base_url:
            st.session_state["add_projects"] = list_projects(client)
            st.session_state["add_projects_for"] = client.base_url
    except AzureDevOpsError as exc:
        st.error(str(exc))
        return None, None, None, None
    projects = st.session_state.get("add_projects") or []
    if not projects:
        st.info("No projects are visible to this token.")
        return None, None, None, None
    names = [project.name for project in projects]
    preferred = st.session_state.get("sprint_project") or settings.azdo_project
    if st.session_state.get("add_project") not in names:
        st.session_state["add_project"] = preferred if preferred in names else names[0]
    st.selectbox("Project", names, key="add_project")
    project_name = st.session_state["add_project"]
    team_key = f"{client.base_url}|{project_name}"
    try:
        if st.session_state.get("add_teams_for") != team_key:
            st.session_state["add_teams"] = list_teams(client, project_name)
            st.session_state["add_teams_for"] = team_key
    except AzureDevOpsError as exc:
        st.error(str(exc))
        return None, None, None, None
    teams = st.session_state.get("add_teams") or []
    if not teams:
        st.info("This project has no teams.")
        return None, None, None, None
    team_names = [team.name for team in teams]
    preferred_team = st.session_state.get("sprint_team") or settings.azdo_team
    if st.session_state.get("add_team") not in team_names:
        st.session_state["add_team"] = preferred_team if preferred_team in team_names else team_names[0]
    st.selectbox("Team", team_names, key="add_team")
    team = next(item for item in teams if item.name == st.session_state["add_team"])
    iteration_key = f"{project_name}|{team.name}"
    try:
        if st.session_state.get("add_iterations_for") != iteration_key:
            st.session_state["add_iterations"] = list_iterations(client, project_name, team.name)
            st.session_state["add_iterations_for"] = iteration_key
    except AzureDevOpsError as exc:
        st.error(str(exc))
        return None, None, None, None
    iterations = st.session_state.get("add_iterations") or []
    if not iterations:
        st.info("This team has no sprints.")
        return None, None, None, None
    labels = [item.name for item in iterations]
    current_id = st.session_state.get("selected_iteration_id")
    current = next((item.name for item in iterations if item.id == current_id), None)
    if st.session_state.get("add_sprint") not in labels:
        st.session_state["add_sprint"] = current if current in labels else labels[0]
    st.selectbox("Sprint", labels, key="add_sprint")
    iteration = next(item for item in iterations if item.name == st.session_state["add_sprint"])
    return project_name, team.name, team.id, iteration


def _stories(client, project_name: str, team_name: str, iteration: Iteration, base_url: str) -> list[StoryRow] | None:
    cache_key = f"{base_url}|{project_name}|{team_name}|{iteration.id}"
    load_clicked = st.button("Load user stories")
    cached = st.session_state.get("add_stories_for") == cache_key
    if load_clicked or not cached:
        previous = st.session_state.get("add_stories_for")
        try:
            st.session_state["add_stories"] = list_sprint_stories(
                client, project_name, team_name, iteration.path, base_url
            )
            st.session_state["add_stories_for"] = cache_key
            if previous != cache_key:
                st.session_state["add_selected_story_ids"] = []
        except AzureDevOpsError as exc:
            st.session_state["add_stories"] = []
            st.session_state["add_stories_for"] = cache_key
            st.session_state["add_stories_error"] = str(exc)
            st.error(str(exc))
            return None
        st.session_state["add_stories_error"] = None
    if st.session_state.get("add_stories_error") and st.session_state.get("add_stories_for") == cache_key:
        st.error(st.session_state["add_stories_error"])
        return None
    stories = st.session_state.get("add_stories")
    if not stories:
        st.info("This sprint has no User Story, Product Backlog Item, or Requirement items.")
        return []
    return stories


def _story_selector(stories: list[StoryRow]) -> list[StoryRow]:
    search = st.text_input("Search stories by ID, title, state, or assignee", key="add_story_search")
    shown = filter_stories(stories, search)
    selected_ids = {int(item) for item in st.session_state.get("add_selected_story_ids") or []}
    controls = st.columns(2)
    if controls[0].button("Select all"):
        selected_ids = merge_selection(selected_ids, {story.id for story in shown}, {story.id for story in shown})
        st.session_state["add_selected_story_ids"] = sorted(selected_ids)
        st.session_state["add_editor_nonce"] = int(st.session_state.get("add_editor_nonce") or 0) + 1
        st.rerun()
    if controls[1].button("Deselect all"):
        st.session_state["add_selected_story_ids"] = []
        st.session_state["add_editor_nonce"] = int(st.session_state.get("add_editor_nonce") or 0) + 1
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
    nonce = int(st.session_state.get("add_editor_nonce") or 0)
    edited = st.data_editor(
        frame,
        disabled=["ID", "Title", "State", "Assignee"],
        hide_index=True,
        use_container_width=True,
        key=f"add_story_editor_{nonce}",
    )
    checked = {int(row.ID) for row in edited.itertuples() if bool(row.Select)}
    selected_ids = merge_selection(selected_ids, {story.id for story in shown}, checked)
    st.session_state["add_selected_story_ids"] = sorted(selected_ids)
    return [story for story in stories if story.id in selected_ids]


def _context_source(selected: list[StoryRow]) -> str:
    ids = tuple(story.id for story in selected)
    previous = st.session_state.get("add_context_selected_ids")
    clicked = st.button("extract the sprint")
    if clicked:
        source = "sprint"
    elif previous == ids and st.session_state.get("add_context_source") == "sprint":
        source = "sprint"
    else:
        source = "selection"
    st.session_state["add_context_source"] = source
    st.session_state["add_context_selected_ids"] = ids
    if source == "sprint":
        st.caption("Exporting every User Story in this sprint.")
    return source


def _download_story_context(
    client,
    project_name: str,
    team_name: str,
    iteration: Iteration,
    selected: list[StoryRow],
    source: str,
) -> None:
    scope = f"{client.base_url}|{project_name}|body-v6"
    if st.session_state.get("add_context_scope") != scope:
        st.session_state["add_context_rows"] = {}
        st.session_state["add_context_fields"] = None
        st.session_state["add_context_pdf"] = None
        st.session_state["add_context_pdf_for"] = None
        st.session_state["add_context_scope"] = scope
    rows: dict[int, dict] = st.session_state["add_context_rows"]
    missing = [story for story in selected if story.id not in rows]
    if missing:
        try:
            if st.session_state.get("add_context_fields") is None:
                st.session_state["add_context_fields"] = resolve_context_fields(client, project_name)
            loaded = load_story_context(client, project_name, missing, st.session_state["add_context_fields"])
        except AzureDevOpsError as exc:
            st.error(str(exc))
            return
        for row in loaded:
            rows[int(row["id"])] = row
    document = story_context_document(
        [rows[story.id] for story in selected],
        project=project_name,
        team=team_name,
        sprint=iteration.name,
        iteration_path=iteration.path,
    )
    json_payload = story_context_json(document)
    stories = document["stories"]
    body_keys = (
        "description",
        "acceptance_criteria",
        "design",
        "field_validations",
        "scenarios_validations",
        "core_mapping",
        "dependencies",
    )
    if stories and all(not any(story.get(key) for key in body_keys) for story in stories):
        st.warning("Azure DevOps returned no story text for this export.")
    if st.session_state.get("add_context_format") not in {"JSON", "PDF"}:
        st.session_state["add_context_format"] = "JSON"
    file_format = st.segmented_control("Download format", ["JSON", "PDF"], key="add_context_format")
    stem = _context_file_stem(iteration.name)
    if file_format == "PDF":
        pdf_key = (source, tuple(story.id for story in selected))
        if st.session_state.get("add_context_pdf_for") != pdf_key:
            try:
                st.session_state["add_context_pdf"] = story_context_pdf(document)
                st.session_state["add_context_pdf_error"] = None
            except Exception as exc:
                st.session_state["add_context_pdf"] = None
                st.session_state["add_context_pdf_error"] = str(exc)
            st.session_state["add_context_pdf_for"] = pdf_key
        pdf_payload = st.session_state.get("add_context_pdf")
        if not pdf_payload:
            st.error(st.session_state.get("add_context_pdf_error") or "The PDF could not be created.")
            return
        data, file_name, mime = pdf_payload, f"{stem}.pdf", "application/pdf"
    else:
        data, file_name, mime = json_payload, f"{stem}.json", "application/json"
    st.download_button(
        "Download user stories context",
        data=data,
        file_name=file_name,
        mime=mime,
        key=f"download_story_context_{file_format or 'JSON'}",
    )
    st.caption(
        "Empty fields are left out. The file can include ID, name, description, acceptance criteria, design, "
        "Field Validations, Scenarios Validations, Core Mapping, and Dependencies."
    )


def _context_file_stem(sprint: str) -> str:
    cleaned = "".join(character if character.isalnum() else "-" for character in sprint).strip("-")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return f"user-stories-context-{cleaned}" if cleaned else "user-stories-context"


def _assignees(
    client,
    project_name: str,
    team_name: str,
    team_id: str,
    iteration_id: str,
) -> tuple[list[IdentityOption], IdentityOption | None]:
    cache_key = f"{client.base_url}|{project_name}|{team_id}|{iteration_id}"
    if st.session_state.get("add_assignees_for") != cache_key:
        try:
            people, current = load_assignees(
                client,
                project_name,
                team_id,
                team_name=team_name,
                iteration_id=iteration_id,
            )
        except AzureDevOpsError as exc:
            st.warning(str(exc))
            people, current = [], None
        st.session_state["add_assignees"] = people
        st.session_state["add_current_user"] = current
        st.session_state["add_assignees_for"] = cache_key
    return st.session_state.get("add_assignees") or [], st.session_state.get("add_current_user")


_DEFAULT_QUICK_TITLES = (
    "[QC] Writing Test Cases",
    "[QC] Execute Test Cases",
    "[QC] Verify Resolved Bugs",
)
_DEFAULT_QUICK_ASSIGNEES = ("Moamen Ali", "Sherif Tawfik")
_MODE_OPTIONS = (
    "Create each selected title for every selected User Story",
    "Create one shared work item for each selected title",
)


def _configuration(client, project_name: str, base_url: str, selected: list[StoryRow], assignees, current) -> None:
    work_item_type = st.selectbox("Work item type", ["Task", "Bug"], key="add_type")
    titles = _quick_titles()
    chosen = _assignee_picker(assignees, current)
    estimate = None
    severity = None
    priority = None
    activity = None
    severity_meta = FieldChoices(SEVERITY_FIELD, (), None, False)
    priority_meta = FieldChoices(PRIORITY_FIELD, (), None, False)
    activity_meta = FieldChoices(ACTIVITY_FIELD, (), None, False)
    estimate_available = True
    if work_item_type == "Task":
        estimate_meta = _cached_field(client, project_name, "Task", ESTIMATE_FIELD)
        activity_meta = _cached_field(client, project_name, "Task", ACTIVITY_FIELD)
        estimate_available = estimate_meta.present
        activity_meta = _task_activity_choices(activity_meta)
        activity = _activity_dropdown(activity_meta)
        if estimate_available:
            estimate = int(st.selectbox("Original Estimate (hours)", list(range(1, 11)), key="add_estimate"))
            st.caption("Remaining Work is set to the same number of hours. Completed Work is 0. This process rejects a task that has an estimate and no remaining work.")
        else:
            st.warning("This process does not include Original Estimate on Task.")
    else:
        severity_meta = _cached_field(client, project_name, "Bug", SEVERITY_FIELD)
        priority_meta = _cached_field(client, project_name, "Bug", PRIORITY_FIELD)
        severity = _choice_input("Severity", severity_meta, "add_severity")
        priority = _choice_input("Priority", priority_meta, "add_priority")
    link_type_label = st.selectbox("Link type", ["Child", "Related"], key="add_link_type")
    if st.session_state.get("add_mode") not in _MODE_OPTIONS:
        st.session_state["add_mode"] = _MODE_OPTIONS[0]
    mode_label = st.radio("Creation mode", list(_MODE_OPTIONS), key="add_mode")
    per_story = mode_label.startswith("Create each selected title")
    primary_id = selected[0].id
    if not per_story:
        parent_labels = [f"{story.id} · {story.title}" for story in selected]
        if st.session_state.get("add_primary") not in parent_labels:
            st.session_state["add_primary"] = parent_labels[0]
        st.selectbox("Primary parent User Story", parent_labels, key="add_primary")
        primary_id = int(str(st.session_state["add_primary"]).split(" · ", 1)[0])
        st.caption(
            "A work item can have only one parent. The primary story receives the Child link when that "
            "relationship is selected. Every other selected story is linked as Related, not as another parent."
        )
    else:
        story_count = len(selected)
        title_count = len(titles)
        st.caption(
            f"{title_count} selected title(s) create {title_count} separate work item(s) on each selected user story "
            f"({title_count * story_count} in total)."
        )
    st.info(DUPLICATE_POLICY)
    spec = NewWorkItemSpec(
        work_item_type=work_item_type,
        title=titles[0] if titles else "",
        assignee_unique_name=None if chosen is None else chosen.unique_name or None,
        assignee_display_name=None if chosen is None else chosen.display_name,
        original_estimate=estimate,
        severity=severity,
        priority=priority,
        link_type="child" if link_type_label == "Child" else "related",
        mode="per_story" if per_story else "shared",
        primary_story_id=None if per_story else primary_id,
        severity_choices=severity_meta,
        priority_choices=priority_meta,
        estimate_available=estimate_available,
        activity=activity,
        activity_choices=activity_meta,
    )
    signature = _signature(spec, selected, titles)
    if st.session_state.get("add_plan_signature") != signature:
        st.session_state["add_plan"] = None
        st.session_state["add_plan_signature"] = None
        st.session_state["add_confirm"] = False
    if st.session_state.pop("add_create_requested", False):
        queued = st.session_state.get("add_plan")
        if isinstance(queued, CreationPlan) and st.session_state.get("add_plan_signature") == signature:
            try:
                st.session_state["add_report"] = execute_plan(client, queued, project_name, base_url, confirmed=True)
            except (AzureDevOpsError, ValueError) as exc:
                st.error(str(exc))
            st.session_state["add_plan"] = None
            st.session_state["add_plan_signature"] = None
    if st.button("Preview"):
        try:
            plan = build_plan_for_titles(client, spec, titles, selected, project_name)
        except (ValueError, AzureDevOpsError) as exc:
            st.error(str(exc))
        else:
            st.session_state["add_plan"] = plan
            st.session_state["add_plan_signature"] = signature
    plan = st.session_state.get("add_plan")
    if isinstance(plan, CreationPlan) and st.session_state.get("add_plan_signature") == signature:
        _preview(plan)
        st.checkbox("I confirm these new work items should be created", key="add_confirm")
        st.button(
            "Create work items",
            disabled=not st.session_state.get("add_confirm"),
            on_click=_queue_create,
        )
    report = st.session_state.get("add_report")
    if report is not None:
        _results(report)


def _queue_create() -> None:
    """Runs before widgets are created, so the confirmation checkbox can be cleared."""
    st.session_state["add_create_requested"] = True
    st.session_state["add_confirm"] = False


def _quick_titles() -> list[str]:
    custom = [title for title in _string_list("add_custom_titles") if title not in _DEFAULT_QUICK_TITLES]
    options = [*_DEFAULT_QUICK_TITLES, *custom]
    selected = [title for title in _string_list("add_selected_titles") if title in options]
    if st.session_state.get("add_selected_titles") != selected:
        st.session_state["add_selected_titles"] = selected
    chosen = st.multiselect(
        "Quick titles",
        options,
        key="add_selected_titles",
        placeholder="Select one or more titles",
    )
    st.caption("Each selected title is created as its own work item.")
    st.text_input(
        "Add a new quick action",
        key="add_new_quick_title",
        placeholder="Type a title, then add it",
    )
    st.button("Add quick action", on_click=_add_quick_title)
    if custom:
        st.caption("Custom quick actions. Remove drops that title from the list.")
        for title in custom:
            label, action = st.columns([5, 1])
            label.write(title)
            action.button("Remove", key=f"remove_title_{title}", on_click=_remove_quick_title, args=(title,))
    return [str(title) for title in chosen]


def _assignee_picker(assignees: list[IdentityOption], current: IdentityOption | None) -> IdentityOption | None:
    del current
    custom = [name for name in _string_list("add_custom_assignees") if name not in _DEFAULT_QUICK_ASSIGNEES]
    options = ["Unassigned", *_DEFAULT_QUICK_ASSIGNEES, *custom]
    if st.session_state.get("add_quick_assignee") not in options:
        st.session_state["add_quick_assignee"] = "Unassigned"
    selected_name = str(st.selectbox("Assign To", options, key="add_quick_assignee"))
    if custom:
        st.caption("People added to the quick assigning list. Remove drops that person from the list.")
        for name in custom:
            label, action = st.columns([5, 1])
            label.write(name)
            action.button("Remove", key=f"remove_assignee_{name}", on_click=_remove_quick_assignee, args=(name,))
    st.caption("Find a team member and add that person to the quick assigning list.")
    labels = [_assignee_label(person, assignees) for person in assignees]
    query = st.text_input(
        "Filter team members",
        key="add_assignee_filter",
        placeholder="Type a name to narrow the list",
    )
    shown = matching_labels(labels, query)
    picked: IdentityOption | None = None
    if not assignees:
        st.caption("No team members were returned for the selected team.")
    elif not shown:
        st.caption("No team member matches that text.")
    else:
        if st.session_state.get("add_assignee_label") not in shown:
            st.session_state["add_assignee_label"] = shown[0]
        st.selectbox("Team member", shown, key="add_assignee_label")
        picked = next(
            (person for person in assignees if _assignee_label(person, assignees) == st.session_state["add_assignee_label"]),
            None,
        )
    st.button(
        "Add to quick assigning list",
        on_click=_add_quick_assignee,
        args=(None if picked is None else picked.display_name,),
        disabled=picked is None,
    )
    person = _resolve_quick_assignee(selected_name, assignees)
    if person is not None and not person.unique_name:
        st.caption(f"{person.display_name} is not on the loaded team list. Azure DevOps will receive that display name.")
    return person


def _resolve_quick_assignee(name: str, assignees: list[IdentityOption]) -> IdentityOption | None:
    if not name or name == "Unassigned":
        return None
    matches = [person for person in assignees if person.display_name.casefold() == name.casefold()]
    if len(matches) == 1:
        return matches[0]
    return IdentityOption(name, "", "")


def _string_list(key: str) -> list[str]:
    value = st.session_state.get(key)
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _add_quick_title() -> None:
    raw = str(st.session_state.get("add_new_quick_title") or "").strip()
    if not raw:
        return
    custom = [title for title in _string_list("add_custom_titles") if title not in _DEFAULT_QUICK_TITLES]
    if raw not in _DEFAULT_QUICK_TITLES and raw not in custom:
        custom.append(raw)
        st.session_state["add_custom_titles"] = custom
    selected = _string_list("add_selected_titles")
    if raw not in selected:
        selected.append(raw)
    st.session_state["add_selected_titles"] = selected
    st.session_state["add_new_quick_title"] = ""


def _remove_quick_title(title: str) -> None:
    st.session_state["add_custom_titles"] = [item for item in _string_list("add_custom_titles") if item != title]
    st.session_state["add_selected_titles"] = [item for item in _string_list("add_selected_titles") if item != title]


def _add_quick_assignee(name: str | None) -> None:
    if not name:
        return
    custom = [item for item in _string_list("add_custom_assignees") if item not in _DEFAULT_QUICK_ASSIGNEES]
    if name not in _DEFAULT_QUICK_ASSIGNEES and name not in custom:
        custom.append(name)
        st.session_state["add_custom_assignees"] = custom
    st.session_state["add_quick_assignee"] = name


def _remove_quick_assignee(name: str) -> None:
    st.session_state["add_custom_assignees"] = [item for item in _string_list("add_custom_assignees") if item != name]
    if st.session_state.get("add_quick_assignee") == name:
        st.session_state["add_quick_assignee"] = "Unassigned"


def _assignee_label(person: IdentityOption, people: list[IdentityOption]) -> str:
    duplicates = sum(1 for other in people if other.display_name == person.display_name)
    if duplicates > 1 and person.unique_name:
        return f"{person.display_name} ({person.unique_name})"
    return person.display_name


def _cached_field(client, project_name: str, work_item_type: str, reference_name: str) -> FieldChoices:
    cache_key = f"{client.base_url}|{project_name}|{work_item_type}|{reference_name}"
    store = st.session_state.setdefault("add_fields", {})
    if cache_key not in store:
        try:
            store[cache_key] = field_choices(client, project_name, work_item_type, reference_name)
        except AzureDevOpsError as exc:
            st.warning(str(exc))
            store[cache_key] = FieldChoices(reference_name, (), None, False)
    return store[cache_key]


_ACTIVITY_OPTIONS = (
    "Deployment",
    "Design",
    "Development",
    "Documentation",
    "Requirements",
    "Review",
    "Testing",
    "Implementation",
)


def _task_activity_choices(remote: FieldChoices) -> FieldChoices:
    options = list(_ACTIVITY_OPTIONS)
    for value in remote.allowed_values:
        if value not in options:
            options.append(value)
    return FieldChoices(ACTIVITY_FIELD, tuple(options), "Testing", True)


def _activity_dropdown(choices: FieldChoices) -> str:
    options = list(choices.allowed_values)
    if st.session_state.get("add_activity_choice") not in options:
        st.session_state["add_activity_choice"] = "Testing" if "Testing" in options else options[0]
    return str(st.selectbox("Activity", options, key="add_activity_choice"))


def _choice_input(label: str, choices: FieldChoices, key: str) -> str | None:
    if not choices.present:
        st.caption(f"This process has no {label} field. It will not be sent.")
        return None
    if choices.allowed_values:
        options = list(choices.allowed_values)
        if st.session_state.get(key) not in options:
            default = choices.default_value if choices.default_value in options else options[0]
            st.session_state[key] = default
        return str(st.selectbox(label, options, key=key))
    return st.text_input(label, key=key, placeholder=choices.default_value or "").strip() or None


def _signature(spec: NewWorkItemSpec, selected: list[StoryRow], titles: list[str]) -> tuple:
    return (
        spec.work_item_type,
        tuple(title.strip() for title in titles),
        spec.assignee_unique_name,
        spec.original_estimate,
        spec.activity,
        spec.severity,
        spec.priority,
        spec.link_type,
        spec.mode,
        spec.primary_story_id,
        tuple(sorted(story.id for story in selected)),
    )


def _preview(plan: CreationPlan) -> None:
    st.subheader("Preview")
    st.write(
        f"Mode: {'each selected title on every story' if plan.mode == 'per_story' else 'one shared work item per selected title'}. "
        f"Type: {plan.work_item_type}. Titles: {plan.title}. "
        f"Relationship: {plan.link_type}. "
        f"New work items: {plan.expected_creates}. Duplicates to skip: {plan.expected_skips}."
    )
    rows = [_preview_row(item) for item in plan.items]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def _preview_row(item: PlannedItem) -> dict[str, object]:
    parents = [str(link.story_id) for link in item.links if link.relationship == "child"]
    related = [str(link.story_id) for link in item.links if link.relationship == "related"]
    return {
        "Action": "Skip duplicate" if item.duplicate_of else "Create",
        "Type": item.work_item_type,
        "Title": item.title,
        "Parent stories": ", ".join(parents) or "—",
        "Related stories": ", ".join(related) or "—",
        "Assignee": item.assignee_display_name or "Unassigned",
        "Activity": item.activity or "—",
        "Original Estimate": item.original_estimate if item.original_estimate is not None else "—",
        "Remaining Work": item.original_estimate if item.original_estimate is not None else "—",
        "Completed Work": 0 if item.original_estimate is not None else "—",
        "Severity": item.severity or "—",
        "Priority": item.priority or "—",
        "Existing child": item.duplicate_of or "—",
    }


def _results(report) -> None:
    st.subheader("Results")
    columns = st.columns(3)
    columns[0].metric("Created", report.created)
    columns[1].metric("Skipped as duplicates", report.skipped)
    columns[2].metric("Failed", report.failed)
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Parent story": result.parent_id,
                    "Created work item": result.created_id or "—",
                    "Status": result.status,
                    "Link": result.created_url or "—",
                    "Detail": result.message,
                }
                for result in report.results
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )
