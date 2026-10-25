import pytest

from services.azure_devops_client import ApiResult, AzureDevOpsError
from services.test_suite_create import (
    DEFAULT_AREA_PATH,
    REQUIREMENT_GROUP,
    SuiteCreationNotConfirmed,
    SuiteLink,
    build_suite_plan,
    execute_suite_plan,
    parse_suite_url,
    requirement_query,
)
from config.settings import ConfigError

BASE = "https://dev.azure.com/fabrikam"


class FakeClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.parent_type = "staticTestSuite"
        self.children: list[dict] = []
        self.fail_ids: set[int] = set()
        self.next_id = 800

    def get(self, *segments, params=None):
        self.calls.append(("GET", segments))
        if segments[-1] == "4":
            return ApiResult({"id": 4, "name": "Sprint suite", "suiteType": self.parent_type})
        if segments[-1] == "suites":
            return ApiResult({"value": self.children})
        raise AssertionError(segments)

    def post_json(self, *segments, body, params=None):
        self.calls.append(("POST", segments, body))
        if body["requirementId"] in self.fail_ids:
            raise AzureDevOpsError("Azure DevOps rejected the request (HTTP 400). The suite was rejected.", status_code=400)
        self.next_id += 1
        return ApiResult({"id": self.next_id, "suiteType": "requirementTestSuite"})

    def request(self, method, *segments, json_body=None, params=None):
        self.calls.append((method, segments, json_body))
        return ApiResult({"id": int(segments[-1]), "queryString": json_body["queryString"]})


def _link() -> SuiteLink:
    return SuiteLink("fabrikam", BASE, "Fabrikam", 15, 4)


def test_suite_url_reads_plan_and_parent_suite():
    link = parse_suite_url(
        "https://dev.azure.com/fabrikam/Fabrikam%20Fiber/_testPlans/define?planId=15&suiteId=20"
    )
    assert link.base_url == "https://dev.azure.com/fabrikam"
    assert link.project == "Fabrikam Fiber"
    assert link.plan_id == 15
    assert link.suite_id == 20
    server = parse_suite_url(
        "https://tfs.example.com/tfs/DefaultCollection/Fabrikam/_testPlans/execute?planId=3&suiteId=8"
    )
    assert server.base_url == "https://tfs.example.com/tfs/DefaultCollection"
    assert server.plan_id == 3
    with pytest.raises(ConfigError):
        parse_suite_url("http://dev.azure.com/fabrikam/Fabrikam/_testPlans/define?planId=1&suiteId=2")
    with pytest.raises(ConfigError):
        parse_suite_url("https://dev.azure.com/fabrikam/Fabrikam/_testPlans/define?planId=1")


def test_requirement_query_uses_the_default_clauses_and_story_id():
    query = requirement_query("Fabrikam", DEFAULT_AREA_PATH, 75817)
    assert f"[System.WorkItemType] IN GROUP '{REQUIREMENT_GROUP}'" in query
    assert "[System.AreaPath] UNDER 'Retail\\Retail In-House'" in query
    assert "[System.Id] = 75817" in query
    with pytest.raises(ValueError):
        requirement_query("Fabrikam", "  ", 1)


def test_each_selected_story_gets_its_own_requirement_suite():
    client = FakeClient()
    plan = build_suite_plan(client, _link(), [(10, "Sign in"), (11, "Search")], DEFAULT_AREA_PATH)
    assert plan.parent_suite_name == "Sprint suite"
    assert plan.expected_creates == 2
    report = execute_suite_plan(client, _link(), plan, confirmed=True)
    posts = [call for call in client.calls if call[0] == "POST"]
    assert len(posts) == 2
    assert posts[0][2]["suiteType"] == "requirementTestSuite"
    assert posts[0][2]["parentSuite"] == {"id": 4}
    assert {body[2]["requirementId"] for body in posts} == {10, 11}
    assert all("queryString" not in body[2] for body in posts)
    assert not any(call[0] == "PATCH" for call in client.calls)
    assert report.created == 2
    assert report.results[0].suite_url.endswith("planId=15&suiteId=801") or "suiteId=" in report.results[0].suite_url


def test_existing_requirement_suite_is_skipped_and_confirmation_is_required():
    client = FakeClient()
    client.children = [
        {
            "id": 90,
            "suiteType": "requirementTestSuite",
            "requirementId": 10,
            "parentSuite": {"id": 4},
        }
    ]
    plan = build_suite_plan(client, _link(), [(10, "Sign in"), (11, "Search")], DEFAULT_AREA_PATH)
    assert plan.expected_creates == 1
    assert plan.expected_skips == 1
    with pytest.raises(SuiteCreationNotConfirmed):
        execute_suite_plan(client, _link(), plan, confirmed=False)
    assert not any(call[0] == "POST" for call in client.calls)
    report = execute_suite_plan(client, _link(), plan, confirmed=True)
    assert report.skipped == 1
    assert report.created == 1
    assert len([call for call in client.calls if call[0] == "POST"]) == 1


def test_parent_must_be_a_static_suite_and_failures_stay_per_story():
    client = FakeClient()
    client.parent_type = "dynamicTestSuite"
    with pytest.raises(ValueError, match="static"):
        build_suite_plan(client, _link(), [(10, "Sign in")], DEFAULT_AREA_PATH)
    client.parent_type = "staticTestSuite"
    client.fail_ids.add(10)
    plan = build_suite_plan(client, _link(), [(10, "Sign in"), (11, "Search")], DEFAULT_AREA_PATH)
    report = execute_suite_plan(client, _link(), plan, confirmed=True)
    assert report.failed == 1
    assert report.created == 1
    assert [result.story_id for result in report.results if result.status == "failed"] == [10]
