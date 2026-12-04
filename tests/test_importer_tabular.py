"""Τεστ importer CSV/XLSX με αντιστοίχιση στηλών (M4-T03 · FR-INV-02)."""

from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.importers.pdf_ktimatologio import ParseError
from app.importers.tabular import (
    Table,
    guess_mapping,
    parse_mapping,
    parse_table,
    read_csv,
    read_table,
    read_xlsx,
)
from app.services.assets import AssetQuery, export_assets
from app.services.seed import SeedReport
from tests.web_helpers import LAB

DAY = date(2026, 1, 15)
CSV_SEMI = (
    "Κωδ. Κτημ.;Περιγραφή;Ποσ.;Χώρος;Κατάσταση;Σχόλια;Συστατικά;Υποστοιχείο του\n"
    "kt 900001;HP COMPAQ DC7900;1;ΑΠΟΘΗΚΗ;Με βλάβη;δεν ανάβει;WINDOWS VISTA | DDR2 4GB;\n"
    "ΚΤ-900500;ΚΑΡΤΑ ΓΡΑΦΙΚΩΝ;1;ΑΠΟΘΗΚΗ;;;;ΚΤ-900001\n"
    "ΚΤ-900002;DELL P2422H;2;ΕΡΓΑΣΤΗΡΙΟ;;;;\n"
)


def test_guess_mapping_greek_headers() -> None:
    headers = [
        "Κωδ. Κτημ.",
        "ΠΕΡΙΓΡΑΦΉ",
        "Ποσ.",
        "χώρος",
        "Κατάσταση",
        "Σχόλια",
        "Συστατικά",
        "Υποστοιχείο του",
    ]
    assert guess_mapping(headers) == {
        "code": 0,
        "description": 1,
        "quantity": 2,
        "location": 3,
        "status": 4,
        "comment": 5,
        "components": 6,
        "parent": 7,
    }
    assert guess_mapping(["Α", "Β"]) == {}


def test_parse_csv_semicolon() -> None:
    table = read_csv(CSV_SEMI.encode("utf-8-sig"))
    parsed = parse_table(table, guess_mapping(table.headers), "1001", DAY)
    first, second = parsed.items
    assert (
        first.code == "ΚΤ-900001"
        and first.status_text == "Με βλάβη"
        and first.comment_text == "δεν ανάβει"
    )
    assert first.components == ["WINDOWS VISTA", "DDR2 4GB"]
    assert [(s.code, s.description) for s in first.subitems] == [("ΚΤ-900500", "ΚΑΡΤΑ ΓΡΑΦΙΚΩΝ")]
    assert second.quantity == 2 and parsed.row_count == 3
    assert parsed.quality.complete and parsed.quality.codes_in_text == 3


def test_csv_comma_and_cp1253() -> None:
    text = "Κωδικός,Περιγραφή,Χώρος\nΚΤ-900001,Οθόνη,ΑΠΟΘΗΚΗ\n"
    table = read_csv(text.encode("cp1253"))
    assert table.headers == ["Κωδικός", "Περιγραφή", "Χώρος"]
    parsed = parse_table(table, guess_mapping(table.headers), "5", DAY)
    assert parsed.items[0].location == "ΑΠΟΘΗΚΗ" and parsed.items[0].quantity == 1


def test_problem_rows_are_reported() -> None:
    """Μη έγκυρος/διπλός κωδικός, χωρίς περιγραφή, ορφανό υποστοιχείο → αναφορά ποιότητας."""
    text = (
        "Κωδικός;Περιγραφή;Χώρος;Ποσότητα;Υποστοιχείο του\n"
        "ΚΤ-900001;Α;Χ;1;\n"
        "12345;Β;Χ;1;\n"
        "ΚΤ-900001;Γ;Χ;1;\n"
        "ΚΤ-900003;;Χ;1;\n"
        "ΚΤ-900004;Δ;Χ;δύο;\n"
        "ΚΤ-900005;Ε;Χ;1;ΚΤ-900999\n"
    )
    table = read_csv(text.encode())
    parsed = parse_table(table, guess_mapping(table.headers), "5", DAY)
    assert [i.code for i in parsed.items] == ["ΚΤ-900001", "ΚΤ-900004"]
    lines = parsed.quality.unparsed_lines
    assert any("Γραμμή 3: μη έγκυρος κωδικός «12345»" in x for x in lines)
    assert any("διπλός κωδικός ΚΤ-900001" in x for x in lines)
    assert any("ΚΤ-900003 χωρίς περιγραφή" in x for x in lines)
    assert any("μη έγκυρη ποσότητα «δύο»" in x for x in lines)
    assert any("γονικό ΚΤ-900999" in x for x in lines)
    assert not parsed.quality.complete


@pytest.mark.parametrize(
    ("mapping", "message"),
    [({"code": 0, "description": 1}, "Χώρος"), ({}, "Κωδικός ΚΤ, Περιγραφή, Χώρος")],
)
def test_required_mapping(mapping: dict[str, int], message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse_table(Table(["a", "b", "c"], [["ΚΤ-900001", "x", "y"]]), mapping, "5", DAY)


def test_parse_mapping_from_form() -> None:
    form = {"map_code": "2", "map_description": "0", "map_location": "", "map_status": "9"}
    assert parse_mapping(form, width=3) == {"code": 2, "description": 0}


def test_empty_and_invalid_files() -> None:
    with pytest.raises(ParseError, match="κενό"):
        read_csv(b"\n\n")
    with pytest.raises(ParseError, match="XLSX"):
        read_xlsx(b"PK\x03\x04 not really")
    with pytest.raises(ParseError, match="αριθμό απογραφής"):
        table = read_csv(CSV_SEMI.encode())
        parse_table(table, guess_mapping(table.headers), " ", DAY)


def test_roundtrip_own_xlsx_export(session: Session, seeded: SeedReport) -> None:
    """Η εξαγωγή XLSX της εφαρμογής (με υποστοιχεία) διαβάζεται πίσω: 233 είδη + 4 υποστοιχεία."""
    export = export_assets(session, AssetQuery(with_subitems=True), "x")
    table = read_table("eksoplismos.xlsx", to_xlsx(export))
    mapping = guess_mapping(table.headers)
    assert {"code", "description", "location", "status", "quantity", "parent"} <= set(mapping)
    parsed = parse_table(table, mapping, "1001", DAY)
    assert len(parsed.items) == 233 and parsed.row_count == 237 and parsed.quality.complete
    assert parsed.quality.per_location[LAB] == 58
    csv_table = read_table("eksoplismos.csv", to_csv(export))
    assert parse_table(csv_table, guess_mapping(csv_table.headers), "1001", DAY).row_count == 237
