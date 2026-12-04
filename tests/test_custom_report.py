"""Τεστ δυναμικής αναφοράς και αποθηκευμένων αναφορών (M3-T04 · FR-REP-02, FR-REP-03)."""

import io
import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.services.assets import AssetQuery
from app.services.custom_report import (
    COLUMNS,
    DEFAULT_COLUMNS,
    MAX_SAVED,
    SavedReportError,
    build,
    delete_saved,
    export_custom,
    list_saved,
    parse_columns,
    save_report,
)
from app.services.seed import SeedReport
from tests.test_ui_base import _assert_local_urls
from tests.web_helpers import LAB, location_id


def test_parse_columns() -> None:
    """Στήλες στη σειρά του καταλόγου· άγνωστες αγνοούνται· καμία → προεπιλογή."""
    assert [c.key for c in parse_columns(["ram", "code", "άγνωστη", "os"])] == ["code", "os", "ram"]
    assert [c.key for c in parse_columns([])] == list(DEFAULT_COLUMNS)
    assert len(COLUMNS) >= 20


def test_build_and_export(session: Session, seeded: SeedReport) -> None:
    """FR-REP-02: φίλτρα της λίστας + στήλες + ομαδοποίηση → εξαγωγή με τις ίδιες στήλες."""
    lab = location_id(session, LAB)
    cols = parse_columns(["code", "os", "ram", "cpu"])
    result = build(session, AssetQuery(location_id=lab, group="os"), cols)
    assert len(result.rows) == 58 and result.groups and ("Χώρος", LAB) in result.criteria
    export = export_custom(result, "x", "Εργαστήριο — ΛΣ")
    # σειρά του καταλόγου στηλών, όχι της επιλογής
    assert [c.header for c in export.main.columns] == ["Κωδικός", "ΛΣ", "Επεξεργαστής", "RAM (GB)"]
    assert len(export.main.rows) == 58 and export.extra[0].title == "Ομάδες"
    assert 4 in {row[3] for row in export.main.rows}  # RAM ως αριθμός
    assert ("Αναφορά", "Εργαστήριο — ΛΣ") in export.criteria


def test_saved_reports(session: Session, seeded: SeedReport) -> None:
    """Αποθήκευση με όνομα (ίδιο όνομα → αντικατάσταση), λίστα, διαγραφή, όρια."""
    first = save_report(session, "  Windows XP ", "os=Windows+XP&col=code")
    assert first.name == "Windows XP" and first.url == "/reports/custom?os=Windows+XP&col=code"
    save_report(session, "windows xp", "os=Windows+XP")  # αντικατάσταση (χωρίς πεζά/κεφαλαία)
    save_report(session, "Αποθήκη", "location_id=1")
    names = [r.name for r in list_saved(session)]
    assert names == ["windows xp", "Αποθήκη"]
    with pytest.raises(SavedReportError, match="όνομα"):
        save_report(session, "  ", "")
    delete_saved(session, list_saved(session)[1].id)
    assert [r.name for r in list_saved(session)] == ["windows xp"]
    with pytest.raises(SavedReportError, match="δεν βρέθηκε"):
        delete_saved(session, 999)
    for n in range(MAX_SAVED - 1):
        save_report(session, f"r{n}", "")
    with pytest.raises(SavedReportError, match=str(MAX_SAVED)):
        save_report(session, "μία ακόμη", "")


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def test_custom_page(web: TestClient, web_db: Session) -> None:
    lab = location_id(web_db, LAB)
    url = f"/reports/custom?location_id={lab}&group=os&col=code&col=os&col=hostname"
    html = web.get(url).text
    assert "<strong>58</strong> είδη" in html and "<th>Hostname</th>" in html
    assert re.search(r'value="hostname" checked', html) and not re.search(
        r'value="serial" checked', html
    )
    assert f'href="/reports/custom.xlsx?location_id={lab}&amp;group=os&amp;col=code' in html
    _assert_local_urls(html, "/reports/custom")
    wb = load_workbook(
        io.BytesIO(web.get(url.replace("/reports/custom?", "/reports/custom.xlsx?")).content)
    )
    assert [c.value for c in wb["Αναφορά"][1]] == ["Κωδικός", "ΛΣ", "Hostname"]
    assert wb.sheetnames == ["Αναφορά", "Ομάδες", "Κριτήρια"]


def test_save_and_open_from_index(web: TestClient) -> None:
    """Αποθήκευση από τη σελίδα → εμφανίζεται στις «Αναφορές» → ανοίγει με τα ίδια κριτήρια."""
    html = web.get("/reports/custom?os=Windows+XP&col=code&col=os").text
    query = re.search(r'name="query" value="([^"]*)"', html)
    assert query
    resp = web.post(
        "/reports/custom/save",
        data={
            "name": "Μηχανήματα με XP",
            "query": query.group(1).replace("&amp;", "&"),
            "csrf_token": _csrf(html),
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"].startswith("/reports/custom?")
    assert "Αποθηκεύτηκε η αναφορά «Μηχανήματα με XP»." in web.get(resp.headers["location"]).text
    index = web.get("/reports").text
    link = re.search(r'<a href="(/reports/custom\?[^"]+)">Μηχανήματα με XP</a>', index)
    assert link
    reopened = web.get(link.group(1).replace("&amp;", "&")).text
    assert "<strong>27</strong> είδη" in reopened
    rid = re.search(r'action="/reports/saved/(\d+)/delete"', index)
    assert rid
    web.post(
        f"/reports/saved/{rid.group(1)}/delete",
        data={"csrf_token": _csrf(index)},
        follow_redirects=False,
    )
    assert "Μηχανήματα με XP" not in web.get("/reports").text


def test_save_without_name(web: TestClient) -> None:
    html = web.get("/reports/custom").text
    resp = web.post(
        "/reports/custom/save",
        data={"name": "", "query": "q=x", "csrf_token": _csrf(html)},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/reports/custom?q=x"
    assert "Δώστε όνομα" in web.get("/reports/custom?q=x").text


def test_custom_csv(web: TestClient) -> None:
    resp = web.get("/reports/custom.csv?col=code&col=serial&title=" + quote("Σειριακοί"))
    assert (
        resp.status_code == 200
        and resp.content.decode("utf-8-sig").splitlines()[0] == "Κωδικός;Σειριακός"
    )
