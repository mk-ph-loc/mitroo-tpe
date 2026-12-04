"""Τεστ δελτίου μηχανήματος A4 και QR (M2-T06 · FR-REP-04)."""

import re
from urllib.parse import quote

import qrcode
from fastapi.testclient import TestClient

from app.config import Settings
from app.services.qr import qr_svg, qr_url
from tests.test_ui_base import _assert_local_urls

CODE = "ΚΤ-900002"
URL = "/assets/" + quote(CODE)


def test_qr_url_uses_base_url(settings: Settings) -> None:
    """Ο QR οδηγεί στο σταθερό `<base_url>/qr/<κωδικός>` (κωδικοποιημένο)."""
    assert qr_url(settings, CODE) == "http://127.0.0.1:8000/qr/%CE%9A%CE%A4-900002"
    slash = settings.model_copy(
        update={"app": settings.app.model_copy(update={"base_url": "http://192.0.2.60:8000/"})}
    )
    assert qr_url(slash, "ΤΟΠ-0001").startswith("http://192.0.2.60:8000/qr/%CE%A4")


def test_qr_svg_matches_qr_matrix() -> None:
    """Το SVG έχει ακριβώς τα μαύρα κελιά του πίνακα QR, χωρίς inline στυλ (CSP)."""
    text = "http://127.0.0.1:8000/qr/%CE%9A%CE%A4-900002"
    svg = str(qr_svg(text, 30, label="<ΚΤ>"))
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    assert f'viewBox="0 0 {n} {n}"' in svg and 'width="30mm"' in svg
    cells = set()
    for x, y, w in re.findall(r'<rect x="(\d+)" y="(\d+)" width="(\d+)" height="1"/>', svg):
        cells.update((int(x) + i, int(y)) for i in range(int(w)))
    expected = {(x, y) for y, row in enumerate(matrix) for x, v in enumerate(row) if v}
    assert cells == expected
    assert "style=" not in svg and "<title>&lt;ΚΤ&gt;</title>" in svg


def test_card_page(web: TestClient) -> None:
    """FR-REP-04: κεφαλίδα σχολείου, QR, στοιχεία, συστατικά, δίκτυο, ιστορικό, υπογραφή."""
    assert 'href="' + URL + '/card"' in web.get(URL).text
    resp = web.get(URL + "/card")
    assert resp.status_code == 200
    html = resp.text
    assert "Δοκιμαστικό Γυμνάσιο" in html and "Δελτίο μηχανήματος" in html  # από config.dev.yaml
    assert '<svg class="qr"' in html and "/qr/%CE%9A%CE%A4-900002" in html
    for heading in ("Συστατικά", "Δίκτυο", "Ιστορικό", "Βλάβες", "Σημειώσεις"):
        assert f"<h2>{heading}" in html
    assert "HP COMPAQ DC7900" in html and "Μνήμη RAM" in html and "Εισαγωγή" in html
    assert "Υπογραφή" in html and "data-print" in html
    assert re.search(r"Ημερομηνία: \d{2}/\d{2}/\d{4}", html)
    _assert_local_urls(html, URL + "/card")


def test_card_limits_history_to_15(web: TestClient) -> None:
    """Το δελτίο δείχνει τα τελευταία 15 γεγονότα (docs/05 §3)."""
    html = web.get(URL).text
    token = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert token
    for n in range(20):
        status = "operational" if n % 2 == 0 else "faulty"
        web.post(
            URL + "/status",
            data={"status": status, "csrf_token": token.group(1)},
            follow_redirects=False,
        )
    card = web.get(URL + "/card").text
    assert "Ιστορικό (τελευταία 15)" in card
    assert card.count("Αλλαγή κατάστασης") == 15


def test_card_not_found_and_canonical(web: TestClient) -> None:
    assert web.get("/assets/" + quote("ΚΤ-999999") + "/card").status_code == 404
    resp = web.get("/assets/kt900002/card", follow_redirects=False)
    assert resp.status_code == 301 and resp.headers["location"] == URL + "/card"


def test_qr_route(web: TestClient, seeded_settings: Settings, clock: object) -> None:
    """Το URL του QR οδηγεί στην καρτέλα· είναι δημόσιο όταν `public_qr` (η καρτέλα όχι)."""
    resp = web.get("/qr/" + quote(CODE), follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == URL
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as anon:
        first = anon.get("/qr/" + quote(CODE), follow_redirects=False)
        assert first.status_code == 303 and first.headers["location"] == URL
        assert anon.get(URL, follow_redirects=False).headers["location"].startswith("/login")


def test_print_css_has_card_rules() -> None:
    from app.web.deps import STATIC_DIR

    css = (STATIC_DIR / "css" / "print.css").read_text(encoding="utf-8")
    assert ".sheet" in css and "break-inside: avoid" in css
