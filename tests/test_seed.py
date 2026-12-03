"""Τεστ αρχικοποίησης από seed (M1-T05 · docs/03 §5, FR-INV-01, ADR-0003/0004)."""

import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    Asset,
    AuditLog,
    Category,
    CategoryRule,
    Component,
    Event,
    Location,
    Snapshot,
    SnapshotItem,
)
from app.domain.categorize import DEFAULT_CATEGORIES, DEFAULT_RULES
from app.domain.enums import AssetStatus, ComponentKind, EventType, SnapshotState
from app.services.seed import SeedError, SeedReport, seed_inventory

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample" / "seed_inventory_sample.json"
EXPECTED_PER_LOCATION = {
    "ΑΠΟΘΗΚΗ": 83,
    "ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1": 58,
    "ΑΙΘΟΥΣΑ": 58,
    "ΔΙΟΙΚΗΣΗ": 14,
    "ΑΙΘΟΥΣΑ ΠΡΟΒΟΛΩΝ": 7,
    "ΕΚΦΕ 1": 7,
    "ΑΙΘΟΥΣΑ ΕΚΔΗΛΩΣΕΩΝ": 6,
}


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def seeded(session: Session) -> SeedReport:
    with session.begin():
        report = seed_inventory(session, SAMPLE)
    return report


def _write(tmp_path: Path, data: dict[str, object]) -> Path:
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_sizes_per_location(session: Session, seeded: SeedReport) -> None:
    """03 §5 (τεστ αποδοχής): 233 κύρια είδη με τα μεγέθη ανά χώρο."""
    rows = session.execute(
        select(Location.official_name, func.count(Asset.id))
        .join(Asset, Asset.location_id == Location.id)
        .where(Asset.parent_asset_id.is_(None))
        .group_by(Location.official_name)
    ).all()
    assert dict(rows) == EXPECTED_PER_LOCATION
    assert sum(EXPECTED_PER_LOCATION.values()) == seeded.items == 233
    assert dict(seeded.per_location) == EXPECTED_PER_LOCATION


def test_extra_empty_locations(session: Session, seeded: SeedReport) -> None:
    """03 §5: δημιουργούνται και οι κενοί χώροι (ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 2, ΒΙΒΛΙΟΘΗΚΗ)."""
    names = session.scalars(select(Location.official_name).order_by(Location.sort)).all()
    assert len(names) == seeded.locations == 9
    assert names[-2:] == ["ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 2", "ΒΙΒΛΙΟΘΗΚΗ"]


def test_subitems_have_parent(session: Session, seeded: SeedReport) -> None:
    """ADR-0004: 4 υποστοιχεία ως assets με parent, στον χώρο του γονέα."""
    subs = session.scalars(select(Asset).where(Asset.parent_asset_id.is_not(None))).all()
    assert len(subs) == seeded.subitems == 4
    assert _count(session, Asset) == 237
    parents = Counter(s.parent.kt_code for s in subs if s.parent)
    assert parents == {"ΚΤ-900186": 2, "ΚΤ-900189": 2}
    for sub in subs:
        assert sub.parent is not None
        assert sub.location_id == sub.parent.location_id
        assert sub.category is not None and sub.category.name == "Εξάρτημα Η/Υ"
        assert sub.components == []


def test_final_snapshot(session: Session, seeded: SeedReport) -> None:
    """FR-INV-01: οριστική απογραφή με 237 γραμμές (233 + 4 υποστοιχεία)."""
    snap = session.scalars(select(Snapshot)).one()
    assert snap.state == SnapshotState.FINAL and snap.finalized_at is not None
    assert snap.source_type == "seed"
    assert (snap.inventory_no, snap.inventory_date.isoformat()) == ("999", "2024-12-13")
    assert snap.source_sha256 == hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    assert len(snap.items) == 237
    assert sum(1 for i in snap.items if i.parent_kt_code) == 4
    assert all(i.row_hash and len(i.row_hash) == 40 for i in snap.items)


def test_seeded_snapshot_is_immutable(session: Session, seeded: SeedReport) -> None:
    """ADR-0003: μετά το seed η απογραφή δεν αλλάζει."""
    with pytest.raises(IntegrityError, match="οριστική"):
        session.execute(text("UPDATE snapshot_item SET description = 'x'"))
    session.rollback()


def test_assets_fields(session: Session, seeded: SeedReport) -> None:
    """03 §5: κατάσταση «unknown», σειριακός από serial_candidate, model_key χωρίς σειριακό."""
    assets = session.scalars(select(Asset)).all()
    assert {a.status for a in assets} == {AssetStatus.UNKNOWN}
    snap_id = seeded.snapshot_id
    assert all(a.first_snapshot_id == a.last_seen_snapshot_id == snap_id for a in assets)
    assert all(a.kt_code and a.kt_code.startswith("ΚΤ-9") for a in assets)
    ops = [a for a in assets if a.model_key == "HUSHIDA OPS MINI PC"]
    assert len(ops) == 5
    assert sorted(a.serial for a in ops if a.serial) == ["SN00000007"]
    kit = session.scalars(select(Asset).where(Asset.kt_code == "ΚΤ-900043")).one()
    assert kit.serial == "SN00000001"


def test_categories_and_rules(session: Session, seeded: SeedReport) -> None:
    """FR-AST-12: κατηγορίες και επεξεργάσιμοι κανόνες στη βάση· κανένα είδος «Λοιπό»."""
    assert _count(session, Category) == len(DEFAULT_CATEGORIES)
    assert _count(session, CategoryRule) == len(DEFAULT_RULES)
    assert "Λοιπό" not in seeded.per_category
    assert sum(seeded.per_category.values()) == 237
    assert seeded.per_category["Σταθμός εργασίας"] == 31


def test_components(session: Session, seeded: SeedReport) -> None:
    """Συστατικά από τις γραμμές «- …» με είδος και δομημένα στοιχεία."""
    assert _count(session, Component) == seeded.components == 314
    kinds = Counter(session.scalars(select(Component.kind)).all())
    assert ComponentKind.OTHER not in kinds
    ram = session.scalars(select(Component).where(Component.kind == "ram")).first()
    assert ram is not None and "ram_gb" in ram.parsed_json
    asset = session.scalars(select(Asset).where(Asset.kt_code == "ΚΤ-900001")).one()
    assert [c.ord for c in asset.components] == [0, 1, 2, 3]
    assert {c.origin for c in asset.components} == {"official"}


def test_events_and_audit(session: Session, seeded: SeedReport) -> None:
    """FR-SYS-05: ένα event «imported» ανά είδος και μία εγγραφή audit για το seed."""
    events = session.scalars(select(Event)).all()
    assert len(events) == 237
    assert {(e.type, e.origin) for e in events} == {(EventType.IMPORTED, "import")}
    assert events[0].data_json == {"snapshot_id": seeded.snapshot_id, "inventory_no": "999"}
    audit = session.scalars(select(AuditLog)).one()
    assert (audit.entity, audit.action) == ("snapshot", "seed")
    assert audit.after_json["items"] == 233


def test_refuses_second_seed(session: Session, seeded: SeedReport) -> None:
    with pytest.raises(SeedError, match="ήδη"), session.begin():
        seed_inventory(session, SAMPLE)
    assert _count(session, Snapshot) == 1


def test_latin_codes_are_normalized(session: Session, tmp_path: Path) -> None:
    """ADR-0009: κωδικοί με λατινικά/κενά κανονικοποιούνται πριν την αποθήκευση."""
    source = _write(
        tmp_path,
        {
            "meta": {"inventory_no": "1", "inventory_date": "01/02/2025"},
            "items": [
                {
                    "code": "KT 900001",
                    "description": "DELL VOSTRO 3681",
                    "location": "Αποθήκη",
                    "subitems": [{"code": "kt-900002", "description": "TP-LINK TG-3269"}],
                }
            ],
        },
    )
    with session.begin():
        seed_inventory(session, source, extra_locations=())
    assert set(session.scalars(select(Asset.kt_code))) == {"ΚΤ-900001", "ΚΤ-900002"}
    assert (
        session.scalars(
            select(SnapshotItem.parent_kt_code).where(SnapshotItem.parent_kt_code.is_not(None))
        ).one()
        == "ΚΤ-900001"
    )
    assert session.scalars(select(Location.official_name)).one() == "ΑΠΟΘΗΚΗ"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (
            {
                "items": [{"code": "ΚΤ-1", "description": "x"}],
                "meta": {"inventory_date": "01/01/2025"},
            },
            "κωδικός",
        ),
        (
            {
                "items": [{"code": "ΚΤ-900001", "description": "x"}],
                "meta": {"inventory_date": "2025/13/01"},
            },
            "ημερομηνία",
        ),
        (
            {
                "meta": {"inventory_date": "01/01/2025"},
                "items": [
                    {"code": "ΚΤ-900001", "description": "a"},
                    {"code": "KT-900001", "description": "b"},
                ],
            },
            "Διπλός",
        ),
        ({"meta": {}, "items": []}, "δεν περιέχει"),
        ({"meta": {}}, "μορφή"),
    ],
)
def test_bad_seed_is_rejected_atomically(
    session: Session, tmp_path: Path, data: dict[str, object], message: str
) -> None:
    """Λάθος seed → σαφές σφάλμα και καμία μερική εγγραφή (μία συναλλαγή)."""
    source = _write(tmp_path, data)
    with pytest.raises(SeedError, match=message), session.begin():
        seed_inventory(session, source)
    assert _count(session, Location) == _count(session, Snapshot) == _count(session, Category) == 0


def test_missing_or_invalid_file(session: Session, tmp_path: Path) -> None:
    with pytest.raises(SeedError, match="Δεν βρέθηκε"):
        seed_inventory(session, tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(SeedError, match="JSON"):
        seed_inventory(session, bad)


def _load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_db", REPO_ROOT / "tools" / "seed_db.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """FR-SYS-03 + FR-INV-01: το εργαλείο εφαρμόζει migrations και κάνει seed σε νέα βάση."""
    cli = _load_cli()
    db = tmp_path / "new" / "mitroo.db"
    assert cli.main(["--sample", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "233 + 4 υποστοιχεία = 237" in out
    assert cli.main(["--sample", "--db", str(db)]) == 1
    assert "ήδη" in capsys.readouterr().err


def test_cli_uses_settings_db(config_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Χωρίς --db, η βάση προκύπτει από το paths.db των ρυθμίσεων."""
    cli = _load_cli()
    assert cli.main(["--sample", "--config", str(config_file)]) == 0
    assert (config_file.parent / "var" / "mitroo.db").is_file()
