"""One recorded state change from the work item updates API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class HistoryEvent:
    work_item_id: int
    revision: int | None
    changed_at: datetime | None
    old_state: str | None
    new_state: str | None
    changed_by: str | None
    is_reopen: bool = False
