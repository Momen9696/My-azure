"""WIQL lookup and batched work-item reads."""

from __future__ import annotations

from datetime import date
from urllib.parse import quote

from config.settings import Settings
from services.azure_devops_client import AzureDevOpsError
from models.work_item import WorkItem
from services.classification import StateCatalog, build_catalog, category_bucket
from services.constants import BATCH_LIMIT, WIQL_MAX_RESULTS, WORK_ITEM_FIELDS
from services.parsing import as_float, as_int, parse_identity, parse_tags, values_from
from services.wiql import build_iteration_wiql
from utils.dates import parse_date_only, parse_datetime


def build_sprint_wiql(
    *,
    project: str,
    iteration_path: str,
    settings: Settings,
    area_clauses: list[tuple[str, bool]] | None,
) -> str:
    return build_iteration_wiql(
        project=project,
        iteration_path=iteration_path,
        scope=settings.azdo_iteration_scope,
        work_item_types=settings.work_item_types,
        area_clauses=area_clauses,
    )


def query_work_item_ids(client, project: str, team: str, wiql: str) -> tuple[list[int], str | None]:
    result = client.post_json(
        project,
        team,
        "_apis",
        "wit",
        "wiql",
        body={"query": wiql},
        params={"timePrecision": "false", "$top": WIQL_MAX_RESULTS},
    )
    body = result.body if isinstance(result.body, dict) else {}
    query_type = body.get("queryType")
    if query_type not in (None, "flat"):
        raise AzureDevOpsError("The WIQL result was not a flat work item list, so it was not used.")
    identifiers: list[int] = []
    seen: set[int] = set()
    for entry in body.get("workItems") or []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), int) and entry["id"] not in seen:
            seen.add(entry["id"])
            identifiers.append(entry["id"])
    warning = None
    if len(identifiers) >= WIQL_MAX_RESULTS:
        warning = "The WIQL query returned 20,000 items, which is the service limit. The list may be truncated."
    return identifiers, warning


def fetch_work_items(
    client, project: str, identifiers: list[int], base_url: str, settings: Settings
) -> tuple[list[WorkItem], int]:
    items: list[WorkItem] = []
    for start in range(0, len(identifiers), BATCH_LIMIT):
        chunk = identifiers[start : start + BATCH_LIMIT]
        result = client.post_json(
            project,
            "_apis",
            "wit",
            "workitemsbatch",
            body={"ids": chunk, "fields": WORK_ITEM_FIELDS, "errorPolicy": "omit"},
        )
        for payload in values_from(result.body):
            items.append(parse_work_item(payload, project=project, base_url=base_url, settings=settings))
    return dedupe_work_items(items)


def dedupe_work_items(items: list[WorkItem]) -> tuple[list[WorkItem], int]:
    kept: dict[int, WorkItem] = {}
    duplicates = 0
    for item in items:
        if item.id in kept:
            duplicates += 1
            continue
        kept[item.id] = item
    return list(kept.values()), duplicates


def fetch_state_catalog(client, project: str, work_item_types: list[str]) -> tuple[StateCatalog, list[str]]:
    raw: dict[str, list[tuple[str, str]]] = {}
    warnings: list[str] = []
    for type_name in work_item_types:
        try:
            result = client.get(project, "_apis", "wit", "workitemtypes", type_name, "states")
        except AzureDevOpsError:
            warnings.append(
                f"Workflow states for {type_name} could not be loaded. Name-based classification is the fallback."
            )
            continue
        states: list[tuple[str, str]] = []
        for entry in values_from(result.body):
            name = entry.get("name")
            category = entry.get("category")
            if name and category:
                states.append((str(name), str(category)))
        if states:
            raw[type_name] = states
        else:
            warnings.append(f"Workflow states for {type_name} did not include categories.")
    return build_catalog(raw), warnings


def classify_items(items: list[WorkItem], catalog: StateCatalog, settings: Settings) -> None:
    for item in items:
        bucket, used_fallback = category_bucket(item.state, item.work_item_type, catalog, settings)
        item.state_category = bucket
        item.used_name_fallback = used_fallback


def parse_work_item(payload: dict, *, project: str, base_url: str, settings: Settings) -> WorkItem:
    fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
    item_id = as_int(payload.get("id")) or as_int(fields.get("System.Id")) or 0
    display, unique = parse_identity(fields.get("System.AssignedTo"))
    tags = parse_tags(fields.get("System.Tags"))
    blocked, blocked_reason = blocked_status(fields, tags, settings)
    due_date, due_source = _due_date(fields)
    title = str(fields.get("System.Title") or "")
    work_item_type = str(fields.get("System.WorkItemType") or "Unknown")
    state = str(fields.get("System.State") or "Unknown")
    return WorkItem(
        id=item_id,
        title=title,
        work_item_type=work_item_type,
        state=state,
        state_category="unknown",
        assigned_to=display,
        assigned_to_unique=unique,
        created_at=parse_datetime(fields.get("System.CreatedDate")),
        changed_at=parse_datetime(fields.get("System.ChangedDate")),
        iteration_path=str(fields["System.IterationPath"]) if fields.get("System.IterationPath") else None,
        priority=as_int(fields.get("Microsoft.VSTS.Common.Priority")),
        original_estimate=as_float(fields.get("Microsoft.VSTS.Scheduling.OriginalEstimate")),
        completed_work=as_float(fields.get("Microsoft.VSTS.Scheduling.CompletedWork")),
        remaining_work=as_float(fields.get("Microsoft.VSTS.Scheduling.RemainingWork")),
        due_date=due_date,
        due_date_source=due_source,
        tags=tags,
        blocked=blocked,
        blocked_reason=blocked_reason,
        url=work_item_web_url(base_url, project, item_id),
    )


def work_item_web_url(base_url: str, project: str, item_id: int) -> str:
    return f"{base_url.rstrip('/')}/{quote(project, safe='')}/_workitems/edit/{item_id}"


def blocked_status(fields: dict, tags: list[str], settings: Settings) -> tuple[bool, str | None]:
    raw = fields.get("Microsoft.VSTS.CMMI.Blocked")
    if isinstance(raw, bool) and raw:
        return True, "Microsoft.VSTS.CMMI.Blocked is true."
    if isinstance(raw, str) and raw.strip().casefold() in {"yes", "true"}:
        return True, "Microsoft.VSTS.CMMI.Blocked is Yes."
    state = str(fields.get("System.State") or "")
    if settings.blocked_states and state.casefold() in settings.blocked_states:
        return True, f"State {state} is configured as a blocked state."
    tag = settings.azdo_blocked_tag.strip()
    if tag and any(item.casefold() == tag.casefold() for item in tags):
        return True, f"Tag '{tag}' is present."
    return False, None


def _due_date(fields: dict) -> tuple[date | None, str | None]:
    due = parse_date_only(fields.get("Microsoft.VSTS.Scheduling.DueDate"))
    if due is not None:
        return due, "due date"
    target = parse_date_only(fields.get("Microsoft.VSTS.Scheduling.TargetDate"))
    if target is not None:
        return target, "target date"
    return None, None


def chunked(identifiers: list[int], size: int = BATCH_LIMIT) -> list[list[int]]:
    return [identifiers[start : start + size] for start in range(0, len(identifiers), size)]
