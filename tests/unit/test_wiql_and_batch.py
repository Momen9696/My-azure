import pytest

from services.azure_devops_client import ApiResult
from services.wiql import build_iteration_wiql
from services.work_item_service import chunked, fetch_work_items, query_work_item_ids
from tests.unit.test_settings import settings


def test_wiql_escapes_quotes_and_scopes_iteration_and_area():
    query = build_iteration_wiql(
        project="O'Reilly",
        iteration_path="O'Reilly\\Sprint 1",
        scope="under",
        work_item_types=["Bug", "User Story"],
        area_clauses=[("O'Reilly\\Web", True), ("O'Reilly\\Api", False)],
    )
    assert "[System.TeamProject] = 'O''Reilly'" in query
    assert "[System.IterationPath] UNDER 'O''Reilly\\Sprint 1'" in query
    assert "[System.WorkItemType] IN ('Bug', 'User Story')" in query
    assert "([System.AreaPath] UNDER 'O''Reilly\\Web' OR [System.AreaPath] = 'O''Reilly\\Api')" in query
    assert "SELECT [System.Id] FROM WorkItems WHERE " in query


def test_exact_scope_and_empty_types():
    query = build_iteration_wiql(project="Fabrikam", iteration_path="Fabrikam\\Sprint 1", scope="exact")
    assert "[System.IterationPath] = 'Fabrikam\\Sprint 1'" in query
    assert "WorkItemType" not in query
    with pytest.raises(ValueError):
        build_iteration_wiql(project="Fabrikam", iteration_path="Fabrikam\\Sprint 1", scope="tree")


class FakeClient:
    def __init__(self):
        self.posts = []

    def post_json(self, *segments, body, params=None):
        self.posts.append((segments, body))
        if segments[-1] == "wiql":
            return ApiResult({"queryType": "flat", "workItems": [{"id": 3}, {"id": 3}, {"id": 4}]})
        return ApiResult({"value": [{"id": identifier, "fields": {"System.Title": "Item", "System.WorkItemType": "Task", "System.State": "New"}} for identifier in body["ids"]]})


def test_wiql_ids_are_deduped():
    identifiers, warning = query_work_item_ids(FakeClient(), "Fabrikam", "Team", "SELECT [System.Id] FROM WorkItems")
    assert identifiers == [3, 4]
    assert warning is None


def test_batch_splits_at_200():
    fake = FakeClient()
    items, duplicates = fetch_work_items(fake, "Fabrikam", list(range(1, 202)), "https://dev.azure.com/fabrikam", settings())
    assert [len(body["ids"]) for _, body in fake.posts] == [200, 1]
    assert len(items) == 201
    assert duplicates == 0
    assert chunked(list(range(5)), 2) == [[0, 1], [2, 3], [4]]
