"""Τεστ περιορισμών βάσης (M1-T03 · ADR-0003, ADR-0004, ADR-0009)."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.db.models import (
    Asset,
    AuditLog,
    Category,
    CategoryRule,
    Component,
    Event,
    Location,
    Setting,
    Snapshot,
    SnapshotItem,
)
from app.domain.enums import AssetStatus, EventType, SnapshotSource, SnapshotState

KT1, KT2 = "ΚΤ-900001", "ΚΤ-900002"


def _commit_fails(session: Session, match: str = "") -> None:
    with pytest.raises(IntegrityError, match=match):
        session.commit()
    session.rollback()


def _snapshot(session: Session, *, final: bool) -> Snapshot:
    snap = Snapshot(
        inventory_no="999",
        inventory_date=date(2024, 12, 13),
        source_type=SnapshotSource.SEED,
    )
    snap.items.append(SnapshotItem(kt_code=KT1, description="HP COMPAQ DC7900"))
    session.add(snap)
    session.commit()
    if final:
        snap.state = SnapshotState.FINAL
        snap.finalized_at = datetime.now(UTC)
        session.commit()
    return snap


# ── Είδη: κωδικοί (ADR-0004) ──────────────────────────────────────────────


def test_asset_with_kt_code_and_defaults(session: Session) -> None:
    """FR-AST-01: είδος με κωδικό ΚΤ· προεπιλογές κατάσταση «unknown», ποσότητα 1."""
    session.add(Asset(kt_code=KT1, description="DELL VOSTRO 3681"))
    session.commit()
    asset = session.scalars(select(Asset)).one()
    assert asset.status == AssetStatus.UNKNOWN
    assert asset.quantity == 1
    assert asset.code == KT1
    assert asset.created_at.tzinfo is UTC


def test_local_asset_without_kt_code(session: Session) -> None:
    """FR-AST-08: τοπικό είδος χωρίς ΚΤ, με κωδικό ΤΟΠ-nnnn."""
    session.add(Asset(local_code="ΤΟΠ-0001", description="Προσωπικός server"))
    session.commit()
    assert session.scalars(select(Asset)).one().code == "ΤΟΠ-0001"


def test_unique_kt_code(session: Session) -> None:
    """ADR-0004: ο κωδικός ΚΤ είναι μοναδικός."""
    session.add_all([Asset(kt_code=KT1, description="a"), Asset(kt_code=KT1, description="b")])
    _commit_fails(session, "UNIQUE")


def test_unique_local_code(session: Session) -> None:
    session.add_all(
        [
            Asset(local_code="ΤΟΠ-0001", description="a"),
            Asset(local_code="ΤΟΠ-0001", description="b"),
        ]
    )
    _commit_fails(session, "UNIQUE")


def test_many_assets_without_local_code(session: Session) -> None:
    """Πολλά είδη με NULL local_code επιτρέπονται (UNIQUE αγνοεί τα NULL)."""
    session.add_all([Asset(kt_code=KT1, description="a"), Asset(kt_code=KT2, description="b")])
    session.commit()


def test_asset_requires_a_code(session: Session) -> None:
    """ADR-0004: CHECK — τουλάχιστον ένας από kt_code / local_code."""
    session.add(Asset(description="χωρίς κωδικό"))
    _commit_fails(session, "ck_asset_has_code")


@pytest.mark.parametrize(
    "code",
    ["KT-900001", "ΚΤ-90001", "ΚΤ-9000011", "ΚΤ 900001", "ΚΤ-90000A", "κτ-900001", ""],
)
def test_kt_code_format(session: Session, code: str) -> None:
    """ADR-0009: μόνο κανονική μορφή `ΚΤ-nnnnnn` (ελληνικά Κ, Τ, 6 ψηφία)."""
    session.add(Asset(kt_code=code, description="x"))
    _commit_fails(session, "ck_asset_kt_code_format")


@pytest.mark.parametrize("code", ["TOП-0001", "ΤΟΠ-001", "ΤΟΠ-00001", "ΤΟΠ0001"])
def test_local_code_format(session: Session, code: str) -> None:
    """ADR-0009: μόνο κανονική μορφή `ΤΟΠ-nnnn`."""
    session.add(Asset(local_code=code, description="x"))
    _commit_fails(session, "ck_asset_local_code_format")


def test_status_must_be_known(session: Session) -> None:
    session.add(Asset(kt_code=KT1, description="x", status="broken"))
    _commit_fails(session, "ck_asset_status")


def test_quantity_positive(session: Session) -> None:
    session.add(Asset(kt_code=KT1, description="x", quantity=0))
    _commit_fails(session, "ck_asset_quantity_positive")


def test_subitem_parent_and_not_own_parent(session: Session) -> None:
    """Υποστοιχεία με parent (ADR-0004)· ένα είδος δεν είναι γονέας του εαυτού του."""
    parent = Asset(kt_code=KT1, description="Σταθμός εργασίας")
    parent.subitems.append(Asset(kt_code=KT2, description="Κάρτα δικτύου"))
    session.add(parent)
    session.commit()
    assert [s.kt_code for s in parent.subitems] == [KT2]
    with pytest.raises(IntegrityError, match="ck_asset_not_own_parent"):
        session.execute(
            update(Asset).where(Asset.id == parent.id).values(parent_asset_id=parent.id)
        )
    session.rollback()


def test_foreign_keys_enforced(session: Session) -> None:
    """ADR-0002: PRAGMA foreign_keys=ON — άγνωστος χώρος απορρίπτεται."""
    session.add(Asset(kt_code=KT1, description="x", location_id=999))
    _commit_fails(session, "FOREIGN KEY")


def test_location_delete_sets_null(session: Session) -> None:
    loc = Location(official_name="ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1")
    session.add(Asset(kt_code=KT1, description="x", location=loc))
    session.commit()
    session.execute(delete(Location))
    session.commit()
    assert session.scalars(select(Asset.location_id)).one() is None


def test_unique_location_and_category_names(session: Session) -> None:
    session.add_all([Location(official_name="ΑΠΟΘΗΚΗ"), Location(official_name="ΑΠΟΘΗΚΗ")])
    _commit_fails(session, "UNIQUE")
    session.add_all([Category(name="Οθόνη"), Category(name="Οθόνη")])
    _commit_fails(session, "UNIQUE")


def test_category_rules_cascade(session: Session) -> None:
    cat = Category(name="Οθόνη", rules=[CategoryRule(pattern="LCD|LED", priority=10)])
    session.add(cat)
    session.commit()
    session.delete(cat)
    session.commit()
    assert session.scalars(select(CategoryRule)).all() == []


def test_component_kind_checked_and_cascade(session: Session) -> None:
    asset = Asset(kt_code=KT1, description="x")
    asset.components.append(
        Component(kind="ram", text="GENERIC DDR3 4GB", parsed_json={"ram_gb": 4})
    )
    session.add(asset)
    session.commit()
    assert asset.components[0].parsed_json == {"ram_gb": 4}
    asset.components.append(Component(kind="floppy", text="?"))
    _commit_fails(session, "ck_component_kind")


def test_event_types_and_asset_with_history_not_deletable(session: Session) -> None:
    """FR-SYS-05/ιστορικό: τα γεγονότα μένουν — είδος με ιστορικό δεν διαγράφεται."""
    asset = Asset(kt_code=KT1, description="x")
    asset.events.append(Event(type=EventType.IMPORTED, origin="import", data_json={"snap": 1}))
    session.add(asset)
    session.commit()
    session.add(Event(asset_id=asset.id, type="exploded"))
    _commit_fails(session, "ck_event_type")
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        session.execute(delete(Asset).where(Asset.id == asset.id))
    session.rollback()


def test_audit_log_and_setting_json(session: Session) -> None:
    """FR-SYS-05: εγγραφή audit με παλιά/νέα τιμή σε JSON· ρυθμίσεις ως JSON."""
    session.add(
        AuditLog(
            entity="asset",
            entity_id="1",
            action="update",
            before_json={"status": "unknown"},
            after_json={"status": "operational"},
        )
    )
    session.add(Setting(key="school.header", value_json={"lines": ["Α", "Β"]}))
    session.commit()
    assert session.get(Setting, "school.header").value_json == {"lines": ["Α", "Β"]}  # type: ignore[union-attr]


# ── Ημερομηνίες UTC ──────────────────────────────────────────────────────


def test_datetimes_stored_as_utc(session: Session) -> None:
    """CLAUDE.md: αποθήκευση UTC· επιστροφή aware UTC."""
    athens_noon = datetime(2026, 6, 1, 12, 0, tzinfo=timezone(timedelta(hours=3)))
    session.add(Asset(kt_code=KT1, description="x", retired_at=athens_noon))
    session.commit()
    raw = session.execute(text("SELECT retired_at FROM asset")).scalar_one()
    assert str(raw).startswith("2026-06-01 09:00:00")
    session.expire_all()
    got = session.scalars(select(Asset.retired_at)).one()
    assert got == athens_noon and got is not None and got.tzinfo is UTC


def test_naive_datetime_rejected(session: Session) -> None:
    session.add(Asset(kt_code=KT1, description="x", retired_at=datetime(2026, 1, 1)))
    with pytest.raises(StatementError, match="aware"):
        session.commit()
    session.rollback()


# ── Απογραφές: αμεταβλητότητα (ADR-0003) ─────────────────────────────────


def test_snapshot_item_unique_per_snapshot(session: Session) -> None:
    snap = _snapshot(session, final=False)
    session.add(SnapshotItem(snapshot_id=snap.id, kt_code=KT1, description="dup"))
    _commit_fails(session, "UNIQUE")


def test_preview_snapshot_is_editable_and_deletable(session: Session) -> None:
    snap = _snapshot(session, final=False)
    snap.items[0].description = "διόρθωση"
    session.add(SnapshotItem(snapshot_id=snap.id, kt_code=KT2, description="νέα γραμμή"))
    session.commit()
    session.execute(delete(Snapshot).where(Snapshot.id == snap.id))
    session.commit()
    assert session.scalars(select(SnapshotItem)).all() == []


def test_finalized_at_required_iff_final(session: Session) -> None:
    snap = _snapshot(session, final=False)
    snap.state = SnapshotState.FINAL
    _commit_fails(session, "ck_snapshot_finalized_iff_final")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE snapshot SET notes = 'x'",
        "UPDATE snapshot SET state = 'preview', finalized_at = NULL",
        "DELETE FROM snapshot",
        "UPDATE snapshot_item SET description = 'x'",
        "DELETE FROM snapshot_item",
        "INSERT INTO snapshot_item (snapshot_id, kt_code, description, quantity) "
        "SELECT id, 'ΚΤ-900099', 'νέα', 1 FROM snapshot",
    ],
)
def test_final_snapshot_is_immutable(session: Session, sql: str) -> None:
    """ADR-0003: οριστική απογραφή — καμία αλλαγή, ούτε με απευθείας SQL (triggers)."""
    _snapshot(session, final=True)
    with pytest.raises(IntegrityError, match="οριστική"):
        session.execute(text(sql))
    session.rollback()
    assert session.scalars(select(SnapshotItem.description)).one() == "HP COMPAQ DC7900"


def test_cannot_move_item_into_final_snapshot(session: Session) -> None:
    final = _snapshot(session, final=True)
    preview = Snapshot(inventory_no="1000", inventory_date=date(2025, 1, 1), source_type="pdf")
    preview.items.append(SnapshotItem(kt_code=KT2, description="x"))
    session.add(preview)
    session.commit()
    with pytest.raises(IntegrityError, match="οριστική"):
        session.execute(
            update(SnapshotItem).where(SnapshotItem.kt_code == KT2).values(snapshot_id=final.id)
        )
    session.rollback()
