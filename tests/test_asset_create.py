"""Τεστ νέου είδους, σύνδεσης με ΚΤ και υποστοιχείων (M2-T03 · FR-AST-08, ADR-0004)."""

import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Category, Event
from app.services.asset_create import (
    CreateError,
    NewAsset,
    create_asset,
    db_categorizer,
    link_kt,
    set_parent,
)
from app.services.asset_edit import apply_edit, form_values, validate
from app.services.assets import AssetQuery, list_assets
from app.services.seed import SeedReport
from tests.web_helpers import LAB, location_id

PARENT = "ΚΤ-900002"


def _asset(session: Session, code: str) -> Asset:
    asset = session.scalar(
        select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code))
    )
    assert asset is not None
    return asset


def _events(session: Session, asset: Asset) -> list[str]:
    return [
        e.type
        for e in session.scalars(select(Event).where(Event.asset_id == asset.id).order_by(Event.id))
    ]


# ── Service ──


def test_create_local_asset(session: Session, seeded: SeedReport) -> None:
    """FR-AST-08(β): τοπικό είδος → επόμενος ΤΟΠ-nnnn, αυτόματη κατηγορία, event created."""
    lab = location_id(session, LAB)
    asset = create_asset(
        session, NewAsset("Mini PC DELL OPTIPLEX 3000 προσωπικό", lab, note="δωρεά")
    )
    session.commit()
    assert asset.local_code == "ΤΟΠ-0001" and asset.kt_code is None and asset.code == "ΤΟΠ-0001"
    assert asset.category is not None and asset.category.name == "Mini PC / OPS"
    assert asset.model_key and asset.status == "operational"
    assert _events(session, asset) == ["created"]
    second = create_asset(session, NewAsset("Router δοκιμών", lab))
    assert second.local_code == "ΤΟΠ-0002"
    audit = session.scalars(select(AuditLog).where(AuditLog.action == "create")).first()
    assert audit is not None and audit.after_json["local_code"] == "ΤΟΠ-0001"
    assert list_assets(session, AssetQuery(local_only=True)).total == 2


def test_create_with_kt(session: Session, seeded: SeedReport) -> None:
    """FR-AST-08(α): νέα παραλαβή με κωδικό ΚΤ (κανονικοποίηση, μοναδικότητα)."""
    lab = location_id(session, LAB)
    asset = create_asset(session, NewAsset("DELL VOSTRO 3020", lab, kt_code="kt 999001"))
    assert asset.kt_code == "ΚΤ-999001" and asset.local_code is None
    with pytest.raises(CreateError, match="υπάρχει ήδη") as err:
        create_asset(session, NewAsset("Άλλο", lab, kt_code="ΚΤ-999001"))
    assert err.value.field == "kt_code"
    with pytest.raises(CreateError, match="Μη έγκυρος"):
        create_asset(session, NewAsset("Άλλο", lab, kt_code="12345"))


@pytest.mark.parametrize(
    ("data", "field"),
    [
        (NewAsset("", 1), "description"),
        (NewAsset("Χ", None), "location_id"),
        (NewAsset("Χ", 9999), "location_id"),
        (NewAsset("Χ", 1, quantity=0), "quantity"),
        (NewAsset("Χ", 1, status="λάθος"), "status"),
        (NewAsset("Χ", 1, category_id=9999), "category_id"),
        (NewAsset("Χ", 1, parent_code="ΚΤ-999999"), "parent_code"),
    ],
)
def test_create_validation(
    session: Session, seeded: SeedReport, data: NewAsset, field: str
) -> None:
    with pytest.raises(CreateError) as err:
        create_asset(session, data)
    assert err.value.field == field


def test_create_subitem_inherits_location(session: Session, seeded: SeedReport) -> None:
    """Υποστοιχείο: παίρνει τον χώρο του γονέα· ένα μόνο επίπεδο."""
    parent = _asset(session, PARENT)
    child = create_asset(session, NewAsset("Κάρτα γραφικών GT 1030", None, parent_code="kt900002"))
    assert child.parent is parent and child.location_id == parent.location_id
    with pytest.raises(CreateError, match="ένα επίπεδο"):
        create_asset(session, NewAsset("Χ", None, parent_code=child.code))


def test_link_local_to_kt(session: Session, seeded: SeedReport) -> None:
    """FR-AST-08: σύνδεση τοπικού με ΚΤ — κρατά και τον τοπικό κωδικό, event kt_linked."""
    asset = create_asset(session, NewAsset("Router δοκιμών", location_id(session, LAB)))
    link_kt(session, asset, "ΚΤ-999100")
    session.commit()
    assert (
        asset.kt_code == "ΚΤ-999100"
        and asset.local_code == "ΤΟΠ-0001"
        and asset.code == "ΚΤ-999100"
    )
    assert _events(session, asset) == ["created", "kt_linked"]
    with pytest.raises(CreateError, match="έχει ήδη κωδικό"):
        link_kt(session, asset, "ΚΤ-999101")
    other = create_asset(session, NewAsset("Άλλο", location_id(session, LAB)))
    with pytest.raises(CreateError, match="υπάρχει ήδη"):
        link_kt(session, other, "ΚΤ-900001")


def test_set_parent_moves_with_parent(session: Session, seeded: SeedReport) -> None:
    """Ορισμός γονέα σε άλλο χώρο → το είδος μετακινείται μαζί (event moved)."""
    store = create_asset(session, NewAsset("Δίσκος SSD 480GB", location_id(session, "ΑΠΟΘΗΚΗ")))
    set_parent(session, store, PARENT)
    parent = _asset(session, PARENT)
    assert store.parent is parent and store.location_id == parent.location_id
    assert _events(session, store) == ["created", "edited", "moved"]
    set_parent(session, store, None)
    assert store.parent is None
    with pytest.raises(CreateError, match="εαυτού"):
        set_parent(session, parent, PARENT)
    with pytest.raises(CreateError, match="δικά του υποστοιχεία"):
        set_parent(session, _asset(session, "ΚΤ-900186"), "ΚΤ-900001")


def test_db_categorizer_uses_rules_from_db(session: Session, seeded: SeedReport) -> None:
    """FR-AST-12: οι κανόνες της βάσης (επεξεργάσιμοι) αποφασίζουν την κατηγορία."""
    assert db_categorizer(session).categorize("EPSON EB-X41 PROJECTOR") == "Βιντεοπροβολέας"
    assert session.scalar(select(Category).where(Category.name == "Βιντεοπροβολέας")) is not None


def test_local_description_is_editable(session: Session, seeded: SeedReport) -> None:
    """Τοπικό είδος: η περιγραφή αλλάζει από την επεξεργασία (το model_key ξαναϋπολογίζεται)."""
    asset = create_asset(session, NewAsset("Router δοκιμών", location_id(session, LAB)))
    values, errors = validate(
        session, asset, form_values(asset) | {"description": "MikroTik hAP ax2"}
    )
    assert not errors
    [change] = apply_edit(session, asset, values, None)
    assert change.field == "description" and asset.model_key == "MIKROTIK HAP AX2"
    kt_asset = _asset(session, PARENT)
    values, _ = validate(session, kt_asset, form_values(kt_asset) | {"description": "άλλο"})
    assert "description" not in values  # τα επίσημα δεν αλλάζουν


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def test_new_asset_page_and_submit(web: TestClient, web_db: Session) -> None:
    """FR-AST-08: φόρμα → 303 στην καρτέλα του νέου ΤΟΠ με μήνυμα."""
    assert 'href="/assets/new"' in web.get("/assets").text
    html = web.get("/assets/new").text
    assert web.get("/assets/new").status_code == 200 and 'action="/assets/new"' in html
    lab = location_id(web_db, LAB)
    resp = web.post(
        "/assets/new",
        data={
            "description": "Προσωπικός server",
            "location_id": str(lab),
            "quantity": "1",
            "status": "operational",
            "csrf_token": _csrf(html),
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/assets/" + quote("ΤΟΠ-0001")
    card = web.get(resp.headers["location"]).text
    assert "Καταχωρίστηκε νέο τοπικό είδος ΤΟΠ-0001." in card
    assert "Νέο είδος (τοπικό)" in card and "/link-kt" in card


def test_new_asset_errors_keep_values(web: TestClient) -> None:
    html = web.get("/assets/new").text
    resp = web.post(
        "/assets/new",
        data={
            "description": "Κάτι",
            "kt_code": "ΚΤ-900001",
            "location_id": "",
            "quantity": "1",
            "csrf_token": _csrf(html),
        },
    )
    assert resp.status_code == 422
    assert "Επιλέξτε χώρο." in resp.text or "υπάρχει ήδη" in resp.text
    assert 'value="Κάτι"' in resp.text
    bad_qty = web.post(
        "/assets/new", data={"description": "Χ", "quantity": "δύο", "csrf_token": _csrf(html)}
    )
    assert bad_qty.status_code == 422 and "ακέραιος" in bad_qty.text


def test_new_subitem_prefill_and_link(web: TestClient, web_db: Session) -> None:
    card = web.get("/assets/" + quote(PARENT)).text
    assert 'href="/assets/new?parent=' + quote(PARENT) + '"' in card
    form = web.get("/assets/new?parent=" + quote(PARENT)).text
    assert f'value="{PARENT}"' in form
    resp = web.post(
        "/assets/new",
        data={
            "description": "Κάρτα WiFi",
            "parent_code": PARENT,
            "quantity": "1",
            "status": "operational",
            "csrf_token": _csrf(form),
        },
        follow_redirects=False,
    )
    url = resp.headers["location"]
    token = _csrf(web.get(url).text)
    web.post(
        url + "/link-kt", data={"kt_code": "kt-999200", "csrf_token": token}, follow_redirects=False
    )
    linked = web.get("/assets/" + quote("ΚΤ-999200"))
    assert linked.status_code == 200 and "Σύνδεση με ΚΤ-999200 (τοπικός ΤΟΠ-0001)" in linked.text
    assert "υποστοιχείο του " + PARENT in linked.text or "Υποστοιχείο του" in linked.text


def test_new_route_is_not_a_code(web: TestClient) -> None:
    """Το /assets/new δεν μπερδεύεται με καρτέλα είδους «new»."""
    assert "Νέο είδος" in web.get("/assets/new").text
