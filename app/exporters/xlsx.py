"""Εξαγωγή σε XLSX με openpyxl (ADR-0006, FR-REP-03)."""

from __future__ import annotations

import io
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.cell.cell import TYPE_STRING, Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.exporters.table import Export, Sheet

HEADER_FONT = Font(bold=True)
HEADER_FILL = PatternFill("solid", fgColor="E6E6E6")
MAX_TITLE = 31  # όριο του Excel για όνομα φύλλου
_BAD_TITLE_CHARS = str.maketrans({c: "-" for c in "[]:*?/\\"})


def safe_title(title: str) -> str:
    return title.translate(_BAD_TITLE_CHARS)[:MAX_TITLE] or "Φύλλο"


def _set_text(cell: Cell, value: str) -> None:
    """Ρητά κείμενο: ένα «=…» από την απογραφή δεν γίνεται ποτέ τύπος (formula injection)."""
    cell.value = value
    cell.data_type = TYPE_STRING


def _fill(ws: Worksheet, sheet: Sheet) -> None:
    ws.title = safe_title(sheet.title)
    for c, column in enumerate(sheet.columns, start=1):
        cell = ws.cell(row=1, column=c)
        _set_text(cell, column.header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
    for r, row in enumerate(sheet.rows, start=2):
        for c, (value, column) in enumerate(zip(row, sheet.columns, strict=True), start=1):
            cell = ws.cell(row=r, column=c)
            if isinstance(value, str):
                _set_text(cell, value)
            else:
                cell.value = value
            if column.kind == "date" and isinstance(value, datetime):
                has_time = (value.hour, value.minute) != (0, 0)
                cell.number_format = "DD/MM/YYYY HH:MM" if has_time else "DD/MM/YYYY"
            elif column.kind == "date" and isinstance(value, date):
                cell.number_format = "DD/MM/YYYY"
    for c, column in enumerate(sheet.columns, start=1):
        ws.column_dimensions[get_column_letter(c)].width = column.width
    ws.freeze_panes = "A2"
    if sheet.rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(sheet.columns))}{len(sheet.rows) + 1}"


def to_xlsx(export: Export) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    _fill(ws, export.main)
    for sheet in export.extra:
        _fill(wb.create_sheet(), sheet)
    if export.criteria:
        meta = wb.create_sheet(safe_title(export.criteria_title))
        for key, value in export.criteria:
            row = meta.max_row + 1 if meta.max_row > 1 or meta["A1"].value else 1
            _set_text(meta.cell(row=row, column=1), key)
            meta.cell(row=row, column=1).font = HEADER_FONT
            _set_text(meta.cell(row=row, column=2), value)
        meta.column_dimensions["A"].width = 28
        meta.column_dimensions["B"].width = 60
        for row in meta.iter_rows():
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
