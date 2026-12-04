"""Δίκτυο: σαρώσεις LAN και αναφορά R11 (M6-T05, FR-TEC-05).

Ροή: ανέβασμα αρχείου σάρωσης → `importers.lan_scan.parse_scan` → αποθήκευση `lan_scan` με
τις συσκευές και **αντιστοίχιση** με είδη (πρώτα MAC, μετά hostname, τέλος IP) →
προεπισκόπηση με προτεινόμενες αλλαγές (IP / hostname / MAC) → ο χρήστης επιλέγει τι θα
εφαρμοστεί, ή συνδέει χειροκίνητα άγνωστες συσκευές με κωδικό είδους → οι αλλαγές γράφονται
μέσω `asset_edit.apply_edit` (ίδιο `event` `edited` + `audit_log` με τη φόρμα επεξεργασίας).
Η σάρωση μένει ως καταγραφή «ποιες συσκευές φάνηκαν πότε» (R11: τελευταία εμφάνιση).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, AuditLog, LanScan, LanScanRow, Location
from app.domain.enums import AssetStatus
from app.domain.fields import FieldError, optional_text, parse_date
from app.domain.text import sort_key
from app.exporters.table import Cell, Column, Export, Sheet
from app.importers.lan_scan import ParsedScan

NOTE_MAX = 300
NETWORK_FIELDS = ("ip", "hostname", "mac")
FIELD_LABELS = {"ip": "IP", "hostname": "Hostname", "mac": "MAC"}
MATCH_LABELS = {
    "mac": "MAC",
    "hostname": "Hostname",
    "ip": "IP (αδύναμη)",
    "manual": "Χειροκίνητα",
}
_GONE = (AssetStatus.DISPOSED.value,)


class NetworkError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def _audit(session: Session, scan: LanScan, action: str, **data: Any) -> None:
    session.add(AuditLog(entity="lan_scan", entity_id=str(scan.id), action=action, **data))


# ── αντιστοίχιση ──


@dataclass
class _Index:
    by_mac: dict[str, Asset]
    by_hostname: dict[str, Asset]
    by_ip: dict[str, Asset]

    @classmethod
    def build(cls, session: Session) -> _Index:
        assets = session.scalars(
            select(Asset).where(
                Asset.status.not_in(_GONE),
                (Asset.mac.is_not(None)) | (Asset.hostname.is_not(None)) | (Asset.ip.is_not(None)),
            )
        ).all()
        return cls(
            by_mac={a.mac: a for a in assets if a.mac},
            by_hostname={a.hostname.lower(): a for a in assets if a.hostname},
            by_ip={a.ip: a for a in assets if a.ip},
        )

    def match(self, row: LanScanRow) -> tuple[Asset | None, str | None]:
        if row.mac and row.mac in self.by_mac:
            return self.by_mac[row.mac], "mac"
        if row.hostname and row.hostname.lower() in self.by_hostname:
            return self.by_hostname[row.hostname.lower()], "hostname"
        if row.ip and row.ip in self.by_ip:
            return self.by_ip[row.ip], "ip"
        return None, None


def create_scan(
    session: Session,
    parsed: ParsedScan,
    filename: str,
    form: Mapping[str, str],
) -> LanScan:
    """Αποθήκευση σάρωσης σε προεπισκόπηση, με αυτόματη αντιστοίχιση."""
    try:
        scanned_on = parse_date(form.get("scanned_on"))
        note = optional_text(form.get("note"), NOTE_MAX)
    except FieldError as exc:
        raise NetworkError(str(exc), "scanned_on") from None
    loc = (form.get("location") or "").strip()
    location = session.get(Location, int(loc)) if loc.isdigit() else None
    if loc and location is None:
        raise NetworkError("Άγνωστος χώρος.", "location")
    scan = LanScan(
        filename=(filename or "σάρωση")[:200],
        source=parsed.source,
        location=location,
        scanned_on=scanned_on,
        note=note,
    )
    index = _Index.build(session)
    for item in parsed.rows:
        row = LanScanRow(
            ip=item.ip,
            mac=item.mac,
            hostname=(item.hostname or None) and item.hostname[:100],
            vendor=(item.vendor or None) and item.vendor[:200],
            alive=item.alive,
            comment=(item.comment or None) and item.comment[:300],
        )
        asset, how = index.match(row)
        row.asset, row.match = asset, how
        scan.rows.append(row)
    session.add(scan)
    session.flush()
    _audit(
        session,
        scan,
        "create",
        after_json={
            "filename": scan.filename,
            "source": scan.source,
            "devices": len(scan.rows),
            "matched": sum(1 for r in scan.rows if r.asset),
        },
    )
    return scan


def get_scan(session: Session, scan_id: int) -> LanScan | None:
    return session.scalar(
        select(LanScan)
        .where(LanScan.id == scan_id)
        .options(
            selectinload(LanScan.rows).selectinload(LanScanRow.asset).selectinload(Asset.location)
        )
    )


def list_scans(session: Session) -> list[LanScan]:
    return list(
        session.scalars(
            select(LanScan).options(selectinload(LanScan.rows)).order_by(LanScan.created_at.desc())
        )
    )


def delete_scan(session: Session, scan: LanScan) -> None:
    _audit(session, scan, "delete", before_json={"filename": scan.filename})
    session.delete(scan)
    session.flush()


# ── προτάσεις ──


@dataclass(frozen=True)
class FieldChange:
    field: str
    old: str | None
    new: str
    conflict: str = ""  # π.χ. «χρησιμοποιείται από ΚΤ-…» — τότε δεν προτείνεται

    @property
    def label(self) -> str:
        return FIELD_LABELS[self.field]

    @property
    def key(self) -> str:
        return self.field


@dataclass(frozen=True)
class RowProposal:
    row: LanScanRow
    changes: list[FieldChange]

    @property
    def asset(self) -> Asset | None:
        return self.row.asset

    @property
    def applicable(self) -> list[FieldChange]:
        return [c for c in self.changes if not c.conflict]


def _owner(session: Session, name: str, value: str, own_id: int) -> Asset | None:
    column = getattr(Asset, name)
    found = session.scalar(select(Asset).where(column == value, Asset.id != own_id))
    return found


def field_changes(session: Session, row: LanScanRow, asset: Asset) -> list[FieldChange]:
    """Τι θα άλλαζε στο είδος από τη γραμμή (μόνο πεδία με τιμή στη σάρωση)."""
    changes: list[FieldChange] = []
    for name in NETWORK_FIELDS:
        new = getattr(row, name)
        old = getattr(asset, name)
        if not new or new == old:
            continue
        conflict = ""
        if name in ("mac", "hostname"):
            other = _owner(session, name, new, asset.id)
            if other is not None:
                conflict = f"χρησιμοποιείται από {other.code}"
        changes.append(FieldChange(name, old, new, conflict))
    return changes


def proposals(session: Session, scan: LanScan) -> list[RowProposal]:
    return [
        RowProposal(row, field_changes(session, row, row.asset) if row.asset else [])
        for row in scan.rows
    ]


@dataclass
class ScanSummary:
    total: int
    matched: int
    with_changes: int
    unknown: int
    dead: int
    random_macs: int
    by_match: dict[str, int] = field(default_factory=dict)


def summarize(props: Sequence[RowProposal]) -> ScanSummary:
    by_match: dict[str, int] = {}
    for p in props:
        if p.row.match:
            by_match[p.row.match] = by_match.get(p.row.match, 0) + 1
    return ScanSummary(
        total=len(props),
        matched=sum(1 for p in props if p.asset),
        with_changes=sum(1 for p in props if p.applicable),
        unknown=sum(1 for p in props if not p.asset),
        dead=sum(1 for p in props if p.row.alive is False),
        random_macs=sum(1 for p in props if is_random_mac(p.row.mac)),
        by_match=by_match,
    )


def is_random_mac(mac: str | None) -> bool:
    return bool(mac) and len(mac or "") > 1 and (mac or "  ")[1] in "26AE"


# ── εφαρμογή ──


@dataclass
class ApplyReport:
    assets: int = 0
    changes: int = 0
    linked: int = 0
    errors: list[str] = field(default_factory=list)


def _resolve_code(session: Session, raw: str) -> Asset | None:
    from app.services.assets import normalize_code

    code = normalize_code(raw)
    if code is None:
        return None
    return session.scalar(select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code)))


def apply_scan(
    session: Session, scan: LanScan, selected: Sequence[str], form: Mapping[str, str]
) -> ApplyReport:
    """Εφαρμόζει τις επιλεγμένες αλλαγές.

    `selected`: τιμές «<row id>:<πεδίο>» (checkbox ανά πρόταση). `form["code_<row id>"]`:
    χειροκίνητη σύνδεση άγνωστης συσκευής με είδος (εφαρμόζονται όλα τα διαθέσιμα πεδία).
    Συγκρούσεις μοναδικότητας (MAC/hostname σε άλλο είδος) αναφέρονται και παραλείπονται.
    """
    from app.services.asset_edit import apply_edit

    wanted: dict[int, set[str]] = {}
    for item in selected:
        row_id, _, name = item.partition(":")
        if row_id.isdigit() and name in NETWORK_FIELDS:
            wanted.setdefault(int(row_id), set()).add(name)
    report = ApplyReport()
    touched: set[int] = set()
    for row in scan.rows:
        raw_code = (form.get(f"code_{row.id}") or "").strip()
        if row.asset is None and raw_code:
            asset = _resolve_code(session, raw_code)
            if asset is None:
                report.errors.append(f"{row.ip or row.mac}: άγνωστος κωδικός «{raw_code}».")
                continue
            row.asset, row.match = asset, "manual"
            wanted[row.id] = set(NETWORK_FIELDS)
            report.linked += 1
        names = wanted.get(row.id)
        if not names or row.asset is None:
            continue
        values: dict[str, Any] = {}
        for change in field_changes(session, row, row.asset):
            if change.field not in names:
                continue
            if change.conflict:
                report.errors.append(
                    f"{row.asset.code}: {change.label} {change.new} — {change.conflict}."
                )
                continue
            values[change.field] = change.new
        if not values:
            continue
        done = apply_edit(session, row.asset, values, None)
        session.flush()
        row.applied = True
        report.changes += len(done)
        touched.add(row.asset.id)
    report.assets = len(touched)
    scan.state = "applied"
    scan.applied_at = datetime.now(UTC)
    session.flush()
    _audit(
        session,
        scan,
        "apply",
        after_json={
            "assets": report.assets,
            "changes": report.changes,
            "linked": report.linked,
            "errors": len(report.errors),
        },
    )
    return report


# ── R11: δίκτυο ──


@dataclass(frozen=True)
class NetRow:
    asset: Asset
    last_seen: date | None
    last_ip: str | None  # IP της τελευταίας εμφάνισης, αν διαφέρει από την καταχωρισμένη

    @property
    def seat(self) -> str:
        return self.asset.seat.label if self.asset.seat is not None else ""


@dataclass
class NetworkReport:
    location: Location | None
    rows: list[NetRow]
    latest_scan: LanScan | None
    unknown: list[LanScanRow]  # συσκευές της τελευταίας σάρωσης χωρίς αντιστοίχιση

    @property
    def duplicate_ips(self) -> set[str]:
        seen: dict[str, int] = {}
        for r in self.rows:
            if r.asset.ip:
                seen[r.asset.ip] = seen.get(r.asset.ip, 0) + 1
        return {ip for ip, n in seen.items() if n > 1}


def _scan_day(scan: LanScan) -> date:
    return scan.scanned_on or scan.created_at.date()


def build_r11(session: Session, location_id: int | None) -> NetworkReport:
    """Είδη με στοιχεία δικτύου (ή που εμφανίστηκαν σε σάρωση), κατά χώρο και θέση."""
    location = session.get(Location, location_id) if location_id else None
    scans = list_scans(session)
    last: dict[int, tuple[date, str | None]] = {}
    for scan in reversed(scans):  # παλαιότερη → νεότερη: η νεότερη υπερισχύει
        day = _scan_day(scan)
        for row in scan.rows:
            if row.matched_asset_id and row.alive is not False:
                prev = last.get(row.matched_asset_id)
                if prev is None or day >= prev[0]:
                    last[row.matched_asset_id] = (day, row.ip)
    stmt = (
        select(Asset)
        .where(Asset.status.not_in(_GONE))
        .options(selectinload(Asset.seat), selectinload(Asset.location))
    )
    if location is not None:
        stmt = stmt.where(Asset.location_id == location.id)
    rows: list[NetRow] = []
    for asset in session.scalars(stmt):
        has_net = any((asset.hostname, asset.ip, asset.mac, asset.switch_port))
        if not has_net and asset.id not in last:
            continue
        seen = last.get(asset.id)
        rows.append(
            NetRow(
                asset,
                seen[0] if seen else None,
                seen[1] if seen and seen[1] != asset.ip else None,
            )
        )

    def key(r: NetRow) -> tuple[Any, ...]:
        a = r.asset
        return (
            a.location.sort if a.location else 0,
            sort_key(a.location.official_name if a.location else ""),
            a.seat.sort if a.seat else 10**6,
            a.code,
        )

    rows.sort(key=key)
    latest = scans[0] if scans else None
    unknown: list[LanScanRow] = []
    if latest is not None and (location is None or latest.location_id in (None, location.id)):
        unknown = [r for r in latest.rows if r.matched_asset_id is None]
    return NetworkReport(location, rows, latest, unknown)


def export_r11(report: NetworkReport, generated_at: str) -> Export:
    main = Sheet(
        "Δίκτυο",
        [
            Column("Κωδικός", 12),
            Column("Περιγραφή", 34),
            Column("Χώρος", 26),
            Column("Θέση", 8),
            Column("Hostname", 20),
            Column("IP", 16),
            Column("MAC", 19),
            Column("Θύρα switch", 12),
            Column("Τελευταία εμφάνιση", 14, "date"),
            Column("IP σάρωσης", 16),
        ],
        [
            [
                r.asset.code,
                r.asset.description,
                r.asset.location.official_name if r.asset.location else "",
                r.seat,
                r.asset.hostname or "",
                r.asset.ip or "",
                r.asset.mac or "",
                r.asset.switch_port or "",
                r.last_seen,
                r.last_ip or "",
            ]
            for r in report.rows
        ],
    )
    unknown_rows: list[list[Cell]] = [
        [
            u.ip or "",
            u.mac or "",
            u.hostname or "",
            u.vendor or "",
            "όχι" if u.alive is False else "ναι",
            "τυχαία/εικονική" if is_random_mac(u.mac) else "",
        ]
        for u in report.unknown
    ]
    unknown = Sheet(
        "Άγνωστες συσκευές",
        [
            Column("IP", 16),
            Column("MAC", 19),
            Column("Hostname", 22),
            Column("Κατασκευαστής", 26),
            Column("Ενεργή", 8),
            Column("Σημείωση", 18),
        ],
        unknown_rows,
    )
    criteria = [
        ("Εξαγωγή", generated_at),
        ("Χώρος", report.location.official_name if report.location else "όλοι"),
        ("Είδη", str(len(report.rows))),
    ]
    if report.latest_scan is not None:
        criteria.append(
            (
                "Τελευταία σάρωση",
                f"{_scan_day(report.latest_scan):%d/%m/%Y} ({report.latest_scan.filename})",
            )
        )
    return Export(main, [unknown], criteria)
