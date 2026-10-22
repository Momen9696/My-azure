"""Workflow classification.

Azure DevOps state categories are the authority when work-item-type metadata
is available. Configured state names are a fallback for states the metadata
does not list, and they also identify the Resolved and Closed columns.
"""

from __future__ import annotations

from config.settings import Settings

StateCatalog = dict[str, dict[str, str]]

NAME_FALLBACK_ACTIVE = {
    "active",
    "in progress",
    "doing",
    "committed",
    "ready for test",
    "in review",
    "design",
}
NAME_FALLBACK_NEW = {"new", "to do", "proposed", "approved", "open"}


def normalize(value: str | None) -> str:
    return (value or "").strip().casefold()


def build_catalog(type_states: dict[str, list[tuple[str, str]]]) -> StateCatalog:
    catalog: StateCatalog = {}
    for work_item_type, states in type_states.items():
        catalog[work_item_type] = {normalize(name): category for name, category in states if name}
    return catalog


def category_bucket(
    state_name: str | None,
    work_item_type: str | None,
    catalog: StateCatalog,
    settings: Settings,
) -> tuple[str, bool]:
    """Return `(bucket, used_name_fallback)`.

    Buckets are `completed`, `active`, `new`, `removed`, or `unknown`.
    """
    key = normalize(state_name)
    type_catalog = catalog.get(work_item_type or "", {})
    category = type_catalog.get(key, "")
    if category:
        folded = category.casefold()
        if folded in settings.complete_categories:
            return "completed", False
        if folded in settings.active_categories:
            return "active", False
        if folded in settings.new_categories:
            return "new", False
        if folded in settings.removed_categories:
            return "removed", False
        return "unknown", False
    if not key:
        return "unknown", False
    if key in settings.resolved_states or key in settings.closed_states:
        return "completed", True
    if key == "removed":
        return "removed", True
    if key in NAME_FALLBACK_ACTIVE:
        return "active", True
    if key in NAME_FALLBACK_NEW:
        return "new", True
    return "unknown", True


def is_named_state(state_name: str | None, names: set[str]) -> bool:
    return normalize(state_name) in names
