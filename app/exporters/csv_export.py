"""Εξαγωγή σε CSV (FR-REP-03) — ανοίγει σωστά στο ελληνικό Excel με διπλό κλικ.

UTF-8 με BOM (αλλιώς το Excel δείχνει τα ελληνικά ως «Î•…»), διαχωριστικό `;` (το ελληνικό
Excel έχει «,» ως υποδιαστολή και `;` ως διαχωριστικό λίστας), γραμμές CRLF.
Κελιά που μοιάζουν με τύπο παίρνουν μπροστά απόστροφο (CSV injection).
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime

from app.exporters.table import Cell, Export, is_formula_like

DELIMITER = ";"
BOM = "﻿"


def _text(value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, float):
        return f"{value:g}".replace(".", ",")
    text = str(value)
    return "'" + text if isinstance(value, str) and is_formula_like(text) else text


def to_csv(export: Export) -> bytes:
    """Μόνο το κύριο φύλλο (τα πρόσθετα φύλλα/κριτήρια υπάρχουν μόνο στο XLSX)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\r\n")
    writer.writerow([c.header for c in export.main.columns])
    for row in export.main.rows:
        writer.writerow([_text(v) for v in row])
    return (BOM + buffer.getvalue()).encode("utf-8")
