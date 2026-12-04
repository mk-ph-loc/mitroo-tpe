"""Αναφορές απογραφών (M4-T07): R05 σύγκριση απογραφών, R12 φύλλο ελέγχου ανά χώρο,
R13 αναφορά καμπάνιας (docs/05 §2)."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db.models import Asset, Campaign, CampaignCheck, Location, Snapshot
from app.domain.diff import KIND_ORDER, Change, ChangeKind, DiffResult, Row, diff
from app.domain.enums import AssetStatus, CheckResult, SnapshotState
from app.domain.text import sort_key
from app.exporters.table import Cell, Column, Export, Sheet
from app.services.campaigns import NO_LOCATION, progress
from app.services.inventory import has_status_column, snapshot_rows

# ── R05: σύγκριση δύο απογραφών ──


@dataclass
class SnapshotComparison:
    a: Snapshot
    b: Snapshot
    result: DiffResult
    compare_status: bool

    def groups(self) -> list[tuple[ChangeKind, list[Change]]]:
        return [(k, self.result.of_kind(k)) for k in KIND_ORDER if self.result.of_kind(k)]


def final_snapshots(session: Session) -> list[Snapshot]:
    return list(
        session.scalars(
            select(Snapshot)
            .where(Snapshot.state == SnapshotState.FINAL.value)
            .order_by(Snapshot.inventory_date.desc(), Snapshot.id.desc())
        )
    )


def compare_snapshots(session: Session, a_id: int, b_id: int) -> SnapshotComparison:
    """FR-INV-05/R05: Α (παλαιότερη) → Β. `LookupError` αν λείπει κάποια."""
    snaps = {
        s.id: s
        for s in session.scalars(
            select(Snapshot)
            .where(Snapshot.id.in_([a_id, b_id]))
            .options(selectinload(Snapshot.items))
        )
    }
    if a_id not in snaps or b_id not in snaps:
        raise LookupError("Άγνωστη απογραφή.")
    a, b = snaps[a_id], snaps[b_id]
    status = has_status_column(a) and has_status_column(b)
    return SnapshotComparison(
        a, b, diff(snapshot_rows(a), snapshot_rows(b), compare_status=status), status
    )


def _side(row: Row | None, status: bool) -> str:
    if row is None:
        return ""
    parts = [row.location or "—"]
    if row.quantity != 1:
        parts.append(f"×{row.quantity}")
    if status and row.status:
        parts.append(row.status)
    if row.parent:
        parts.append(f"υπό {row.parent}")
    return " · ".join(parts)


def _label(s: Snapshot) -> str:
    return f"{s.inventory_no} · {s.inventory_date:%d/%m/%Y}"


def export_comparison(cmp: SnapshotComparison, generated_at: str) -> Export:
    columns = [
        Column("Αλλαγή", 26),
        Column("Κωδικός", 12),
        Column("Περιγραφή", 45),
        Column(f"Α: {_label(cmp.a)}", 30),
        Column(f"Β: {_label(cmp.b)}", 30),
        Column("Συστατικά +", 30),
        Column("Συστατικά −", 30),
    ]
    rows: list[list[Cell]] = []
    for kind, changes in cmp.groups():
        for c in changes:
            row = c.after or c.before
            rows.append(
                [
                    kind.label,
                    c.code,
                    row.description if row else "",
                    _side(c.before, cmp.compare_status),
                    _side(c.after, cmp.compare_status),
                    ", ".join(c.components_added()),
                    ", ".join(c.components_removed()),
                ]
            )
    counts = cmp.result.counts()
    summary_rows: list[list[Cell]] = [[k.label, counts.get(k, 0)] for k in KIND_ORDER]
    summary_rows += [
        ["Αμετάβλητα", cmp.result.unchanged],
        ["Γραμμές Α", cmp.result.total_a],
        ["Γραμμές Β", cmp.result.total_b],
    ]
    summary = Sheet(
        "Σύνοψη",
        [Column("Ομάδα", 32), Column("Πλήθος", 10, "int")],
        summary_rows,
    )
    criteria = [
        ("Εξαγωγή", generated_at),
        ("Απογραφή Α", _label(cmp.a)),
        ("Απογραφή Β", _label(cmp.b)),
        ("Σύγκριση κατάστασης", "ναι" if cmp.compare_status else "όχι (λείπει στήλη)"),
    ]
    return Export(Sheet("Διαφορές", columns, rows), [summary], criteria)


# ── R12: φύλλο ελέγχου απογραφής ανά χώρο ──


@dataclass
class CheckSheet:
    location: Location | None
    assets: list[Asset] = field(default_factory=list)


def check_sheets(session: Session, location_ids: list[int]) -> list[CheckSheet]:
    """R12: ένα φύλλο ανά χώρο (ή όλους), ενεργά είδη, υποστοιχεία κάτω από τον γονέα τους."""
    locations = list(session.scalars(select(Location).where(Location.active.is_(True))))
    locations.sort(key=lambda loc: (loc.sort, sort_key(loc.official_name)))
    if location_ids:
        locations = [loc for loc in locations if loc.id in location_ids]
    assets = session.scalars(
        select(Asset)
        .where(Asset.status != AssetStatus.DISPOSED.value)
        .options(joinedload(Asset.parent), joinedload(Asset.category))
    ).unique()
    per: dict[int | None, list[Asset]] = {}
    for a in assets:
        per.setdefault(a.location_id, []).append(a)
    sheets = []
    for loc in locations:
        items = per.get(loc.id, [])
        items.sort(
            key=lambda a: (
                sort_key(a.category.name if a.category else "~"),
                a.parent.code if a.parent else a.code,
                a.parent is not None,
                a.code,
            )
        )
        sheets.append(CheckSheet(loc, items))
    return sheets


# ── R13: αναφορά καμπάνιας ──

RESULT_ORDER = (
    CheckResult.MISSING,
    CheckResult.ELSEWHERE,
    CheckResult.UNCHECKED,
    CheckResult.FOUND,
)


@dataclass
class CampaignReport:
    campaign: Campaign
    checks: list[CampaignCheck]
    progress_rows: list[tuple[str, int, int, int, dict[str, int]]]
    added: list[CampaignCheck]  # είδη που καταχωρίστηκαν κατά την καμπάνια
    status_changes: list[CampaignCheck]

    def of_result(self, result: CheckResult) -> list[CampaignCheck]:
        return [c for c in self.checks if c.result == result.value]


def campaign_report(session: Session, campaign: Campaign) -> CampaignReport:
    checks = list(
        session.scalars(
            select(CampaignCheck)
            .where(CampaignCheck.campaign_id == campaign.id)
            .options(
                joinedload(CampaignCheck.asset),
                joinedload(CampaignCheck.expected_location),
                joinedload(CampaignCheck.found_location),
            )
        ).unique()
    )
    order = {
        loc.id: (loc.sort, sort_key(loc.official_name)) for loc in session.scalars(select(Location))
    }
    checks.sort(
        key=lambda c: (order.get(c.expected_location_id or NO_LOCATION, (10**9, ())), c.asset.code)
    )
    prog = progress(session, campaign)
    rows = [(p.name, p.total, p.checked, p.percent, p.counts) for p in prog.locations]
    added = [c for c in checks if c.asset.created_at and c.asset.created_at >= campaign.started_at]
    changes = [c for c in checks if c.observed_status]
    return CampaignReport(campaign, checks, rows, added, changes)


def _check_row(c: CampaignCheck) -> list[Cell]:
    return [
        CheckResult(c.result).label,
        c.asset.code,
        c.asset.description,
        c.expected_location.official_name if c.expected_location else "",
        c.found_location.official_name if c.found_location else "",
        AssetStatus(c.observed_status).label if c.observed_status in AssetStatus.values() else "",
        c.comment or "",
    ]


def export_campaign(report: CampaignReport, generated_at: str) -> Export:
    columns = [
        Column("Αποτέλεσμα", 16),
        Column("Κωδικός", 12),
        Column("Περιγραφή", 45),
        Column("Αναμενόμενος χώρος", 26),
        Column("Βρέθηκε σε", 26),
        Column("Κατάσταση", 16),
        Column("Σχόλιο", 30),
    ]
    order = {r.value: n for n, r in enumerate(RESULT_ORDER)}
    rows = [_check_row(c) for c in sorted(report.checks, key=lambda c: order[c.result])]
    per_loc = Sheet(
        "Ανά χώρο",
        [
            Column("Χώρος", 30),
            Column("Είδη", 8, "int"),
            Column("Ελέγχθηκαν", 10, "int"),
            Column("%", 6, "int"),
            Column("Βρέθηκαν", 10, "int"),
            Column("Δεν βρέθηκαν", 12, "int"),
            Column("Αλλού", 8, "int"),
        ],
        [
            [
                name,
                total,
                checked,
                pct,
                c.get("found", 0),
                c.get("missing", 0),
                c.get("elsewhere", 0),
            ]
            for name, total, checked, pct, c in report.progress_rows
        ],
    )
    camp = report.campaign
    criteria = [
        ("Εξαγωγή", generated_at),
        ("Καμπάνια", camp.name),
        ("Κατάσταση", "κλειστή" if camp.closed_at else "ανοιχτή"),
        ("Είδη", str(len(report.checks))),
        ("Νέα είδη κατά την καμπάνια", str(len(report.added))),
    ]
    return Export(Sheet("Έλεγχοι", columns, rows), [per_loc], criteria)
