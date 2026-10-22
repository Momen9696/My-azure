"""Selection keys that keep one sprint's results from leaking into another."""

from __future__ import annotations

from models.sprint import SprintSnapshot


def selection_key(organization: str, project: str, team: str, iteration_id: str) -> str:
    return "\n".join([organization.strip(), project.strip(), team.strip(), iteration_id.strip()])


def snapshot_for_selection(
    snapshot: SprintSnapshot | None,
    loaded_key: str | None,
    current_key: str,
) -> SprintSnapshot | None:
    """Hide a snapshot when the project, team, or sprint changed."""
    if snapshot is None or not loaded_key or loaded_key != current_key:
        return None
    return snapshot
