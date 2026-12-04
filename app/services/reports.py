"""Έτοιμες αναφορές (FR-REP-01, docs/05 §2): R01 ανά χώρο, R02 ανά κατηγορία.

Βασίζονται στις γραμμές της λίστας ειδών (`all_rows`) — ίδια λογική φίλτρων/ελληνικής
ταξινόμησης — με επιλογή **πολλών** χώρων/κατηγοριών/καταστάσεων. Κάθε αναφορά εξάγεται
σε XLSX/CSV με τον κοινό εξαγωγέα (ADR-0012).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Category, Location
from app.domain.enums import AssetStatus
from app.domain.text import sort_key
from app.exporters.table import Cell, Column, ColumnKind, Export, Sheet
from app.services.assets import NO_CATEGORY, NO_LOCATION, AssetQuery, AssetRow, all_rows


@dataclass(frozen=True)
class ReportParams:
    location_ids: frozenset[int] = frozenset()
    category_ids: frozenset[int] = frozenset()
    statuses: frozenset[str] = frozenset()
    with_subitems: bool = False

    @classmethod
    def build(
        cls,
        locations: Iterable[str] = (),
        categories: Iterable[str] = (),
        statuses: Iterable[str] = (),
        with_subitems: bool = False,
    ) -> ReportParams:
        """Από τιμές φόρμας (άκυρες αγνοούνται)."""
        return cls(
            frozenset(int(v) for v in locations if str(v).isdigit()),
            frozenset(int(v) for v in categories if str(v).isdigit()),
            frozenset(v for v in statuses if v in AssetStatus.values()),
            with_subitems,
        )


@dataclass
class Section:
    key: str
    title: str
    rows: list[AssetRow] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def quantity(self) -> int:
        return sum(r.quantity for r in self.rows)

    @property
    def by_status(self) -> list[tuple[str, int]]:
        counts = Counter(r.status_label for r in self.rows)
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


@dataclass(frozen=True)
class ReportColumn:
    header: str
    width: int
    value: Callable[[AssetRow], Cell]
    kind: ColumnKind = "text"


@dataclass
class GroupedReport:
    code: str
    title: str
    group_label: str
    columns: list[ReportColumn]
    sections: list[Section]
    criteria: list[tuple[str, str]]

    @property
    def total(self) -> int:
        return sum(s.count for s in self.sections)

    @property
    def quantity(self) -> int:
        return sum(s.quantity for s in self.sections)


_CODE = ReportColumn("Κωδικός", 12, lambda r: r.code)
_DESC = ReportColumn("Περιγραφή", 50, lambda r: r.description)
_CAT = ReportColumn("Κατηγορία", 22, lambda r: r.category)
_LOC = ReportColumn("Χώρος", 26, lambda r: r.location)
_STATUS = ReportColumn("Κατάσταση", 16, lambda r: r.status_label)
_OS = ReportColumn("ΛΣ", 16, lambda r: r.os if r.summary.os_family else "")
_QTY = ReportColumn("Ποσότητα", 10, lambda r: r.quantity, "int")


def _rows(session: Session, params: ReportParams) -> list[AssetRow]:
    rows = all_rows(session, AssetQuery(with_subitems=params.with_subitems))
    if params.location_ids:
        rows = [r for r in rows if r.location_id in params.location_ids]
    if params.category_ids:
        rows = [r for r in rows if r.category_id in params.category_ids]
    if params.statuses:
        rows = [r for r in rows if r.status in params.statuses]
    return rows


def _criteria(session: Session, params: ReportParams) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if params.location_ids:
        names = session.scalars(
            select(Location.official_name).where(Location.id.in_(params.location_ids))
        )
        out.append(("Χώροι", ", ".join(sorted(names, key=sort_key))))
    if params.category_ids:
        names = session.scalars(select(Category.name).where(Category.id.in_(params.category_ids)))
        out.append(("Κατηγορίες", ", ".join(sorted(names, key=sort_key))))
    if params.statuses:
        labels = [s.label for s in AssetStatus if s.value in params.statuses]
        out.append(("Καταστάσεις", ", ".join(labels)))
    if params.with_subitems:
        out.append(("Με υποστοιχεία", "Ναι"))
    return out


def report_by_location(session: Session, params: ReportParams) -> GroupedReport:
    """R01: εξοπλισμός ανά χώρο (σειρά χώρων· μέσα σε κάθε χώρο κατά κατηγορία, κωδικό)."""
    rows = _rows(session, params)
    sections: dict[int | None, Section] = {}
    locations = session.scalars(select(Location).order_by(Location.sort)).all()
    for loc in sorted(locations, key=lambda x: (x.sort, sort_key(x.official_name))):
        if params.location_ids and loc.id in params.location_ids:
            sections[loc.id] = Section(str(loc.id), loc.official_name)  # και κενός, αν επιλέχθηκε
    for r in rows:
        sections.setdefault(
            r.location_id, Section(str(r.location_id or ""), r.location or NO_LOCATION)
        ).rows.append(r)
    order: dict[int | None, tuple[int, tuple[tuple[int, int | str], ...]]] = {
        loc.id: (loc.sort, sort_key(loc.official_name)) for loc in locations
    }
    ordered = sorted(sections.items(), key=lambda kv: order.get(kv[0], (10**9, ())))
    for _, section in ordered:
        section.rows.sort(key=lambda r: (sort_key(r.category), sort_key(r.code)))
    return GroupedReport(
        "R01",
        "Εξοπλισμός ανά χώρο",
        "Χώρος",
        [_CODE, _DESC, _CAT, _STATUS, _OS, _QTY],
        [s for _, s in ordered],
        _criteria(session, params),
    )


def report_by_category(session: Session, params: ReportParams) -> GroupedReport:
    """R02: εξοπλισμός ανά κατηγορία (ελληνική σειρά· μέσα σε κάθε κατηγορία κατά χώρο, κωδικό)."""
    rows = _rows(session, params)
    sections: dict[int | None, Section] = {}
    for r in rows:
        sections.setdefault(
            r.category_id, Section(str(r.category_id or ""), r.category or NO_CATEGORY)
        ).rows.append(r)
    ordered = sorted(sections.values(), key=lambda s: sort_key(s.title))
    for section in ordered:
        section.rows.sort(key=lambda r: (r.location_sort, sort_key(r.location), sort_key(r.code)))
    return GroupedReport(
        "R02",
        "Εξοπλισμός ανά κατηγορία",
        "Κατηγορία",
        [_CODE, _DESC, _LOC, _STATUS, _OS, _QTY],
        ordered,
        _criteria(session, params),
    )


def export_grouped(report: GroupedReport, generated_at: str) -> Export:
    """Κύριο φύλλο: όλες οι γραμμές με στήλη ομάδας· φύλλο «Σύνοψη»· φύλλο «Κριτήρια»."""
    columns = [Column(report.group_label, 26)] + [
        Column(c.header, c.width, c.kind) for c in report.columns
    ]
    rows: list[list[Cell]] = [
        [s.title, *(c.value(r) for c in report.columns)] for s in report.sections for r in s.rows
    ]
    summary_rows: list[list[Cell]] = [[s.title, s.count, s.quantity] for s in report.sections]
    summary_rows.append(["Σύνολο", report.total, report.quantity])
    summary = Sheet(
        "Σύνοψη",
        [Column(report.group_label, 34), Column("Είδη", 10, "int"), Column("Ποσότητα", 10, "int")],
        summary_rows,
    )
    criteria = [
        ("Αναφορά", f"{report.code} — {report.title}"),
        ("Εξαγωγή", generated_at),
        ("Είδη", str(report.total)),
        *report.criteria,
    ]
    return Export(main=Sheet(report.code, columns, rows), extra=[summary], criteria=criteria)
