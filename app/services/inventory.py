"""Απογραφές: προεπισκόπηση, σύγκριση, οριστικοποίηση, συγχρονισμός μητρώου (M4-T04).

Ροή Α (docs/04): αρχείο → `ParsedInventory` → `create_preview` (snapshot state=preview) →
σύγκριση με την τελευταία οριστική απογραφή **και** με το τρέχον μητρώο → `discard_preview`
ή `finalize` (state=final, αμετάβλητο — ADR-0003/0009) + συγχρονισμός του μητρώου με επιλογές.
Τα τοπικά πεδία (hostname, MAC, σημειώσεις, φωτογραφίες, τοπικά συστατικά) δεν αλλάζουν ποτέ.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db.base import utcnow
from app.db.models import (
    Asset,
    AuditLog,
    Category,
    Component,
    Event,
    Location,
    Snapshot,
    SnapshotItem,
)
from app.domain.components import parse_component
from app.domain.diff import ChangeKind, DiffResult, Row, diff, normalize_status
from app.domain.enums import (
    AssetStatus,
    ComponentOrigin,
    EventOrigin,
    EventType,
    SnapshotSource,
    SnapshotState,
)
from app.domain.model_key import extract_serial, model_key
from app.domain.text import clean
from app.importers.pdf_ktimatologio import ParsedInventory
from app.services.asset_create import db_categorizer


class InventoryError(ValueError):
    """Μη έγκυρη ενέργεια απογραφής (το μήνυμα εμφανίζεται στον χρήστη)."""


class DuplicateImportError(InventoryError):
    """Η ίδια απογραφή (αριθμός ή αρχείο) υπάρχει ήδη — η εισαγωγή απαιτεί επιβεβαίωση."""


# ── Γραμμές για σύγκριση ──

# Εκτός μητρώου για τη σύγκριση· αν ξαναεμφανιστούν στην απογραφή → «επανεμφάνιση».
GONE = (AssetStatus.DISPOSED.value, AssetStatus.MISSING.value)


def snapshot_rows(snapshot: Snapshot) -> list[Row]:
    return [
        Row(
            code=item.kt_code,
            description=item.description,
            location=item.location_name or "",
            quantity=item.quantity,
            status=item.status_text or "",
            components=tuple(item.components_json or ()),
            parent=item.parent_kt_code,
        )
        for item in snapshot.items
    ]


def registry_rows(session: Session) -> list[Row]:
    """Το τρέχον μητρώο ως γραμμές απογραφής: είδη με ΚΤ που δεν έχουν αποσυρθεί ή χαθεί.

    Επίσημα στοιχεία μόνο (περιγραφή, χώρος, ποσότητα, κατάσταση, επίσημα συστατικά, γονικό).
    """
    assets = session.scalars(
        select(Asset)
        .where(Asset.kt_code.is_not(None), Asset.status.not_in(GONE))
        .options(
            joinedload(Asset.location), joinedload(Asset.parent), selectinload(Asset.components)
        )
    ).unique()
    return [
        Row(
            code=a.kt_code or "",
            description=a.description,
            location=a.location.official_name if a.location else "",
            quantity=a.quantity,
            status=a.status,
            components=tuple(
                c.text for c in a.components if c.origin == ComponentOrigin.OFFICIAL.value
            ),
            parent=a.parent.kt_code if a.parent else None,
        )
        for a in assets
    ]


def has_status_column(snapshot: Snapshot) -> bool:
    return any(item.status_text for item in snapshot.items)


def latest_final(session: Session, exclude_id: int | None = None) -> Snapshot | None:
    stmt = select(Snapshot).where(Snapshot.state == SnapshotState.FINAL.value)
    if exclude_id is not None:
        stmt = stmt.where(Snapshot.id != exclude_id)
    return session.scalars(
        stmt.order_by(Snapshot.inventory_date.desc(), Snapshot.id.desc())
    ).first()


@dataclass
class Comparison:
    against_previous: DiffResult | None  # απογραφή B έναντι της προηγούμενης οριστικής
    previous: Snapshot | None
    against_registry: DiffResult  # τρέχον μητρώο (A) → απογραφή (B)
    local_assets: list[Asset]  # τοπικά (χωρίς ΚΤ) — «υποψήφια για καταχώριση»
    compare_status: bool


def compare(session: Session, snapshot: Snapshot) -> Comparison:
    """FR-INV-03: διαφορές μιας απογραφής από την προηγούμενη οριστική και από το μητρώο."""
    status = has_status_column(snapshot)
    rows = snapshot_rows(snapshot)
    previous = latest_final(session, exclude_id=snapshot.id)
    if previous is not None and previous.inventory_date > snapshot.inventory_date:
        previous = None  # δεν συγκρίνουμε με νεότερη
    against_previous = None
    if previous is not None:
        against_previous = diff(
            snapshot_rows(previous), rows, compare_status=status and has_status_column(previous)
        )
    local = list(
        session.scalars(
            select(Asset)
            .where(Asset.kt_code.is_(None), Asset.status != AssetStatus.DISPOSED.value)
            .options(joinedload(Asset.location))
            .order_by(Asset.local_code)
        )
    )
    return Comparison(
        against_previous=against_previous,
        previous=previous,
        against_registry=diff(registry_rows(session), rows, compare_status=status),
        local_assets=local,
        compare_status=status,
    )


# ── Προεπισκόπηση ──


def _row_hash(*parts: Any) -> str:
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()


def find_duplicates(session: Session, inventory_no: str, sha256: str | None) -> list[Snapshot]:
    stmt = select(Snapshot).where(Snapshot.inventory_no == inventory_no)
    found = list(session.scalars(stmt))
    if sha256:
        found += [
            s
            for s in session.scalars(select(Snapshot).where(Snapshot.source_sha256 == sha256))
            if s not in found
        ]
    return found


def create_preview(
    session: Session,
    parsed: ParsedInventory,
    source_type: SnapshotSource,
    filename: str | None,
    content: bytes | None,
    note: str | None = None,
    force: bool = False,
) -> Snapshot:
    """Νέα απογραφή σε προεπισκόπηση.

    Ίδιος αριθμός ή αρχείο → `DuplicateImportError` (εκτός αν `force`).
    """
    sha256 = hashlib.sha256(content).hexdigest() if content else None
    duplicates = find_duplicates(session, parsed.inventory_no, sha256)
    if duplicates and not force:
        names = ", ".join(
            f"{d.inventory_no}/{d.inventory_date:%d/%m/%Y} ({SnapshotState(d.state).label})"
            for d in duplicates
        )
        raise DuplicateImportError(
            f"Υπάρχει ήδη απογραφή με τον ίδιο αριθμό ή το ίδιο αρχείο: {names}."
        )
    snapshot = Snapshot(
        inventory_no=parsed.inventory_no,
        inventory_date=parsed.inventory_date,
        state=SnapshotState.PREVIEW.value,
        source_type=source_type.value,
        source_filename=(filename or "")[:300] or None,
        source_sha256=sha256,
        school_name=parsed.school or None,
        notes=clean(note) or None,
    )
    seen: set[str] = set()
    for item in parsed.items:
        for code in [item.code, *(s.code for s in item.subitems)]:
            if code in seen:
                raise InventoryError(f"Διπλός κωδικός στο αρχείο: {code}")
            seen.add(code)
        snapshot.items.append(
            SnapshotItem(
                kt_code=item.code,
                description=item.description_full,
                location_name=item.location,
                quantity=item.quantity,
                status_text=item.status_text or None,
                comment_text=item.comment_text or None,
                components_json=item.components or None,
                subitems_json=[
                    {"code": s.code, "description": s.description} for s in item.subitems
                ]
                or None,
                serial_candidate=item.serial_candidate or None,
                row_hash=_row_hash(
                    item.code,
                    item.description_full,
                    item.location,
                    item.quantity,
                    sorted(item.components),
                ),
            )
        )
        for sub in item.subitems:
            snapshot.items.append(
                SnapshotItem(
                    kt_code=sub.code,
                    description=sub.description,
                    location_name=item.location,
                    quantity=1,
                    parent_kt_code=item.code,
                    row_hash=_row_hash(sub.code, sub.description, item.location, 1, item.code),
                )
            )
    session.add(snapshot)
    session.flush()
    session.add(
        AuditLog(
            entity="snapshot",
            entity_id=str(snapshot.id),
            action="preview",
            after_json={
                "inventory_no": snapshot.inventory_no,
                "date": snapshot.inventory_date.isoformat(),
                "source": source_type.value,
                "filename": snapshot.source_filename,
                "sha256": sha256,
                "rows": len(snapshot.items),
                "forced": bool(duplicates),
                "quality": parsed.quality.lines(),
                "unparsed": parsed.quality.unparsed_lines[:50],
            },
        )
    )
    session.flush()
    return snapshot


def get_snapshot(session: Session, snapshot_id: int) -> Snapshot | None:
    return session.scalars(
        select(Snapshot).where(Snapshot.id == snapshot_id).options(selectinload(Snapshot.items))
    ).first()


def discard_preview(session: Session, snapshot: Snapshot) -> None:
    """Απόρριψη προεπισκόπησης (οι οριστικές δεν διαγράφονται ποτέ)."""
    if snapshot.state != SnapshotState.PREVIEW.value:
        raise InventoryError("Μόνο απογραφές σε προεπισκόπηση απορρίπτονται.")
    info = {"inventory_no": snapshot.inventory_no, "rows": len(snapshot.items)}
    session.execute(delete(SnapshotItem).where(SnapshotItem.snapshot_id == snapshot.id))
    session.delete(snapshot)
    session.add(
        AuditLog(entity="snapshot", entity_id=str(snapshot.id), action="discard", before_json=info)
    )
    session.flush()


# ── Οριστικοποίηση + συγχρονισμός ──

REMOVED_ACTIONS = {"missing": AssetStatus.MISSING, "disposed": AssetStatus.DISPOSED, "ignore": None}


@dataclass(frozen=True)
class SyncOptions:
    """Τι εφαρμόζεται στο μητρώο (docs/04 Ροή Α — επιλογές ανά ομάδα αλλαγών)."""

    add: bool = True
    move: bool = True
    describe: bool = True
    quantity: bool = True
    status: bool = True
    reparent: bool = True
    removed: str = "missing"  # missing | disposed | ignore
    # νέος ΚΤ → id τοπικού είδους (χωρίς ΚΤ) που είναι το ίδιο φυσικό αντικείμενο
    links: dict[str, int] = field(default_factory=dict)


@dataclass
class SyncReport:
    counts: dict[str, int] = field(default_factory=dict)
    new_locations: list[str] = field(default_factory=list)

    def bump(self, key: str) -> None:
        self.counts[key] = self.counts.get(key, 0) + 1


def _location(
    session: Session, name: str, cache: dict[str, Location], report: SyncReport
) -> Location | None:
    name = clean(name)
    if not name:
        return None
    if name not in cache:
        found = session.scalar(select(Location).where(Location.official_name == name))
        if found is None:
            top = session.scalar(select(func.max(Location.sort))) or 0
            found = Location(official_name=name, sort=top + 10)
            session.add(found)
            session.flush()
            report.new_locations.append(name)
        cache[name] = found
    return cache[name]


def registry_status(text: str | None) -> str:
    """Κατάσταση μητρώου από κείμενο απογραφής· άγνωστο κείμενο → «unknown»."""
    value = normalize_status(text)
    return value if value in AssetStatus.values() else AssetStatus.UNKNOWN.value


def _linked_local(session: Session, asset_id: int | None) -> Asset | None:
    if asset_id is None:
        return None
    asset = session.get(Asset, asset_id)
    if asset is None or asset.kt_code is not None:
        raise InventoryError("Η σύνδεση γίνεται μόνο με τοπικό είδος χωρίς ΚΤ.")
    return asset


def _event(asset: Asset, kind: EventType, data: dict[str, Any]) -> None:
    asset.events.append(Event(type=kind, origin=EventOrigin.IMPORT, data_json=data))


def finalize(session: Session, snapshot: Snapshot, options: SyncOptions) -> SyncReport:
    """FR-INV-04: οριστικοποίηση (αμετάβλητη από εδώ και πέρα) και συγχρονισμός του μητρώου."""
    if snapshot.state != SnapshotState.PREVIEW.value:
        raise InventoryError("Η απογραφή είναι ήδη οριστική.")
    if options.removed not in REMOVED_ACTIONS:
        raise InventoryError("Άγνωστη επιλογή για τα είδη που αφαιρέθηκαν.")
    comparison = compare(session, snapshot)
    result = comparison.against_registry
    items = {i.kt_code: i for i in snapshot.items}
    snapshot.state = SnapshotState.FINAL.value
    snapshot.finalized_at = utcnow()
    session.flush()  # από εδώ το snapshot είναι αμετάβλητο (triggers)

    report = SyncReport()
    locations: dict[str, Location] = {}
    assets = {
        a.kt_code: a for a in session.scalars(select(Asset).where(Asset.kt_code.is_not(None)))
    }
    categorizer = db_categorizer(session)
    base_info = {"snapshot_id": snapshot.id, "inventory_no": snapshot.inventory_no}
    category_ids = {c.name: c.id for c in session.scalars(select(Category))}

    def official_components(asset: Asset, texts: list[str]) -> None:
        for comp in [c for c in asset.components if c.origin == ComponentOrigin.OFFICIAL.value]:
            asset.components.remove(comp)
        start = max((c.ord for c in asset.components), default=-1) + 1
        for n, text in enumerate(texts):
            parsed = parse_component(text)
            asset.components.append(
                Component(
                    kind=parsed.kind.value,
                    text=text,
                    parsed_json=parsed.data or None,
                    origin=ComponentOrigin.OFFICIAL.value,
                    ord=start + n,
                )
            )

    for change in result.changes:
        item = items.get(change.code)
        asset = assets.get(change.code)
        if ChangeKind.ADDED in change.kinds and item is not None:
            if asset is not None:  # υπάρχει αλλά ήταν αποσυρμένο → επανεμφάνιση
                if options.status:
                    old = asset.status
                    asset.status = AssetStatus.UNKNOWN.value
                    asset.retired_at = None
                    _event(
                        asset,
                        EventType.STATUS,
                        {**base_info, "from": {"status": old}, "to": {"status": asset.status}},
                    )
                    report.bump("reappeared")
                continue
            local = _linked_local(session, options.links.get(change.code))
            if local is not None:
                old_code = local.code
                local.kt_code = item.kt_code
                local.description = item.description
                local.model_key = model_key(item.description, local.serial)
                local.quantity = item.quantity
                if item.location_name:
                    local.location = _location(session, item.location_name, locations, report)
                local.first_snapshot_id = snapshot.id
                official_components(local, list(item.components_json or []))
                _event(
                    local,
                    EventType.EDITED,
                    {
                        **base_info,
                        "fields": {"kt_code": [None, item.kt_code]},
                        "local_code": old_code,
                    },
                )
                assets[item.kt_code] = local
                report.bump("linked")
                continue
            if not options.add:
                continue
            serial = item.serial_candidate or extract_serial(item.description)
            new = Asset(
                kt_code=item.kt_code,
                description=item.description,
                model_key=model_key(item.description, serial),
                serial=serial,
                category_id=category_ids.get(categorizer.categorize(item.description)),
                location=_location(session, item.location_name or "", locations, report),
                quantity=item.quantity,
                status=registry_status(item.status_text),
                first_snapshot_id=snapshot.id,
                last_seen_snapshot_id=snapshot.id,
            )
            session.add(new)
            official_components(new, list(item.components_json or []))
            _event(new, EventType.IMPORTED, base_info)
            assets[item.kt_code] = new
            report.bump("added")
            continue
        if asset is None:
            continue
        if ChangeKind.REMOVED in change.kinds:
            target = REMOVED_ACTIONS[options.removed]
            if target is not None and asset.status != target.value:
                old = asset.status
                asset.status = target.value
                if target is AssetStatus.DISPOSED:
                    asset.retired_at = utcnow()
                _event(
                    asset,
                    EventType.STATUS,
                    {
                        **base_info,
                        "from": {"status": old},
                        "to": {"status": target.value},
                        "note": "δεν υπάρχει στην απογραφή",
                    },
                )
                report.bump("removed")
            continue
        assert item is not None
        if ChangeKind.MOVED in change.kinds and options.move:
            old_loc = asset.location.official_name if asset.location else None
            asset.location = _location(session, item.location_name or "", locations, report)
            _event(
                asset,
                EventType.MOVED,
                {
                    **base_info,
                    "from": {"location": old_loc},
                    "to": {"location": item.location_name},
                },
            )
            report.bump("moved")
        if ChangeKind.STATUS in change.kinds and options.status:
            new_status = normalize_status(item.status_text)
            if new_status in AssetStatus.values():
                old = asset.status
                asset.status = new_status
                _event(
                    asset,
                    EventType.STATUS,
                    {**base_info, "from": {"status": old}, "to": {"status": new_status}},
                )
                report.bump("status")
        if ChangeKind.DESCRIBED in change.kinds and options.describe:
            before = {"description": asset.description}
            if clean(asset.description).upper() != clean(item.description).upper():
                asset.description = item.description
                asset.model_key = model_key(item.description, asset.serial)
            official_components(asset, list(item.components_json or []))
            _event(
                asset,
                EventType.EDITED,
                {
                    **base_info,
                    "fields": {"description": [before["description"], asset.description]},
                },
            )
            report.bump("described")
        if ChangeKind.QUANTITY in change.kinds and options.quantity:
            old_qty = asset.quantity
            asset.quantity = item.quantity
            _event(
                asset,
                EventType.EDITED,
                {**base_info, "fields": {"quantity": [old_qty, item.quantity]}},
            )
            report.bump("quantity")
        if ChangeKind.REPARENTED in change.kinds and options.reparent:
            parent = assets.get(item.parent_kt_code or "")
            old_parent = asset.parent.code if asset.parent else None
            asset.parent = parent
            _event(
                asset,
                EventType.EDITED,
                {**base_info, "fields": {"parent": [old_parent, parent.code if parent else None]}},
            )
            report.bump("reparented")

    # γονείς για τα νέα υποστοιχεία, «τελευταία φορά στην απογραφή» για όλα όσα υπάρχουν
    session.flush()
    for code, item in items.items():
        asset = assets.get(code)
        if asset is None:
            continue
        asset.last_seen_snapshot_id = snapshot.id
        if item.parent_kt_code and asset.parent is None and options.add:
            asset.parent = assets.get(item.parent_kt_code)
    session.add(
        AuditLog(
            entity="snapshot",
            entity_id=str(snapshot.id),
            action="finalize",
            after_json={
                "inventory_no": snapshot.inventory_no,
                "options": {k: v for k, v in options.__dict__.items() if k != "links"},
                "links": options.links,
                "sync": report.counts,
                "new_locations": report.new_locations,
            },
        )
    )
    session.flush()
    return report


def preview_info(session: Session, snapshot: Snapshot) -> dict[str, Any]:
    """Τα στοιχεία της εισαγωγής (αναφορά ποιότητας κ.λπ.) από το audit."""
    entry = session.scalar(
        select(AuditLog)
        .where(
            AuditLog.entity == "snapshot",
            AuditLog.entity_id == str(snapshot.id),
            AuditLog.action == "preview",
        )
        .order_by(AuditLog.id.desc())
    )
    return dict(entry.after_json or {}) if entry else {}


def list_snapshots(session: Session) -> list[tuple[Snapshot, int]]:
    """Όλες οι απογραφές (νεότερη πρώτη) με το πλήθος γραμμών."""
    counts = dict(
        session.execute(
            select(SnapshotItem.snapshot_id, func.count()).group_by(SnapshotItem.snapshot_id)
        ).all()
    )
    snaps = session.scalars(
        select(Snapshot).order_by(Snapshot.inventory_date.desc(), Snapshot.id.desc())
    )
    return [(s, counts.get(s.id, 0)) for s in snaps]
