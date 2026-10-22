"""Extension points for later versions.

The MVP does not persist snapshots and does not call a language model.
A future store can save the immutable snapshot produced for a sprint.
A future summary provider can read that snapshot and return text.
Neither extension is allowed to call a mutating Azure DevOps API.
"""

from __future__ import annotations

from typing import Protocol

from models.sprint import SprintSnapshot


class SnapshotStore(Protocol):
    def save(self, snapshot: SprintSnapshot) -> None:
        """Persist a point-in-time sprint snapshot."""

    def load_latest(self, organization: str, project: str, team: str, iteration_id: str) -> SprintSnapshot | None:
        """Return the newest stored snapshot for this selection, if any."""


class SummaryProvider(Protocol):
    def summarize(self, snapshot: SprintSnapshot) -> str:
        """Return a narrative summary of an already calculated snapshot."""


class NullSnapshotStore:
    """In-memory placeholder. It does not write a database."""

    def save(self, snapshot: SprintSnapshot) -> None:
        return None

    def load_latest(self, organization: str, project: str, team: str, iteration_id: str) -> SprintSnapshot | None:
        return None
