"""M4-T04: προεπισκόπηση, σύγκριση, οριστικοποίηση και συγχρονισμός απογραφής (service)."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location, Snapshot
from app.domain.diff import ChangeKind
from app.domain.enums import AssetStatus, EventOrigin, EventType, SnapshotSource, SnapshotState
from app.services import inventory as inv
from tests.inventory_helpers import changed_sample, parsed_from, sample_items
from tests.web_helpers import LAB


def _asset(session: Session, code: str) -> Asset:
    asset = session.scalar(select(Asset).where(Asset.kt_code == code))
    assert asset is not None
    return asset


def test_preview_same_as_registry_has_no_changes(session: Session, seeded: object) -> None:
    """FR-INV-02/03: ίδια απογραφή με το μητρώο → καμία διαφορά."""
    with session.begin():
        snap = inv.create_preview(
            session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"one"
        )
        cmp = inv.compare(session, snap)
    assert snap.state == SnapshotState.PREVIEW.value
    assert len(snap.items) == 237  # 233 είδη + 4 υποστοιχεία
    assert cmp.against_registry.is_empty
    assert cmp.previous is not None and cmp.against_previous is not None
    assert cmp.against_previous.is_empty


def test_preview_detects_change_groups(session: Session, seeded: object) -> None:
    """FR-INV-03: νέα, αφαιρεμένα, μετακινήσεις, περιγραφή, ποσότητα."""
    parsed, codes = changed_sample()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        result = inv.compare(session, snap).against_registry
    assert [c.code for c in result.of_kind(ChangeKind.ADDED)] == [codes["added"]]
    assert [c.code for c in result.of_kind(ChangeKind.REMOVED)] == [codes["removed"]]
    assert [c.code for c in result.of_kind(ChangeKind.MOVED)] == [codes["moved"]]
    assert codes["described"] in {c.code for c in result.of_kind(ChangeKind.DESCRIBED)}
    assert codes["quantity"] in {c.code for c in result.of_kind(ChangeKind.QUANTITY)}


def test_duplicate_number_or_file_rejected_unless_forced(session: Session, seeded: object) -> None:
    """FR-INV-02: ίδιος αριθμός ή ίδιο αρχείο → προειδοποίηση."""
    with session.begin():
        inv.create_preview(session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"x")
    with pytest.raises(inv.DuplicateImportError):
        inv.create_preview(session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"x")
    session.rollback()
    with pytest.raises(inv.DuplicateImportError):  # ίδιο αρχείο, άλλος αριθμός
        inv.create_preview(
            session, parsed_from(sample_items(), no="2000"), SnapshotSource.PDF, "c.pdf", b"x"
        )
    session.rollback()
    with pytest.raises(inv.DuplicateImportError):  # ίδιος αριθμός με το seed (999)
        inv.create_preview(
            session, parsed_from(sample_items(), no="999"), SnapshotSource.PDF, "d.pdf", b"y"
        )
    session.rollback()
    with session.begin():
        snap = inv.create_preview(
            session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"x", force=True
        )
    assert snap.id


def test_duplicate_code_in_file_rejected(session: Session, seeded: object) -> None:
    items = sample_items()
    items.append(dict(items[0]))
    with pytest.raises(inv.InventoryError, match="Διπλός"):
        inv.create_preview(session, parsed_from(items), SnapshotSource.CSV, "a.csv", b"z")


def test_discard_preview_removes_it(session: Session, seeded: object) -> None:
    with session.begin():
        snap = inv.create_preview(
            session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"q"
        )
        snap_id = snap.id
        inv.discard_preview(session, snap)
    assert session.get(Snapshot, snap_id) is None
    actions = session.scalars(select(AuditLog.action).where(AuditLog.entity == "snapshot")).all()
    assert {"preview", "discard"} <= set(actions)


def test_final_cannot_be_discarded(session: Session, seeded: object) -> None:
    final = inv.latest_final(session)
    assert final is not None
    with pytest.raises(inv.InventoryError):
        inv.discard_preview(session, final)


def test_finalize_syncs_registry(session: Session, seeded: object) -> None:
    """FR-INV-04: οριστικοποίηση + συγχρονισμός με events origin=import."""
    parsed, codes = changed_sample()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        report = inv.finalize(session, snap, inv.SyncOptions())
    assert snap.state == SnapshotState.FINAL.value and snap.finalized_at is not None
    assert report.counts == {"added": 1, "removed": 1, "moved": 1, "described": 1, "quantity": 1}
    assert report.new_locations == ["ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ"]

    added = _asset(session, codes["added"])
    assert added.location is not None and added.location.official_name == "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ"
    assert added.first_snapshot_id == snap.id and added.category_id is not None
    assert [c.text for c in added.components] == ["WINDOWS 11 PRO"]
    assert _asset(session, codes["removed"]).status == AssetStatus.MISSING.value
    moved = _asset(session, codes["moved"])
    assert moved.location is not None and moved.location.official_name == "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ"
    assert _asset(session, codes["described"]).description.endswith("REV2")
    assert _asset(session, codes["quantity"]).last_seen_snapshot_id == snap.id

    events = [
        e
        for e in session.scalars(select(Event).where(Event.origin == EventOrigin.IMPORT))
        if (e.data_json or {}).get("snapshot_id") == snap.id
    ]
    types = sorted(e.type for e in events)
    assert types.count(EventType.MOVED) == 1 and types.count(EventType.IMPORTED) == 1
    assert len(events) == 5

    # νέα σύγκριση με το μητρώο: τίποτα πια
    assert inv.compare(session, snap).against_registry.is_empty


def test_finalized_snapshot_is_immutable(session: Session, seeded: object) -> None:
    with session.begin():
        snap = inv.create_preview(
            session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"i"
        )
        inv.finalize(session, snap, inv.SyncOptions())
    with pytest.raises(inv.InventoryError):
        inv.finalize(session, snap, inv.SyncOptions())
    snap.notes = "αλλαγή"
    with pytest.raises(DatabaseError):
        session.commit()
    session.rollback()


def test_finalize_options_skip_groups(session: Session, seeded: object) -> None:
    """Επιλογές ανά ομάδα: χωρίς προσθήκη/μετακίνηση, αφαιρεμένα → αποσυρμένα."""
    parsed, codes = changed_sample()
    loc_before = _asset(session, codes["moved"]).location_id
    session.rollback()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        report = inv.finalize(
            session, snap, inv.SyncOptions(add=False, move=False, removed="disposed")
        )
    assert "added" not in report.counts and "moved" not in report.counts
    assert session.scalar(select(Asset).where(Asset.kt_code == codes["added"])) is None
    assert _asset(session, codes["moved"]).location_id == loc_before
    removed = _asset(session, codes["removed"])
    assert removed.status == AssetStatus.DISPOSED.value and removed.retired_at is not None
    # ο νέος χώρος δεν δημιουργείται αν δεν χρειάστηκε
    assert (
        session.scalar(select(Location).where(Location.official_name == "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ")) is None
    )


def test_finalize_ignore_removed(session: Session, seeded: object) -> None:
    parsed, codes = changed_sample()
    status = _asset(session, codes["removed"]).status
    session.rollback()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        inv.finalize(session, snap, inv.SyncOptions(removed="ignore"))
    assert _asset(session, codes["removed"]).status == status


def test_finalize_keeps_local_fields(session: Session, seeded: object) -> None:
    """Τα τοπικά πεδία (σημειώσεις, hostname) δεν αλλάζουν από την απογραφή."""
    parsed, codes = changed_sample()
    asset = _asset(session, codes["described"])
    asset.notes = "τοπική σημείωση"
    asset.hostname = "pc-test"
    session.commit()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        inv.finalize(session, snap, inv.SyncOptions())
    asset = _asset(session, codes["described"])
    assert asset.notes == "τοπική σημείωση" and asset.hostname == "pc-test"


def test_status_column_applied(session: Session, seeded: object) -> None:
    items = sample_items()
    for i in items:
        i["status_text"] = "Σε λειτουργία"
    code = next(i["code"] for i in items if not i.get("subitems"))
    next(i for i in items if i["code"] == code)["status_text"] = "Χαλασμένο"
    with session.begin():
        snap = inv.create_preview(session, parsed_from(items), SnapshotSource.XLSX, "s.xlsx", b"s")
        cmp = inv.compare(session, snap)
        assert cmp.compare_status
        inv.finalize(session, snap, inv.SyncOptions())
    assert _asset(session, code).status == AssetStatus.FAULTY.value


def test_registry_status_maps_unknown_text() -> None:
    assert inv.registry_status("Χαλασμένο") == AssetStatus.FAULTY.value
    assert inv.registry_status("κάτι άλλο") == AssetStatus.UNKNOWN.value
    assert inv.registry_status(None) == AssetStatus.UNKNOWN.value


def test_missing_asset_reappears(session: Session, seeded: object) -> None:
    """Είδος που χάθηκε και ξαναεμφανίζεται στην επόμενη απογραφή → κατάσταση «άγνωστη»."""
    parsed, codes = changed_sample()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        inv.finalize(session, snap, inv.SyncOptions())
    with session.begin():
        snap2 = inv.create_preview(
            session, parsed_from(sample_items(), no="1001"), SnapshotSource.PDF, "c.pdf", b"3"
        )
        report = inv.finalize(session, snap2, inv.SyncOptions())
    assert report.counts.get("reappeared") == 1
    assert _asset(session, codes["removed"]).status == AssetStatus.UNKNOWN.value


def test_finalize_links_new_code_to_local_asset(session: Session, seeded: object) -> None:
    """Ροή Α: νέο ΚΤ → σύνδεση με υπάρχον τοπικό είδος (όχι δεύτερο είδος)."""
    from app.services.asset_create import NewAsset, create_asset

    lab = session.scalar(select(Location.id).where(Location.official_name == LAB))
    session.rollback()
    with session.begin():
        local = create_asset(session, NewAsset(description="ΤΟΠΙΚΟ PC", location_id=lab))
        local.notes = "κρατιέται"
        local_id = local.id
    parsed, codes = changed_sample()
    with session.begin():
        snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
        assert local_id in {a.id for a in inv.compare(session, snap).local_assets}
        report = inv.finalize(session, snap, inv.SyncOptions(links={codes["added"]: local_id}))
    assert report.counts.get("linked") == 1 and "added" not in report.counts
    linked = session.get(Asset, local_id)
    assert linked is not None and linked.kt_code == codes["added"]
    assert linked.notes == "κρατιέται" and linked.description == "DELL OPTIPLEX 7090"
    assert session.scalars(select(Asset).where(Asset.kt_code == codes["added"])).all() == [linked]


def test_link_to_asset_with_code_rejected(session: Session, seeded: object) -> None:
    parsed, codes = changed_sample()
    other = _asset(session, codes["moved"]).id
    session.rollback()
    snap = inv.create_preview(session, parsed, SnapshotSource.PDF, "b.pdf", b"two")
    with pytest.raises(inv.InventoryError, match="τοπικό"):
        inv.finalize(session, snap, inv.SyncOptions(links={codes["added"]: other}))
    session.rollback()


def test_list_and_preview_info(session: Session, seeded: object) -> None:
    with session.begin():
        snap = inv.create_preview(
            session, parsed_from(sample_items()), SnapshotSource.PDF, "a.pdf", b"l"
        )
    rows = inv.list_snapshots(session)
    assert rows[0][0].id == snap.id and rows[0][1] == 237 and len(rows) == 2
    info = inv.preview_info(session, snap)
    assert info["rows"] == 237 and info["quality"][0].endswith("✔")
