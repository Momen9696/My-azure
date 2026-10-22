"""Plotly figures for the dashboard."""

from __future__ import annotations

from datetime import date

import plotly.graph_objects as go

from models.work_item import WorkItem
from services.workload_service import WorkloadRow


def _layout(title: str) -> dict:
    return {
        "title": {"text": title, "x": 0, "font": {"size": 16, "color": "#FAFAFA"}},
        "font": {"color": "#FAFAFA"},
        "margin": {"l": 40, "r": 20, "t": 48, "b": 40},
        "height": 360,
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "xaxis": {"gridcolor": "#334155", "zerolinecolor": "#334155"},
        "yaxis": {"gridcolor": "#334155", "zerolinecolor": "#334155"},
    }


STORY_TYPES = {"user story", "product backlog item", "requirement"}
_CYCLE_COLORS = ["#4DA3FF", "#7C5CFF", "#3DDC97", "#F5C16C", "#FF7A90", "#5ED0E8", "#C084FC", "#94A3B8"]


def user_stories(items: list[WorkItem]) -> list[WorkItem]:
    return [item for item in items if item.work_item_type.casefold() in STORY_TYPES]


def story_status_counts(items: list[WorkItem]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for item in user_stories(items):
        status = item.state or "Unknown"
        counts[status] = counts.get(status, 0) + 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0].casefold()))


def resource_estimates(rows: list[WorkloadRow]) -> list[tuple[str, float]]:
    recorded = [(row.assignee, row.original_estimate) for row in rows if row.original_estimate is not None]
    return sorted(recorded, key=lambda pair: (-pair[1], pair[0].casefold()))


def status_cycle(items: list[WorkItem]) -> go.Figure | None:
    counts = story_status_counts(items)
    if not counts:
        return None
    return _cycle(
        [label for label, _ in counts],
        [count for _, count in counts],
        "User stories by current status",
    )


def effort_cycle(rows: list[WorkloadRow]) -> go.Figure | None:
    recorded = [(name, hours) for name, hours in resource_estimates(rows) if hours > 0]
    if not recorded:
        return None
    return _cycle(
        [name for name, _ in recorded],
        [hours for _, hours in recorded],
        "Resources by estimated effort",
    )


def _cycle(labels: list[str], values: list[float], title: str) -> go.Figure:
    figure = go.Figure(
        data=[
            go.Pie(
                labels=labels,
                values=values,
                hole=0.62,
                sort=False,
                marker={"colors": [_CYCLE_COLORS[index % len(_CYCLE_COLORS)] for index in range(len(labels))]},
                textinfo="label+value",
                textfont={"color": "#FAFAFA"},
            )
        ]
    )
    figure.update_layout(**_layout(title), showlegend=True)
    return figure


def distribution_chart(items: list[WorkItem], attribute: str, title: str) -> go.Figure | None:
    counts: dict[str, int] = {}
    for item in items:
        label = getattr(item, attribute) or "Unknown"
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return None
    labels = list(counts.keys())
    values = [counts[label] for label in labels]
    figure = go.Figure(data=[go.Bar(x=labels, y=values, marker_color="#4DA3FF")])
    figure.update_layout(**_layout(title))
    figure.update_yaxes(title_text="Work items", rangemode="tozero")
    return figure


def completion_by_assignee(rows: list[WorkloadRow]) -> go.Figure | None:
    visible = [row for row in rows if row.assigned_count]
    if not visible:
        return None
    figure = go.Figure(
        data=[
            go.Bar(name="Completed", x=[row.assignee for row in visible], y=[row.completed_count for row in visible]),
            go.Bar(name="Incomplete", x=[row.assignee for row in visible], y=[row.incomplete_count for row in visible]),
        ]
    )
    figure.update_layout(barmode="stack", **_layout("Completion by assignee (item count)"))
    figure.update_yaxes(title_text="Work items", rangemode="tozero")
    return figure


def progress_chart(series: list[tuple[date, int]] | None) -> go.Figure | None:
    if not series:
        return None
    figure = go.Figure(
        data=[
            go.Scatter(
                x=[day.isoformat() for day, _ in series],
                y=[count for _, count in series],
                mode="lines+markers",
                line={"color": "#4DA3FF"},
                name="Cumulative completed",
            )
        ]
    )
    figure.update_layout(**_layout("Cumulative completed items"))
    figure.update_yaxes(title_text="Completed items still in this sprint", rangemode="tozero")
    return figure
