"""Τεστ αναφορών R01/R02 (M3-T01 · FR-REP-01, FR-REP-03)."""

import io
import re

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Category
from app.domain.text import sort_key
from app.services.reports import (
    ReportParams,
    export_grouped,
    report_by_category,
    report_by_location,
)
from app.services.seed import SeedReport
from app.web.menu import MAIN_MENU
from tests.test_ui_base import _assert_local_urls
from tests.web_helpers import LAB, location_id

EXPECTED_PER_LOCATION = {
    "ΑΠΟΘΗΚΗ": 83,
    LAB: 58,
    "ΑΙΘΟΥΣΑ": 58,
    "ΔΙΟΙΚΗΣΗ": 14,
    "ΑΙΘΟΥΣΑ ΠΡΟΒΟΛΩΝ": 7,
    "ΕΚΦΕ 1": 7,
    "ΑΙΘΟΥΣΑ ΕΚΔΗΛΩΣΕΩΝ": 6,
}


# ── Service ──


def test_r01_all_locations(session: Session, seeded: SeedReport) -> None:
    """R01: ομάδες ανά χώρο με τα μεγέθη της απογραφής, στη σειρά των χώρων."""
    report = report_by_location(session, ReportParams())
    assert {s.title: s.count for s in report.sections} == EXPECTED_PER_LOCATION
    assert report.total == 233 and report.code == "R01" and report.criteria == []
    assert [c.header for c in report.columns] == [
        "Κωδικός",
        "Περιγραφή",
        "Κατηγορία",
        "Κατάσταση",
        "ΛΣ",
        "Ποσότητα",
    ]
    lab = next(s for s in report.sections if s.title == LAB)
    cats = [r.category for r in lab.rows]
    assert cats == sorted(
        cats, key=lambda c: __import__("app.domain.text", fromlist=["sort_key"]).sort_key(c)
    )
    assert lab.by_status == [("Άγνωστη", 58)]


def test_r01_selected_locations_and_status(session: Session, seeded: SeedReport) -> None:
    """R01 με επιλογή χώρων (και κενού) και κατάστασης."""
    lab = location_id(session, LAB)
    empty = location_id(session, "ΒΙΒΛΙΟΘΗΚΗ")  # κενός χώρος του seed
    params = ReportParams.build([str(lab), str(empty), "x"], statuses=["unknown", "λάθος"])
    report = report_by_location(session, params)
    # σειρά χώρων του seed: οι κενοί (ΕΡΓ. 2, ΒΙΒΛΙΟΘΗΚΗ) στο τέλος
    assert [(s.title, s.count) for s in report.sections] == [(LAB, 58), ("ΒΙΒΛΙΟΘΗΚΗ", 0)]
    assert ("Καταστάσεις", "Άγνωστη") in report.criteria
    assert report_by_location(session, ReportParams.build(statuses=["operational"])).sections == []


def test_r02_by_category(session: Session, seeded: SeedReport) -> None:
    """R02: ομάδες ανά κατηγορία (ελληνική σειρά), φίλτρο χώρου."""
    report = report_by_category(session, ReportParams())
    assert report.total == 233
    titles = [s.title for s in report.sections]
    assert titles == sorted(titles, key=sort_key)
    lab = location_id(session, LAB)
    in_lab = report_by_category(session, ReportParams.build([str(lab)]))
    assert in_lab.total == 58 and all(r.location == LAB for s in in_lab.sections for r in s.rows)
    cat = session.scalar(select(Category).where(Category.name == "Οθόνη"))
    assert cat is not None
    only = report_by_category(session, ReportParams.build(categories=[str(cat.id)]))
    assert [s.title for s in only.sections] == ["Οθόνη"]


def test_export_grouped(session: Session, seeded: SeedReport) -> None:
    """FR-REP-03: XLSX με στήλη ομάδας, φύλλο «Σύνοψη» (με σύνολο) και «Κριτήρια»."""
    export = export_grouped(report_by_location(session, ReportParams()), "04/12/2026 10:00")
    assert export.main.columns[0].header == "Χώρος" and len(export.main.rows) == 233
    [summary] = export.extra
    assert summary.rows[-1] == ["Σύνολο", 233, 233]
    assert ("Αναφορά", "R01 — Εξοπλισμός ανά χώρο") in export.criteria


# ── Web ──


def test_reports_menu_and_index(web: TestClient) -> None:
    assert next(m for m in MAIN_MENU if m.key == "reports").ready
    html = web.get("/reports").text
    assert 'href="/reports/r01"' in html and 'href="/reports/r02"' in html
    assert "έρχεται στην v0.6" in html
    assert web.get("/reports/r99").status_code == 404


def test_r01_page(web: TestClient, web_db: Session) -> None:
    html = web.get("/reports/r01").text
    assert "R01 · Εξοπλισμός ανά χώρο" in html and "Σύνοψη — 233 είδη" in html
    assert html.count('class="report-section"') == 7 and "data-print" in html
    _assert_local_urls(html, "/reports/r01")
    lab = location_id(web_db, LAB)
    filtered = web.get(f"/reports/r01?loc={lab}&status=unknown").text
    assert "Σύνοψη — 58 είδη" in filtered
    assert f'href="/reports/r01.xlsx?loc={lab}&amp;status=unknown"' in filtered
    assert re.search(rf'value="{lab}" checked', filtered)


def test_r02_page_and_exports(web: TestClient) -> None:
    html = web.get("/reports/r02").text
    assert "R02 · Εξοπλισμός ανά κατηγορία" in html
    xlsx = web.get("/reports/r02.xlsx")
    assert xlsx.status_code == 200 and "mitroo-tpe_r02_" in xlsx.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(xlsx.content))
    assert wb.sheetnames == ["R02", "Σύνοψη", "Κριτήρια"]
    assert [c.value for c in wb["R02"][1]] == [
        "Κατηγορία",
        "Κωδικός",
        "Περιγραφή",
        "Χώρος",
        "Κατάσταση",
        "ΛΣ",
        "Ποσότητα",
    ]
    assert wb["R02"].max_row == 234
    csv = web.get("/reports/r01.csv")
    assert csv.content.startswith(b"\xef\xbb\xbf") and csv.content.count(b"\r\n") == 234
    assert web.get("/reports/r99.xlsx").status_code == 404


# ── M3-T02: R03, R04 ──


def test_r03_by_model(session: Session, seeded: SeedReport) -> None:
    """R03: «22× LENOVO IDEAPAD…» πρώτο, σύνολο 233."""
    from app.services.reports import report_by_model

    report = report_by_model(session, ReportParams())
    assert report.total == 233 and report.code == "R03"
    first = report.sections[0]
    assert first.count == 22 and first.title.startswith("22× LENOVO IDEAPAD S10E")
    counts = [s.count for s in report.sections]
    assert counts == sorted(counts, reverse=True)


def test_r04_pivot_current(session: Session, seeded: SeedReport) -> None:
    """R04: χώρος × κατηγορία — σύνολα γραμμών = μεγέθη χώρων, γενικό σύνολο 233."""
    from app.services.reports import export_pivot, pivot_location_category

    pivot = pivot_location_category(session, ReportParams())
    assert pivot.total == 233 and pivot.source == "Τρέχον μητρώο"
    assert {r: pivot.row_total(r) for r in pivot.rows} == EXPECTED_PER_LOCATION
    assert sum(pivot.col_total(c) for c in pivot.cols) == 233
    assert pivot.cols == sorted(pivot.cols, key=sort_key) and pivot.rows[0] == LAB
    export = export_pivot(pivot, "x")
    assert export.main.rows[-1][0] == "Σύνολο" and export.main.rows[-1][-1] == 233
    assert export.main.columns[0].header == "Χώρος" and export.main.columns[-1].header == "Σύνολο"


def test_r04_pivot_from_snapshot(session: Session, seeded: SeedReport) -> None:
    """R04 από την οριστική απογραφή: ίδια σύνολα ανά χώρο (καμία αλλαγή ακόμη)."""
    import pytest

    from app.services.reports import pivot_location_category

    pivot = pivot_location_category(session, ReportParams(), seeded.snapshot_id)
    assert pivot.source.startswith("Απογραφή ") and pivot.total == 233
    assert {r: pivot.row_total(r) for r in pivot.rows} == EXPECTED_PER_LOCATION
    with_sub = pivot_location_category(
        session, ReportParams(with_subitems=True), seeded.snapshot_id
    )
    assert with_sub.total == 237
    with pytest.raises(LookupError):
        pivot_location_category(session, ReportParams(), 9999)


def test_r03_r04_pages(web: TestClient) -> None:
    html = web.get("/reports/r03").text
    assert "22× LENOVO IDEAPAD S10E" in html and "Σύνοψη — 233 είδη" in html
    pivot = web.get("/reports/r04").text
    assert (
        'class="pivot"' in pivot
        and "Τρέχον μητρώο" in pivot
        and '<th class="num">233</th>' in pivot
    )
    _assert_local_urls(pivot, "/reports/r04")
    snap = re.search(r'<option value="(\d+)">Απογραφή ', pivot)
    assert snap
    from_snap = web.get(f"/reports/r04?snap={snap.group(1)}").text
    assert "<strong>Πηγή:</strong> Απογραφή " in from_snap
    assert web.get("/reports/r04?snap=9999").status_code == 404
    wb = load_workbook(io.BytesIO(web.get(f"/reports/r04.xlsx?snap={snap.group(1)}").content))
    assert (
        wb.sheetnames == ["R04", "Κριτήρια"]
        and wb["R04"].cell(wb["R04"].max_row, 1).value == "Σύνολο"
    )
    assert web.get("/reports/r04.xlsx?snap=9999").status_code == 404
