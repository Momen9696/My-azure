"""Filter the in-memory sprint snapshot. Filters never trigger another query."""

from __future__ import annotations

from models.work_item import WorkItem
from services.constants import UNASSIGNED


def filter_work_items(
    items: list[WorkItem],
    *,
    types: list[str] | None = None,
    states: list[str] | None = None,
    assignees: list[str] | None = None,
    search: str = "",
) -> list[WorkItem]:
    """None means the dimension is not filtered. An empty list matches nothing."""
    query = search.strip().casefold()
    selected: list[WorkItem] = []
    for item in items:
        if not _allowed(item.work_item_type, types):
            continue
        if not _allowed(item.state, states):
            continue
        if not _allowed(item.assigned_to or UNASSIGNED, assignees, casefold=False):
            continue
        if query and query not in item.title.casefold() and query not in str(item.id):
            continue
        selected.append(item)
    return selected


def _allowed(value: str, selected: list[str] | None, *, casefold: bool = True) -> bool:
    if selected is None:
        return True
    if not selected:
        return False
    if casefold:
        return value.casefold() in {item.casefold() for item in selected}
    return value in set(selected)


def filters_are_active(*, types: list[str], states: list[str], assignees: list[str], search: str, available_types: list[str], available_states: list[str], available_assignees: list[str]) -> bool:
    """True when the user has narrowed the loaded sprint."""
    if search.strip():
        return True
    if set(types) != set(available_types):
        return True
    if set(states) != set(available_states):
        return True
    if set(assignees) != set(available_assignees):
        return True
    return False
