"""Plotly figures for the dashboard."""

from __future__ import annotations

from datetime import date

import plotly.graph_objects as go

from models.work_item import WorkItem
from services.workload_service import WorkloadRow


def _layout(title: str) -> dict:
    return {
        "title": {"text": title, "x": 0, "font": {"size": 16}},
        "margin": {"l": 40, "r": 20, "t": 48, "b": 40},
        "height": 360,
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
    }


def distribution_chart(items: list[WorkItem], attribute: str, title: str) -> go.Figure | None:
    counts: dict[str, int] = {}
    for item in items:
        label = getattr(item, attribute) or "Unknown"
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return None
    labels = list(counts.keys())
    values = [counts[label] for label in labels]
    figure = go.Figure(data=[go.Bar(x=labels, y=values, marker_color="#0F6CBD")])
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
                line={"color": "#0F6CBD"},
                name="Cumulative completed",
            )
        ]
    )
    figure.update_layout(**_layout("Cumulative completed items"))
    figure.update_yaxes(title_text="Completed items still in this sprint", rangemode="tozero")
    return figure
