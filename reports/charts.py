"""Self-contained SVG charts for the printable HTML report."""

from __future__ import annotations

from datetime import date

from markupsafe import escape


def bar_chart_svg(title: str, pairs: list[tuple[str, float]]) -> str:
    if not pairs:
        return ""
    width = 680
    row_height = 28
    label_width = 180
    height = 32 + len(pairs) * row_height
    maximum = max(value for _, value in pairs) or 1
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" role="img">',
        f'<title>{escape(title)}</title>',
        f'<text x="0" y="16" font-family="Segoe UI, sans-serif" font-size="14">{escape(title)}</text>',
    ]
    for index, (label, value) in enumerate(pairs):
        y = 28 + index * row_height
        bar_width = max(0, int((width - label_width - 70) * (value / maximum)))
        parts.append(
            f'<text x="0" y="{y + 16}" font-family="Segoe UI, sans-serif" font-size="12">{escape(label)}</text>'
        )
        parts.append(f'<rect x="{label_width}" y="{y}" width="{bar_width}" height="18" fill="#0F6CBD"></rect>')
        parts.append(
            f'<text x="{label_width + bar_width + 8}" y="{y + 14}" font-family="Segoe UI, sans-serif" font-size="12">{escape(_number(value))}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def line_chart_svg(title: str, series: list[tuple[date, int]]) -> str:
    if not series:
        return ""
    width = 680
    height = 220
    left = 36
    top = 28
    plot_width = width - left - 16
    plot_height = height - top - 28
    maximum = max(value for _, value in series) or 1
    points: list[str] = []
    last = len(series) - 1 or 1
    for index, (_, value) in enumerate(series):
        x = left + (plot_width * index / last)
        y = top + plot_height - (plot_height * value / maximum)
        points.append(f"{x:.1f},{y:.1f}")
    start_label = series[0][0].isoformat()
    end_label = series[-1][0].isoformat()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" role="img">'
        f"<title>{escape(title)}</title>"
        f'<text x="0" y="16" font-family="Segoe UI, sans-serif" font-size="14">{escape(title)}</text>'
        f'<polyline fill="none" stroke="#0F6CBD" stroke-width="2" points="{" ".join(points)}"></polyline>'
        f'<text x="{left}" y="{height - 8}" font-family="Segoe UI, sans-serif" font-size="11">{escape(start_label)}</text>'
        f'<text x="{width - 90}" y="{height - 8}" font-family="Segoe UI, sans-serif" font-size="11">{escape(end_label)}</text>'
        "</svg>"
    )


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.1f}"
