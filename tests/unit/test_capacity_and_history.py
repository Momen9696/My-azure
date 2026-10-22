from datetime import date, datetime, timezone

from services.azure_devops_client import ApiResult
from services.capacity_service import calculate_member_capacity, parse_capacity_payload
from services.history_service import apply_history, list_updates, parse_state_events
from services.classification import build_catalog
from tests.unit.factories import NOW, make_item
from tests.unit.test_settings import settings


def _member(days_off, activities, team_off=None, today=date(2026, 3, 2)):
    from models.capacity import ActivityCapacity, DateRange

    return calculate_member_capacity(
        member_id="1",
        display_name="Ada",
        unique_name="ada@example.com",
        activities=[ActivityCapacity(name=name, hours_per_day=hours) for name, hours in activities],
        member_days_off=[DateRange(*item) for item in days_off],
        sprint_start=date(2026, 3, 2),
        sprint_finish=date(2026, 3, 8),
        working_day_names=["monday", "tuesday", "wednesday", "thursday", "friday"],
        team_days_off=[DateRange(*item) for item in (team_off or [])],
        today=today,
    )


def test_capacity_sums_activities_once_and_removes_days_off_once():
    member = _member(
        days_off=[(date(2026, 3, 4), date(2026, 3, 4))],
        activities=[("Development", 4), ("Testing", 2)],
        team_off=[(date(2026, 3, 6), date(2026, 3, 6))],
        today=date(2026, 3, 4),
    )
    assert member.daily_hours == 6
    assert len(member.working_days) == 3
    assert member.available_hours == 18
    assert member.remaining_hours == 6

    overlap = _member(
        days_off=[(date(2026, 3, 6), date(2026, 3, 6))],
        activities=[("Development", 6)],
        team_off=[(date(2026, 3, 6), date(2026, 3, 6))],
    )
    assert overlap.available_hours == 24


def test_missing_activity_does_not_invent_hours():
    member = _member(days_off=[], activities=[])
    assert member.capacity_configured is False
    assert member.available_hours is None


def test_payload_ignores_team_total_and_keeps_activity_sum():
    members, _warnings = parse_capacity_payload(
        {
            "totalCapacityPerDay": 99,
            "teamMembers": [
                {
                    "teamMember": {"id": "1", "displayName": "Ada", "uniqueName": "ada@example.com"},
                    "activities": [{"name": "Development", "capacityPerDay": 4}, {"name": "Testing", "capacityPerDay": 2}],
                    "daysOff": [],
                }
            ],
        },
        sprint_start=date(2026, 3, 2),
        sprint_finish=date(2026, 3, 6),
        working_day_names=["monday", "tuesday", "wednesday", "thursday", "friday"],
        team_days_off=[],
        today=date(2026, 3, 2),
    )
    assert members[0].daily_hours == 6
    assert members[0].available_hours == 30


def test_state_history_first_dates_reopen_and_sentinel_timestamp():
    updates = [
        _update(1, None, "New", "2026-03-02T09:00:00Z"),
        _update(2, "New", "Active", "2026-03-02T10:00:00Z"),
        _update(3, "Active", "Resolved", "2026-03-03T10:00:00Z"),
        _update(4, "Resolved", "Closed", "2026-03-04T10:00:00Z"),
        _update(5, "Closed", "Active", "2026-03-05T10:00:00Z"),
        _update(6, "Active", "Closed", "2026-03-06T10:00:00Z"),
    ]
    events = parse_state_events(10, updates)
    assert [event.new_state for event in events] == ["New", "Active", "Resolved", "Closed", "Active", "Closed"]
    assert events[0].changed_at == datetime(2026, 3, 2, 9, tzinfo=timezone.utc)
    item = make_item(id=10, state="Closed", state_category="completed", work_item_type="Bug")
    catalog = build_catalog({"Bug": [("New", "Proposed"), ("Active", "InProgress"), ("Resolved", "Resolved"), ("Closed", "Completed")]})
    apply_history(item, events, catalog, settings(), datetime(2026, 3, 6, 12, tzinfo=timezone.utc))
    assert item.first_active_at == datetime(2026, 3, 2, 10, tzinfo=timezone.utc)
    assert item.first_resolved_at == datetime(2026, 3, 3, 10, tzinfo=timezone.utc)
    assert item.first_closed_at == datetime(2026, 3, 4, 10, tzinfo=timezone.utc)
    assert item.first_completed_at == datetime(2026, 3, 3, 10, tzinfo=timezone.utc)
    assert item.reopen_count == 1
    assert item.reopened is True
    assert item.cycle_time.total_seconds() == 24 * 3600
    assert item.events[-1].is_reopen is False
    assert item.events[4].is_reopen is True


def test_removed_is_not_a_reopen_and_incomplete_history_does_not_crash():
    events = parse_state_events(
        1,
        [
            {"id": 1, "rev": 1, "revisedDate": "9999-01-01T00:00:00Z", "fields": {"System.State": {"newValue": "Closed"}, "System.ChangedDate": {"newValue": "2026-03-01T00:00:00Z"}}},
            {"id": 2, "rev": 2, "fields": {"System.State": {"oldValue": "Closed", "newValue": "Removed"}}},
            {"id": 3, "rev": 3, "fields": {"System.Title": {"newValue": "same state"}}},
        ],
    )
    item = make_item(state="Removed", work_item_type="Task")
    apply_history(item, events, {}, settings(), NOW)
    assert item.reopen_count == 0
    assert item.first_closed_at == datetime(2026, 3, 1, tzinfo=timezone.utc)
    assert item.history_status == "loaded"


class PagingClient:
    def __init__(self):
        self.calls = 0

    def get(self, *segments, params=None):
        self.calls += 1
        if self.calls == 1:
            return ApiResult({"value": [{"id": 1, "rev": 1, "fields": {"System.State": {"newValue": "New"}, "System.ChangedDate": {"newValue": "2026-03-02T00:00:00Z"}}}]})
        return ApiResult({"value": [{"id": 1, "rev": 1, "fields": {"System.State": {"newValue": "New"}}}]})


def test_update_paging_stops_on_repeated_ids():
    updates = list_updates(PagingClient(), "Fabrikam", 5, page_size=1)
    assert len(updates) == 1


def _update(revision, old, new, changed):
    return {
        "id": revision,
        "rev": revision,
        "revisedBy": {"displayName": "Ada"},
        "revisedDate": "9999-01-01T00:00:00Z",
        "fields": {
            "System.State": {"oldValue": old, "newValue": new},
            "System.ChangedDate": {"newValue": changed},
        },
    }
