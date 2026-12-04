"""Απογραφή από CSV/XLSX με αντιστοίχιση στηλών (FR-INV-02, M4-T03).

Διαβάζει πίνακα (πρώτη γραμμή = κεφαλίδες), μαντεύει ποια στήλη είναι ποιο πεδίο από το όνομά
της (ο χρήστης μπορεί να το αλλάξει) και επιστρέφει το ίδιο `ParsedInventory` με τον importer
PDF — ώστε προεπισκόπηση/οριστικοποίηση να είναι κοινές. Διαβάζει και τις εξαγωγές της ίδιας
της εφαρμογής (Κωδικός, Περιγραφή, Χώρος, Κατάσταση, Ποσότητα…).
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from app.domain.codes import InvalidCodeError, normalize_kt_code
from app.domain.text import clean, search_key
from app.importers.pdf_ktimatologio import (
    ParsedInventory,
    ParsedItem,
    ParsedSubitem,
    ParseError,
    Quality,
)

MAX_ROWS = 20000

# πεδίο → συνώνυμα κεφαλίδων (συγκρίνονται χωρίς τόνους/πεζά/κενά στα άκρα)
FIELDS: dict[str, tuple[str, ...]] = {
    "code": (
        "κωδικος",
        "κωδικος κτ",
        "κωδ. κτημ.",
        "κωδ κτημ",
        "κτ",
        "kt",
        "code",
        "κωδικος κτηματολογιου",
    ),
    "description": ("περιγραφη", "description", "ειδος", "περιγραφη ειδους"),
    "location": ("χωρος", "τοποθεσια", "location", "αιθουσα"),
    "quantity": ("ποσοτητα", "ποσ.", "ποσ", "quantity", "τεμαχια"),
    "status": ("κατασταση", "status"),
    "comment": ("σχολια", "ελεγχος/σχολια", "ελεγχος", "παρατηρησεις", "comment"),
    "components": ("συστατικα", "components"),
    "parent": ("υποστοιχειο του", "γονικο", "parent"),
}
FIELD_LABELS = {
    "code": "Κωδικός ΚΤ",
    "description": "Περιγραφή",
    "location": "Χώρος",
    "quantity": "Ποσότητα",
    "status": "Κατάσταση",
    "comment": "Σχόλια",
    "components": "Συστατικά",
    "parent": "Υποστοιχείο του",
}
REQUIRED = ("code", "description", "location")


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[str]]


def read_csv(data: bytes) -> Table:
    """CSV σε UTF-8 (με/χωρίς BOM) ή Windows-1253· διαχωριστικό `;`, `,` ή tab (αυτόματα)."""
    for encoding in ("utf-8-sig", "cp1253"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover — το cp1253 δέχεται σχεδόν τα πάντα
        raise ParseError("Άγνωστη κωδικοποίηση κειμένου.")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";"
    rows = [[clean(c) for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return _table(rows)


def read_xlsx(data: bytes) -> Table:
    """Πρώτο φύλλο XLSX (τιμές, όχι τύποι)."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # zipfile/openpyxl σηκώνουν διάφορα
        raise ParseError("Το αρχείο δεν είναι έγκυρο XLSX.") from exc
    try:
        ws = wb.worksheets[0]
        rows = [
            [
                ""
                if v is None
                else clean(str(int(v)) if isinstance(v, float) and v.is_integer() else str(v))
                for v in row
            ]
            for row in ws.iter_rows(values_only=True)
        ]
    finally:
        wb.close()
    return _table(rows)


def read_table(filename: str, data: bytes) -> Table:
    if data.startswith(b"PK\x03\x04") or filename.lower().endswith((".xlsx", ".xlsm")):
        return read_xlsx(data)
    return read_csv(data)


def _table(rows: list[list[str]]) -> Table:
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        raise ParseError("Το αρχείο είναι κενό.")
    if len(rows) - 1 > MAX_ROWS:
        raise ParseError(f"Έως {MAX_ROWS} γραμμές.")
    headers = rows[0]
    width = len(headers)
    body = [(r + [""] * width)[:width] for r in rows[1:]]
    return Table(headers, body)


def guess_mapping(headers: list[str]) -> dict[str, int]:
    """Πεδίο → δείκτης στήλης από τα ονόματα των κεφαλίδων (πρώτη αντιστοίχιση κερδίζει)."""
    keys = [search_key(h).strip(" :") for h in headers]
    mapping: dict[str, int] = {}
    for field_name, synonyms in FIELDS.items():
        wanted = {search_key(s) for s in synonyms}  # ίδια κανονικοποίηση (π.χ. τελικό ς → σ)
        for idx, key in enumerate(keys):
            if key in wanted and idx not in mapping.values():
                mapping[field_name] = idx
                break
    return mapping


def parse_mapping(form: Mapping[str, str], width: int) -> dict[str, int]:
    """Αντιστοίχιση από φόρμα (`map_<πεδίο>` = δείκτης ή κενό)."""
    mapping: dict[str, int] = {}
    for field_name in FIELDS:
        raw = form.get(f"map_{field_name}", "")
        if raw.isdigit() and int(raw) < width:
            mapping[field_name] = int(raw)
    return mapping


def parse_table(
    table: Table,
    mapping: Mapping[str, int],
    inventory_no: str,
    inventory_date: date,
    school: str = "",
) -> ParsedInventory:
    """Γραμμές του πίνακα → `ParsedInventory` (υποστοιχεία κάτω από τον γονέα τους)."""
    missing = [FIELD_LABELS[f] for f in REQUIRED if f not in mapping]
    if missing:
        raise ParseError("Λείπει αντιστοίχιση για: " + ", ".join(missing))
    if not clean(inventory_no):
        raise ParseError("Δώστε αριθμό απογραφής.")

    def cell(row: list[str], name: str) -> str:
        idx = mapping.get(name)
        return row[idx] if idx is not None and idx < len(row) else ""

    items: dict[str, ParsedItem] = {}
    pending_subs: list[tuple[str, str, str, int]] = []  # (code, desc, parent, line)
    problems: list[str] = []
    codes_seen = 0
    for line_no, row in enumerate(table.rows, start=2):
        raw_code = cell(row, "code")
        if not raw_code:
            continue
        codes_seen += 1
        try:
            code = normalize_kt_code(raw_code)
        except InvalidCodeError:
            problems.append(f"Γραμμή {line_no}: μη έγκυρος κωδικός «{raw_code}»")
            continue
        if code in items or any(s[0] == code for s in pending_subs):
            problems.append(f"Γραμμή {line_no}: διπλός κωδικός {code}")
            continue
        description = cell(row, "description")
        if not description:
            problems.append(f"Γραμμή {line_no}: {code} χωρίς περιγραφή")
            continue
        parent_raw = cell(row, "parent")
        if parent_raw:
            try:
                pending_subs.append((code, description, normalize_kt_code(parent_raw), line_no))
            except InvalidCodeError:
                problems.append(f"Γραμμή {line_no}: μη έγκυρος γονικός κωδικός «{parent_raw}»")
            continue
        qty_raw = cell(row, "quantity")
        try:
            quantity = int(float(qty_raw.replace(",", "."))) if qty_raw else 1
        except ValueError:
            problems.append(f"Γραμμή {line_no}: μη έγκυρη ποσότητα «{qty_raw}» — θεωρήθηκε 1")
            quantity = 1
        components = [
            c.strip() for c in cell(row, "components").replace(";", "|").split("|") if c.strip()
        ]
        items[code] = ParsedItem(
            code=code,
            description=description,
            quantity=max(1, quantity),
            location=cell(row, "location") or None,
            status_text=cell(row, "status"),
            comment_text=cell(row, "comment"),
            components=components,
        )
    for code, description, parent, line_no in pending_subs:
        if parent in items:
            items[parent].subitems.append(ParsedSubitem(code, description))
        else:
            problems.append(
                f"Γραμμή {line_no}: το γονικό {parent} του {code} δεν υπάρχει στο αρχείο"
            )
    if not items:
        raise ParseError("Δεν βρέθηκε καμία έγκυρη γραμμή με κωδικό ΚΤ.")
    parsed_items = list(items.values())
    parsed_count = len(parsed_items) + sum(len(i.subitems) for i in parsed_items)
    quality = Quality(
        codes_in_text=codes_seen,
        codes_parsed=parsed_count,
        unparsed_lines=problems,
        per_location=Counter(i.location or "" for i in parsed_items),
        without_location=sum(1 for i in parsed_items if not i.location),
    )
    return ParsedInventory(clean(inventory_no), inventory_date, school, parsed_items, quality)
