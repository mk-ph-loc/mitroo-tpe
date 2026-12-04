"""Δυναμική αναφορά (FR-REP-02, M3-T04): φίλτρα της λίστας + επιλογή στηλών + ομαδοποίηση,
με αποθήκευση ως «αγαπημένη» (στο `setting`, χωρίς νέο πίνακα — ένας χρήστης).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog, Setting
from app.domain.fields import FieldError, optional_text
from app.exporters.table import Cell, Column, ColumnKind, Export, Sheet
from app.services.assets import AssetQuery, AssetRow, _group, all_rows, describe_query

SAVED_KEY = "reports.saved"
MAX_SAVED = 50


@dataclass(frozen=True)
class ColumnDef:
    key: str
    header: str
    width: int
    get: Callable[[AssetRow], Cell]
    kind: ColumnKind = "text"


def _num(value: float | None) -> Cell:
    return value if value is not None else ""


COLUMNS: dict[str, ColumnDef] = {
    c.key: c
    for c in (
        ColumnDef("code", "Κωδικός", 12, lambda r: r.code),
        ColumnDef("description", "Περιγραφή", 50, lambda r: r.description),
        ColumnDef("category", "Κατηγορία", 22, lambda r: r.category),
        ColumnDef("location", "Χώρος", 26, lambda r: r.location),
        ColumnDef("status", "Κατάσταση", 16, lambda r: r.status_label),
        ColumnDef("quantity", "Ποσότητα", 10, lambda r: r.quantity, "int"),
        ColumnDef("model", "Μοντέλο", 30, lambda r: r.model_key),
        ColumnDef("serial", "Σειριακός", 18, lambda r: r.serial),
        ColumnDef("os", "ΛΣ", 16, lambda r: r.os if r.summary.os_family else ""),
        ColumnDef("cpu", "Επεξεργαστής", 30, lambda r: r.summary.cpu or ""),
        ColumnDef("ram", "RAM (GB)", 9, lambda r: _num(r.summary.ram_gb), "int"),
        ColumnDef("disk", "Δίσκος (GB)", 10, lambda r: _num(r.summary.disk_gb), "int"),
        ColumnDef("hostname", "Hostname", 18, lambda r: r.hostname),
        ColumnDef("ip", "IP", 16, lambda r: r.ip),
        ColumnDef("mac", "MAC", 18, lambda r: r.mac),
        ColumnDef("switch_port", "Θύρα switch", 12, lambda r: r.switch_port),
        ColumnDef("acquired_year", "Έτος", 8, lambda r: _num(r.acquired_year), "int"),
        ColumnDef("funding", "Χρηματοδότηση", 24, lambda r: r.funding),
        ColumnDef("warranty_until", "Εγγύηση έως", 12, lambda r: r.warranty_until, "date"),
        ColumnDef("tags", "Ετικέτες", 20, lambda r: r.tags),
        ColumnDef("notes", "Σημειώσεις", 40, lambda r: r.notes),
        ColumnDef("parent", "Υποστοιχείο του", 14, lambda r: r.parent_code or ""),
    )
}
DEFAULT_COLUMNS = ("code", "description", "category", "location", "status", "quantity")


def parse_columns(keys: Iterable[str]) -> list[ColumnDef]:
    """Επιλεγμένες στήλες στη σειρά του καταλόγου· καμία έγκυρη → προεπιλογή."""
    wanted = set(keys)
    chosen = [c for k, c in COLUMNS.items() if k in wanted]
    return chosen or [COLUMNS[k] for k in DEFAULT_COLUMNS]


@dataclass(frozen=True)
class CustomResult:
    columns: list[ColumnDef]
    rows: list[AssetRow]
    groups: list[Any]
    criteria: list[tuple[str, str]]


def build(session: Session, query: AssetQuery, columns: list[ColumnDef]) -> CustomResult:
    query = query.normalized()
    rows = all_rows(session, query)
    return CustomResult(columns, rows, _group(rows, query.group), describe_query(session, query))


def export_custom(
    result: CustomResult, generated_at: str, title: str = "Δυναμική αναφορά"
) -> Export:
    columns = [Column(c.header, c.width, c.kind) for c in result.columns]
    rows: list[list[Cell]] = [[c.get(r) for c in result.columns] for r in result.rows]
    extra = []
    if result.groups:
        group_rows: list[list[Cell]] = [[g.label, g.count, g.quantity] for g in result.groups]
        extra.append(
            Sheet(
                "Ομάδες",
                [Column("Ομάδα", 40), Column("Είδη", 10, "int"), Column("Ποσότητα", 10, "int")],
                group_rows,
            )
        )
    criteria = [
        ("Αναφορά", title),
        ("Εξαγωγή", generated_at),
        ("Είδη", str(len(result.rows))),
        *result.criteria,
    ]
    return Export(main=Sheet("Αναφορά", columns, rows), extra=extra, criteria=criteria)


# ── Αποθηκευμένες ──


@dataclass(frozen=True)
class SavedReport:
    id: int
    name: str
    query: str  # query string της σελίδας (φίλτρα, στήλες, ομαδοποίηση)
    created: str

    @property
    def url(self) -> str:
        return "/reports/custom" + (f"?{self.query}" if self.query else "")


class SavedReportError(ValueError):
    pass


def _load(session: Session) -> list[dict[str, Any]]:
    row = session.get(Setting, SAVED_KEY)
    data = row.value_json if row else None
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _store(
    session: Session, items: list[dict[str, Any]], action: str, detail: dict[str, Any]
) -> None:
    row = session.get(Setting, SAVED_KEY)
    if row is None:
        row = Setting(key=SAVED_KEY)
        session.add(row)
    row.value_json = items
    session.add(AuditLog(entity="setting", entity_id=SAVED_KEY, action=action, after_json=detail))
    session.flush()


def list_saved(session: Session) -> list[SavedReport]:
    out = []
    for d in _load(session):
        try:
            out.append(
                SavedReport(
                    int(d["id"]), str(d["name"]), str(d.get("query", "")), str(d.get("created", ""))
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda s: s.name.casefold())


def save_report(session: Session, name: str | None, query: str) -> SavedReport:
    """Νέα αποθηκευμένη αναφορά (ίδιο όνομα → αντικατάσταση). Δεν κάνει commit."""
    try:
        clean_name = optional_text(name, 80)
    except FieldError as exc:
        raise SavedReportError(f"Όνομα: {exc}") from exc
    if not clean_name:
        raise SavedReportError("Δώστε όνομα για την αναφορά.")
    items = _load(session)
    items = [d for d in items if str(d.get("name", "")).casefold() != clean_name.casefold()]
    if len(items) >= MAX_SAVED:
        raise SavedReportError(f"Έως {MAX_SAVED} αποθηκευμένες αναφορές.")
    new_id = max((int(d.get("id", 0)) for d in items), default=0) + 1
    created = datetime.now(UTC).isoformat(timespec="seconds")
    stored_query = query[:2000]
    record: dict[str, Any] = {
        "id": new_id,
        "name": clean_name,
        "query": stored_query,
        "created": created,
    }
    items.append(record)
    _store(session, items, "create", record)
    return SavedReport(new_id, clean_name, stored_query, created)


def delete_saved(session: Session, report_id: int) -> None:
    items = _load(session)
    remaining = [d for d in items if int(d.get("id", 0)) != report_id]
    if len(remaining) == len(items):
        raise SavedReportError("Η αναφορά δεν βρέθηκε.")
    _store(session, remaining, "delete", {"id": report_id})
