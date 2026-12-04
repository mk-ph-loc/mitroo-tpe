"""Τεστ μετακίνησης/αλλαγής κατάστασης, μεμονωμένα και μαζικά (M2-T02 · FR-AST-06/07/09)."""

import re
from urllib.parse import quote, urlencode

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location
from app.services.asset_actions import (
    MAX_BULK,
    ActionError,
    ActionResult,
    change_status,
    load_assets,
    move_assets,
    parse_note,
    summary_message,
)
from app.services.assets import AssetQuery, list_assets
from app.services.seed import SeedReport
from tests.web_helpers import LAB, location_id

PARENT = "ΚΤ-900186"  # έχει 2 υποστοιχεία στο δείγμα
STORE = "ΑΠΟΘΗΚΗ"


def _asset(session: Session, code: str) -> Asset:
    asset = session.scalar(select(Asset).where(Asset.kt_code == code))
    assert asset is not None
    return asset


def _events(session: Session, asset: Asset, kind: str) -> list[Event]:
    return list(
        session.scalars(select(Event).where(Event.asset_id == asset.id, Event.type == kind))
    )


# ── Service ──


def test_move_records_event_and_audit(session: Session, seeded: SeedReport) -> None:
    """FR-AST-06: μετακίνηση → event `moved` (από/προς, σημείωση) και audit_log."""
    asset = _asset(session, "ΚΤ-900002")
    store = location_id(session, STORE)
    result = move_assets(session, [asset], store, "για επισκευή")
    session.commit()
    assert result.count == 1 and asset.location_id == store
    [event] = _events(session, asset, "moved")
    assert event.data_json == {
        "from": {"location_id": location_id(session, LAB), "location": LAB},
        "to": {"location_id": store, "location": STORE},
        "note": "για επισκευή",
    }
    audit = session.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert audit is not None and audit.action == "move" and audit.after_json["location"] == STORE


def test_move_takes_subitems(session: Session, seeded: SeedReport) -> None:
    """Τα υποστοιχεία (κάρτες, δίσκοι) ακολουθούν τον γονέα — με δικό τους event."""
    parent = _asset(session, PARENT)
    target = next(
        loc.id
        for loc in session.scalars(select(Location))
        if loc.id != parent.location_id and loc.official_name != STORE
    )
    result = move_assets(session, [parent], target)
    assert result.count == 3 and result.with_subitems == 2
    for sub in parent.subitems:
        assert sub.location_id == target and len(_events(session, sub, "moved")) == 1
    assert summary_message(result, "Μετακινήθηκε") == "Μετακινήθηκε 1 είδος (+2 υποστοιχεία)."


def test_move_unchanged_and_errors(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session, "ΚΤ-900002")
    result = move_assets(session, [asset], asset.location_id or 0)
    assert result.count == 0 and result.unchanged == 1
    assert _events(session, asset, "moved") == []
    assert summary_message(result, "Μετακινήθηκαν").startswith("Καμία αλλαγή")
    with pytest.raises(ActionError, match="Άγνωστος χώρος"):
        move_assets(session, [asset], 9999)


def test_change_status(session: Session, seeded: SeedReport) -> None:
    """FR-AST-07: αλλαγή κατάστασης → event `status`· «Αποσύρθηκε» ορίζει retired_at."""
    asset = _asset(session, "ΚΤ-900003")
    result = change_status(session, [asset], "faulty", "δεν ανάβει")
    assert result.count == 1 and asset.status == "faulty" and asset.retired_at is None
    [event] = _events(session, asset, "status")
    assert event.data_json == {
        "from": {"status": "unknown"},
        "to": {"status": "faulty"},
        "note": "δεν ανάβει",
    }
    change_status(session, [asset], "disposed")
    assert asset.retired_at is not None
    change_status(session, [asset], "operational")
    assert asset.retired_at is None and len(_events(session, asset, "status")) == 3
    assert change_status(session, [asset], "operational").unchanged == 1
    with pytest.raises(ActionError, match="Άγνωστη κατάσταση"):
        change_status(session, [asset], "χαλασμένο")


def test_bulk_status_on_lab(session: Session, seeded: SeedReport) -> None:
    """FR-AST-09: όλο το εργαστήριο σε «Λειτουργικό» — 58 events, ένα ανά είδος."""
    lab = location_id(session, LAB)
    ids = [r.id for r in list_assets(session, AssetQuery(location_id=lab, per_page=100)).rows]
    result = change_status(session, load_assets(session, ids), "operational")
    session.commit()
    assert result.count == 58
    assert list_assets(session, AssetQuery(status="operational")).total == 58
    count = session.scalar(select(func.count()).select_from(Event).where(Event.type == "status"))
    assert count == 58


def test_load_assets_limits(session: Session, seeded: SeedReport) -> None:
    with pytest.raises(ActionError, match="κανένα"):
        load_assets(session, [])
    with pytest.raises(ActionError, match="δεν υπάρχουν"):
        load_assets(session, [1, 999999])
    with pytest.raises(ActionError, match=str(MAX_BULK)):
        load_assets(session, range(1, MAX_BULK + 2))
    assert parse_note("  σημείωση ") == "σημείωση"
    with pytest.raises(ActionError, match="Σημείωση"):
        parse_note("x" * 301)


def test_summary_message() -> None:
    assert (
        summary_message(ActionResult(unchanged=2), "Χ") == "Καμία αλλαγή — τα είδη ήταν ήδη έτσι."
    )


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def test_single_move_from_card(web: TestClient, web_db: Session) -> None:
    """FR-AST-06: φόρμα στην καρτέλα → 303, μήνυμα μία φορά, ιστορικό «Χώρος: Α → Β»."""
    url = "/assets/" + quote("ΚΤ-900002")
    html = web.get(url).text
    assert 'action="' + url + '/move"' in html and 'action="' + url + '/status"' in html
    store = location_id(web_db, STORE)
    resp = web.post(
        url + "/move",
        data={"location_id": str(store), "note": "επισκευή", "csrf_token": _csrf(html)},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == url + "#istoriko"
    card = web.get(url).text
    assert "Μετακινήθηκε 1 είδος." in card
    assert f"Χώρος: {LAB} → {STORE} (επισκευή)" in card
    assert "Μετακινήθηκε 1 είδος." not in web.get(url).text  # το μήνυμα εμφανίζεται μία φορά


def test_single_status_and_error_flash(web: TestClient) -> None:
    url = "/assets/" + quote("ΚΤ-900003")
    token = _csrf(web.get(url).text)
    web.post(
        url + "/status", data={"status": "repair", "csrf_token": token}, follow_redirects=False
    )
    card = web.get(url).text
    assert "Κατάσταση: Άγνωστη → Σε επισκευή" in card
    web.post(url + "/status", data={"status": "λάθος", "csrf_token": token}, follow_redirects=False)
    assert 'role="alert" class="flash">Άγνωστη κατάσταση.' in web.get(url).text


def test_bulk_selected_from_list(web: TestClient, web_db: Session) -> None:
    """FR-AST-09: επιλογή γραμμών στη λίστα → μαζική κατάσταση → επιστροφή στο ίδιο φίλτρο."""
    lab = location_id(web_db, LAB)
    html = web.get(f"/assets?location_id={lab}").text
    assert "data-bulk" in html and 'name="ids"' in html
    ids = re.findall(r'name="ids" value="(\d+)"', html)[:3]
    data = {
        "ids": ids,
        "action": "status",
        "status": "operational",
        "scope": "selected",
        "csrf_token": _csrf(html),
        "return_to": f"/assets?location_id={lab}",
    }
    resp = web.post("/assets/bulk", data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == f"/assets?location_id={lab}"
    page = web.get(resp.headers["location"]).text
    assert "Άλλαξε η κατάσταση σε 3 είδη." in page


def test_bulk_all_filtered(web: TestClient, web_db: Session) -> None:
    """FR-AST-09: «όλα τα αποτελέσματα του φίλτρου» — μετακίνηση 58 ειδών του εργαστηρίου."""
    lab, store = location_id(web_db, LAB), location_id(web_db, STORE)
    html = web.get(f"/assets?location_id={lab}").text
    data = {
        "scope": "all",
        "list_query": urlencode({"location_id": lab}),
        "action": "move",
        "location_id": str(store),
        "csrf_token": _csrf(html),
        "return_to": "/assets",
    }
    web.post("/assets/bulk", data=data, follow_redirects=False)
    assert "<strong>58</strong>" not in web.get(f"/assets?location_id={lab}").text
    assert "<strong>141</strong> είδη" in web.get(f"/assets?location_id={store}").text  # 83 + 58


def test_bulk_errors_and_safety(web: TestClient) -> None:
    html = web.get("/assets").text
    token = _csrf(html)
    # χωρίς επιλογή → μήνυμα σφάλματος
    web.post(
        "/assets/bulk",
        data={"action": "status", "status": "faulty", "csrf_token": token},
        follow_redirects=False,
    )
    assert "Δεν επιλέχθηκε κανένα είδος." in web.get("/assets").text
    # εξωτερικό return_to → πίσω στη λίστα (όχι open redirect)
    resp = web.post(
        "/assets/bulk",
        data={"action": "x", "csrf_token": token, "return_to": "https://example.org/"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/assets"
    # χωρίς CSRF → 403
    assert web.post("/assets/bulk", data={"action": "status"}).status_code == 403
