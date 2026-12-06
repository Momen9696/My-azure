import json

from services.azure_devops_client import ApiResult, AzureDevOpsError
from services.story_context import (
    html_to_text,
    load_story_context,
    story_context_document,
    story_context_json,
    story_context_pdf,
    user_stories_only,
)
from services.work_item_create import StoryRow

BASE = "https://dev.azure.com/fabrikam"

TYPE_FIELDS = [
    {"name": "Description", "referenceName": "System.Description"},
    {"name": "Acceptance Criteria", "referenceName": "Microsoft.VSTS.Common.AcceptanceCriteria"},
    {"name": "Design", "referenceName": "Custom.Design"},
]


class FakeClient:
    def __init__(self, payloads: list[dict], singles: dict[int, dict] | None = None, type_fields: list[dict] | None = None):
        self.payloads = {item["id"]: item for item in payloads}
        self.singles = singles or {}
        self.type_fields = TYPE_FIELDS if type_fields is None else type_fields
        self.calls: list[tuple] = []

    def get(self, *segments, params=None):
        self.calls.append((segments, params))
        if segments[-1] == "workitemtypes" or (len(segments) >= 2 and segments[-2] == "workitemtypes"):
            if segments[-1] != "User Story":
                raise AzureDevOpsError("missing type", status_code=404)
            return ApiResult({"fields": self.type_fields})
        if segments[-1] == "workitems":
            identifiers = [int(item_id) for item_id in str(params["ids"]).split(",")]
            use_full = not (params or {}).get("fields")
            values = []
            for item_id in identifiers:
                if use_full and item_id in self.singles:
                    values.append(self.singles[item_id])
                else:
                    values.append(self.payloads[item_id])
            return ApiResult({"value": values})
        item_id = int(segments[-1])
        return ApiResult(self.singles.get(item_id, self.payloads[item_id]))


def _story(item_id: int, title: str) -> StoryRow:
    return StoryRow(item_id, title, "Active", "Ada", "Fabrikam\\Sprint 1", "Fabrikam\\Web", f"{BASE}/edit/{item_id}")


def test_html_description_becomes_plain_text():
    text = html_to_text("<p>Sign in</p><ul><li>Email</li><li>Password</li></ul>")
    assert text == "Sign in\n- Email\n- Password"


def test_story_body_includes_description_acceptance_criteria_and_design():
    client = FakeClient(
        [
            {
                "id": 12,
                "fields": {
                    "System.Title": "Search",
                    "System.Description": "<div>Find records</div>",
                    "Microsoft.VSTS.Common.AcceptanceCriteria": "<p>Results match the query</p>",
                    "Custom.Design": "<p>Search box on the header</p>",
                },
            }
        ]
    )
    stories = load_story_context(client, "Fabrikam", [_story(12, "Search")])
    document = story_context_document(
        stories,
        project="Fabrikam",
        team="Web",
        sprint="Sprint 1",
        iteration_path="Fabrikam\\Sprint 1",
    )
    story = document["stories"][0]
    assert story == {
        "id": 12,
        "name": "Search",
        "description": "Find records",
        "acceptance_criteria": "Results match the query",
        "design": "Search box on the header",
    }
    work_item_calls = [(segments, params) for segments, params in client.calls if segments[-1] == "workitems"]
    assert len(work_item_calls) == 1
    requested = work_item_calls[0][1]["fields"]
    assert "System.Description" in requested
    assert "Custom.Design" in requested
    assert "Microsoft.VSTS.Scheduling.StoryPoints" not in requested
    parsed = json.loads(story_context_json(document))
    assert parsed["stories"][0]["description"] == "Find records"
    pdf = story_context_pdf(document)
    assert pdf.startswith(b"%PDF")
    assert b"NotoNaskhArabic" in pdf


def test_arabic_story_text_is_kept_for_pdf_layout():
    document = story_context_document(
        [
            {
                "id": 15,
                "name": "تسجيل الدخول",
                "description": "يمكن للمستخدم تسجيل الدخول باستخدام البريد الإلكتروني",
                "acceptance_criteria": "يظهر اسم المستخدم بعد الدخول",
                "design": "نموذج الدخول في أعلى الصفحة",
            }
        ],
        project="Fabrikam",
        team="Web",
        sprint="Sprint 1",
        iteration_path="Fabrikam\\Sprint 1",
    )
    pdf = story_context_pdf(document)
    assert pdf.startswith(b"%PDF")
    assert b"NotoNaskhArabic" in pdf


def test_empty_fields_are_omitted_and_named_fields_are_kept():
    client = FakeClient(
        [
            {
                "id": 4,
                "fields": {
                    "System.Title": "Pay",
                    "System.Description": "<p>Pay a bill</p>",
                    "Custom.FieldValidations": "<p>Amount is required</p>",
                    "Custom.ScenariosValidations": "Happy path",
                    "Custom.CoreMapping": "Account to ledger",
                    "Custom.Dependencies": " ",
                },
            }
        ],
        type_fields=[
            *TYPE_FIELDS,
            {"name": "Field Validations", "referenceName": "Custom.FieldValidations"},
            {"name": "Scenarios Validations", "referenceName": "Custom.ScenariosValidations"},
            {"name": "Core Mapping", "referenceName": "Custom.CoreMapping"},
            {"name": "Dependencies", "referenceName": "Custom.Dependencies"},
        ],
    )
    story = load_story_context(client, "Fabrikam", [_story(4, "Pay")])[0]
    assert story["description"] == "Pay a bill"
    assert story["field_validations"] == "Amount is required"
    assert story["scenarios_validations"] == "Happy path"
    assert story["core_mapping"] == "Account to ledger"
    assert "dependencies" not in story
    assert "acceptance_criteria" not in story
    assert "design" not in story


def test_sprint_extract_keeps_user_stories_only():
    stories = [
        StoryRow(1, "Sign in", "Active", "Ada", "Sprint", "Web", f"{BASE}/edit/1", work_item_type="User Story"),
        StoryRow(2, "Task", "Active", "Ada", "Sprint", "Web", f"{BASE}/edit/2", work_item_type="Task"),
        StoryRow(3, "Backlog", "Active", "Ada", "Sprint", "Web", f"{BASE}/edit/3", work_item_type="Product Backlog Item"),
    ]
    assert [story.id for story in user_stories_only(stories)] == [1]


def test_a_populated_story_skips_the_extra_read():
    client = FakeClient(
        [
            {
                "id": 12,
                "fields": {"System.Title": "Search", "System.Description": "<p>Find records</p>"},
            },
            {"id": 9, "fields": {"System.Title": "Sign in"}},
        ]
    )
    stories = load_story_context(client, "Fabrikam", [_story(12, "Search"), _story(9, "Sign in")])
    assert stories[0]["description"] == "Find records"
    assert "description" not in stories[1]
    assert sum(1 for segments, _params in client.calls if segments[-1] == "workitems") == 1
    assert sum(1 for segments, _params in client.calls if "workitemtypes" in segments) == 1


def test_empty_list_response_falls_back_to_the_work_item():
    client = FakeClient(
        [{"id": 9, "fields": {"System.Title": "Sign in"}}],
        singles={
            9: {
                "id": 9,
                "fields": {
                    "System.Title": "Sign in",
                    "System.Description": "<div>As a user I can sign in</div>",
                    "Microsoft.VSTS.Common.AcceptanceCriteria": "Email and password are required",
                    "Custom.Design": "Login form",
                },
            }
        },
    )
    stories = load_story_context(client, "Fabrikam", [_story(9, "Sign in")])
    story = stories[0]
    assert story["description"] == "As a user I can sign in"
    assert story["acceptance_criteria"] == "Email and password are required"
    assert story["design"] == "Login form"
    work_item_calls = [(segments, params) for segments, params in client.calls if segments[-1] == "workitems"]
    assert len(work_item_calls) == 2
    assert "fields" not in work_item_calls[1][1]
    assert not any(segments[-1] == "9" for segments, _params in client.calls)
