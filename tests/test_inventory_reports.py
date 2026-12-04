"""M4-T07: αναφορές R05 (σύγκριση απογραφών), R12 (φύλλο ελέγχου), R13 (αναφορά καμπάνιας)."""

from __future__ import annotations

import io
import re

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, Location
from app.domain.diff import ChangeKind
from app.domain.enums import CheckResult, SnapshotSource
from app.services import campaigns as cs
from app.services import inventory as inv
from app.services import inventory_reports as ir
from tests.inventory_helpers import changed_sample
from tests.web_helpers import LAB, location_id


def _second_snapshot(session: Session) -> tuple[int, int, dict[str, str]]:
    first = inv.latest_final(session)
    assert first is not None
    parsed, codes = changed_sample()
    snap = inv.create_preview(session, parsed, SnapshotSource.CSV, "n.csv", b"n")
    inv.finalize(session, snap, inv.SyncOptions())
    session.commit()
    return first.id, snap.id, codes


def test_compare_snapshots(session: Session, seeded: object) -> None:
    """FR-INV-05 / R05: Α → Β με ομάδες αλλαγών."""
    a, b, codes = _second_snapshot(session)
    cmp = ir.compare_snapshots(session, a, b)
    assert [c.code for c in cmp.result.of_kind(ChangeKind.ADDED)] == [codes["added"]]
    assert [c.code for c in cmp.result.of_kind(ChangeKind.REMOVED)] == [codes["removed"]]
    assert {k for k, _ in cmp.groups()} >= {ChangeKind.ADDED, ChangeKind.MOVED}
    export = ir.export_comparison(cmp, "now")
    assert len(export.main.rows) == sum(len(v) for _, v in cmp.groups())
    assert export.extra[0].title == "Σύνοψη"
    reverse = ir.compare_snapshots(session, b, a)
    assert [c.code for c in reverse.result.of_kind(ChangeKind.REMOVED)] == [codes["added"]]
    try:
        ir.compare_snapshots(session, a, 10**6)
    except LookupError:
        pass
    else:  # pragma: no cover
        raise AssertionError("LookupError expected")


def test_check_sheets(session: Session, seeded: object) -> None:
    """R12: ένα φύλλο ανά χώρο, υποστοιχεία μετά τον γονέα τους."""
    lab = location_id(session, LAB)
    sheets = ir.check_sheets(session, [lab])
    assert len(sheets) == 1 and sheets[0].location is not None
    assert len(sheets[0].assets) == 58
    codes = [a.code for a in sheets[0].assets]
    for a in sheets[0].assets:
        if a.parent is not None:
            assert codes.index(a.parent.code) < codes.index(a.code)
    assert len(ir.check_sheets(session, [])) >= 7


def test_campaign_report(session: Session, seeded: object) -> None:
    lab = location_id(session, LAB)
    campaign = cs.create_campaign(session, "Δ", location_ids=[lab])
    checks = cs.location_checks(session, campaign, lab)
    cs.record_check(session, campaign, checks[0], "missing", comment="x")
    cs.record_check(session, campaign, checks[1], "found", observed_status="faulty")
    cs.add_unlisted(session, campaign, lab, "ΝΕΟ ΕΙΔΟΣ")
    session.commit()
    report = ir.campaign_report(session, campaign)
    assert len(report.checks) == 59
    assert len(report.of_result(CheckResult.MISSING)) == 1
    assert len(report.status_changes) == 1 and len(report.added) == 1
    export = ir.export_campaign(report, "now")
    assert export.main.rows[0][0] == "Δεν βρέθηκε"
    assert export.extra[0].rows[0][1] == 59


# ── web ──


def test_r05_page_and_exports(web: TestClient, web_db: Session) -> None:
    page = web.get("/reports/r05")
    assert page.status_code == 200 and "δύο οριστικές" in page.text
    a, b, codes = _second_snapshot(web_db)
    page = web.get("/reports/r05")
    assert page.status_code == 200 and codes["added"] in page.text and "Νέα (1)" in page.text
    assert web.get(f"/reports/r05?a={a}&b=99999").status_code == 404
    x = web.get(f"/reports/r05.xlsx?a={a}&b={b}")
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[:2] == ["Διαφορές", "Σύνοψη"]
    assert web.get(f"/reports/r05.csv?a={a}&b={b}").content.startswith(b"\xef\xbb\xbf")
    assert web.get("/reports/r05.csv?a=1&b=99999").status_code == 404


def test_r05_export_needs_two(web: TestClient) -> None:
    assert web.get("/reports/r05.xlsx").status_code == 400


def test_r12_page(web: TestClient, web_db: Session) -> None:
    page = web.get("/reports/r12")
    assert page.status_code == 200 and "check-table" not in page.text
    lab = location_id(web_db, LAB)
    other = web_db.scalar(select(Location.id).where(Location.id != lab))
    page = web.get(f"/reports/r12?loc={lab}&loc={other}")
    assert page.text.count('class="sheet checksheet"') == 2
    assert page.text.count("☐") >= 2 * (58 + 5)
    assert "Υπογραφή" in page.text


def test_r13_page_and_exports(web: TestClient, web_db: Session) -> None:
    lab = location_id(web_db, LAB)
    campaign = cs.create_campaign(web_db, "Αναφορά", location_ids=[lab])
    check = cs.location_checks(web_db, campaign, lab)[0]
    cs.record_check(web_db, campaign, check, "missing", comment="πουθενά")
    web_db.commit()
    url = f"/campaigns/{campaign.id}/report"
    page = web.get(url)
    asset = web_db.get(Asset, check.asset_id)
    assert asset is not None
    assert page.status_code == 200 and asset.code in page.text and "πουθενά" in page.text
    assert "Δεν βρέθηκε (1)" in page.text
    assert f'href="{url}"' in web.get(f"/campaigns/{campaign.id}").text
    x = web.get(url + ".xlsx")
    assert x.status_code == 200 and "kampania" in x.headers["content-disposition"]
    assert load_workbook(io.BytesIO(x.content)).sheetnames[:2] == ["Έλεγχοι", "Ανά χώρο"]
    assert web.get(url + ".csv").status_code == 200
    assert web.get("/campaigns/999/report").status_code == 404
    assert web.get("/campaigns/999/report.xlsx").status_code == 404


def test_catalog_links(web: TestClient) -> None:
    page = web.get("/reports").text
    for href in ("/reports/r05", "/inventory/pending", "/reports/r12", "/campaigns"):
        assert re.search(f'href="{re.escape(href)}"', page), href


def test_timeline(session: Session, seeded: object) -> None:
    """FR-INV-10: μεγέθη ανά απογραφή, ανά χώρο/κατηγορία, μεταβολή."""
    tl = ir.timeline(session)
    assert len(tl.points) == 1 and tl.points[0].items == 233 and tl.points[0].lines == 237
    assert tl.delta(0) is None
    assert sum(tl.series("by_location", n)[0] for n in tl.locations) == 233
    _second_snapshot(session)
    tl = ir.timeline(session)
    assert len(tl.points) == 2 and tl.delta(1) == 0  # +1 νέο, −1 αφαιρέθηκε
    assert "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ" in tl.locations
    assert tl.series("by_location", "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ") == [0, 2]
    export = ir.export_timeline(tl, "now")
    assert len(export.main.rows) == 2 and [s.title for s in export.extra] == [
        "Ανά χώρο",
        "Ανά κατηγορία",
    ]


def test_timeline_page(web: TestClient, web_db: Session) -> None:
    page = web.get("/inventory/timeline")
    assert page.status_code == 200 and "Ανά χώρο" in page.text and ">233<" in page.text
    _second_snapshot(web_db)
    page = web.get("/inventory/timeline")
    assert "R05" in page.text and "▲" in page.text
    x = web.get("/inventory/timeline.xlsx")
    assert load_workbook(io.BytesIO(x.content)).sheetnames == [
        "Χρονολόγιο",
        "Ανά χώρο",
        "Ανά κατηγορία",
        "Κριτήρια",
    ]
    assert web.get("/inventory/timeline.csv").status_code == 200
    assert 'href="/inventory/timeline"' in web.get("/inventory").text
