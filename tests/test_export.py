"""Τεστ εξαγωγής λίστας σε XLSX/CSV (M1-T09 · FR-REP-03, NFR-09)."""

import csv
import io
import re
from datetime import date
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.config import Settings
from app.exporters.csv_export import to_csv
from app.exporters.table import Column, Export, Sheet
from app.exporters.xlsx import safe_title, to_xlsx
from app.services.assets import AssetQuery, export_assets, list_assets
from app.services.seed import SeedReport
from tests.web_helpers import LAB, location_id

NOW = "04/12/2026 01:30"


def _xlsx(data: bytes):  # type: ignore[no-untyped-def]
    return load_workbook(io.BytesIO(data))


def _csv_rows(data: bytes) -> list[list[str]]:
    assert data.startswith(b"\xef\xbb\xbf"), "χωρίς BOM το Excel δεν δείχνει ελληνικά"
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), delimiter=";"))


class _Headers(HTMLParser):
    """Κείμενα των <th> του πίνακα ειδών (class="assets")."""

    def __init__(self) -> None:
        super().__init__()
        self.headers: list[str] = []
        self._in_table = self._in_th = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table" and ("class", "assets") in attrs:
            self._in_table = True
        elif tag == "th" and self._in_table:
            self._in_th = True
            self.headers.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "th":
            self._in_th = False
        elif tag == "table":
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_th:
            self.headers[-1] += data


def screen_headers(html: str) -> list[str]:
    parser = _Headers()
    parser.feed(html)
    # η στήλη επιλογής (checkbox, χωρίς κείμενο) δεν είναι δεδομένο και δεν εξάγεται
    return [h for h in (re.sub(r"[▲▼]", "", h).strip() for h in parser.headers) if h]


SIMPLE = Export(
    main=Sheet(
        "Δοκιμή",
        [
            Column("Κωδικός"),
            Column("Περιγραφή", 40),
            Column("Ποσότητα", 8, "int"),
            Column("Ημ.", kind="date"),
        ],
        [
            ["ΚΤ-900001", "Οθόνη 22''", 1, date(2024, 12, 13)],
            ["ΚΤ-900002", '=HYPERLINK("x")', 2, None],
            ["ΚΤ-900003", "-5 βαθμοί; «ελληνικά»", 3, None],
        ],
    ),
    criteria=[("Χώρος", LAB)],
)


# ── Εξαγωγείς ──


def test_xlsx_structure() -> None:
    """FR-REP-03: κεφαλίδα, τύποι κελιών, πάγωμα, αυτόματο φίλτρο, φύλλο κριτηρίων."""
    wb = _xlsx(to_xlsx(SIMPLE))
    assert wb.sheetnames == ["Δοκιμή", "Κριτήρια"]
    ws = wb["Δοκιμή"]
    assert [c.value for c in ws[1]] == ["Κωδικός", "Περιγραφή", "Ποσότητα", "Ημ."]
    assert ws["A1"].font.bold and ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:D4"
    assert ws["B2"].value == "Οθόνη 22''"
    assert ws["C3"].value == 2 and isinstance(ws["C3"].value, int)
    assert ws["D2"].value.date() == date(2024, 12, 13) and ws["D2"].number_format == "DD/MM/YYYY"
    assert ws.column_dimensions["B"].width == 40
    assert [[c.value for c in r] for r in wb["Κριτήρια"].iter_rows()] == [["Χώρος", LAB]]


def test_xlsx_never_writes_formulas() -> None:
    """Ασφάλεια: κείμενο «=…» μένει κείμενο (δεν εκτελείται ως τύπος στο Excel)."""
    ws = _xlsx(to_xlsx(SIMPLE))["Δοκιμή"]
    assert ws["B3"].value == '=HYPERLINK("x")' and ws["B3"].data_type == "s"
    assert ws["B4"].data_type == "s"


def test_xlsx_sheet_titles_are_sanitized() -> None:
    assert safe_title("Ανά χώρο/κατηγορία: [όλα]?") == "Ανά χώρο-κατηγορία- -όλα--"
    assert len(safe_title("Α" * 50)) == 31 and safe_title("") == "Φύλλο"


def test_xlsx_empty_sheet() -> None:
    ws = _xlsx(to_xlsx(Export(main=Sheet("Κενό", [Column("Κωδικός")], []))))["Κενό"]
    assert ws.max_row == 1 and ws.auto_filter.ref is None


def test_csv_format_for_greek_excel() -> None:
    """FR-REP-03/NFR-04: UTF-8 με BOM, «;», CRLF, ημερομηνίες dd/mm/yyyy, ελληνικά."""
    data = to_csv(SIMPLE)
    assert b"\r\n" in data
    rows = _csv_rows(data)
    assert rows[0] == ["Κωδικός", "Περιγραφή", "Ποσότητα", "Ημ."]
    assert rows[1] == ["ΚΤ-900001", "Οθόνη 22''", "1", "13/12/2024"]
    assert rows[3][1] == "'-5 βαθμοί; «ελληνικά»"  # «;» μέσα σε κελί → σωστό quoting
    assert len(rows) == 4


def test_csv_neutralizes_formulas() -> None:
    """Ασφάλεια (CSV injection): κελιά που αρχίζουν με = + - @ παίρνουν απόστροφο."""
    rows = _csv_rows(to_csv(SIMPLE))
    assert rows[2][1] == '\'=HYPERLINK("x")'
    assert rows[2][2] == "2"  # οι αριθμοί δεν πειράζονται


def test_sheet_rejects_ragged_rows() -> None:
    with pytest.raises(ValueError, match="Γραμμή 1"):
        Sheet("Χ", [Column("A"), Column("B")], [["μόνο ένα"]])


# ── Service ──


def test_export_all_items_same_order_as_screen(session: Session, seeded: SeedReport) -> None:
    """Κριτήριο αποδοχής M1-T09: όλες οι σελίδες της λίστας, με τη σειρά της οθόνης."""
    export = export_assets(session, AssetQuery(sort="description"), NOW)
    assert len(export.main.rows) == 233
    screen = list_assets(session, AssetQuery(sort="description", per_page=200))
    assert [r[0] for r in export.main.rows[:200]] == [r.code for r in screen.rows]
    criteria = dict(export.criteria)
    assert criteria["Εξαγωγή"] == NOW and criteria["Είδη"] == "233"
    assert criteria["Ταξινόμηση"] == "Περιγραφή"


def test_export_filters_and_criteria(session: Session, seeded: SeedReport) -> None:
    """FR-REP-03: ίδια φίλτρα με την οθόνη· τα κριτήρια με ελληνικές ετικέτες."""
    loc = location_id(session, LAB)
    export = export_assets(session, AssetQuery(location_id=loc, status="unknown"), NOW)
    assert len(export.main.rows) == 58 and {r[3] for r in export.main.rows} == {LAB}
    criteria = dict(export.criteria)
    assert criteria["Χώρος"] == LAB and criteria["Κατάσταση"] == "Άγνωστη"
    assert criteria["Είδη"] == "58"
    xp = export_assets(session, AssetQuery(os="Windows XP"), NOW)
    assert len(xp.main.rows) == 27 and {r[5] for r in xp.main.rows} == {"Windows XP"}
    assert dict(xp.criteria)["Λειτουργικό σύστημα"] == "Windows XP"


def test_export_subitems_column_and_groups_sheet(session: Session, seeded: SeedReport) -> None:
    """Με υποστοιχεία → στήλη «Υποστοιχείο του»· με ομαδοποίηση → φύλλο ομάδων."""
    export = export_assets(session, AssetQuery(with_subitems=True, group="model"), NOW)
    assert export.main.columns[-1].header == "Υποστοιχείο του"
    parents = {r[0]: r[-1] for r in export.main.rows}
    assert parents["ΚΤ-900187"] == "ΚΤ-900186" and parents["ΚΤ-900186"] == ""
    assert len(export.main.rows) == 237
    [groups] = export.extra
    assert groups.title == "Ανά μοντέλο" and sum(r[1] for r in groups.rows) == 237
    wb = _xlsx(to_xlsx(export))
    assert wb.sheetnames == ["Εξοπλισμός", "Ανά μοντέλο", "Κριτήρια"]


def test_export_without_matches(session: Session, seeded: SeedReport) -> None:
    export = export_assets(session, AssetQuery(q="δεν-υπάρχει"), NOW)
    assert export.main.rows == [] and dict(export.criteria)["Είδη"] == "0"
    assert len(_csv_rows(to_csv(export))) == 1  # μόνο κεφαλίδα


# ── Web ──


def test_columns_as_on_screen(web: TestClient) -> None:
    """Κριτήριο αποδοχής M1-T09: στήλες του αρχείου = στήλες της οθόνης."""
    html = web.get("/assets").text
    headers = screen_headers(html)
    assert headers == ["Κωδικός", "Περιγραφή", "Κατηγορία", "Χώρος", "Κατάσταση", "ΛΣ", "Ποσότητα"]
    ws = _xlsx(web.get("/assets.xlsx").content).active
    assert [c.value for c in ws[1]] == headers
    assert _csv_rows(web.get("/assets.csv").content)[0] == headers


def test_xlsx_download(web: TestClient, web_db: Session) -> None:
    """Κριτήριο αποδοχής: το αρχείο ανοίγει· 58 γραμμές για το εργαστήριο."""
    loc = location_id(web_db, LAB)
    resp = web.get(f"/assets.xlsx?location_id={loc}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    disposition = resp.headers["content-disposition"]
    assert re.fullmatch(
        r'attachment; filename="mitroo-tpe_eksoplismos_\d{4}-\d{2}-\d{2}_\d{4}\.xlsx"', disposition
    )
    assert resp.headers["cache-control"] == "no-store"
    wb = _xlsx(resp.content)
    ws = wb["Εξοπλισμός"]
    assert ws.max_row == 1 + 58
    criteria = {r[0].value: r[1].value for r in wb["Κριτήρια"].iter_rows()}
    assert criteria["Χώρος"] == LAB and criteria["Είδη"] == "58"
    assert re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", criteria["Εξαγωγή"])


def test_csv_download(web: TestClient) -> None:
    resp = web.get("/assets.csv?q=dc7900")
    assert resp.status_code == 200 and resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["content-disposition"].endswith('.csv"')
    rows = _csv_rows(resp.content)
    assert len(rows) == 1 + 8 and all("DC7900" in r[1] for r in rows[1:])


def test_export_links_keep_filters_not_page(web: TestClient, web_db: Session) -> None:
    """Οι σύνδεσμοι εξαγωγής κρατούν τα κριτήρια αλλά όχι τη σελίδα (εξάγονται όλα)."""
    loc = location_id(web_db, LAB)
    html = web.get(f"/assets?location_id={loc}&sort=description&per=25&page=2").text
    assert f'href="/assets.xlsx?location_id={loc}&amp;sort=description"' in html
    assert f'href="/assets.csv?location_id={loc}&amp;sort=description"' in html
    fragment = web.get(
        f"/assets?location_id={loc}", headers={"HX-Request": "true", "HX-Target": "results"}
    )
    assert f'href="/assets.xlsx?location_id={loc}"' in fragment.text


def test_no_export_links_without_results(web: TestClient) -> None:
    assert "/assets.xlsx" not in web.get("/assets?q=δεν-υπάρχει").text


@pytest.mark.parametrize("query", ["page=9&per=7", "location_id=x", "sort=?&group=zz"])
def test_export_tolerates_bad_params(web: TestClient, query: str) -> None:
    assert web.get(f"/assets.xlsx?{query}").status_code == 200
    assert web.get(f"/assets.csv?{query}").status_code == 200


def test_export_requires_login(seeded_settings: Settings, clock: object) -> None:
    """FR-AUTH-04: η εξαγωγή μόνο με σύνδεση."""
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as c:
        for path in ("/assets.xlsx", "/assets.csv"):
            assert c.get(path, follow_redirects=False).status_code == 303
