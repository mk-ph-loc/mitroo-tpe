"""M4-T06: οθόνες καμπάνιας — δημιουργία, έλεγχος ανά χώρο (κινητό), σάρωση, κλείσιμο, σύνδεση."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, Campaign, CampaignCheck
from app.domain.enums import AssetStatus, CheckResult
from tests.web_helpers import LAB, csrf, location_id


def _create(web: TestClient, web_db: Session, **extra: object) -> int:
    data: dict[str, object] = {"csrf_token": csrf(web, "/campaigns"), "name": "Δοκιμή"} | extra
    r = web.post("/campaigns", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    m = re.fullmatch(r"/campaigns/(\d+)", r.headers["location"])
    assert m
    return int(m.group(1))


def test_index_and_create(web: TestClient, web_db: Session) -> None:
    """FR-INV-07: δημιουργία από το τρέχον μητρώο, πρόοδος ανά χώρο."""
    page = web.get("/campaigns")
    assert page.status_code == 200 and "Νέα καμπάνια" in page.text
    cid = _create(web, web_db)
    page = web.get(f"/campaigns/{cid}")
    assert "0 / 237" in page.text and LAB in page.text and "Κλείσιμο καμπάνιας" in page.text
    page = web.get("/campaigns")
    assert "Ανοιχτή καμπάνια" in page.text and "Νέα καμπάνια" not in page.text
    assert 'href="/campaigns"' in web.get("/inventory").text


def test_second_open_campaign_rejected(web: TestClient, web_db: Session) -> None:
    _create(web, web_db)
    r = web.post(
        "/campaigns",
        data={"csrf_token": csrf(web, "/campaigns"), "name": "Β"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/campaigns"
    assert "ανοιχτή καμπάνια" in web.get("/campaigns").text


def test_location_checklist_and_actions(web: TestClient, web_db: Session) -> None:
    lab = location_id(web_db, LAB)
    cid = _create(web, web_db, loc=[str(lab)])
    url = f"/campaigns/{cid}/loc/{lab}"
    page = web.get(url)
    assert page.status_code == 200 and page.text.count('class="check-item') == 58
    assert "Σάρωση QR" in page.text and "Βρέθηκε είδος που δεν υπάρχει" in page.text
    ids = [int(x) for x in re.findall(r'id="c(\d+)"', page.text)]
    token = csrf(web, url)

    r = web.post(
        f"/campaigns/{cid}/checks/{ids[0]}",
        data={"csrf_token": token, "back": str(lab), "result": "found"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == f"{url}#c{ids[0]}"
    web.post(
        f"/campaigns/{cid}/checks/{ids[1]}",
        data={"csrf_token": token, "back": str(lab), "result": "missing", "comment": "όχι"},
    )
    other = next(o for o in re.findall(r'<option value="(\d+)">', page.text) if int(o) != lab)
    web.post(
        f"/campaigns/{cid}/checks/{ids[2]}",
        data={
            "csrf_token": token,
            "back": str(lab),
            "result": "elsewhere",
            "found_location_id": other,
            "observed_status": "faulty",
        },
    )
    r = web.post(
        f"/campaigns/{cid}/checks/{ids[3]}",
        data={"csrf_token": token, "back": str(lab), "result": "elsewhere"},
        follow_redirects=False,
    )
    assert "Επιλέξτε τον χώρο" in web.get(url).text

    results = {
        c.id: c.result
        for c in web_db.scalars(select(CampaignCheck).where(CampaignCheck.id.in_(ids[:4])))
    }
    assert results == {
        ids[0]: CheckResult.FOUND.value,
        ids[1]: CheckResult.MISSING.value,
        ids[2]: CheckResult.ELSEWHERE.value,
        ids[3]: CheckResult.UNCHECKED.value,
    }
    todo = web.get(url + "?show=todo")
    assert todo.text.count('class="check-item') == 55
    assert "3 / 58" in web.get(f"/campaigns/{cid}").text


def test_scan_and_unlisted(web: TestClient, web_db: Session) -> None:
    lab = location_id(web_db, LAB)
    cid = _create(web, web_db, loc=[str(lab)])
    url = f"/campaigns/{cid}/loc/{lab}"
    code = web_db.scalar(select(Asset.kt_code).where(Asset.location_id == lab))
    assert code
    r = web.post(
        url + "/scan",
        data={"csrf_token": csrf(web, url), "code": code.lower()},
        follow_redirects=False,
    )
    assert r.headers["location"] == url + "#scan"
    assert f"{code}: βρέθηκε" in web.get(url).text
    web.post(
        url + "/scan", data={"csrf_token": csrf(web, url), "code": "κάτι"}, follow_redirects=False
    )
    assert "Δεν βρέθηκε είδος" in web.get(url).text
    web.post(
        url + "/unlisted",
        data={"csrf_token": csrf(web, url), "description": "ΠΟΝΤΙΚΙ USB"},
        follow_redirects=False,
    )
    page = web.get(url)
    assert "ως «βρέθηκε»" in page.text and "ΠΟΝΤΙΚΙ USB" in page.text
    assert page.text.count('class="check-item') == 59


def test_close_and_link(web: TestClient, web_db: Session) -> None:
    """FR-INV-08: κλείσιμο → ευρήματα στο μητρώο → εκκρεμότητες· σύνδεση με απογραφή."""
    lab = location_id(web_db, LAB)
    cid = _create(web, web_db, loc=[str(lab)])
    url = f"/campaigns/{cid}"
    r = web.post(
        url + "/close",
        data={"csrf_token": csrf(web, url), "unchecked": "missing"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    page = web.get(url)
    assert "δεν βρέθηκαν 58" in page.text and "Σύνδεση με επίσημη απογραφή" in page.text
    assert "Κλείσιμο καμπάνιας" not in page.text
    web_db.expire_all()
    statuses = set(
        web_db.scalars(
            select(Asset.status).where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
        )
    )
    assert statuses == {AssetStatus.MISSING.value}
    assert "Δεν βρέθηκαν" in web.get("/inventory/pending").text
    # η λίστα του χώρου δεν έχει πια κουμπιά
    assert "✖ Δεν βρέθηκε" not in web.get(f"{url}/loc/{lab}").text

    snap = re.search(r'<option value="(\d+)">', page.text)
    assert snap
    web.post(
        url + "/link",
        data={"csrf_token": csrf(web, url), "snapshot_id": snap.group(1)},
        follow_redirects=False,
    )
    camp = web_db.get(Campaign, cid)
    web_db.refresh(camp)
    assert camp is not None and camp.linked_snapshot_id == int(snap.group(1))
    assert "Η σύνδεση με την απογραφή αποθηκεύτηκε" in web.get(url).text


def test_not_found(web: TestClient, web_db: Session) -> None:
    assert web.get("/campaigns/999").status_code == 404
    cid = _create(web, web_db)
    assert web.get(f"/campaigns/{cid}/loc/99999").status_code == 404
