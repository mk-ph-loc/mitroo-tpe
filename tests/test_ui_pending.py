"""M4-T05: σελίδα εκκρεμοτήτων Κτηματολογίου (FR-INV-06), «Περάστηκε», XLSX/CSV."""

from __future__ import annotations

import html
import io
import re

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, Location
from app.domain.enums import AssetStatus
from app.services.asset_actions import change_status, move_assets
from tests.inventory_helpers import sample_items
from tests.web_helpers import csrf

URL = "/inventory/pending"


def _changes(db: Session) -> tuple[str, str]:
    codes = [i["code"] for i in sample_items() if not i.get("subitems")][:2]
    a, b = (db.scalar(select(Asset).where(Asset.kt_code == c)) for c in codes)
    assert a is not None and b is not None
    other = db.scalar(select(Location.id).where(Location.id != a.location_id))
    assert other is not None
    move_assets(db, [a], other)
    change_status(db, [b], AssetStatus.FAULTY.value)
    db.commit()
    return codes[0], codes[1]


def test_empty_page(web: TestClient) -> None:
    page = web.get(URL)
    assert page.status_code == 200
    assert "<strong>0</strong> ανοιχτές" in page.text and "Μετακινήσεις" in page.text


def test_pending_shown_and_acknowledged(web: TestClient, web_db: Session) -> None:
    """FR-INV-06: λίστα ανά ομάδα, «✔ Περάστηκε», απόκρυψη, αναίρεση."""
    moved, status = _changes(web_db)
    page = web.get(URL)
    assert "<strong>2</strong> ανοιχτές" in page.text
    assert moved in page.text and status in page.text
    assert 'data-select-name="key"' in page.text
    key = html.unescape(
        next(v for v in re.findall(r'name="key" value="([^"]+)"', page.text) if v.startswith(moved))
    )
    r = web.post(
        URL + "/ack",
        data={"csrf_token": csrf(web, URL), "key": [key], "note": "πρωτ. 12"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == URL
    page = web.get(URL)
    assert "Σημειώθηκε 1" in page.text and "<strong>1</strong> ανοιχτές" in page.text
    assert moved not in page.text  # κρυμμένο
    page = web.get(URL + "?all=1")
    assert moved in page.text and "πρωτ. 12" in page.text and "Αναίρεση" in page.text
    r = web.post(
        URL + "/unack",
        data={"csrf_token": csrf(web, URL), "unkey": key, "all": "1"},
        follow_redirects=False,
    )
    assert r.headers["location"] == URL + "?all=1"
    assert "<strong>2</strong> ανοιχτές" in web.get(URL).text


def test_ack_without_selection(web: TestClient) -> None:
    r = web.post(URL + "/ack", data={"csrf_token": csrf(web, URL)}, follow_redirects=False)
    assert r.status_code == 303
    assert "Δεν επιλέχθηκε" in web.get(URL).text


def test_export_xlsx_and_csv(web: TestClient, web_db: Session) -> None:
    moved, _ = _changes(web_db)
    r = web.get(URL + ".xlsx")
    assert r.status_code == 200 and "ekkremotites" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[0] == "Εκκρεμότητες" and "Μετακινήσεις" in wb.sheetnames
    rows = list(wb["Εκκρεμότητες"].iter_rows(values_only=True))
    assert rows[0][0] == "Ομάδα" and len(rows) == 3
    assert any(moved in r for r in rows)
    csv = web.get(URL + ".csv")
    assert csv.status_code == 200 and csv.content.startswith(b"\xef\xbb\xbf")


def test_dashboard_shows_count(web: TestClient, web_db: Session) -> None:
    _changes(web_db)
    page = web.get("/")
    assert 'href="/inventory/pending"><strong>2</strong>' in page.text


def test_pending_route_not_swallowed_by_snapshot_route(web: TestClient) -> None:
    assert web.get(URL).status_code == 200
    assert web.get("/inventory").text.count("/inventory/pending") >= 1
