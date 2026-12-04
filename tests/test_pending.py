"""M4-T05: εκκρεμότητες Κτηματολογίου (υπολογιζόμενες) + «Περάστηκε» + εξαγωγή."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Location
from app.domain.enums import AssetStatus, PendingKind, SnapshotSource
from app.services import inventory as inv
from app.services import pending as pd
from app.services.asset_actions import change_status, move_assets
from app.services.asset_create import NewAsset, create_asset
from tests.inventory_helpers import parsed_from, sample_items
from tests.web_helpers import LAB


def _plain_codes(n: int) -> list[str]:
    return [i["code"] for i in sample_items() if not i.get("subitems")][:n]


def _assets(session: Session, codes: list[str]) -> list[Asset]:
    return list(session.scalars(select(Asset).where(Asset.kt_code.in_(codes)).order_by(Asset.id)))


def _make_changes(session: Session) -> dict[str, str]:
    """Μετακίνηση, κατάσταση, απόσυρση, «δεν βρέθηκε», νέο ΚΤ, τοπικό."""
    c = _plain_codes(5)
    other = session.scalar(select(Location).where(Location.official_name != LAB))
    lab = session.scalar(select(Location).where(Location.official_name == LAB))
    assert other is not None and lab is not None
    moved = _assets(session, [c[0]])
    if moved[0].location_id == other.id:
        other = lab
    move_assets(session, moved, other.id)
    change_status(session, _assets(session, [c[1]]), AssetStatus.FAULTY.value)
    change_status(session, _assets(session, [c[2]]), AssetStatus.DISPOSED.value)
    change_status(session, _assets(session, [c[3]]), AssetStatus.MISSING.value)
    create_asset(session, NewAsset("DELL OPTIPLEX 7090", lab.id, kt_code="ΚΤ-999901"))
    local = create_asset(session, NewAsset("ΤΟΠΙΚΟ PC", lab.id))
    session.commit()
    return {
        "moved": c[0],
        "status": c[1],
        "disposed": c[2],
        "missing": c[3],
        "new": "ΚΤ-999901",
        "local": local.code,
        "to": other.official_name,
    }


def test_no_changes_no_pending(session: Session, seeded: object) -> None:
    """FR-INV-06: αμέσως μετά το seed δεν υπάρχει εκκρεμότητα."""
    result = pd.compute_pending(session)
    assert result.snapshot is not None and result.items == [] and result.open_count == 0


def test_pending_groups(session: Session, seeded: object) -> None:
    """FR-INV-06: ομαδοποίηση ανά ενέργεια (docs/04 Ροή Γ)."""
    codes = _make_changes(session)
    result = pd.compute_pending(session)
    by_kind = {k: [i.code for i in result.of_kind(k)] for k in pd.KIND_ORDER}
    assert by_kind[PendingKind.MOVED] == [codes["moved"]]
    assert by_kind[PendingKind.STATUS] == [codes["status"]]
    assert by_kind[PendingKind.DISPOSED] == [codes["disposed"]]
    assert by_kind[PendingKind.MISSING] == [codes["missing"]]
    assert by_kind[PendingKind.NEW_KT] == [codes["new"]]
    assert by_kind[PendingKind.LOCAL] == [codes["local"]]
    moved = result.of_kind(PendingKind.MOVED)[0]
    assert moved.to_label == codes["to"] and moved.from_value != codes["to"]
    status = result.of_kind(PendingKind.STATUS)[0]
    assert status.to_label == "Με βλάβη" or status.to_value == AssetStatus.FAULTY.value
    assert result.open_count == 6


def test_moving_back_clears_pending(session: Session, seeded: object) -> None:
    code = _plain_codes(1)[0]
    asset = _assets(session, [code])[0]
    home = asset.location_id
    other = session.scalar(select(Location.id).where(Location.id != home))
    assert other is not None
    move_assets(session, [asset], other)
    session.commit()
    assert len(pd.compute_pending(session).items) == 1
    move_assets(session, [asset], home)  # type: ignore[arg-type]
    session.commit()
    assert pd.compute_pending(session).items == []


def test_acknowledge_and_undo(session: Session, seeded: object) -> None:
    """«✔ Περάστηκε» με ημερομηνία· αναίρεση· audit."""
    codes = _make_changes(session)
    item = pd.compute_pending(session).of_kind(PendingKind.MOVED)[0]
    assert pd.acknowledge(session, [item.key, item.key, ("x", "moved", "y")], "ok") == 1
    session.commit()
    result = pd.compute_pending(session)
    acked = result.of_kind(PendingKind.MOVED)[0]
    assert acked.ack is not None and acked.ack.note == "ok" and acked.ack.acked_at
    assert result.open_count == 5
    assert result.of_kind(PendingKind.MOVED, include_acked=False) == []
    # ξανά → τίποτα
    assert pd.acknowledge(session, [item.key]) == 0
    assert pd.unacknowledge(session, *item.key)
    session.commit()
    assert pd.compute_pending(session).open_count == 6
    assert not pd.unacknowledge(session, *item.key)
    actions = session.scalars(select(AuditLog.action).where(AuditLog.entity == "pending_ack")).all()
    assert list(actions) == ["create", "delete"]
    assert codes


def test_new_change_after_ack_reappears(session: Session, seeded: object) -> None:
    """Αν το είδος μετακινηθεί ξανά, το παλιό «Περάστηκε» δεν καλύπτει τη νέα τιμή."""
    _make_changes(session)
    item = pd.compute_pending(session).of_kind(PendingKind.MOVED)[0]
    pd.acknowledge(session, [item.key])
    session.commit()
    asset = _assets(session, [item.code])[0]
    third = session.scalars(select(Location)).all()
    target = next(
        loc for loc in third if loc.id != asset.location_id and loc.official_name != item.from_value
    )
    move_assets(session, [asset], target.id)
    session.commit()
    again = pd.compute_pending(session).of_kind(PendingKind.MOVED)[0]
    assert again.ack is None and again.to_label == target.official_name


def test_new_inventory_clears_pending(session: Session, seeded: object) -> None:
    """Νέα οριστική απογραφή που περιέχει τις αλλαγές → οι εκκρεμότητες εξαφανίζονται."""
    codes = _make_changes(session)
    items = sample_items()
    for i in items:
        if i["code"] == codes["moved"]:
            i["location"] = codes["to"]
        if i["code"] == codes["status"]:
            i["status_text"] = "Με βλάβη"
    items = [i for i in items if i["code"] not in (codes["disposed"], codes["missing"])]
    items.append(
        {"code": "ΚΤ-999901", "description": "DELL OPTIPLEX 7090", "quantity": 1, "location": LAB}
    )
    snap = inv.create_preview(session, parsed_from(items), SnapshotSource.CSV, "n.csv", b"n")
    inv.finalize(session, snap, inv.SyncOptions(removed="ignore"))
    session.commit()
    result = pd.compute_pending(session)
    # μένει μόνο το τοπικό (και ό,τι έχει άγνωστη κατάσταση στην απογραφή με στήλη κατάστασης)
    assert [i.kind for i in result.items] == [PendingKind.LOCAL]


def test_parse_key() -> None:
    assert pd.parse_key("ΚΤ-900001|moved|ΑΠΟΘΗΚΗ") == ("ΚΤ-900001", "moved", "ΑΠΟΘΗΚΗ")
    assert pd.parse_key("ΚΤ-900001|bad|x") is None
    assert pd.parse_key("nothing") is None
    assert pd.parse_key("ΚΤ-1|status|a|b") == ("ΚΤ-1", "status", "a|b")


def test_export_pending(session: Session, seeded: object) -> None:
    _make_changes(session)
    result = pd.compute_pending(session)
    pd.acknowledge(session, [result.items[0].key])
    session.commit()
    result = pd.compute_pending(session)
    export = pd.export_pending(result, "04/12/2026 10:00", False, lambda d: "x")
    assert len(export.main.rows) == 5
    assert {s.title for s in export.extra} <= {k.label for k in pd.KIND_ORDER}
    full = pd.export_pending(result, "now", True, lambda d: "ΗΜ")
    assert len(full.main.rows) == 6 and full.main.rows[0][-1] == "ΗΜ"
    assert ("Ανοιχτές εκκρεμότητες", "5") in full.criteria


def test_enum_labels_do_not_collide() -> None:
    """Ίδια τιμή σε διαφορετικά enum (status/moved/disposed) → διαφορετικές ετικέτες."""
    from app.domain.enums import EventType

    assert EventType.STATUS.label == "Αλλαγή κατάστασης"
    assert PendingKind.STATUS.label == "Καταστάσεις"
    assert AssetStatus.DISPOSED.label != PendingKind.DISPOSED.label
