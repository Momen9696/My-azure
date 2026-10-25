import base64

import pytest
import responses

from services.azure_devops_client import AzureDevOpsClient, AzureDevOpsError, ReadOnlyViolation
from services.project_service import list_projects
from tests.conftest import PAT

BASE = "https://dev.azure.com/fabrikam"


def client(**kwargs) -> AzureDevOpsClient:
    sleeps: list[float] = []
    return AzureDevOpsClient(BASE, PAT, sleeper=sleeps.append, max_retries=kwargs.get("max_retries", 3), timeout=5)


@responses.activate
def test_pat_header_is_basic_and_not_in_the_url():
    def capture(request):
        assert PAT not in request.url
        assert "access_token" not in request.url
        scheme, token = request.headers["Authorization"].split(" ", 1)
        assert scheme == "Basic"
        assert base64.b64decode(token).decode() == f":{PAT}"
        assert "api-version=7.1" in request.url
        return (200, {}, '{"value": []}')

    responses.add_callback(responses.GET, f"{BASE}/_apis/projects", callback=capture)
    client().get("_apis", "projects")


@responses.activate
def test_invalid_pat_is_not_retried_or_echoed():
    responses.add(responses.GET, f"{BASE}/_apis/projects", json={"message": f"rejected {PAT}"}, status=401)
    with pytest.raises(AzureDevOpsError) as caught:
        client().get("_apis", "projects")
    assert caught.value.status_code == 401
    assert PAT not in str(caught.value)
    assert "expired" in str(caught.value).lower() or "rejected" in str(caught.value).lower()
    assert len(responses.calls) == 1


@responses.activate
def test_validation_error_redacts_secret_and_is_not_retried():
    responses.add(responses.GET, f"{BASE}/_apis/projects", json={"message": f"query failed {PAT}"}, status=400)
    with pytest.raises(AzureDevOpsError) as caught:
        client().get("_apis", "projects")
    assert PAT not in str(caught.value)
    assert "[redacted]" in str(caught.value)
    assert len(responses.calls) == 1


@responses.activate
def test_forbidden_and_not_found_messages():
    responses.add(responses.GET, f"{BASE}/missing", status=403)
    with pytest.raises(AzureDevOpsError, match="HTTP 403"):
        client().get("missing")
    responses.add(responses.GET, f"{BASE}/gone", json={"message": "iteration missing"}, status=404)
    with pytest.raises(AzureDevOpsError, match="HTTP 404"):
        client().get("gone")


@responses.activate
def test_retries_429_then_succeeds():
    sleeps: list[float] = []
    responses.add(responses.GET, f"{BASE}/_apis/projects", status=429, headers={"Retry-After": "0"})
    responses.add(responses.GET, f"{BASE}/_apis/projects", json={"value": []}, status=200)
    AzureDevOpsClient(BASE, PAT, sleeper=sleeps.append, max_retries=3, timeout=5).get("_apis", "projects")
    assert len(responses.calls) == 2
    assert sleeps == [0.0]


@responses.activate
def test_project_continuation_token():
    url = f"{BASE}/_apis/projects"
    responses.add(responses.GET, url, json={"value": [{"id": "1", "name": "One"}]}, headers={"x-ms-continuationtoken": "page-2"})
    responses.add(responses.GET, url, json={"value": [{"id": "2", "name": "Two"}]})
    projects = list_projects(client())
    assert [item.name for item in projects] == ["One", "Two"]
    assert "continuationToken=page-2" in responses.calls[1].request.url


@responses.activate
def test_requirement_suite_query_patch_is_allowed():
    responses.add(
        responses.PATCH,
        f"{BASE}/Fabrikam/_apis/testplan/plans/15/suites/20",
        json={"id": 20},
    )
    result = client().request(
        "PATCH",
        "Fabrikam",
        "_apis",
        "testplan",
        "plans",
        "15",
        "suites",
        "20",
        json_body={"queryString": "SELECT [System.Id] FROM WorkItems"},
    )
    assert result.body["id"] == 20
    assert responses.calls[0].request.method == "PATCH"
    assert PAT not in (responses.calls[0].request.body or b"").decode()


def test_mutating_methods_are_rejected_without_a_request():
    http = client()
    with pytest.raises(ReadOnlyViolation):
        http.request("PATCH", "proj", "_apis", "wit", "workitems", "1")
    with pytest.raises(ReadOnlyViolation):
        http.request("PATCH", "proj", "_apis", "testplan", "plans", "15", "suites", "20", "points")
    with pytest.raises(ReadOnlyViolation):
        http.request("DELETE", "_apis", "wit", "workitems", "1")
    with pytest.raises(ReadOnlyViolation):
        http.request("PUT", "proj", "team", "_apis", "work", "teamsettings", "iterations", "id", "capacities")
    with pytest.raises(ReadOnlyViolation):
        http.request("POST", "proj", "_apis", "wit", "workitems", "Bug")


def test_non_https_base_url_is_rejected():
    with pytest.raises(AzureDevOpsError):
        AzureDevOpsClient("http://dev.azure.com/fabrikam", PAT)


@responses.activate
def test_wiql_post_is_allowed():
    responses.add(responses.POST, f"{BASE}/Fabrikam/Team/_apis/wit/wiql", json={"queryType": "flat", "workItems": []})
    result = client().post_json("Fabrikam", "Team", "_apis", "wit", "wiql", body={"query": "SELECT [System.Id] FROM WorkItems"})
    assert result.body["queryType"] == "flat"
    assert responses.calls[0].request.method == "POST"
    assert PAT not in responses.calls[0].request.body.decode()


@responses.activate
def test_create_work_item_posts_a_patch_document():
    responses.add(responses.POST, f"{BASE}/Fabrikam/_apis/wit/workitems/%24Task", json={"id": 41})
    result = client().create_work_item(
        "Fabrikam",
        "Task",
        [{"op": "add", "path": "/fields/System.Title", "value": "Investigate"}],
    )
    assert result.body["id"] == 41
    sent = responses.calls[0].request
    body = sent.body.decode() if isinstance(sent.body, bytes) else sent.body
    assert sent.headers["Content-Type"] == "application/json-patch+json"
    assert PAT not in body
    assert "Investigate" in body
