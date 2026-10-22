"""Sprint, iteration, and loaded-snapshot models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from models.capacity import DateRange, MemberCapacity
from models.work_item import WorkItem


@dataclass
class Iteration:
    id: str
    name: str
    path: str
    start_date: date | None
    finish_date: date | None
    time_frame: str | None
    url: str | None = None

    @property
    def status(self) -> str:
        if self.time_frame:
            return self.time_frame.casefold()
        return "unscheduled"


@dataclass
class ProjectInfo:
    id: str
    name: str
    state: str | None = None


@dataclass
class TeamInfo:
    id: str
    name: str
    description: str | None = None


@dataclass
class SprintSnapshot:
    organization: str
    project: str
    team: str
    iteration: Iteration
    items: list[WorkItem]
    members: list[MemberCapacity]
    team_days_off: list[DateRange]
    working_day_names: list[str]
    working_days_assumed: bool
    area_filter_applied: bool
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    refreshed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    duplicate_items_dropped: int = 0
    wiql: str = ""
    state_catalog_types: list[str] = field(default_factory=list)
