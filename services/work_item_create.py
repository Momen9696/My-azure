"""Create Tasks or Bugs linked to sprint user stories.

Existing work items are never updated. A new item can have at most one parent
relation (System.LinkTypes.Hierarchy-Reverse). Extra stories are Related.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from services.azure_devops_client import AzureDevOpsError
from services.parsing import parse_identity, values_from
from services.wiql import build_iteration_wiql
from services.work_item_service import query_work_item_ids, work_item_web_url

STORY_TYPES = ("User Story", "Product Backlog Item", "Requirement")
PARENT_LINK = "System.LinkTypes.Hierarchy-Reverse"
CHILD_LINK = "System.LinkTypes.Hierarchy-Forward"
RELATED_LINK = "System.LinkTypes.Related"
SEVERITY_FIELD = "Microsoft.VSTS.Common.Severity"
PRIORITY_FIELD = "Microsoft.VSTS.Common.Priority"
ESTIMATE_FIELD = "Microsoft.VSTS.Scheduling.OriginalEstimate"
ACTIVITY_FIELD = "Microsoft.VSTS.Common.Activity"
REMAINING_FIELD = "Microsoft.VSTS.Scheduling.RemainingWork"
COMPLETED_FIELD = "Microsoft.VSTS.Scheduling.CompletedWork"
TITLE_FIELD = "System.Title"
ASSIGNED_FIELD = "System.AssignedTo"
TYPE_FIELD = "System.WorkItemType"
ITERATION_FIELD = "System.IterationPath"
AREA_FIELD = "System.AreaPath"

DUPLICATE_POLICY = (
    "If the parent story already has a child with this work item type and title, "
    "that create is skipped. Existing stories and work items are not changed. "
    "Running the same operation again does not create a second copy."
)

_STORY_FIELDS = [
    "System.Id",
    "System.Title",
    "System.State",
    "System.AssignedTo",
    "System.WorkItemType",
    "System.IterationPath",
    "System.AreaPath",
]
_CHILD_FIELDS = ["System.Id", "System.Title", "System.WorkItemType"]
_ID_IN_URL = re.compile(r"/workitems/(\d+)", re.IGNORECASE)


class CreationNotConfirmed(RuntimeError):
    """Raised when creation is called before the user confirms the preview."""


class MultipleParentsError(ValueError):
    """A single work item was given more than one parent relation."""


@dataclass(frozen=True)
class StoryRow:
    id: int
    title: str
    state: str
    assignee: str
    iteration_path: str
    area_path: str
    url: str
    api_url: str = ""
    work_item_type: str = ""


@dataclass(frozen=True)
class IdentityOption:
    display_name: str
    unique_name: str
    identifier: str


@dataclass(frozen=True)
class FieldChoices:
    reference_name: str
    allowed_values: tuple[str, ...]
    default_value: str | None
    present: bool


@dataclass(frozen=True)
class NewWorkItemSpec:
    work_item_type: str
    title: str
    assignee_unique_name: str | None
    assignee_display_name: str | None
    original_estimate: int | None
    severity: str | None
    priority: str | None
    link_type: str
    mode: str
    primary_story_id: int | None
    severity_choices: FieldChoices
    priority_choices: FieldChoices
    estimate_available: bool
    activity: str | None = None
    activity_choices: FieldChoices = FieldChoices(ACTIVITY_FIELD, (), None, False)


@dataclass(frozen=True)
class PlannedLink:
    story_id: int
    relationship: str
    url: str = ""


@dataclass(frozen=True)
class PlannedItem:
    anchor_story_id: int
    anchor_title: str
    title: str
    work_item_type: str
    assignee_display_name: str | None
    assignee_unique_name: str | None
    original_estimate: int | None
    severity: str | None
    priority: str | None
    iteration_path: str
    area_path: str
    links: tuple[PlannedLink, ...]
    duplicate_of: int | None = None
    activity: str | None = None

    @property
    def will_create(self) -> bool:
        return self.duplicate_of is None


@dataclass
class CreationPlan:
    mode: str
    work_item_type: str
    title: str
    link_type: str
    items: list[PlannedItem] = field(default_factory=list)

    @property
    def expected_creates(self) -> int:
        return sum(1 for item in self.items if item.will_create)

    @property
    def expected_skips(self) -> int:
        return sum(1 for item in self.items if not item.will_create)


@dataclass(frozen=True)
class ItemResult:
    parent_id: int
    created_id: int | None
    created_url: str | None
    status: str
    message: str


@dataclass
class CreationReport:
    created: int
    skipped: int
    failed: int
    results: list[ItemResult]


def filter_stories(stories: list[StoryRow], search: str) -> list[StoryRow]:
    query = search.strip().casefold()
    if not query:
        return list(stories)
    matched: list[StoryRow] = []
    for story in stories:
        haystack = " ".join([str(story.id), story.title, story.state, story.assignee]).casefold()
        if query in haystack:
            matched.append(story)
    return matched


def merge_selection(previous: set[int], visible: set[int], checked: set[int]) -> set[int]:
    """Keep selections hidden by search, and apply checks only to visible rows."""
    return (set(previous) - set(visible)) | (set(checked) & set(visible))


def list_sprint_stories(client, project: str, team: str, iteration_path: str, base_url: str) -> list[StoryRow]:
    wiql = build_iteration_wiql(
        project=project,
        iteration_path=iteration_path,
        scope="exact",
        work_item_types=list(STORY_TYPES),
    )
    identifiers, _warning = query_work_item_ids(client, project, team, wiql)
    stories: list[StoryRow] = []
    for start in range(0, len(identifiers), 200):
        chunk = identifiers[start : start + 200]
        result = client.post_json(
            project,
            "_apis",
            "wit",
            "workitemsbatch",
            body={"ids": chunk, "fields": _STORY_FIELDS, "errorPolicy": "omit"},
        )
        for payload in values_from(result.body):
            story = _parse_story(payload, project, base_url)
            if story is not None:
                stories.append(story)
    stories.sort(key=lambda item: item.id)
    return stories


def load_assignees(
    client,
    project: str,
    team_id: str,
    *,
    team_name: str | None = None,
    iteration_id: str | None = None,
) -> tuple[list[IdentityOption], IdentityOption | None]:
    members = _merge_identities(
        _team_members(client, project, team_id),
        _capacity_members(client, project, team_name or team_id, iteration_id),
    )
    current = _current_identity(client)
    if current is None:
        return members, None
    for member in members:
        same_id = current.identifier and member.identifier.casefold() == current.identifier.casefold()
        same_account = current.unique_name and member.unique_name.casefold() == current.unique_name.casefold()
        if same_id or same_account:
            return members, member
    return _merge_identities([current], members), current


def matching_labels(labels: list[str], query: str) -> list[str]:
    """Keep labels whose display text contains the typed filter."""
    needle = query.strip().casefold()
    if not needle:
        return list(labels)
    return [label for label in labels if needle in label.casefold()]


def field_choices(client, project: str, work_item_type: str, reference_name: str) -> FieldChoices:
    result = client.get(project, "_apis", "wit", "workitemtypes", work_item_type)
    body = result.body if isinstance(result.body, dict) else {}
    for entry in body.get("fields") or []:
        if not isinstance(entry, dict) or entry.get("referenceName") != reference_name:
            continue
        allowed = _allowed_values(entry.get("allowedValues"))
        default = entry.get("defaultValue")
        if not allowed:
            definition = client.get(project, "_apis", "wit", "fields", reference_name)
            defined = definition.body if isinstance(definition.body, dict) else {}
            allowed = _allowed_values(defined.get("allowedValues"))
            if default is None:
                default = defined.get("defaultValue")
        return FieldChoices(reference_name, allowed, None if default is None else str(default), True)
    return FieldChoices(reference_name, (), None, False)


def _allowed_values(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(value) for value in raw if value is not None and str(value) != "")


def validate_spec(spec: NewWorkItemSpec, selected: list[StoryRow]) -> None:
    if spec.work_item_type not in {"Task", "Bug"}:
        raise ValueError("Choose Task or Bug.")
    if not spec.title.strip():
        raise ValueError("Enter a title.")
    if spec.link_type not in {"child", "related"}:
        raise ValueError("Choose a Child or Related link.")
    if spec.mode not in {"per_story", "shared"}:
        raise ValueError("Choose a creation mode.")
    if not selected:
        raise ValueError("Select at least one user story.")
    if spec.work_item_type == "Task":
        if not spec.estimate_available:
            raise ValueError("This process has no Original Estimate field on Task, so a Task cannot be created with an estimate.")
        if spec.original_estimate is None or not 1 <= spec.original_estimate <= 10:
            raise ValueError("Original Estimate must be a whole number from 1 to 10.")
        _require_choice("Activity", spec.activity, spec.activity_choices)
        if spec.severity or spec.priority:
            raise ValueError("Severity and Priority apply to Bugs, not Tasks.")
    if spec.work_item_type == "Bug":
        if spec.original_estimate is not None:
            raise ValueError("Original Estimate applies to Tasks, not Bugs.")
        _require_choice("Severity", spec.severity, spec.severity_choices)
        _require_choice("Priority", spec.priority, spec.priority_choices)
    selected_ids = {story.id for story in selected}
    if spec.mode == "shared":
        if spec.primary_story_id not in selected_ids:
            raise ValueError("Choose one selected user story as the primary parent.")


def build_plan_for_titles(
    client,
    spec: NewWorkItemSpec,
    titles: list[str],
    selected: list[StoryRow],
    project: str,
) -> CreationPlan:
    """One separate work item for each title. Per-story mode repeats that set on every story."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for title in titles:
        text = title.strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
    if not cleaned:
        raise ValueError("Select at least one quick title. Each selected title is a separate work item.")
    items: list[PlannedItem] = []
    for title in cleaned:
        plan = build_plan(client, replace(spec, title=title), selected, project)
        items.extend(plan.items)
    summary = cleaned[0] if len(cleaned) == 1 else ", ".join(cleaned)
    return CreationPlan(spec.mode, spec.work_item_type, summary, spec.link_type, items)


def build_plan(client, spec: NewWorkItemSpec, selected: list[StoryRow], project: str) -> CreationPlan:
    validate_spec(spec, selected)
    ordered = sorted(selected, key=lambda story: story.id)
    if spec.mode == "shared":
        primary = next(story for story in ordered if story.id == spec.primary_story_id)
        others = [story for story in ordered if story.id != primary.id]
        duplicate = _matching_child_id(client, project, primary.id, spec.work_item_type, spec.title)
        item = _planned_item(spec, primary, others, duplicate)
        return CreationPlan(spec.mode, spec.work_item_type, spec.title.strip(), spec.link_type, [item])
    items = [
        _planned_item(spec, story, [], _matching_child_id(client, project, story.id, spec.work_item_type, spec.title))
        for story in ordered
    ]
    return CreationPlan(spec.mode, spec.work_item_type, spec.title.strip(), spec.link_type, items)


def execute_plan(client, plan: CreationPlan, project: str, base_url: str, *, confirmed: bool) -> CreationReport:
    if not confirmed:
        raise CreationNotConfirmed("Work items are not created until the preview is confirmed.")
    results: list[ItemResult] = []
    for item in plan.items:
        if not item.will_create:
            results.append(
                ItemResult(
                    item.anchor_story_id,
                    None,
                    None,
                    "skipped",
                    f"Skipped. Story {item.anchor_story_id} already has child {item.duplicate_of} with this title and type.",
                )
            )
            continue
        operations = build_operations(item, base_url)
        try:
            created = client.create_work_item(project, item.work_item_type, operations)
            created_id = int(created.body["id"])
            created_url = work_item_web_url(base_url, project, created_id)
            results.append(
                ItemResult(
                    item.anchor_story_id,
                    created_id,
                    created_url,
                    "created",
                    f"Created {item.work_item_type} {created_id} for story {item.anchor_story_id}.",
                )
            )
        except (AzureDevOpsError, KeyError, TypeError, ValueError) as exc:
            results.append(ItemResult(item.anchor_story_id, None, None, "failed", _failure_message(exc)))
    return CreationReport(
        created=sum(1 for result in results if result.status == "created"),
        skipped=sum(1 for result in results if result.status == "skipped"),
        failed=sum(1 for result in results if result.status == "failed"),
        results=results,
    )


def build_operations(item: PlannedItem, base_url: str) -> list[dict]:
    operations: list[dict] = [_patch("add", f"/fields/{TITLE_FIELD}", item.title)]
    assigned = item.assignee_unique_name or item.assignee_display_name
    if assigned:
        operations.append(_patch("add", f"/fields/{ASSIGNED_FIELD}", assigned))
    if item.iteration_path:
        operations.append(_patch("add", f"/fields/{ITERATION_FIELD}", item.iteration_path))
    if item.area_path:
        operations.append(_patch("add", f"/fields/{AREA_FIELD}", item.area_path))
    if item.activity:
        operations.append(_patch("add", f"/fields/{ACTIVITY_FIELD}", item.activity))
    if item.original_estimate is not None:
        operations.append(_patch("add", f"/fields/{ESTIMATE_FIELD}", item.original_estimate))
        # This process requires Remaining Work when Original Estimate is set,
        # and Original Estimate must equal Completed Work plus Remaining Work.
        operations.append(_patch("add", f"/fields/{REMAINING_FIELD}", item.original_estimate))
        operations.append(_patch("add", f"/fields/{COMPLETED_FIELD}", 0))
    if item.severity:
        operations.append(_patch("add", f"/fields/{SEVERITY_FIELD}", item.severity))
    if item.priority:
        operations.append(_patch("add", f"/fields/{PRIORITY_FIELD}", _priority_value(item.priority)))
    parent_links = 0
    for link in item.links:
        rel = PARENT_LINK if link.relationship == "child" else RELATED_LINK
        if rel == PARENT_LINK:
            parent_links += 1
        target = link.url or _api_work_item_url(base_url, link.story_id)
        link_name = "Parent" if rel == PARENT_LINK else "Related"
        operations.append(
            _patch(
                "add",
                "/relations/-",
                {"rel": rel, "url": target, "attributes": {"name": link_name}},
            )
        )
    if parent_links > 1:
        raise MultipleParentsError("A work item cannot have more than one parent.")
    return operations


def _patch(op: str, path: str, value: object) -> dict:
    # Azure DevOps deserializes the documented patch shape. Omitting "from"
    # makes some collections return HTTP 500 with the message "Internal Server Error".
    return {"op": op, "path": path, "from": None, "value": value}


def _planned_item(spec: NewWorkItemSpec, anchor: StoryRow, others: list[StoryRow], duplicate: int | None) -> PlannedItem:
    links: list[PlannedLink] = [PlannedLink(anchor.id, spec.link_type, anchor.api_url)]
    if spec.mode == "shared":
        links.extend(PlannedLink(story.id, "related", story.api_url) for story in others)
    parent_count = sum(1 for link in links if link.relationship == "child")
    if parent_count > 1:
        raise MultipleParentsError("A work item cannot have more than one parent.")
    return PlannedItem(
        anchor_story_id=anchor.id,
        anchor_title=anchor.title,
        title=spec.title.strip(),
        work_item_type=spec.work_item_type,
        assignee_display_name=spec.assignee_display_name,
        assignee_unique_name=spec.assignee_unique_name,
        original_estimate=spec.original_estimate if spec.work_item_type == "Task" else None,
        severity=spec.severity if spec.work_item_type == "Bug" else None,
        priority=spec.priority if spec.work_item_type == "Bug" else None,
        activity=spec.activity if spec.work_item_type == "Task" else None,
        iteration_path=anchor.iteration_path,
        area_path=anchor.area_path,
        links=tuple(links),
        duplicate_of=duplicate,
    )


def _require_choice(label: str, value: str | None, choices: FieldChoices) -> None:
    if not choices.present:
        if value:
            raise ValueError(f"This process has no {label} field, so it cannot be set.")
        return
    if not value:
        raise ValueError(f"Choose a {label} value published by this project.")
    if choices.allowed_values and value not in choices.allowed_values:
        raise ValueError(f"{label} '{value}' is not one of the values configured for this project.")


def _matching_child_id(client, project: str, story_id: int, work_item_type: str, title: str) -> int | None:
    result = client.get(project, "_apis", "wit", "workitems", str(story_id), params={"$expand": "relations"})
    body = result.body if isinstance(result.body, dict) else {}
    child_ids: list[int] = []
    for relation in body.get("relations") or []:
        if not isinstance(relation, dict) or relation.get("rel") != CHILD_LINK:
            continue
        identifier = _id_from_url(str(relation.get("url") or ""))
        if identifier is not None:
            child_ids.append(identifier)
    if not child_ids:
        return None
    batch = client.post_json(
        project,
        "_apis",
        "wit",
        "workitemsbatch",
        body={"ids": child_ids, "fields": _CHILD_FIELDS, "errorPolicy": "omit"},
    )
    target_title = title.strip()
    for payload in values_from(batch.body):
        fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
        item_type = str(fields.get(TYPE_FIELD) or "")
        item_title = str(fields.get(TITLE_FIELD) or "")
        if item_type.casefold() == work_item_type.casefold() and item_title == target_title:
            return int(payload["id"])
    return None


def _team_members(client, project: str, team_id: str) -> list[IdentityOption]:
    try:
        result = client.get(
            "_apis",
            "projects",
            project,
            "teams",
            team_id,
            "members",
            params={"$top": 1000},
        )
    except AzureDevOpsError:
        return []
    people: list[IdentityOption] = []
    for entry in values_from(result.body):
        identity = entry.get("identity") if isinstance(entry.get("identity"), dict) else entry
        option = _identity_from_payload(identity if isinstance(identity, dict) else {})
        if option is not None:
            people.append(option)
    return people


def _capacity_members(client, project: str, team: str, iteration_id: str | None) -> list[IdentityOption]:
    if not iteration_id:
        return []
    try:
        result = client.get(
            project,
            team,
            "_apis",
            "work",
            "teamsettings",
            "iterations",
            iteration_id,
            "capacities",
        )
    except AzureDevOpsError:
        return []
    body = result.body if isinstance(result.body, dict) else {}
    people: list[IdentityOption] = []
    for entry in body.get("teamMembers") or []:
        if not isinstance(entry, dict):
            continue
        identity = entry.get("teamMember") if isinstance(entry.get("teamMember"), dict) else entry
        option = _identity_from_payload(identity)
        if option is not None:
            people.append(option)
    return people


def _merge_identities(*groups: list[IdentityOption]) -> list[IdentityOption]:
    merged: list[IdentityOption] = []
    seen: set[str] = set()
    for group in groups:
        for person in group:
            key = (person.unique_name or person.identifier or person.display_name).casefold()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(person)
    merged.sort(key=lambda person: person.display_name.casefold())
    return merged


def _current_identity(client) -> IdentityOption | None:
    result = client.get("_apis", "connectionData")
    body = result.body if isinstance(result.body, dict) else {}
    user = body.get("authenticatedUser")
    if not isinstance(user, dict):
        return None
    return _identity_from_payload(user)


def _identity_from_payload(payload: dict) -> IdentityOption | None:
    properties = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
    account = properties.get("Account") if isinstance(properties.get("Account"), dict) else {}
    unique = account.get("$value") or payload.get("uniqueName")
    display = payload.get("providerDisplayName") or payload.get("displayName") or unique
    identifier = payload.get("id") or payload.get("descriptor") or ""
    if not display and not unique:
        return None
    return IdentityOption(str(display), str(unique or ""), str(identifier or ""))


def _parse_story(payload: dict, project: str, base_url: str) -> StoryRow | None:
    fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
    item_type = str(fields.get(TYPE_FIELD) or "")
    if item_type.casefold() not in {name.casefold() for name in STORY_TYPES}:
        return None
    item_id = payload.get("id")
    if not isinstance(item_id, int):
        return None
    display, _unique = parse_identity(fields.get(ASSIGNED_FIELD))
    api_url = payload.get("url") if isinstance(payload.get("url"), str) else ""
    return StoryRow(
        id=item_id,
        title=str(fields.get(TITLE_FIELD) or ""),
        state=str(fields.get("System.State") or ""),
        assignee=display or "Unassigned",
        iteration_path=str(fields.get(ITERATION_FIELD) or ""),
        area_path=str(fields.get(AREA_FIELD) or ""),
        url=work_item_web_url(base_url, project, item_id),
        api_url=api_url,
        work_item_type=item_type,
    )


def _priority_value(priority: str) -> int | str:
    return int(priority) if priority.isdigit() else priority


def _api_work_item_url(base_url: str, item_id: int) -> str:
    return f"{base_url.rstrip('/')}/_apis/wit/workItems/{item_id}"


def _id_from_url(url: str) -> int | None:
    match = _ID_IN_URL.search(url)
    if match is None:
        return None
    return int(match.group(1))


def _failure_message(exc: Exception) -> str:
    if isinstance(exc, AzureDevOpsError):
        if exc.status_code == 403:
            return (
                "Azure DevOps refused to create the work item (HTTP 403). "
                "The token needs Work Items (Read & Write) for this section."
            )
        return str(exc)
    return "The work item could not be created."
