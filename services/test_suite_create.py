"""Create one requirement test suite per selected user story.

The parent suite comes from a test-plan URL. Existing suites and work items
are not modified. A story that already has a requirement suite under that
parent is skipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urlparse

from config.settings import ConfigError
from services.azure_devops_client import AzureDevOpsError
from services.parsing import values_from

DEFAULT_AREA_PATH = "Retail\\Retail In-House"
REQUIREMENT_GROUP = "Microsoft.RequirementCategory"
ID_FIELD = "System.Id"


class SuiteCreationNotConfirmed(RuntimeError):
    pass


@dataclass(frozen=True)
class SuiteLink:
    organization: str
    base_url: str
    project: str
    plan_id: int
    suite_id: int


@dataclass(frozen=True)
class ParentSuite:
    id: int
    name: str
    suite_type: str
    plan_id: int


@dataclass(frozen=True)
class PlannedRequirementSuite:
    story_id: int
    story_title: str
    suite_name: str
    query: str
    existing_suite_id: int | None = None

    @property
    def will_create(self) -> bool:
        return self.existing_suite_id is None


@dataclass
class RequirementSuitePlan:
    parent_suite_id: int
    parent_suite_name: str
    plan_id: int
    items: list[PlannedRequirementSuite]

    @property
    def expected_creates(self) -> int:
        return sum(1 for item in self.items if item.will_create)

    @property
    def expected_skips(self) -> int:
        return sum(1 for item in self.items if not item.will_create)


@dataclass(frozen=True)
class SuiteResult:
    story_id: int
    suite_id: int | None
    suite_url: str | None
    status: str
    message: str


@dataclass
class SuiteReport:
    created: int
    skipped: int
    failed: int
    results: list[SuiteResult]


def parse_suite_url(raw_value: str) -> SuiteLink:
    """Read project, plan, and parent suite from a test-plan page URL."""
    raw = (raw_value or "").strip()
    if not raw:
        raise ConfigError("Paste the test suite URL from the browser address bar.")
    if raw.lower().startswith("http://"):
        raise ConfigError("Test suite URLs must use HTTPS.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ConfigError("Paste a full https test suite URL.")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ConfigError("Do not put credentials in the test suite URL. Enter the personal access token separately.")
    query = parse_qs(parsed.query)
    plan_id = _query_int(query, "planId", "plan id")
    suite_id = _query_int(query, "suiteId", "suite id")
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    marker = next(
        (index for index, part in enumerate(parts) if part.casefold() in {"_testplans", "_testmanagement"}),
        None,
    )
    if marker is None or marker < 1:
        raise ConfigError("The URL must be a test plan page and include /_testPlans/.")
    project = parts[marker - 1].strip()
    if not project:
        raise ConfigError("The test suite URL is missing the project name.")
    host = parsed.netloc
    collection = parts[: marker - 1]
    if host == "dev.azure.com" or host.endswith(".dev.azure.com"):
        if len(collection) != 1:
            raise ConfigError("The dev.azure.com test suite URL must include the organization name.")
        organization = collection[0]
        base_url = f"https://{host}/{organization}"
    elif host.endswith(".visualstudio.com"):
        organization = host.split(".")[0]
        base_url = f"https://{host}"
    else:
        if not collection:
            raise ConfigError("A server test suite URL must include the collection path before the project.")
        organization = collection[-1]
        base_url = f"https://{host}/{'/'.join(collection)}"
    return SuiteLink(organization, base_url, project, plan_id, suite_id)


def requirement_query(project: str, area_path: str, story_id: int) -> str:
    """WIQL for one requirement suite.

    Clauses, in order: work item type in the requirement category, area path
    under the given path, and ID equal to the selected user story.
    """
    area = area_path.strip()
    if not area:
        raise ValueError("Enter an Area Path. The default is Retail\\Retail In-House.")
    if story_id <= 0:
        raise ValueError("The user story id must be a positive number.")
    project_name = project.strip()
    if not project_name:
        raise ValueError("The test suite URL is missing the project name.")
    return (
        "SELECT [System.Id], [System.WorkItemType], [System.Title], [System.State], "
        "[System.AssignedTo], [System.AreaPath] "
        "FROM WorkItems "
        f"WHERE [System.TeamProject] = '{_wiql_literal(project_name)}' "
        f"AND [System.WorkItemType] IN GROUP '{REQUIREMENT_GROUP}' "
        f"AND [System.AreaPath] UNDER '{_wiql_literal(area)}' "
        f"AND [{ID_FIELD}] = {int(story_id)}"
    )


def load_parent_suite(client, link: SuiteLink) -> ParentSuite:
    result = client.get(link.project, "_apis", "testplan", "plans", str(link.plan_id), "suites", str(link.suite_id))
    body = result.body if isinstance(result.body, dict) else {}
    suite_type = str(body.get("suiteType") or "")
    if suite_type.casefold() != "statictestsuite":
        shown = suite_type or "unknown"
        raise ValueError(
            f"The linked suite is '{shown}'. Paste a static test suite URL. "
            "Requirement suites are created inside that static suite."
        )
    name = str(body.get("name") or f"Suite {link.suite_id}")
    return ParentSuite(link.suite_id, name, suite_type, link.plan_id)


def build_suite_plan(client, link: SuiteLink, stories: list[tuple[int, str]], area_path: str) -> RequirementSuitePlan:
    if not stories:
        raise ValueError("Select at least one user story.")
    parent = load_parent_suite(client, link)
    existing = _requirement_children(client, link)
    items: list[PlannedRequirementSuite] = []
    seen: set[int] = set()
    for story_id, title in sorted(stories, key=lambda item: item[0]):
        if story_id in seen:
            continue
        seen.add(story_id)
        query = requirement_query(link.project, area_path, story_id)
        suite_name = title.strip() or f"User Story {story_id}"
        items.append(
            PlannedRequirementSuite(
                story_id=story_id,
                story_title=title.strip(),
                suite_name=suite_name,
                query=query,
                existing_suite_id=existing.get(story_id),
            )
        )
    return RequirementSuitePlan(parent.id, parent.name, link.plan_id, items)


def execute_suite_plan(client, link: SuiteLink, plan: RequirementSuitePlan, *, confirmed: bool) -> SuiteReport:
    if not confirmed:
        raise SuiteCreationNotConfirmed("Requirement suites are not created until the preview is confirmed.")
    results: list[SuiteResult] = []
    for item in plan.items:
        if not item.will_create:
            results.append(
                SuiteResult(
                    item.story_id,
                    item.existing_suite_id,
                    _suite_url(link, item.existing_suite_id),
                    "skipped",
                    f"Skipped. Story {item.story_id} already has requirement suite {item.existing_suite_id} under this parent.",
                )
            )
            continue
        try:
            created = client.post_json(
                link.project,
                "_apis",
                "testplan",
                "plans",
                str(link.plan_id),
                "suites",
                body={
                    "suiteType": "requirementTestSuite",
                    "name": item.suite_name,
                    "parentSuite": {"id": plan.parent_suite_id},
                    "requirementId": item.story_id,
                },
            )
            suite_id = int(created.body["id"])
            url = _suite_url(link, suite_id)
            results.append(
                SuiteResult(
                    item.story_id,
                    suite_id,
                    url,
                    "created",
                    f"Created requirement suite {suite_id} for story {item.story_id}.",
                )
            )
        except (AzureDevOpsError, KeyError, TypeError, ValueError) as exc:
            results.append(SuiteResult(item.story_id, None, None, "failed", str(exc)))
    return SuiteReport(
        created=sum(1 for result in results if result.status == "created"),
        skipped=sum(1 for result in results if result.status == "skipped"),
        failed=sum(1 for result in results if result.status == "failed"),
        results=results,
    )


def _requirement_children(client, link: SuiteLink) -> dict[int, int]:
    found: dict[int, int] = {}
    token: str | None = None
    seen_tokens: set[str] = set()
    while True:
        params: dict[str, object] = {}
        if token:
            params["continuationToken"] = token
        result = client.get(link.project, "_apis", "testplan", "plans", str(link.plan_id), "suites", params=params or None)
        for suite in values_from(result.body):
            parent = suite.get("parentSuite") if isinstance(suite.get("parentSuite"), dict) else {}
            if parent.get("id") != link.suite_id:
                continue
            if str(suite.get("suiteType") or "").casefold() != "requirementtestsuite":
                continue
            requirement_id = suite.get("requirementId")
            suite_id = suite.get("id")
            if isinstance(requirement_id, int) and isinstance(suite_id, int):
                found[requirement_id] = suite_id
        next_token = result.header("x-ms-continuationtoken") if hasattr(result, "header") else None
        if not next_token or next_token in seen_tokens:
            break
        seen_tokens.add(next_token)
        token = next_token
    return found


def _suite_url(link: SuiteLink, suite_id: int | None) -> str | None:
    if suite_id is None:
        return None
    project = quote(link.project, safe="")
    return f"{link.base_url}/{project}/_testPlans/define?planId={link.plan_id}&suiteId={suite_id}"


def _query_int(query: dict[str, list[str]], name: str, label: str) -> int:
    values = query.get(name) or query.get(name.lower()) or []
    if not values or not str(values[0]).isdigit():
        raise ConfigError(f"The test suite URL must include a numeric {label} ({name}).")
    return int(values[0])


def _wiql_literal(value: str) -> str:
    return value.replace("'", "''")
