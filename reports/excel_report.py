"""Multi-sheet Excel export."""

from __future__ import annotations

from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font

from models.sprint import SprintSnapshot
from reports.rows import (
    capacity_rows,
    definition_rows,
    executive_rows,
    history_rows,
    risk_rows,
    work_item_rows,
    workload_rows,
)
from services.analysis import SprintAnalysis


def build_excel(snapshot: SprintSnapshot, analysis: SprintAnalysis, zone: ZoneInfo, secrets: list[str] | None = None) -> bytes:
    hidden = [secret for secret in (secrets or []) if secret]
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Executive Summary"
    _write_pairs(summary, executive_rows(snapshot, analysis, zone, hidden))
    _append_definitions(summary)

    _write_records(workbook.create_sheet("Work Items"), work_item_rows(analysis.items, zone, hidden))
    _write_records(workbook.create_sheet("Team Workload"), workload_rows(analysis, hidden))
    _write_records(workbook.create_sheet("Team Capacity"), capacity_rows(snapshot.members, hidden))
    _write_records(workbook.create_sheet("Lifecycle History"), history_rows(analysis.items, zone, hidden))
    _write_records(workbook.create_sheet("Risks and Data Quality"), risk_rows(analysis, hidden))

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_pairs(worksheet, rows: list[tuple[str, object]]) -> None:
    worksheet.append(["Metric", "Value"])
    worksheet["A1"].font = Font(bold=True)
    worksheet["B1"].font = Font(bold=True)
    for label, value in rows:
        worksheet.append([label, value])
    worksheet.auto_filter.ref = "A1:B1"
    worksheet.column_dimensions["A"].width = 36
    worksheet.column_dimensions["B"].width = 88
    worksheet.freeze_panes = "A2"


def _append_definitions(worksheet) -> None:
    worksheet.append([])
    worksheet.append(["Metric definition", "Meaning"])
    for name, meaning in definition_rows():
        worksheet.append([name, meaning])


def _write_records(worksheet, rows: list[dict[str, object]]) -> None:
    headers = list(rows[0].keys()) if rows else ["Message"]
    worksheet.append(headers)
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
    if not rows:
        worksheet.append(["No data for this section."])
    for row in rows:
        worksheet.append([row.get(header) for header in headers])
    if headers:
        worksheet.auto_filter.ref = worksheet.dimensions
        worksheet.freeze_panes = "A2"
        for column in worksheet.columns:
            worksheet.column_dimensions[column[0].column_letter].width = 24
