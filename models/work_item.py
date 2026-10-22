"""Work item model used by metrics, risks, and reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from models.history_event import HistoryEvent


@dataclass
class WorkItem:
    id: int
    title: str
    work_item_type: str
    state: str
    state_category: str
    assigned_to: str | None
    assigned_to_unique: str | None
    created_at: datetime | None
    changed_at: datetime | None
    iteration_path: str | None
    priority: int | None
    original_estimate: float | None
    completed_work: float | None
    remaining_work: float | None
    due_date: date | None
    due_date_source: str | None = None
    tags: list[str] = field(default_factory=list)
    blocked: bool = False
    blocked_reason: str | None = None
    url: str = ""
    history_status: str = "unavailable"
    history_note: str | None = None
    events: list[HistoryEvent] = field(default_factory=list)
    first_active_at: datetime | None = None
    first_resolved_at: datetime | None = None
    first_closed_at: datetime | None = None
    first_completed_at: datetime | None = None
    last_state_change_at: datetime | None = None
    state_duration: timedelta | None = None
    cycle_time: timedelta | None = None
    reopened: bool = False
    reopen_count: int = 0
    history_inconsistent: bool = False
    used_name_fallback: bool = False
