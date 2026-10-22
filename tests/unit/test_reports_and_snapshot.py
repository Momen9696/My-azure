from datetime import date, datetime, timedelta, timezone
from io import BytesIO

from openpyxl import load_workbook

from models.capacity import ActivityCapacity, MemberCapacity
from models.history_event import HistoryEvent
from models.sprint import Iteration, SprintSnapshot
from reports.excel_report import build_excel
from reports.html_report import build_html
from services.analysis import analyze_sprint
from services.azure_devops_client import ApiResult
from services.sprint_service import load_sprint_snapshot
from tests.conftest import PAT
from tests.unit.factories import make_item
from tests.unit.test_settings import settings
from utils.urls import report_filename


def test_excel_sheets_values_and_formula_injection():
    snapshot = _snapshot(
        [
            make_item(
                id=7,
                title="=1+1",
                assigned_to=f"+cmd {PAT}",
                state="Closed",
                state_category="completed",
                completed_work=5,
                original_estimate=8,
                remaining_work=0,
                history_status="loaded",
                first_active_at=datetime(2026, 3, 2, 10, tzinfo=timezone.utc),
                first_closed_at=datetime(2026, 3, 4, 10, tzinfo=timezone.utc),
                cycle_time=timedelta(days=2),
                events=[
                    HistoryEvent(7, 2, datetime(2026, 3, 2, 10, tzinfo=timezone.utc), "New", "Active", "Ada", False)
                ],
            )
        ]
    )
    analysis = analyze_sprint(snapshot, settings(), today=date(2026, 3, 4))
    workbook = load_workbook(BytesIO(build_excel(snapshot, analysis, timezone.utc, [PAT])))
    assert workbook.sheetnames == [
        "Executive Summary",
        "Work Items",
        "Team Workload",
        "Team Capacity",
        "Lifecycle History",
        "Risks and Data Quality",
    ]
    summary = {}
    for row in workbook["Executive Summary"].iter_rows(values_only=True):
        if row[0] and row[0] not in summary:
            summary[row[0]] = row[1]
    assert summary["Total items"] == 1
    assert summary["Completed items"] == 1
    assert summary["Completion percentage"] == 100
    assert summary["Completed work hours"] == 5
    titles = [row[1] for row in workbook["Work Items"].iter_rows(min_row=2, values_only=True)]
    assert titles[0].startswith("'=")
    assert workbook["Work Items"]["B2"].data_type != "f"
    exported = " ".join(str(cell) for row in workbook["Work Items"].iter_rows(values_only=True) for cell in row)
    assert PAT not in exported
    capacity = list(workbook["Team Capacity"].iter_rows(values_only=True))
    assert capacity[1][0] == "member-total"
    assert capacity[1][6] == 30
    assert capacity[2][0] == "activity"
    assert capacity[2][6] is None


def test_html_escapes_untrusted_text_and_redacts_secrets():
    snapshot = _snapshot(
        [make_item(title="<script>alert(1)</script>", state="<script>", state_category="active", assigned_to=PAT)]
    )
    analysis = analyze_sprint(snapshot, settings(), today=date(2026, 3, 4))
    html = build_html(snapshot, analysis, timezone.utc, [PAT])
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert PAT not in html
    assert "[redacted]" in html
    assert "Use the browser print dialog" in html
    assert "Completed items divided by total items" in html


def test_report_filename_uses_sprint_and_date():
    name = report_filename("Sprint / 1", datetime(2026, 3, 4, tzinfo=timezone.utc), "xlsx")
    assert name == "sprint-report-Sprint-1-20260304.xlsx"


class FakeAzure:
    def __init__(self):
        self.base_url = "https://dev.azure.com/fabrikam"
        self.calls = []

    def get(self, *segments, params=None):
        self.calls.append(("GET", segments))
        last = segments[-1]
        if last == "teamsettings":
            return ApiResult({"workingDays": ["monday", "tuesday", "wednesday", "thursday", "friday"]})
        if last == "teamfieldvalues":
            return ApiResult({"values": [{"value": "Fabrikam\\Web", "includeChildren": True}]})
        if last == "states":
            return ApiResult({"value": [{"name": "New", "category": "Proposed"}, {"name": "Active", "category": "InProgress"}, {"name": "Closed", "category": "Completed"}]})
        if last == "updates":
            return ApiResult({"value": [
                {"id": 1, "rev": 1, "revisedDate": "9999-01-01T00:00:00Z", "fields": {"System.State": {"newValue": "New"}, "System.ChangedDate": {"newValue": "2026-03-02T09:00:00Z"}}},
                {"id": 2, "rev": 2, "revisedDate": "9999-01-01T00:00:00Z", "fields": {"System.State": {"oldValue": "New", "newValue": "Active"}, "System.ChangedDate": {"newValue": "2026-03-02T10:00:00Z"}}},
                {"id": 3, "rev": 3, "revisedDate": "9999-01-01T00:00:00Z", "fields": {"System.State": {"oldValue": "Active", "newValue": "Closed"}, "System.ChangedDate": {"newValue": "2026-03-04T10:00:00Z"}}},
            ]})
        if last == "teamdaysoff":
            return ApiResult({"daysOff": []})
        if last == "capacities":
            assert "sprint-guid" in segments
            return ApiResult({"totalCapacityPerDay": 99, "teamMembers": [{"teamMember": {"displayName": "Ada", "uniqueName": "ada@example.com", "id": "1"}, "activities": [{"name": "Development", "capacityPerDay": 8}], "daysOff": []}]})
        raise AssertionError(segments)

    def post_json(self, *segments, body, params=None):
        self.calls.append(("POST", segments, body))
        if segments[-1] == "wiql":
            assert "UNDER" in body["query"]
            assert "Fabrikam\\Sprint 1" in body["query"]
            assert "Fabrikam\\Web" in body["query"]
            return ApiResult({"queryType": "flat", "workItems": [{"id": 10}]})
        return ApiResult({"value": [{"id": 10, "fields": {"System.Id": 10, "System.Title": "Ship", "System.WorkItemType": "Task", "System.State": "Closed", "System.AssignedTo": {"displayName": "Ada", "uniqueName": "ada@example.com"}, "Microsoft.VSTS.Scheduling.OriginalEstimate": 8, "Microsoft.VSTS.Scheduling.CompletedWork": 5, "Microsoft.VSTS.Scheduling.RemainingWork": 0}}]})


def test_snapshot_load_uses_read_methods_and_history():
    fake = FakeAzure()
    iteration = Iteration("sprint-guid", "Sprint 1", "Fabrikam\\Sprint 1", date(2026, 3, 2), date(2026, 3, 6), "current")
    snapshot = load_sprint_snapshot(
        fake,
        settings(),
        organization="fabrikam",
        project="Fabrikam",
        team="Team",
        iteration=iteration,
        today=date(2026, 3, 2),
        now=datetime(2026, 3, 4, 12, tzinfo=timezone.utc),
    )
    assert {call[0] for call in fake.calls} <= {"GET", "POST"}
    assert snapshot.items[0].completed_work == 5
    assert snapshot.items[0].first_active_at == datetime(2026, 3, 2, 10, tzinfo=timezone.utc)
    assert snapshot.items[0].first_closed_at == datetime(2026, 3, 4, 10, tzinfo=timezone.utc)
    assert snapshot.members[0].available_hours == 40
    analysis = analyze_sprint(snapshot, settings(), today=date(2026, 3, 4))
    assert analysis.kpis.completion_percentage == 100
    assert analysis.kpis.capacity_utilization == 12.5
    assert analysis.kpis.average_cycle_time == timedelta(days=2)


def test_services_do_not_import_streamlit():
    import services.analysis  # noqa: F401
    import services.sprint_service  # noqa: F401
    import sys

    assert "streamlit" not in sys.modules


def _snapshot(items):
    member = MemberCapacity(
        member_id="1",
        display_name="Ada",
        unique_name="ada@example.com",
        activities=[ActivityCapacity("Development", 6)],
        daily_hours=6,
        working_days=[date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4), date(2026, 3, 5), date(2026, 3, 6)],
        available_hours=30,
        remaining_working_days=[date(2026, 3, 4), date(2026, 3, 5), date(2026, 3, 6)],
        remaining_hours=18,
        capacity_configured=True,
    )
    return SprintSnapshot(
        organization="fabrikam",
        project="Fabrikam",
        team="Team",
        iteration=Iteration("sprint-1", "Sprint 1", "Fabrikam\\Sprint 1", date(2026, 3, 2), date(2026, 3, 6), "current"),
        items=items,
        members=[member],
        team_days_off=[],
        working_day_names=["monday", "tuesday", "wednesday", "thursday", "friday"],
        working_days_assumed=False,
        area_filter_applied=False,
        refreshed_at=datetime(2026, 3, 4, 12, tzinfo=timezone.utc),
    )
