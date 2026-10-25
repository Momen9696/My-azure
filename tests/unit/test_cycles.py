from services.workload_service import WorkloadRow
from tests.unit.factories import make_item
from ui.charts import effort_cycle, resource_estimates, status_cycle, story_status_counts, user_stories


def test_story_cycle_keeps_every_story_and_its_status():
    items = [
        make_item(id=1, work_item_type="User Story", state="Active", title="Sign in"),
        make_item(id=2, work_item_type="Product Backlog Item", state="New", title="Search"),
        make_item(id=3, work_item_type="Task", state="Active", title="Implement"),
        make_item(id=4, work_item_type="User Story", state="Active", title="Sign out"),
    ]
    stories = user_stories(items)
    assert [item.id for item in stories] == [1, 2, 4]
    assert story_status_counts(items) == [("Active", 2), ("New", 1)]
    figure = status_cycle(items)
    assert figure is not None
    assert figure.data[0].textinfo == "none"
    assert list(figure.data[0].labels) == ["Active · 2", "New · 1"]
    assert list(figure.data[0].values) == [2, 1]


def test_resource_cycle_uses_recorded_estimates_only():
    rows = [
        _row("Ada", 5),
        _row("Bea", None),
        _row("Cam", 0),
    ]
    assert resource_estimates(rows) == [("Ada", 5), ("Cam", 0)]
    figure = effort_cycle(rows)
    assert figure is not None
    assert list(figure.data[0].labels) == ["Ada · 5"]
    assert list(figure.data[0].values) == [5]


def test_cycle_colors_are_unique_for_every_slice():
    rows = [_row(f"Person {index}", float(index + 1)) for index in range(9)]
    figure = effort_cycle(rows)
    colors = list(figure.data[0].marker.colors)
    assert len(colors) == 9
    assert len(set(colors)) == 9


def _row(name: str, estimate: float | None) -> WorkloadRow:
    return WorkloadRow(
        assignee=name,
        assigned_count=1,
        completed_count=0,
        incomplete_count=1,
        original_estimate=estimate,
        completed_work=None,
        remaining_work=None,
        capacity_hours=None,
        remaining_capacity_hours=None,
        utilization=None,
        note="",
        over_allocated=None,
    )
