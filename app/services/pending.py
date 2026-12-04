"""Εκκρεμότητες Κτηματολογίου (M4-T05, FR-INV-06, docs/04 Ροή Γ, ADR-0003).

Τι πρέπει να περάσει ο υπεύθυνος στο inventory.sch.gr: η διαφορά του τρέχοντος μητρώου από την
τελευταία οριστική απογραφή. **Δεν αποθηκεύεται** — υπολογίζεται κάθε φορά· αποθηκεύεται μόνο το
«✔ Περάστηκε» (`pending_ack`) για τη συγκεκριμένη αλλαγή (κωδικός + ομάδα + νέα τιμή). Όταν
εισαχθεί νέα οριστική απογραφή που περιέχει την αλλαγή, η εκκρεμότητα εξαφανίζεται μόνη της.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import Asset, AuditLog, PendingAck, Snapshot
from app.domain.diff import normalize_status
from app.domain.enums import AssetStatus, PendingKind
from app.domain.text import clean, normalize_text, sort_key
from app.exporters.table import Cell, Column, Export, Sheet
from app.services.inventory import latest_final

KIND_ORDER = tuple(PendingKind)
# Τι γίνεται στο Κτηματολόγιο για κάθε ομάδα (docs/04 Ροή Γ).
ACTIONS = {
    PendingKind.MOVED: "Αλλαγή τοποθεσίας",
    PendingKind.STATUS: "Ενημέρωση κατάστασης/σχολίων",
    PendingKind.NEW_KT: "Νέα παραλαβή",
    PendingKind.LOCAL: "Αξιολόγηση: καταχώριση ή όχι",
    PendingKind.DISPOSED: "Διαγραφή με αρ. πρωτοκόλλου",
    PendingKind.MISSING: "Διερεύνηση πριν από οποιαδήποτε ενέργεια",
}
GONE = (AssetStatus.DISPOSED.value, AssetStatus.MISSING.value)


class PendingError(ValueError):
    pass


@dataclass(frozen=True)
class PendingItem:
    kind: PendingKind
    code: str  # ΚΤ ή τοπικός κωδικός
    description: str
    location: str  # τρέχων χώρος
    from_value: str  # στην απογραφή (κείμενο για εμφάνιση)
    to_value: str  # νέα τιμή — μέρος του κλειδιού του ack
    to_label: str
    ack: PendingAck | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.code, self.kind.value, self.to_value)


@dataclass
class PendingList:
    snapshot: Snapshot | None
    items: list[PendingItem] = field(default_factory=list)

    def of_kind(self, kind: PendingKind, include_acked: bool = True) -> list[PendingItem]:
        return [i for i in self.items if i.kind is kind and (include_acked or i.ack is None)]

    @property
    def open_count(self) -> int:
        return sum(1 for i in self.items if i.ack is None)

    def counts(self) -> dict[PendingKind, tuple[int, int]]:
        """Ανά ομάδα: (ανοιχτές, περασμένες)."""
        out: dict[PendingKind, tuple[int, int]] = {}
        for kind in KIND_ORDER:
            items = self.of_kind(kind)
            open_ = sum(1 for i in items if i.ack is None)
            out[kind] = (open_, len(items) - open_)
        return out


def _status_label(value: str) -> str:
    return AssetStatus(value).label if value in AssetStatus.values() else value


def compute_pending(session: Session) -> PendingList:
    """FR-INV-06: διαφορές τρέχοντος μητρώου ↔ τελευταίας οριστικής απογραφής."""
    snapshot = latest_final(session)
    result = PendingList(snapshot)
    if snapshot is None:
        return result
    official = {item.kt_code: item for item in snapshot.items}
    assets = session.scalars(
        select(Asset).options(joinedload(Asset.location), joinedload(Asset.parent))
    ).unique()
    items: list[PendingItem] = []
    for asset in assets:
        location = asset.location.official_name if asset.location else ""
        code = asset.code
        if asset.kt_code is None:
            if asset.status != AssetStatus.DISPOSED.value:
                items.append(
                    PendingItem(
                        PendingKind.LOCAL,
                        code,
                        asset.description,
                        location,
                        "",
                        "local",
                        "Χωρίς ΚΤ",
                    )
                )
            continue
        item = official.get(asset.kt_code)
        if item is None:
            if asset.status not in GONE:
                items.append(
                    PendingItem(
                        PendingKind.NEW_KT,
                        code,
                        asset.description,
                        location,
                        "",
                        "new",
                        "Δεν υπάρχει στην απογραφή",
                    )
                )
            continue
        if asset.status == AssetStatus.DISPOSED.value:
            items.append(
                PendingItem(
                    PendingKind.DISPOSED,
                    code,
                    asset.description,
                    location,
                    item.location_name or "",
                    "disposed",
                    _status_label(asset.status),
                )
            )
            continue
        if asset.status == AssetStatus.MISSING.value:
            items.append(
                PendingItem(
                    PendingKind.MISSING,
                    code,
                    asset.description,
                    location,
                    item.location_name or "",
                    "missing",
                    _status_label(asset.status),
                )
            )
            continue
        if normalize_text(location) != normalize_text(item.location_name or ""):
            items.append(
                PendingItem(
                    PendingKind.MOVED,
                    code,
                    asset.description,
                    location,
                    item.location_name or "—",
                    normalize_text(location),
                    location or "—",
                )
            )
        official_status = normalize_status(item.status_text)
        if asset.status != AssetStatus.UNKNOWN.value and asset.status != official_status:
            items.append(
                PendingItem(
                    PendingKind.STATUS,
                    code,
                    asset.description,
                    location,
                    _status_label(official_status) if item.status_text else "—",
                    asset.status,
                    _status_label(asset.status),
                )
            )

    acks = {(a.kt_code, a.kind, a.to_value): a for a in session.scalars(select(PendingAck))}
    items = [
        PendingItem(
            i.kind,
            i.code,
            i.description,
            i.location,
            i.from_value,
            i.to_value,
            i.to_label,
            acks.get(i.key),
        )
        for i in items
    ]
    order = {k: n for n, k in enumerate(KIND_ORDER)}
    items.sort(key=lambda i: (order[i.kind], sort_key(i.location), i.code))
    result.items = items
    return result


def find_item(pending: PendingList, code: str, kind: str, to_value: str) -> PendingItem | None:
    return next((i for i in pending.items if i.key == (code, kind, to_value)), None)


def acknowledge(session: Session, keys: list[tuple[str, str, str]], note: str | None = None) -> int:
    """«✔ Περάστηκε» για τρέχουσες εκκρεμότητες (άκυρα/ξεπερασμένα κλειδιά αγνοούνται)."""
    pending = compute_pending(session)
    note = clean(note)[:300] or None
    done = 0
    for key in dict.fromkeys(keys):
        item = find_item(pending, *key)
        if item is None or item.ack is not None:
            continue
        ack = PendingAck(kt_code=item.code, kind=item.kind.value, to_value=item.to_value, note=note)
        session.add(ack)
        session.flush()
        session.add(
            AuditLog(
                entity="pending_ack",
                entity_id=str(ack.id),
                action="create",
                after_json={
                    "code": item.code,
                    "kind": item.kind.value,
                    "to": item.to_value,
                    "note": note,
                },
            )
        )
        done += 1
    session.flush()
    return done


def unacknowledge(session: Session, code: str, kind: str, to_value: str) -> bool:
    ack = session.scalar(
        select(PendingAck).where(
            PendingAck.kt_code == code, PendingAck.kind == kind, PendingAck.to_value == to_value
        )
    )
    if ack is None:
        return False
    session.add(
        AuditLog(
            entity="pending_ack",
            entity_id=str(ack.id),
            action="delete",
            before_json={"code": code, "kind": kind, "to": to_value, "note": ack.note},
        )
    )
    session.delete(ack)
    session.flush()
    return True


def parse_key(raw: str) -> tuple[str, str, str] | None:
    """Κλειδί φόρμας `κωδικός|ομάδα|τιμή`."""
    parts = raw.split("|", 2)
    if len(parts) != 3 or parts[1] not in PendingKind.values():
        return None
    return (parts[0], parts[1], parts[2])


def export_pending(
    pending: PendingList,
    generated_at: str,
    include_acked: bool,
    format_dt: Callable[[datetime], str],
) -> Export:
    """XLSX/CSV: ένα φύλλο με όλα + ένα ανά ομάδα (για δουλειά δίπλα στο inventory.sch.gr)."""

    def acked(item: PendingItem) -> str:
        return format_dt(item.ack.acked_at) if item.ack else ""

    columns = [
        Column("Ομάδα", 18),
        Column("Ενέργεια στο Κτηματολόγιο", 30),
        Column("Κωδικός", 12),
        Column("Περιγραφή", 45),
        Column("Χώρος (τώρα)", 26),
        Column("Στην απογραφή", 26),
        Column("Νέα τιμή", 26),
        Column("Περάστηκε", 18),
    ]
    chosen = [i for i in pending.items if include_acked or i.ack is None]

    def row(i: PendingItem) -> list[Cell]:
        return [
            i.kind.label,
            ACTIONS[i.kind],
            i.code,
            i.description,
            i.location,
            i.from_value,
            i.to_label,
            acked(i),
        ]

    extra = [
        Sheet(kind.label[:31], columns[2:], [row(i)[2:] for i in chosen if i.kind is kind])
        for kind in KIND_ORDER
        if any(i.kind is kind for i in chosen)
    ]
    snap = pending.snapshot
    criteria = [
        ("Εξαγωγή", generated_at),
        (
            "Σε σχέση με την απογραφή",
            f"{snap.inventory_no} · {snap.inventory_date:%d/%m/%Y}" if snap else "—",
        ),
        ("Περιλαμβάνονται όσα περάστηκαν", "ναι" if include_acked else "όχι"),
        ("Ανοιχτές εκκρεμότητες", str(pending.open_count)),
    ]
    return Export(Sheet("Εκκρεμότητες", columns, [row(i) for i in chosen]), extra, criteria)
