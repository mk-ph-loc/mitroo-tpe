"""Τεστ μηχανής σύγκρισης απογραφών (M4-T01 · docs/03 §4, FR-INV-03/05/06)."""

import json
from pathlib import Path

import pytest

from app.domain.diff import KIND_ORDER, ChangeKind, Row, diff, normalize_status

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample" / "seed_inventory_sample.json"


def r(code: str, desc: str = "HP COMPAQ DC7900", loc: str = "ΕΡΓΑΣΤΗΡΙΟ", **kw: object) -> Row:
    return Row(code, desc, loc, **kw)  # type: ignore[arg-type]


def kinds(result, code: str) -> set[ChangeKind]:  # type: ignore[no-untyped-def]
    return next(set(c.kinds) for c in result.changes if c.code == code)


def test_identical_sets() -> None:
    a = [r("ΚΤ-900001"), r("ΚΤ-900002", "DELL")]
    result = diff(a, list(reversed(a)))
    assert result.is_empty and result.unchanged == 2 and result.total_a == result.total_b == 2


def test_added_and_removed() -> None:
    """FR-INV-05: κωδικός μόνο στο B → νέο· μόνο στο A → αφαιρέθηκε."""
    result = diff([r("ΚΤ-900001"), r("ΚΤ-900002")], [r("ΚΤ-900002"), r("ΚΤ-900003")])
    assert kinds(result, "ΚΤ-900001") == {ChangeKind.REMOVED}
    assert kinds(result, "ΚΤ-900003") == {ChangeKind.ADDED}
    added = result.of_kind(ChangeKind.ADDED)[0]
    assert added.before is None and added.after is not None and added.location == "ΕΡΓΑΣΤΗΡΙΟ"
    removed = result.of_kind(ChangeKind.REMOVED)[0]
    assert removed.location == "ΕΡΓΑΣΤΗΡΙΟ"  # ο παλιός χώρος


def test_moved_status_quantity_described_reparented() -> None:
    a = [r("ΚΤ-900001", loc="ΑΠΟΘΗΚΗ", status="", quantity=1, components=("DDR2 4GB", "HDD 160GB"))]
    b = [
        r(
            "ΚΤ-900001",
            loc="ΕΡΓΑΣΤΗΡΙΟ",
            status="Με βλάβη",
            quantity=2,
            components=("HDD 160GB", "DDR2 8GB"),
            parent="ΚΤ-900099",
        )
    ]
    result = diff(a, b)
    assert kinds(result, "ΚΤ-900001") == {
        ChangeKind.MOVED,
        ChangeKind.STATUS,
        ChangeKind.QUANTITY,
        ChangeKind.DESCRIBED,
        ChangeKind.REPARENTED,
    }
    change = result.changes[0]
    assert change.components_added() == ("DDR2 8GB",) and change.components_removed() == (
        "DDR2 4GB",
    )


def test_normalization_ignores_cosmetics() -> None:
    """docs/03 §4: trim, κενά, κεφαλαία, ''' → \", συστατικά ως ταξινομημένο σύνολο."""
    a = [
        r("ΚΤ-900001", "lenovo  b50 15.6''' notebook ", " εργαστηριο ", components=("b", "a", " "))
    ]
    b = [r("ΚΤ-900001", 'LENOVO B50 15.6" NOTEBOOK', "ΕΡΓΑΣΤΗΡΙΟ", components=("A", "B"))]
    assert diff(a, b).is_empty


def test_status_mapping_between_kt_text_and_registry() -> None:
    """Η κατάσταση του Κτηματολογίου (κείμενο) συγκρίνεται με τις τιμές του μητρώου."""
    assert normalize_status("ΛΕΙΤΟΥΡΓΙΚΟ") == "operational"
    assert normalize_status("Με βλάβη") == "faulty"
    assert normalize_status("faulty") == "faulty"
    assert normalize_status("") == normalize_status(None) == "unknown"
    assert normalize_status("κάτι άλλο") == normalize_status("ΚΑΤΙ ΑΛΛΟ") == "κατι αλλο"
    a = [r("ΚΤ-900001", status="ΛΕΙΤΟΥΡΓΙΚΟ")]
    assert diff(a, [r("ΚΤ-900001", status="operational")]).is_empty
    assert kinds(diff(a, [r("ΚΤ-900001", status="faulty")]), "ΚΤ-900001") == {ChangeKind.STATUS}


def test_compare_status_off() -> None:
    a = [r("ΚΤ-900001", status="")]
    b = [r("ΚΤ-900001", status="faulty")]
    assert diff(a, b, compare_status=False).is_empty


def test_duplicate_codes_rejected() -> None:
    with pytest.raises(ValueError, match="Διπλός κωδικός ΚΤ-900001 στο σύνολο A"):
        diff([r("ΚΤ-900001"), r("ΚΤ-900001")], [])


def test_grouping_by_kind_and_location() -> None:
    a = [r("ΚΤ-900001", loc="Α"), r("ΚΤ-900002", loc="Α"), r("ΚΤ-900003", loc="Β")]
    b = [r("ΚΤ-900001", loc="Γ"), r("ΚΤ-900002", loc="Β"), r("ΚΤ-900004", loc="Β")]
    result = diff(a, b)
    counts = result.counts()
    assert list(counts) == list(KIND_ORDER)
    assert (
        counts[ChangeKind.MOVED] == 2
        and counts[ChangeKind.ADDED] == 1
        and counts[ChangeKind.REMOVED] == 1
    )
    moved = result.by_location(ChangeKind.MOVED)
    assert list(moved) == ["Β", "Γ"] and [c.code for c in moved["Β"]] == ["ΚΤ-900002"]
    assert ChangeKind.MOVED.label == "Μετακινήσεις"


def _sample_rows() -> list[Row]:
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    rows = []
    for item in data["items"]:
        rows.append(
            Row(
                item["code"],
                item["description"],
                item["location"],
                item["quantity"],
                "",
                tuple(item["components"]),
            )
        )
        for sub in item["subitems"]:
            rows.append(
                Row(sub["code"], sub["description"], item["location"], 1, "", (), item["code"])
            )
    return rows


def test_realistic_sample_scenario() -> None:
    """Το δείγμα (237 γραμμές) έναντι «νέας απογραφής»: 3 μετακινήσεις, 2 νέα, 1 αφαίρεση."""
    a = _sample_rows()
    assert len(a) == 237
    b = [row for row in a if row.code != "ΚΤ-900233"]
    b = [
        Row(x.code, x.description, "ΑΠΟΘΗΚΗ", x.quantity, x.status, x.components, x.parent)
        if x.code in {"ΚΤ-900001", "ΚΤ-900002", "ΚΤ-900003"}
        else x
        for x in b
    ]
    b += [
        Row("ΚΤ-900500", "DELL OPTIPLEX 3000", "ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1"),
        Row("ΚΤ-900501", "DELL P2422H", "ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1"),
    ]
    result = diff(a, b)
    counts = result.counts()
    assert (
        counts[ChangeKind.MOVED] == 3
        and counts[ChangeKind.ADDED] == 2
        and counts[ChangeKind.REMOVED] == 1
    )
    assert result.unchanged == 237 - 3 - 1
    assert sum(counts.values()) == len(result.changes) == 6


def test_performance_5000() -> None:
    """ADR-0003: αμελητέο κόστος για < 5.000 είδη."""
    import time

    a = [r(f"ΚΤ-9{n:05d}", loc=f"Χ{n % 20}") for n in range(5000)]
    b = [r(f"ΚΤ-9{n:05d}", loc=f"Χ{(n + (n % 7 == 0)) % 20}") for n in range(5000)]
    start = time.perf_counter()
    result = diff(a, b)
    assert time.perf_counter() - start < 1.0
    assert len(result.of_kind(ChangeKind.MOVED)) == len([n for n in range(5000) if n % 7 == 0])
