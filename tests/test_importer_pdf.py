"""Τεστ importer εκτύπωσης Κτηματολογίου (M4-T02 · FR-INV-02, docs/04 Ροή Α)."""

import importlib.util
import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from app.importers.pdf_ktimatologio import ParseError, parse_layout, parse_pdf, pdf_to_layout

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LAYOUT = FIXTURES / "inventory_sample_layout.txt"
SMALL_PDF = FIXTURES / "inventory_sample_small.pdf"
SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample" / "seed_inventory_sample.json"
needs_pdftotext = pytest.mark.skipif(not shutil.which("pdftotext"), reason="χωρίς poppler-utils")


def test_layout_matches_sample_seed() -> None:
    """Κριτήριο αποδοχής: ίδιο αποτέλεσμα με το seed του δείγματος (233 είδη, 237 = 237)."""
    parsed = parse_layout(LAYOUT.read_text(encoding="utf-8"))
    assert (parsed.inventory_no, parsed.inventory_date) == ("999", date(2024, 12, 13))
    assert parsed.school == "ΗΜΕΡΗΣΙΟ ΓΥΜΝΑΣΙΟ ΔΟΚΙΜΩΝ"
    assert len(parsed.items) == 233 and parsed.row_count == 237
    seed = json.loads(SAMPLE.read_text(encoding="utf-8"))
    mine = parsed.to_seed()
    assert mine["meta"] == seed["meta"]
    keys = (
        *("code", "description", "quantity", "location", "components"),
        *("subitems", "extra", "serial_candidate", "description_full"),
    )
    for expected, got in zip(seed["items"], mine["items"], strict=True):
        assert {k: got[k] for k in keys} == {k: expected[k] for k in keys}, expected["code"]


def test_quality_report() -> None:
    """docs/04: αναφορά ποιότητας — κωδικοί στο κείμενο = αναγνωρισμένοι, ανά χώρο."""
    q = parse_layout(LAYOUT.read_text(encoding="utf-8")).quality
    assert q.complete and q.codes_in_text == q.codes_parsed == 237
    assert q.per_location["ΑΠΟΘΗΚΗ"] == 83 and q.per_location["ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1"] == 58
    assert q.lines() == ["Κωδικοί ΚΤ στο κείμενο: 237 · αναγνωρίστηκαν: 237 ✔"]


LAYOUT_WITH_STATUS = """
                     Απογραφή: 1001 15/01/2026
     ΗΜΕΡΗΣΙΟ ΓΥΜΝΑΣΙΟ ΔΟΚΙΜΩΝ στις 15/01/2026
     ΑΠΟΘΗΚΗ στις 15/01/2026
     ΚΤ-900001 HP COMPAQ DC7900                     1     ΜΕ ΒΛΑΒΗ       δεν ανάβει
                        - WINDOWS VISTA BUSINESS
                        - #ΚΤ-900500, ΚΑΡΤΑ ΓΡΑΦΙΚΩΝ
                          GT 1030
     ΚΤ-900002 DELL P2422H                           2
     ΕΚΦΕ 1 στις 15/01/2026
     Δεν υπάρχει απογεγραμμένος εξοπλισμός
"""


def test_status_comment_subitems_and_continuations() -> None:
    parsed = parse_layout(LAYOUT_WITH_STATUS)
    first, second = parsed.items
    assert (first.status_text, first.comment_text) == ("ΜΕ ΒΛΑΒΗ", "δεν ανάβει")
    assert first.components == ["WINDOWS VISTA BUSINESS"]
    subs = [(s.code, s.description) for s in first.subitems]
    assert subs == [("ΚΤ-900500", "ΚΑΡΤΑ ΓΡΑΦΙΚΩΝ GT 1030")]
    assert second.quantity == 2 and second.status_text == "" and second.location == "ΑΠΟΘΗΚΗ"
    assert parsed.row_count == 3 and parsed.quality.complete


def test_unrecognized_lines_are_reported() -> None:
    marker = "     ΑΠΟΘΗΚΗ στις"
    text = LAYOUT_WITH_STATUS.replace(marker, "     κάτι περίεργο εδώ\n" + marker)
    assert parse_layout(text).quality.unparsed_lines == ["κάτι περίεργο εδώ"]


def test_item_without_location_flags_quality() -> None:
    text = "Απογραφή: 5 01/01/2026\nΣΧΟΛΕΙΟ στις 01/01/2026\n     ΚΤ-900001 ΚΑΤΙ                1\n"
    quality = parse_layout(text).quality
    assert quality.without_location == 1 and not quality.complete


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("οτιδήποτε άλλο", "Απογραφή: <αριθμός>"),
        ("Απογραφή: 5 01/01/2026\nΣΧΟΛΕΙΟ στις 01/01/2026\n", "κανένα είδος"),
    ],
)
def test_not_an_inventory(text: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse_layout(text)


@needs_pdftotext
def test_pdf_end_to_end() -> None:
    """PDF → pdftotext -layout → ανάλυση (δείγμα 21 κωδικών με κατάσταση)."""
    parsed = parse_pdf(SMALL_PDF.read_bytes())
    assert parsed.inventory_no == "999"
    assert parsed.quality.codes_in_text == parsed.quality.codes_parsed == 21
    ups = parsed.items[-1]
    assert (ups.code, ups.location, ups.status_text) == ("ΚΤ-900990", "ΑΠΟΘΗΚΗ", "ΛΕΙΤΟΥΡΓΙΚΟ")


@needs_pdftotext
def test_pdf_errors() -> None:
    with pytest.raises(ParseError, match="δεν είναι PDF"):
        pdf_to_layout(b"PK\x03\x04 zip")
    with pytest.raises(ParseError):
        pdf_to_layout(b"%PDF-1.4 broken")


def test_cli_writes_seed_json(tmp_path: Path) -> None:
    """Το tools/parse_inventory.py φτιάχνει το JSON του seed (για private/seed)."""
    tool = Path(__file__).resolve().parent.parent / "tools" / "parse_inventory.py"
    spec = importlib.util.spec_from_file_location("parse_inventory", tool)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    assert cli.main([str(LAYOUT), str(tmp_path / "seed")]) == 0
    data = json.loads((tmp_path / "seed.json").read_text(encoding="utf-8"))
    assert len(data["items"]) == 233 and data["items"][0]["category"] == "Φορητός Η/Υ"
    assert (tmp_path / "seed.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    assert cli.main([str(tmp_path / "δεν-υπάρχει.pdf"), str(tmp_path / "x")]) == 1
