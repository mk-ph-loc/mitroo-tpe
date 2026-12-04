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

from app.db.models import Asset, Category, Location
from app.domain.enums import AssetStatus
from app.domain.obsolescence import Assessment, Rules, applies_to, assess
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


# ── R03: ανά μοντέλο ──

NO_MODEL_TITLE = "(χωρίς μοντέλο)"


def report_by_model(session: Session, params: ReportParams) -> GroupedReport:
    """R03: ομάδες ανά μοντέλο (π.χ. «22× LENOVO IDEAPAD S10E»), οι μεγαλύτερες πρώτες."""
    rows = _rows(session, params)
    sections: dict[str, Section] = {}
    for r in rows:
        key = r.model_key or NO_MODEL_TITLE
        sections.setdefault(key, Section(key, key)).rows.append(r)
    ordered = sorted(sections.values(), key=lambda s: (-s.count, sort_key(s.title)))
    for section in ordered:
        section.title = f"{section.count}× {section.key}"
        section.rows.sort(key=lambda r: (r.location_sort, sort_key(r.code)))
    return GroupedReport(
        "R03",
        "Εξοπλισμός ανά μοντέλο",
        "Μοντέλο",
        [_CODE, _DESC, _LOC, _STATUS, _QTY],
        ordered,
        _criteria(session, params),
    )


# ── R04: πίνακας χώρος × κατηγορία ──


@dataclass
class Pivot:
    code: str
    title: str
    source: str
    rows: list[str]
    cols: list[str]
    cells: dict[tuple[str, str], int]
    criteria: list[tuple[str, str]]

    def cell(self, row: str, col: str) -> int:
        return self.cells.get((row, col), 0)

    def row_total(self, row: str) -> int:
        return sum(self.cell(row, c) for c in self.cols)

    def col_total(self, col: str) -> int:
        return sum(self.cell(r, col) for r in self.rows)

    @property
    def total(self) -> int:
        return sum(self.cells.values())


def pivot_location_category(
    session: Session, params: ReportParams, snapshot_id: int | None = None
) -> Pivot:
    """R04: πλήθος ειδών ανά χώρο (γραμμές) και κατηγορία (στήλες).

    Πηγή: το τρέχον μητρώο (με τα φίλτρα) ή μια απογραφή — τότε οι κατηγορίες βγαίνουν
    από τις περιγραφές με τους κανόνες της βάσης και τα φίλτρα χώρου/κατηγορίας/κατάστασης
    δεν εφαρμόζονται (η απογραφή είναι ό,τι καταγράφηκε).
    """
    from app.db.models import Snapshot, SnapshotItem
    from app.services.asset_create import db_categorizer

    counts: Counter[tuple[str, str]] = Counter()
    location_order = {
        loc.official_name: (loc.sort, sort_key(loc.official_name))
        for loc in session.scalars(select(Location))
    }
    if snapshot_id is None:
        source = "Τρέχον μητρώο"
        for r in _rows(session, params):
            counts[(r.location or NO_LOCATION, r.category or NO_CATEGORY)] += 1
        criteria = _criteria(session, params)
    else:
        snapshot = session.get(Snapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("Άγνωστη απογραφή")
        source = f"Απογραφή {snapshot.inventory_no} / {snapshot.inventory_date:%d/%m/%Y}"
        categorizer = db_categorizer(session)
        stmt = select(SnapshotItem).where(SnapshotItem.snapshot_id == snapshot_id)
        if not params.with_subitems:
            stmt = stmt.where(SnapshotItem.parent_kt_code.is_(None))
        for item in session.scalars(stmt):
            counts[
                (item.location_name or NO_LOCATION, categorizer.categorize(item.description))
            ] += 1
        criteria = [("Με υποστοιχεία", "Ναι")] if params.with_subitems else []
    rows = sorted({r for r, _ in counts}, key=lambda n: location_order.get(n, (10**9, sort_key(n))))
    cols = sorted({c for _, c in counts}, key=sort_key)
    return Pivot("R04", "Πίνακας χώρος × κατηγορία", source, rows, cols, dict(counts), criteria)


def export_pivot(pivot: Pivot, generated_at: str) -> Export:
    columns = [Column("Χώρος", 28)] + [
        Column(c, max(8, min(18, len(c) + 2)), "int") for c in pivot.cols
    ]
    columns.append(Column("Σύνολο", 10, "int"))
    rows: list[list[Cell]] = [
        [r, *(pivot.cell(r, c) for c in pivot.cols), pivot.row_total(r)] for r in pivot.rows
    ]
    rows.append(["Σύνολο", *(pivot.col_total(c) for c in pivot.cols), pivot.total])
    criteria = [
        ("Αναφορά", f"{pivot.code} — {pivot.title}"),
        ("Πηγή", pivot.source),
        ("Εξαγωγή", generated_at),
        ("Είδη", str(pivot.total)),
        *pivot.criteria,
    ]
    return Export(main=Sheet(pivot.code, columns, rows), criteria=criteria)


# ── R07: απαρχαιωμένα / πλάνο αναβάθμισης ──

OBSOLESCENCE_KEY = "reports.r07.rules"
SECTION_REPLACE = "Προς αντικατάσταση"
SECTION_UPGRADE = "Προς αναβάθμιση"
SECTION_UNKNOWN = "Χωρίς στοιχεία συστατικών"


def load_rules(session: Session) -> Rules:
    from app.db.models import Setting

    row = session.get(Setting, OBSOLESCENCE_KEY)
    return Rules.from_json(row.value_json if row else None)


def save_rules(session: Session, rules: Rules) -> None:
    """Αποθήκευση κανόνων R07 (+ audit_log). Δεν κάνει commit."""
    from app.db.models import AuditLog, Setting

    row = session.get(Setting, OBSOLESCENCE_KEY)
    before = row.value_json if row else None
    if row is None:
        row = Setting(key=OBSOLESCENCE_KEY)
        session.add(row)
    row.value_json = rules.to_json()
    session.add(
        AuditLog(
            entity="setting",
            entity_id=OBSOLESCENCE_KEY,
            action="update",
            before_json=before,
            after_json=rules.to_json(),
        )
    )
    session.flush()


def report_obsolete(session: Session, params: ReportParams, current_year: int) -> GroupedReport:
    """R07: μηχανήματα των κατηγοριών των κανόνων — αντικατάσταση / αναβάθμιση / χωρίς στοιχεία."""
    rules = load_rules(session)
    rows = [r for r in _rows(session, params) if applies_to(rules, r.category)]
    years = dict(
        session.execute(
            select(Asset.id, Asset.acquired_year).where(Asset.id.in_([r.id for r in rows]))
        ).all()
    )
    assessments: dict[int, Assessment] = {
        r.id: assess(rules, r.summary, r.os, years.get(r.id), current_year) for r in rows
    }
    sections = {
        key: Section(key, key) for key in (SECTION_REPLACE, SECTION_UPGRADE, SECTION_UNKNOWN)
    }
    for r in rows:
        a = assessments[r.id]
        no_data = r.summary.os_family is None and r.summary.ram_gb is None and r.summary.cpu is None
        if a.replace:
            sections[SECTION_REPLACE].rows.append(r)
        elif a.obsolete:
            sections[SECTION_UPGRADE].rows.append(r)
        elif no_data:
            sections[SECTION_UNKNOWN].rows.append(r)
    for section in sections.values():
        section.rows.sort(key=lambda r: (r.location_sort, sort_key(r.code)))

    def reasons(r: AssetRow) -> Cell:
        return "; ".join(f.text for f in assessments[r.id].findings) or "—"

    def advice(r: AssetRow) -> Cell:
        return assessments[r.id].recommendation or "Καταγραφή συστατικών"

    columns = [
        _CODE,
        _DESC,
        _LOC,
        _OS,
        ReportColumn(
            "RAM (GB)", 9, lambda r: r.summary.ram_gb if r.summary.ram_gb is not None else ""
        ),
        ReportColumn("Λόγοι", 40, reasons),
        ReportColumn("Πρόταση", 34, advice),
    ]
    criteria = _criteria(session, params) + [
        ("Κατηγορίες", ", ".join(rules.categories) or "όλες"),
        ("Απαρχαιωμένα ΛΣ", ", ".join(rules.obsolete_os)),
        ("Ελάχιστη RAM", f"{rules.min_ram_gb:g} GB"),
        ("Ελάχιστος δίσκος", f"{rules.min_disk_gb:g} GB"),
        ("Παλιοί επεξεργαστές", ", ".join(rules.cpu_patterns)),
        ("Μέγιστη ηλικία", f"{rules.max_age_years} έτη" if rules.max_age_years else "—"),
    ]
    return GroupedReport(
        "R07",
        "Απαρχαιωμένα / πλάνο αναβάθμισης",
        "Πρόταση",
        columns,
        [s for s in sections.values() if s.rows],
        criteria,
    )
