"""Plotly figures for the dashboard."""

from __future__ import annotations

from datetime import date

import plotly.graph_objects as go

from models.work_item import WorkItem
from services.workload_service import WorkloadRow


_CHART_FONT = "Source Sans 3, Segoe UI, sans-serif"
_INK = "#E7EEF8"
_GRID = "#243049"
_ACCENT = "#6EA8FF"
_DEEP = "#3D6FBF"


def _layout(title: str) -> dict:
    return {
        "title": {"text": title, "x": 0, "font": {"family": _CHART_FONT, "size": 18, "color": _INK}},
        "font": {"family": _CHART_FONT, "color": _INK, "size": 14},
        "margin": {"l": 40, "r": 20, "t": 48, "b": 40},
        "height": 360,
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "xaxis": {"gridcolor": _GRID, "zerolinecolor": _GRID},
        "yaxis": {"gridcolor": _GRID, "zerolinecolor": _GRID},
    }


STORY_TYPES = {"user story", "product backlog item", "requirement"}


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
    """Donut with names only in the legend.

    Drawing names on the slices overlaps once a sprint has more than a few
    people, and a side-by-side column is too narrow for that legend.
    """
    legend_labels = [f"{label} · {_number(value)}" for label, value in zip(labels, values)]
    height = max(420, 72 + len(labels) * 28)
    figure = go.Figure(
        data=[
            go.Pie(
                labels=legend_labels,
                values=values,
                hole=0.58,
                sort=False,
                direction="clockwise",
                textinfo="none",
                hovertemplate="%{label}<extra></extra>",
                marker={
                    "colors": _distinct_colors(len(labels)),
                    "line": {"color": "#0B1220", "width": 2},
                },
                domain={"x": [0.0, 0.42], "y": [0.08, 0.92]},
            )
        ]
    )
    figure.update_layout(
        title={"text": title, "x": 0, "font": {"family": _CHART_FONT, "size": 18, "color": _INK}},
        font={"family": _CHART_FONT, "color": _INK, "size": 14},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        height=height,
        margin={"l": 8, "r": 8, "t": 52, "b": 8},
        showlegend=True,
        legend={
            "orientation": "v",
            "x": 0.48,
            "y": 0.5,
            "xanchor": "left",
            "yanchor": "middle",
            "font": {"family": _CHART_FONT, "size": 14, "color": _INK},
            "bgcolor": "rgba(0,0,0,0)",
            "itemsizing": "constant",
        },
    )
    return figure


def _distinct_colors(count: int) -> list[str]:
    """One hue per slice so a long team does not reuse a color."""
    colors: list[str] = []
    for index in range(count):
        span = max(count - 1, 1)
        hue = 204 + (index * 32 / span)
        lightness = 0.46 + (index % 3) * 0.1
        saturation = 0.42 + (index % 2) * 0.16
        colors.append(_hsl_hex(hue, saturation, lightness))
    return colors


def _hsl_hex(hue: float, saturation: float, lightness: float) -> str:
    chroma = (1 - abs(2 * lightness - 1)) * saturation
    sector = hue / 60
    x = chroma * (1 - abs(sector % 2 - 1))
    match = lightness - chroma / 2
    if sector < 1:
        red, green, blue = chroma, x, 0.0
    elif sector < 2:
        red, green, blue = x, chroma, 0.0
    elif sector < 3:
        red, green, blue = 0.0, chroma, x
    elif sector < 4:
        red, green, blue = 0.0, x, chroma
    elif sector < 5:
        red, green, blue = x, 0.0, chroma
    else:
        red, green, blue = chroma, 0.0, x

    def channel(value: float) -> int:
        return round((value + match) * 255)

    return f"#{channel(red):02X}{channel(green):02X}{channel(blue):02X}"


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


def distribution_chart(items: list[WorkItem], attribute: str, title: str) -> go.Figure | None:
    counts: dict[str, int] = {}
    for item in items:
        label = getattr(item, attribute) or "Unknown"
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return None
    labels = list(counts.keys())
    values = [counts[label] for label in labels]
    figure = go.Figure(data=[go.Bar(x=labels, y=values, marker_color=_ACCENT)])
    figure.update_layout(**_layout(title))
    figure.update_yaxes(title_text="Work items", rangemode="tozero")
    return figure


def completion_by_assignee(rows: list[WorkloadRow]) -> go.Figure | None:
    visible = [row for row in rows if row.assigned_count]
    if not visible:
        return None
    figure = go.Figure(
        data=[
            go.Bar(
                name="Completed",
                x=[row.assignee for row in visible],
                y=[row.completed_count for row in visible],
                marker_color=_ACCENT,
            ),
            go.Bar(
                name="Incomplete",
                x=[row.assignee for row in visible],
                y=[row.incomplete_count for row in visible],
                marker_color=_DEEP,
            ),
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
                line={"color": _ACCENT, "width": 3},
                name="Cumulative completed",
            )
        ]
    )
    figure.update_layout(**_layout("Cumulative completed items"))
    figure.update_yaxes(title_text="Completed items still in this sprint", rangemode="tozero")
    return figure
