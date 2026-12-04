"""Τεστ ετικετών QR A4 και σελίδας προορισμού QR (M2-T07 · FR-AST-11, FR-AUTH-04)."""

import re
from urllib.parse import quote, urlencode

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Asset
from app.services.labels import LAYOUTS, assets_by_ids, build_sheet, get_layout, public_info
from app.services.seed import SeedReport
from tests.test_ui_base import _assert_local_urls
from tests.web_helpers import LAB, location_id

CODE = "ΚΤ-900002"


def _ids(session: Session, n: int) -> list[int]:
    return list(session.scalars(select(Asset.id).order_by(Asset.id).limit(n)))


# ── Service ──


def test_layouts_fit_a4() -> None:
    """Κάθε διάταξη αντιστοιχεί σε φύλλο A4 (το CSS έχει τις διαστάσεις της)."""
    from app.web.deps import STATIC_DIR

    css = (STATIC_DIR / "css" / "app.css").read_text(encoding="utf-8")
    for key, layout in LAYOUTS.items():
        assert f".label-page.l-{key}" in css
        assert layout.per_page == layout.cols * layout.rows
    assert get_layout("άγνωστο").key == "3x8" and get_layout("2x7").per_page == 14


def test_build_sheet_pages_and_skip(
    session: Session, seeded: SeedReport, settings: Settings
) -> None:
    """FR-AST-11: 30 ετικέτες σε 3x8 με 5 κενές θέσεις → 2 σελίδες (24 + 11)."""
    assets = assets_by_ids(session, _ids(session, 30))
    sheet = build_sheet(settings, assets, LAYOUTS["3x8"], skip=5)
    assert sheet.count == 30 and len(sheet.pages) == 2
    assert (
        sheet.pages[0][:5] == [None] * 5 and len(sheet.pages[0]) == 24 and len(sheet.pages[1]) == 11
    )
    first = sheet.pages[0][5]
    assert first is not None and first.code == assets[0].code and "<svg" in str(first.qr)
    assert build_sheet(settings, assets, LAYOUTS["3x8"], skip=99).skip == 23  # όριο σελίδας
    assert build_sheet(settings, [], LAYOUTS["3x8"]).pages == [[]]


def test_assets_by_ids_keeps_order(session: Session, seeded: SeedReport) -> None:
    ids = _ids(session, 3)
    order = [ids[2], ids[0], 999999, ids[1], ids[0]]
    assert [a.id for a in assets_by_ids(session, order)] == [ids[2], ids[0], ids[1]]


def test_public_info_has_no_sensitive_fields(session: Session, seeded: SeedReport) -> None:
    """Η δημόσια σελίδα δεν δείχνει σειριακό, δίκτυο, σημειώσεις, ιστορικό."""
    asset = session.scalar(select(Asset).where(Asset.kt_code == CODE))
    assert asset is not None
    info = public_info(asset)
    assert set(vars(info)) == {"code", "description", "category", "location", "status"}
    assert info.location == LAB and info.status == "Άγνωστη"


# ── Web: ετικέτες ──


def test_labels_page_by_ids(web: TestClient, web_db: Session) -> None:
    ids = _ids(web_db, 3)
    resp = web.get("/assets/labels?ids=" + ",".join(map(str, ids)) + "&layout=2x7&skip=1")
    assert resp.status_code == 200
    html = resp.text
    assert html.count('<div class="label">') == 3 and html.count("label-empty") == 1
    assert 'class="label-page l-2x7"' in html and html.count('<svg class="qr"') == 3
    assert '<option value="2x7" selected>' in html and 'name="ids" value="' in html
    assert "3 ετικέτες σε 1 σελίδα." in html
    _assert_local_urls(html, "/assets/labels")


def test_labels_for_whole_filter(web: TestClient, web_db: Session) -> None:
    """Ετικέτες για όλο το εργαστήριο (58) → 3 σελίδες των 24."""
    loc = location_id(web_db, LAB)
    html = web.get(f"/assets/labels?all=1&location_id={loc}").text
    assert html.count('<div class="label">') == 58 and html.count('class="label-page l-3x8"') == 3


def test_labels_empty_selection(web: TestClient) -> None:
    html = web.get("/assets/labels").text
    assert "Δεν επιλέχθηκε κανένα είδος" in html


def test_bulk_labels_redirect(web: TestClient, web_db: Session) -> None:
    """FR-AST-09: «Μαζικές ενέργειες → Ετικέτες QR» για επιλεγμένα ή για όλο το φίλτρο."""
    html = web.get("/assets").text
    assert 'value="labels"' in html
    token = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert token
    ids = re.findall(r'name="ids" value="(\d+)"', html)[:2]
    resp = web.post(
        "/assets/bulk",
        data={"action": "labels", "ids": ids, "csrf_token": token.group(1)},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/assets/labels?ids=" + ",".join(
        ids
    )
    loc = location_id(web_db, LAB)
    resp = web.post(
        "/assets/bulk",
        data={
            "action": "labels",
            "scope": "all",
            "list_query": urlencode({"location_id": loc}),
            "csrf_token": token.group(1),
        },
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/assets/labels?all=1&location_id={loc}"


def test_card_has_label_link(web: TestClient, web_db: Session) -> None:
    asset = web_db.scalar(select(Asset).where(Asset.kt_code == CODE))
    assert asset is not None
    assert f'href="/assets/labels?ids={asset.id}"' in web.get("/assets/" + quote(CODE)).text


# ── Web: σελίδα προορισμού QR ──


def test_public_qr_page(seeded_settings: Settings, clock: object) -> None:
    """FR-AUTH-04: χωρίς σύνδεση και με `public_qr` → σελίδα με βασικά στοιχεία, χωρίς ευαίσθητα."""
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as anon:
        resp = anon.get("/qr/" + quote(CODE))
        assert resp.status_code == 200
        html = resp.text
        assert CODE in html and "HP COMPAQ DC7900" in html and LAB in html
        assert "/login?next=%2Fassets%2F%25CE%259A%25CE%25A4-900002" in html
        for hidden in ("Σειριακός", "MAC", "Hostname", "Ιστορικό", 'csrf_token" value'):
            assert hidden not in html
        assert anon.get("/qr/" + quote("ΚΤ-999999")).status_code == 404


@pytest.mark.parametrize("public", [False])
def test_private_qr_requires_login(seeded_settings: Settings, clock: object, public: bool) -> None:
    """Με `public_qr: false` το /qr/ ζητά σύνδεση και μετά οδηγεί στην καρτέλα."""
    from app.main import create_app

    closed = seeded_settings.model_copy(
        update={"app": seeded_settings.app.model_copy(update={"public_qr": public})}
    )
    with TestClient(create_app(closed)) as anon:
        resp = anon.get("/qr/" + quote(CODE), follow_redirects=False)
        assert resp.status_code == 303 and resp.headers["location"].startswith(
            "/login?next=%2Fqr%2F"
        )
