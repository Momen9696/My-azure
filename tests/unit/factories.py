from datetime import date, datetime, timedelta, timezone

from models.work_item import WorkItem


def make_item(**overrides) -> WorkItem:
    values = {
        "id": 1,
        "title": "Sample",
        "work_item_type": "Task",
        "state": "Active",
        "state_category": "active",
        "assigned_to": "Ada",
        "assigned_to_unique": "ada@example.com",
        "created_at": datetime(2026, 3, 2, 9, tzinfo=timezone.utc),
        "changed_at": datetime(2026, 3, 4, 12, tzinfo=timezone.utc),
        "iteration_path": "Fabrikam\\Sprint 1",
        "priority": 2,
        "original_estimate": None,
        "completed_work": None,
        "remaining_work": None,
        "due_date": None,
        "url": "https://dev.azure.com/fabrikam/Fabrikam/_workitems/edit/1",
    }
    values.update(overrides)
    return WorkItem(**values)


NOW = datetime(2026, 3, 4, 12, tzinfo=timezone.utc)
TODAY = date(2026, 3, 4)
TWO_DAYS = timedelta(days=2)
