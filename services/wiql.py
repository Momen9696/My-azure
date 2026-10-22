"""WIQL text for the selected iteration.

Single quotes are escaped by doubling them, which is the WIQL rule. The query
is sent as a JSON body, not in the URL.
"""

from __future__ import annotations


def wiql_escape(value: str) -> str:
    return value.replace("'", "''")


def build_iteration_wiql(
    *,
    project: str,
    iteration_path: str,
    scope: str,
    work_item_types: list[str] | None = None,
    area_clauses: list[tuple[str, bool]] | None = None,
) -> str:
    if scope not in {"under", "exact"}:
        raise ValueError("Iteration scope must be 'under' or 'exact'.")
    if not project.strip() or not iteration_path.strip():
        raise ValueError("Project and iteration path are required.")
    iteration_operator = "UNDER" if scope == "under" else "="
    clauses = [
        f"[System.TeamProject] = '{wiql_escape(project)}'",
        f"[System.IterationPath] {iteration_operator} '{wiql_escape(iteration_path)}'",
    ]
    types = [item for item in (work_item_types or []) if item.strip()]
    if types:
        quoted = ", ".join(f"'{wiql_escape(item)}'" for item in types)
        clauses.append(f"[System.WorkItemType] IN ({quoted})")
    area_sql = _area_clause(area_clauses or [])
    if area_sql:
        clauses.append(area_sql)
    where = " AND ".join(clauses)
    return f"SELECT [System.Id] FROM WorkItems WHERE {where}"


def _area_clause(area_clauses: list[tuple[str, bool]]) -> str | None:
    parts: list[str] = []
    for path, include_children in area_clauses:
        if not path.strip():
            continue
        operator = "UNDER" if include_children else "="
        parts.append(f"[System.AreaPath] {operator} '{wiql_escape(path)}'")
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return "(" + " OR ".join(parts) + ")"


def area_clauses_from_payload(payload: dict) -> list[tuple[str, bool]]:
    values = payload.get("values") if isinstance(payload, dict) else None
    clauses: list[tuple[str, bool]] = []
    for entry in values or []:
        if not isinstance(entry, dict):
            continue
        path = entry.get("value")
        if path:
            clauses.append((str(path), bool(entry.get("includeChildren", False))))
    return clauses
