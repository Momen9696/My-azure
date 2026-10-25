from dataclasses import replace

import pytest

from services.azure_devops_client import ApiResult, AzureDevOpsError
from services.work_item_create import (
    ACTIVITY_FIELD,
    CHILD_LINK,
    COMPLETED_FIELD,
    ESTIMATE_FIELD,
    PARENT_LINK,
    REMAINING_FIELD,
    PRIORITY_FIELD,
    RELATED_LINK,
    SEVERITY_FIELD,
    CreationNotConfirmed,
    FieldChoices,
    MultipleParentsError,
    NewWorkItemSpec,
    PlannedItem,
    PlannedLink,
    StoryRow,
    build_operations,
    build_plan,
    build_plan_for_titles,
    execute_plan,
    field_choices,
    filter_stories,
    list_sprint_stories,
    load_assignees,
    matching_labels,
    merge_selection,
    validate_spec,
)

BASE = "https://dev.azure.com/fabrikam"


class FakeClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.fail_ids: set[int] = set()
        self.children: dict[int, list[dict]] = {}
        self.story_payloads: list[dict] = []
        self.wiql_ids: list[int] = []
        self.members: list[dict] = []
        self.capacity_members: list[dict] = []
        self.user: dict = {}
        self.fields: dict[str, list[dict]] = {}
        self.field_definitions: dict[str, dict] = {}
        self.next_id = 500

    def get(self, *segments, params=None):
        self.calls.append(("GET", segments))
        if segments[-1] == "connectionData":
            return ApiResult({"authenticatedUser": self.user})
        if segments[-1] == "members":
            return ApiResult({"value": [{"identity": member} for member in self.members]})
        if segments[-1] == "capacities":
            return ApiResult({"teamMembers": [{"teamMember": member} for member in self.capacity_members]})
        if "workitemtypes" in segments:
            return ApiResult({"fields": self.fields.get(segments[-1], [])})
        if "fields" in segments:
            return ApiResult(self.field_definitions.get(segments[-1], {}))
        if "workitems" in segments:
            story_id = int(segments[-1])
            relations = [
                {"rel": CHILD_LINK, "url": f"{BASE}/_apis/wit/workItems/{child['id']}"}
                for child in self.children.get(story_id, [])
            ]
            return ApiResult({"id": story_id, "relations": relations})
        raise AssertionError(segments)

    def post_json(self, *segments, body, params=None):
        self.calls.append(("POST", segments[-1], body))
        if segments[-1] == "wiql":
            return ApiResult({"queryType": "flat", "workItems": [{"id": item_id} for item_id in self.wiql_ids]})
        if segments[-1] == "workitemsbatch":
            if "System.State" in body["fields"]:
                values = [item for item in self.story_payloads if item["id"] in body["ids"]]
            else:
                values = [
                    child
                    for children in self.children.values()
                    for child in children
                    if child["id"] in body["ids"]
                ]
            return ApiResult({"value": values})
        raise AssertionError(segments)

    def create_work_item(self, project, work_item_type, operations):
        self.calls.append(("CREATE", work_item_type, operations))
        parents = [op for op in operations if _relation(op) == PARENT_LINK]
        if len(parents) > 1:
            raise MultipleParentsError("too many parents")
        parent_id = int(parents[0]["value"]["url"].rstrip("/").split("/")[-1]) if parents else None
        if parent_id in self.fail_ids:
            raise AzureDevOpsError("Azure DevOps rejected the request (HTTP 400). The request was rejected.", status_code=400)
        self.next_id += 1
        return ApiResult({"id": self.next_id})


def _relation(operation: dict) -> str | None:
    if operation.get("path") != "/relations/-":
        return None
    return operation["value"]["rel"]


def _story(item_id: int, title: str = "Sign in", state: str = "Active", assignee: str = "Ada") -> StoryRow:
    return StoryRow(item_id, title, state, assignee, "Fabrikam\\Sprint 1", "Fabrikam\\Web", f"{BASE}/edit/{item_id}")


def _choices(values: tuple[str, ...] = (), present: bool = True, default: str | None = None) -> FieldChoices:
    return FieldChoices("field", values, default, present)


def _task_spec(**overrides) -> NewWorkItemSpec:
    values = dict(
        work_item_type="Task",
        title="Investigate",
        assignee_unique_name="ada@contoso.com",
        assignee_display_name="Ada",
        original_estimate=5,
        severity=None,
        priority=None,
        link_type="child",
        mode="per_story",
        primary_story_id=None,
        severity_choices=_choices(present=False),
        priority_choices=_choices(present=False),
        estimate_available=True,
    )
    values.update(overrides)
    return NewWorkItemSpec(**values)


def _bug_spec(**overrides) -> NewWorkItemSpec:
    spec = _task_spec(
        work_item_type="Bug",
        original_estimate=None,
        severity="2 - High",
        priority="1",
        severity_choices=_choices(("1 - Critical", "2 - High", "3 - Medium")),
        priority_choices=_choices(("1", "2", "3"), default="2"),
    )
    values = spec.__dict__ | overrides
    return NewWorkItemSpec(**values)


def _field(name: str, value):
    return next(op["value"] for op in value if op["path"] == f"/fields/{name}")


def test_story_search_selection_and_sprint_query():
    stories = [_story(1, "Sign in"), _story(2, "Search", state="New", assignee="Bea"), _story(3, "Sign out")]
    assert [story.id for story in filter_stories(stories, "sign")] == [1, 3]
    assert [story.id for story in filter_stories(stories, "2")] == [2]
    assert merge_selection({1, 2}, {2, 3}, {3}) == {1, 3}

    client = FakeClient()
    client.wiql_ids = [1, 9]
    client.story_payloads = [
        {"id": 1, "fields": {"System.WorkItemType": "User Story", "System.Title": "Sign in", "System.State": "Active", "System.AssignedTo": {"displayName": "Ada", "uniqueName": "ada@contoso.com"}, "System.IterationPath": "Fabrikam\\Sprint 1", "System.AreaPath": "Fabrikam\\Web"}},
        {"id": 9, "fields": {"System.WorkItemType": "Task", "System.Title": "Not a story", "System.State": "Active"}},
    ]
    found = list_sprint_stories(client, "Fabrikam", "Team", "Fabrikam\\Sprint 1", BASE)
    assert [story.id for story in found] == [1]
    assert found[0].assignee == "Ada"
    query = next(body["query"] for kind, name, body in client.calls if kind == "POST" and name == "wiql")
    assert "User Story" in query
    assert "[System.IterationPath] =" in query
    assert not any(call[0] == "CREATE" for call in client.calls)


def test_task_estimate_is_sent_and_out_of_range_is_rejected():
    client = FakeClient()
    plan = build_plan(client, _task_spec(original_estimate=5), [_story(10)], "Fabrikam")
    report = execute_plan(client, plan, "Fabrikam", BASE, confirmed=True)
    operations = next(call[2] for call in client.calls if call[0] == "CREATE")
    assert _field(ESTIMATE_FIELD, operations) == 5
    assert _field(REMAINING_FIELD, operations) == 5
    assert _field(COMPLETED_FIELD, operations) == 0
    assert all(SEVERITY_FIELD not in op["path"] for op in operations)
    assert report.created == 1
    with pytest.raises(ValueError):
        validate_spec(_task_spec(original_estimate=11), [_story(10)])


def test_task_activity_uses_only_process_values():
    choices = _choices(("Development", "Testing"), default="Development")
    with pytest.raises(ValueError):
        validate_spec(_task_spec(activity_choices=choices), [_story(10)])
    with pytest.raises(ValueError):
        validate_spec(_task_spec(activity="Coding", activity_choices=choices), [_story(10)])
    plan = build_plan(
        FakeClient(),
        _task_spec(activity="Development", activity_choices=choices),
        [_story(10)],
        "Fabrikam",
    )
    operations = build_operations(plan.items[0], BASE)
    assert _field(ACTIVITY_FIELD, operations) == "Development"

    client = FakeClient()
    client.fields["Task"] = [{"referenceName": ACTIVITY_FIELD, "allowedValues": []}]
    client.field_definitions[ACTIVITY_FIELD] = {"allowedValues": ["Development", "Testing"], "defaultValue": "Testing"}
    loaded = field_choices(client, "Fabrikam", "Task", ACTIVITY_FIELD)
    assert loaded.allowed_values == ("Development", "Testing")
    assert loaded.default_value == "Testing"


def test_bug_uses_process_severity_and_priority():
    client = FakeClient()
    plan = build_plan(client, _bug_spec(), [_story(10)], "Fabrikam")
    execute_plan(client, plan, "Fabrikam", BASE, confirmed=True)
    operations = next(call[2] for call in client.calls if call[0] == "CREATE")
    assert _field(SEVERITY_FIELD, operations) == "2 - High"
    assert _field(PRIORITY_FIELD, operations) == 1
    with pytest.raises(ValueError):
        validate_spec(_bug_spec(severity="Urgent"), [_story(10)])


def test_child_and_related_links_and_bulk_modes():
    client = FakeClient()
    stories = [_story(10), _story(11)]
    per_story = build_plan(client, _task_spec(mode="per_story", link_type="child"), stories, "Fabrikam")
    execute_plan(client, per_story, "Fabrikam", BASE, confirmed=True)
    creates = [call for call in client.calls if call[0] == "CREATE"]
    assert len(creates) == 2
    for _kind, _type, operations in creates:
        relations = [_relation(op) for op in operations if _relation(op)]
        assert relations == [PARENT_LINK]

    shared_client = FakeClient()
    shared = build_plan(
        shared_client,
        _task_spec(mode="shared", link_type="child", primary_story_id=10),
        stories,
        "Fabrikam",
    )
    assert shared.expected_creates == 1
    execute_plan(shared_client, shared, "Fabrikam", BASE, confirmed=True)
    operations = next(call[2] for call in shared_client.calls if call[0] == "CREATE")
    relations = [_relation(op) for op in operations if _relation(op)]
    assert relations.count(PARENT_LINK) == 1
    assert relations.count(RELATED_LINK) == 1

    related = build_plan(FakeClient(), _task_spec(link_type="related"), [_story(10)], "Fabrikam")
    related_ops = build_operations(related.items[0], BASE)
    assert [_relation(op) for op in related_ops if _relation(op)] == [RELATED_LINK]
    parent = replace(_story(10), api_url="https://dev.azure.com/fabrikam/_apis/wit/workItems/10")
    linked = build_plan(FakeClient(), _task_spec(), [parent], "Fabrikam")
    operations = build_operations(linked.items[0], BASE)
    relation = next(op for op in operations if op["path"] == "/relations/-")
    assert relation["from"] is None
    assert relation["value"]["url"] == parent.api_url
    assert relation["value"]["attributes"]["name"] == "Parent"


def test_each_selected_title_is_a_separate_item_on_every_story():
    client = FakeClient()
    stories = [_story(10), _story(11)]
    titles = ["[QC] Writing Test Cases", "[QC] Execute Test Cases"]
    plan = build_plan_for_titles(client, _task_spec(mode="per_story", link_type="child"), titles, stories, "Fabrikam")
    assert [(item.anchor_story_id, item.title) for item in plan.items] == [
        (10, titles[0]),
        (11, titles[0]),
        (10, titles[1]),
        (11, titles[1]),
    ]
    execute_plan(client, plan, "Fabrikam", BASE, confirmed=True)
    creates = [call for call in client.calls if call[0] == "CREATE"]
    assert len(creates) == 4
    for _kind, _type, operations in creates:
        assert [_relation(op) for op in operations if _relation(op)] == [PARENT_LINK]
    with pytest.raises(ValueError):
        build_plan_for_titles(FakeClient(), _task_spec(), [], stories, "Fabrikam")


def test_shared_mode_creates_one_item_per_selected_title():
    stories = [_story(10), _story(11)]
    plan = build_plan_for_titles(
        FakeClient(),
        _task_spec(mode="shared", link_type="child", primary_story_id=10),
        ["[QC] Writing Test Cases", "[QC] Verify Resolved Bugs"],
        stories,
        "Fabrikam",
    )
    assert plan.expected_creates == 2
    assert all(sum(1 for link in item.links if link.relationship == "child") == 1 for item in plan.items)
    assert {item.title for item in plan.items} == {"[QC] Writing Test Cases", "[QC] Verify Resolved Bugs"}


def test_duplicates_are_skipped_and_existing_items_are_not_changed():
    client = FakeClient()
    client.children[10] = [
        {"id": 77, "fields": {"System.WorkItemType": "Task", "System.Title": "Investigate"}},
    ]
    plan = build_plan(client, _task_spec(), [_story(10), _story(11)], "Fabrikam")
    assert plan.expected_creates == 1
    assert plan.expected_skips == 1
    report = execute_plan(client, plan, "Fabrikam", BASE, confirmed=True)
    assert report.skipped == 1
    assert report.created == 1
    assert report.results[0].message.startswith("Skipped")
    assert len([call for call in client.calls if call[0] == "CREATE"]) == 1
    assert not any(call[0] in {"PATCH", "PUT", "DELETE"} for call in client.calls)


def test_partial_failure_reports_each_parent():
    client = FakeClient()
    client.fail_ids.add(10)
    plan = build_plan(client, _task_spec(), [_story(10), _story(11)], "Fabrikam")
    report = execute_plan(client, plan, "Fabrikam", BASE, confirmed=True)
    assert report.failed == 1
    assert report.created == 1
    assert [result.parent_id for result in report.results if result.status == "failed"] == [10]
    assert report.results[0].message


def test_confirmation_is_required_before_any_create():
    client = FakeClient()
    plan = build_plan(client, _task_spec(), [_story(10)], "Fabrikam")
    with pytest.raises(CreationNotConfirmed):
        execute_plan(client, plan, "Fabrikam", BASE, confirmed=False)
    assert not any(call[0] == "CREATE" for call in client.calls)


def test_one_work_item_cannot_have_two_parents():
    item = PlannedItem(
        anchor_story_id=10,
        anchor_title="Sign in",
        title="Investigate",
        work_item_type="Task",
        assignee_display_name="Ada",
        assignee_unique_name="ada@contoso.com",
        original_estimate=5,
        severity=None,
        priority=None,
        iteration_path="Fabrikam\\Sprint 1",
        area_path="Fabrikam\\Web",
        links=(PlannedLink(10, "child"), PlannedLink(11, "child")),
    )
    with pytest.raises(MultipleParentsError):
        build_operations(item, BASE)


def test_current_user_is_resolved_from_identity_not_a_guessed_email():
    client = FakeClient()
    client.user = {
        "id": "user-1",
        "providerDisplayName": "Ada Lovelace",
        "properties": {"Account": {"$value": "ada@contoso.com"}},
    }
    client.members = [
        {"id": "user-1", "displayName": "Ada Lovelace", "uniqueName": "ada@contoso.com"},
        {"id": "user-2", "displayName": "Bea", "uniqueName": "bea@contoso.com"},
    ]
    people, current = load_assignees(client, "Fabrikam", "team-1")
    assert current is not None
    assert current.identifier == "user-1"
    assert current.unique_name == "ada@contoso.com"
    assert [person.display_name for person in people] == ["Ada Lovelace", "Bea"]


def test_assignee_list_includes_team_and_capacity_members_and_can_be_filtered():
    client = FakeClient()
    client.members = [{"id": "user-2", "displayName": "Bea", "uniqueName": "bea@contoso.com"}]
    client.capacity_members = [
        {"id": "user-3", "displayName": "Cleo", "uniqueName": "cleo@contoso.com"},
        {"id": "user-2", "displayName": "Bea", "uniqueName": "bea@contoso.com"},
    ]
    people, _current = load_assignees(client, "Fabrikam", "team-1", team_name="Web", iteration_id="iter-1")
    assert [person.display_name for person in people] == ["Bea", "Cleo"]
    labels = ["Unassigned", *[person.display_name for person in people]]
    assert matching_labels(labels, "cl") == ["Cleo"]
    assert matching_labels(labels, "") == labels
