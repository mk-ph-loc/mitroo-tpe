"""M4-T04: οθόνες απογραφών — ανέβασμα, αντιστοίχιση, προεπισκόπηση, απόρριψη, οριστικοποίηση."""

from __future__ import annotations

import io
import re
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, Snapshot
from app.domain.enums import AssetStatus, SnapshotState
from tests.inventory_helpers import sample_items
from tests.web_helpers import csrf

FIXTURE_PDF = Path(__file__).parent / "fixtures" / "inventory_sample_small.pdf"


def _upload(web: TestClient, name: str, data: bytes, **fields: str):  # type: ignore[no-untyped-def]
    return web.post(
        "/inventory/upload",
        data={"csrf_token": csrf(web, "/inventory"), **fields},
        files={"file": (name, data)},
        follow_redirects=False,
    )


def _csv(changes: bool = True) -> bytes:
    lines = ["Κωδικός;Περιγραφή;Ποσότητα;Χώρος;Γονικό"]
    items = sample_items()
    for n, i in enumerate(items):
        loc = "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ" if changes and n == 1 else i["location"]
        if changes and n == 0:
            continue
        lines.append(f"{i['code']};{i['description']};{i.get('quantity') or 1};{loc};")
        for s in i.get("subitems") or []:
            lines.append(f"{s['code']};{s['description']};1;{loc};{i['code']}")
    if changes:
        lines.append("ΚΤ-999901;DELL OPTIPLEX 7090;1;ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ;")
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


def test_menu_and_index(web: TestClient) -> None:
    """Το μενού «Απογραφές» είναι ενεργό· η λίστα δείχνει την οριστική απογραφή του δείγματος."""
    page = web.get("/inventory")
    assert page.status_code == 200
    assert 'href="/inventory"' in page.text and "Νέα εισαγωγή" in page.text
    assert "οριστική" in page.text and ">999<" in page.text


def test_upload_rejects_unknown_type(web: TestClient) -> None:
    r = _upload(web, "x.txt", b"hello")
    assert r.status_code == 400 and "PDF, CSV ή XLSX" in r.text


def test_csv_requires_number_and_date(web: TestClient) -> None:
    r = _upload(web, "a.csv", _csv())
    assert r.status_code == 400 and "αριθμό και ημερομηνία" in r.text


def test_csv_flow_preview_and_finalize(web: TestClient, web_db: Session) -> None:
    """FR-INV-02..04: CSV → αντιστοίχιση → προεπισκόπηση → οριστικοποίηση με συγχρονισμό."""
    r = _upload(web, "nea.csv", _csv(), inventory_no="1000", inventory_date="2025-12-01")
    assert r.status_code == 303
    map_url = r.headers["location"]
    assert re.fullmatch(r"/inventory/map/[0-9a-f]{32}", map_url)

    page = web.get(map_url)
    assert page.status_code == 200 and "Αντιστοίχιση στηλών" in page.text
    assert re.search(
        r'name="map_code">\s*<option value="">— καμία —</option>\s*<option value="0" selected',
        page.text,
    )

    form = {"csrf_token": csrf(web, map_url), "action": "preview"}
    form |= {
        "map_code": "0",
        "map_description": "1",
        "map_quantity": "2",
        "map_location": "3",
        "map_parent": "4",
    }
    r = web.post(map_url, data=form, follow_redirects=False)
    assert r.status_code == 303, r.text
    detail_url = r.headers["location"]
    assert web.get(map_url, follow_redirects=False).status_code == 303  # τα προσωρινά σβήστηκαν

    page = web.get(detail_url)
    assert page.status_code == 200 and "προεπισκόπηση" in page.text
    assert "Σε σχέση με το τρέχον μητρώο" in page.text
    assert "ΚΤ-999901" in page.text and "Αφαιρέθηκαν" in page.text and "Μετακινήσεις" in page.text

    form = {"csrf_token": csrf(web, detail_url), "add": "1", "move": "1", "removed": "missing"}
    r = web.post(detail_url + "/finalize", data=form, follow_redirects=False)
    assert r.status_code == 303
    page = web.get(detail_url)
    assert "οριστικοποιήθηκε" in page.text and "νέα είδη: 1" in page.text
    assert "Οριστικοποίηση και συγχρονισμός" not in page.text

    snap = web_db.scalar(select(Snapshot).where(Snapshot.inventory_no == "1000"))
    assert snap is not None and snap.state == SnapshotState.FINAL.value
    added = web_db.scalar(select(Asset).where(Asset.kt_code == "ΚΤ-999901"))
    assert added is not None
    removed = web_db.scalar(select(Asset).where(Asset.kt_code == sample_items()[0]["code"]))
    assert removed is not None and removed.status == AssetStatus.MISSING.value


def test_mapping_missing_required_shows_error(web: TestClient) -> None:
    r = _upload(web, "nea.csv", _csv(), inventory_no="1000", inventory_date="2025-12-01")
    map_url = r.headers["location"]
    r = web.post(map_url, data={"csrf_token": csrf(web, map_url), "map_code": "0"})
    assert r.status_code == 400 and "Λείπει αντιστοίχιση" in r.text


def test_mapping_cancel(web: TestClient) -> None:
    r = _upload(web, "nea.csv", _csv(), inventory_no="1000", inventory_date="2025-12-01")
    map_url = r.headers["location"]
    r = web.post(
        map_url, data={"csrf_token": csrf(web, map_url), "action": "cancel"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/inventory"
    assert web.get(map_url, follow_redirects=False).status_code == 303


def test_bad_token_redirects(web: TestClient) -> None:
    assert web.get("/inventory/map/../../etc", follow_redirects=False).status_code in (303, 404)
    assert web.get("/inventory/map/zz", follow_redirects=False).status_code == 303


def test_xlsx_upload_goes_to_mapping(web: TestClient) -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(["Κωδικός ΚΤ", "Περιγραφή", "Χώρος"])
    ws.append(["ΚΤ-900001", "LAPTOP", "ΕΡΓΑΣΤΗΡΙΟ"])
    buf = io.BytesIO()
    wb.save(buf)
    r = _upload(web, "a.xlsx", buf.getvalue(), inventory_no="5", inventory_date="01/12/2025")
    assert r.status_code == 303 and "/inventory/map/" in r.headers["location"]


def test_pdf_upload_and_discard(web: TestClient, web_db: Session) -> None:
    # ίδιος αριθμός (999) με την απογραφή του δείγματος → χρειάζεται «παρ' όλα αυτά»
    r = _upload(web, "apografi.pdf", FIXTURE_PDF.read_bytes(), force="1")
    assert r.status_code == 303, r.text
    url = r.headers["location"]
    page = web.get(url)
    assert "Αναφορά ποιότητας" in page.text
    r = web.post(url + "/discard", data={"csrf_token": csrf(web, url)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/inventory"
    assert web.get(url).status_code == 404


def test_duplicate_upload_offers_force(web: TestClient) -> None:
    data = FIXTURE_PDF.read_bytes()
    r = _upload(web, "a.pdf", data)  # αριθμός 999 = αριθμός της οριστικής του δείγματος
    assert r.status_code == 400 and "Εισαγωγή παρ' όλα αυτά" in r.text
    assert "999/13/12/2024" in r.text
    assert _upload(web, "a.pdf", data, force="1").status_code == 303


def test_final_snapshot_has_no_actions(web: TestClient, web_db: Session) -> None:
    final = web_db.scalar(select(Snapshot).where(Snapshot.state == SnapshotState.FINAL.value))
    assert final is not None
    url = f"/inventory/{final.id}"
    page = web.get(url)
    assert page.status_code == 200 and "Απόρριψη" not in page.text
    r = web.post(url + "/discard", data={"csrf_token": csrf(web, url)}, follow_redirects=False)
    assert r.status_code == 303
    assert "Μόνο απογραφές σε προεπισκόπηση" in web.get(url).text


def test_unknown_snapshot_404(web: TestClient) -> None:
    assert web.get("/inventory/99999").status_code == 404


def test_requires_login(client: TestClient) -> None:
    r = client.get("/inventory", follow_redirects=False)
    assert r.status_code in (302, 303)


def test_stale_pending_imports_pruned(tmp_path: Path) -> None:
    import os

    from app.web.inventory import PENDING_TTL, _prune_pending

    old, new = tmp_path / "a.bin", tmp_path / "b.json"
    old.write_bytes(b"x")
    new.write_text("{}")
    past = old.stat().st_mtime - PENDING_TTL - 10
    os.utime(old, (past, past))
    _prune_pending(tmp_path)
    assert not old.exists() and new.exists()
