from datetime import date, datetime, timedelta, timezone

from models.capacity import ActivityCapacity, MemberCapacity
from models.sprint import Iteration, SprintSnapshot
from services.analysis import analyze_sprint
from services.filters import filter_work_items
from services.metrics_service import build_kpis, cumulative_completed_series
from services.risk_service import evaluate_risks
from services.selection import selection_key, snapshot_for_selection
from services.workload_service import build_workload
from tests.unit.factories import TODAY, make_item
from tests.unit.test_settings import settings


def _member(hours=10, remaining=4):
    return MemberCapacity(
        member_id="1",
        display_name="Ada",
        unique_name="ada@example.com",
        activities=[ActivityCapacity("Development", 2)],
        daily_hours=2,
        available_hours=hours,
        remaining_hours=remaining,
        capacity_configured=True,
    )


def test_completion_cycle_time_and_closed_task_does_not_invent_hours():
    done = make_item(id=1, state="Closed", state_category="completed", original_estimate=8, completed_work=None, cycle_time=timedelta(days=2))
    active = make_item(id=2, state="Active", state_category="active", completed_work=1, remaining_work=3, original_estimate=4)
    kpis = build_kpis([done, active], [_member()], finish_date=date(2026, 3, 6), today=TODAY, workload_matches_capacity=True, blocked_rule="rule")
    assert kpis.total_items == 2
    assert kpis.completed_items == 1
    assert kpis.completion_percentage == 50
    assert kpis.completed_work_hours == 1
    assert kpis.original_estimate_hours == 12
    assert kpis.average_cycle_time == timedelta(days=2)
    assert kpis.sprint_days_remaining == 2
    assert kpis.capacity_utilization == 10

    empty = build_kpis([], [], finish_date=None, today=TODAY, workload_matches_capacity=True, blocked_rule="rule")
    assert empty.completion_percentage is None
    zero_capacity = build_kpis([done], [MemberCapacity("1", "Ada", None, available_hours=0, remaining_hours=0, capacity_configured=True)], finish_date=TODAY, today=TODAY, workload_matches_capacity=True, blocked_rule="rule")
    assert zero_capacity.capacity_utilization is None


def test_filters_suppress_utilization_and_empty_filter_matches_nothing():
    items = [make_item(id=1, work_item_type="Bug", state="New"), make_item(id=2, title="Login", work_item_type="Task")]
    assert len(filter_work_items(items, types=["Bug"])) == 1
    assert filter_work_items(items, search="login")[0].id == 2
    assert filter_work_items(items, types=[]) == []
    snapshot = _snapshot(items)
    analysis = analyze_sprint(snapshot, settings(), today=TODAY, types=["Bug"], workload_matches_capacity=False)
    assert analysis.kpis.capacity_utilization is None
    assert "filters" in analysis.kpis.capacity_utilization_note.lower()


def test_workload_matches_unique_name_and_keeps_missing_hours_blank():
    items = [
        make_item(id=1, assigned_to="Different Name", assigned_to_unique="ada@example.com", state_category="completed", completed_work=3, remaining_work=1, original_estimate=4),
        make_item(id=2, assigned_to=None, assigned_to_unique=None, state_category="active", remaining_work=5, original_estimate=None, completed_work=None),
    ]
    rows = {row.assignee: row for row in build_workload(items, [_member(hours=10, remaining=4)], sprint_is_open=True)}
    assert rows["Ada"].assigned_count == 1
    assert rows["Ada"].completed_work == 3
    assert rows["Ada"].utilization == 30
    assert rows["Ada"].over_allocated is False
    assert rows["Unassigned"].remaining_work == 5
    assert rows["Unassigned"].capacity_hours is None
    assert rows["Unassigned"].original_estimate is None


def test_progress_series_requires_history_and_uses_utc_dates():
    hidden = make_item(history_status="unavailable", first_completed_at=datetime(2026, 3, 2, tzinfo=timezone.utc))
    assert cumulative_completed_series([hidden], date(2026, 3, 2), date(2026, 3, 4)) is None
    visible = make_item(history_status="loaded", first_completed_at=datetime(2026, 3, 3, 23, tzinfo=timezone.utc))
    series = cumulative_completed_series([visible], date(2026, 3, 2), date(2026, 3, 4))
    assert [count for _, count in series] == [0, 1, 1]


def test_risk_rules_are_explicit():
    stale = make_item(id=10, state="Active", state_category="active", history_status="loaded", state_duration=timedelta(days=8))
    changed_only = make_item(id=11, state="Active", state_category="active", history_status="unavailable", changed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    overdue = make_item(id=12, state_category="active", due_date=date(2026, 3, 1), due_date_source="due date", work_item_type="Bug", priority=1)
    titled = make_item(id=13, title="blocked by vendor", work_item_type="User Story", state_category="active", assigned_to="Ada")
    reopened = make_item(id=14, state_category="active", reopen_count=2, history_status="loaded", work_item_type="Bug", priority=4, assigned_to="Ada")
    task = make_item(id=15, work_item_type="Task", state_category="active", assigned_to="Ada", original_estimate=None, remaining_work=None)
    config = settings(azdo_risk_reopen_threshold=2, azdo_risk_stale_active_days=7)
    findings, notes = evaluate_risks([stale, changed_only, overdue, titled, reopened, task], [], [], settings=config, today=TODAY, sprint_status="current")
    rules = {finding.rule_id for finding in findings}
    assert "stale_active" in rules
    assert "overdue" in rules
    assert "high_priority_bug" in rules
    assert "reopened" in rules
    assert "incomplete_estimate" in rules
    assert all(finding.work_item_id != 11 for finding in findings if finding.rule_id == "stale_active")
    assert all(finding.work_item_id != 13 for finding in findings)
    assert any("Changed Date was not used" in note for note in notes)
    assert any("8.0 days" in finding.reason for finding in findings if finding.rule_id == "stale_active")


def test_selection_hides_a_different_sprint():
    snapshot = _snapshot([])
    key = selection_key("fabrikam", "Fabrikam", "Team", "sprint-1")
    assert snapshot_for_selection(snapshot, key, key) is snapshot
    assert snapshot_for_selection(snapshot, key, selection_key("fabrikam", "Fabrikam", "Team", "sprint-2")) is None
    assert "pat" not in key


def _snapshot(items):
    iteration = Iteration("sprint-1", "Sprint 1", "Fabrikam\\Sprint 1", date(2026, 3, 2), date(2026, 3, 6), "current")
    return SprintSnapshot(
        organization="fabrikam",
        project="Fabrikam",
        team="Team",
        iteration=iteration,
        items=items,
        members=[_member()],
        team_days_off=[],
        working_day_names=["monday"],
        working_days_assumed=False,
        area_filter_applied=True,
    )
