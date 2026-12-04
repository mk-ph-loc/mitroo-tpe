"""Τεστ αρχικής σελίδας και «Σχετικά» (M3-T05 · FR-SYS-07)."""

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.services.backup import create_backup
from app.services.dashboard import backup_status, build_dashboard
from app.services.schema import upgrade_schema
from app.services.seed import SeedReport
from tests.test_ui_base import _assert_local_urls
from tests.web_helpers import LAB


def test_dashboard_numbers(session: Session, seeded: SeedReport, settings: Settings) -> None:
    """Σύνολα ανά χώρο/κατηγορία/κατάσταση, R07, τελευταία απογραφή."""
    board = build_dashboard(session, settings, 2026)
    assert board.total == 233 and board.local == 0
    assert {b.label: b.value for b in board.by_location}[LAB] == 58
    assert board.max_location == 83 and board.by_location[0].label == LAB  # σειρά χώρων
    assert len(board.by_category) == 8 and board.by_category[0].value >= board.by_category[-1].value
    assert [(b.label, b.value) for b in board.by_status] == [("Άγνωστη", 233)]
    assert board.to_replace == 51 and board.to_upgrade == 2
    assert board.snapshot is not None and board.snapshot.inventory_no == seeded.inventory_no
    assert board.recent == []  # τα events της εισαγωγής δεν μετράνε


def test_backup_status(settings: Settings) -> None:
    """Προειδοποίηση όταν δεν υπάρχει αντίγραφο ή είναι παλαιότερο από 36 ώρες."""
    assert backup_status(settings).stale and backup_status(settings).age_text == "κανένα"
    upgrade_schema(settings.paths.db)
    info = create_backup(settings)
    assert not backup_status(settings).stale
    assert backup_status(settings, info.created + timedelta(hours=40)).stale
    old = create_backup(settings, now=datetime.now(UTC) - timedelta(days=5))
    latest = backup_status(settings).latest
    assert latest is not None and latest.path == info.path and old.path.exists()


def test_home_page(web: TestClient) -> None:
    html = web.get("/").text
    assert "είδη στο μητρώο" in html and "<meter" in html and "προς αντικατάσταση" in html
    assert "Αντίγραφα ασφαλείας: δεν υπάρχει κανένα ακόμη" in html  # προειδοποίηση
    assert 'href="/reports/r07"' in html and 'href="/about"' in html
    _assert_local_urls(html, "/")


def test_home_recent_changes(web: TestClient) -> None:
    url = "/assets/" + quote("ΚΤ-900002")
    token = re.search(r'name="csrf_token" value="([^"]+)"', web.get(url).text)
    assert token
    web.post(
        url + "/status",
        data={"status": "faulty", "note": "οθόνη", "csrf_token": token.group(1)},
        follow_redirects=False,
    )
    html = web.get("/").text
    assert "Κατάσταση: Άγνωστη → Με βλάβη (οθόνη)" in html and f'href="{url}"' in html


def test_about_page(web: TestClient) -> None:
    """FR-SYS-07: έκδοση, σχήμα βάσης, τελευταίο αντίγραφο."""
    from app import __version__
    from tests.test_backup import HEAD

    html = web.get("/about").text
    assert __version__ in html and "Έκδοση σχήματος βάσης" in html and HEAD in html
    assert "Τελευταίο αντίγραφο" in html
