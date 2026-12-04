"""Τεστ συστατικών: προσθήκη/επεξεργασία τοπικών, αφαίρεση (M2-T04 · FR-AST-04)."""

import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Component, Event, SnapshotItem
from app.domain.components import parse_as
from app.domain.enums import ComponentKind
from app.services.assets import get_asset_detail
from app.services.components import (
    ComponentError,
    add_component,
    remove_component,
    update_component,
)
from app.services.seed import SeedReport

CODE = "ΚΤ-900002"  # 4 επίσημα συστατικά, DDR2 4GB, Vista
URL = "/assets/" + quote(CODE)


def _asset(session: Session) -> Asset:
    asset = session.scalar(select(Asset).where(Asset.kt_code == CODE))
    assert asset is not None
    return asset


def _ram_component(asset: Asset) -> Component:
    return next(c for c in asset.components if c.kind == "ram")


def test_parse_as_user_kind() -> None:
    """Είδος από τον χρήστη: «Crucial 8GB» ως RAM, παρόλο που το κείμενο είναι ασαφές."""
    parsed = parse_as("Crucial 8GB", ComponentKind.RAM)
    assert parsed.kind is ComponentKind.RAM and parsed.data.get("ram_gb") == 8
    assert parse_as("DDR4 SDRAM 8GB 2666MHz").kind is ComponentKind.RAM


def test_upgrade_ram(session: Session, seeded: SeedReport) -> None:
    """Αναβάθμιση RAM: αφαίρεση επίσημου 4GB, προσθήκη τοπικού 8GB → σύνοψη 8 GB."""
    asset = _asset(session)
    old = _ram_component(asset)
    remove_component(session, asset, old.id)
    new = add_component(session, asset, "ddr2 sdram 8gb 800mhz")
    session.commit()
    assert new.origin == "local" and new.kind == "ram" and new.parsed_json["ram_gb"] == 8
    assert new.ord == max(c.ord for c in asset.components)
    detail = get_asset_detail(session, CODE)
    assert detail is not None and detail.row.summary.ram_gb == 8
    # η επίσημη εικόνα μένει στην απογραφή
    item = session.scalar(select(SnapshotItem).where(SnapshotItem.kt_code == CODE))
    assert item is not None and any("4GB" in c for c in item.components_json)
    events = [
        e.data_json["component"]["action"]
        for e in session.scalars(
            select(Event).where(Event.asset_id == asset.id, Event.type == "edited")
        )
    ]
    assert events == ["remove", "add"]
    audits = [
        a.action
        for a in session.scalars(
            select(AuditLog).where(AuditLog.entity == "component").order_by(AuditLog.id)
        )
    ]
    assert audits == ["delete", "create"]


def test_update_local_only(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session)
    local = add_component(session, asset, "SSD 240GB", "disk")
    updated = update_component(session, asset, local.id, "SSD 480GB", "disk")
    assert updated.text == "SSD 480GB" and updated.parsed_json["disk_gb"] == 480
    last = session.scalars(select(Event).order_by(Event.id.desc())).first()
    assert last is not None and last.data_json["component"]["before"]["text"] == "SSD 240GB"
    with pytest.raises(ComponentError, match="επίσημα"):
        update_component(session, asset, _ram_component(asset).id, "άλλο")
    count = len(session.scalars(select(Event)).all())
    update_component(session, asset, local.id, "SSD 480GB", "disk")  # χωρίς αλλαγή
    assert len(session.scalars(select(Event)).all()) == count


def test_component_errors(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session)
    with pytest.raises(ComponentError, match="περιγραφή"):
        add_component(session, asset, "   ")
    with pytest.raises(ComponentError, match="Άγνωστο είδος"):
        add_component(session, asset, "κάτι", "τροφοδοτικό")
    other = session.scalar(select(Asset).where(Asset.kt_code == "ΚΤ-900003"))
    assert other is not None
    with pytest.raises(ComponentError, match="δεν βρέθηκε"):
        remove_component(session, asset, other.components[0].id)  # συστατικό άλλου είδους


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def test_components_web_flow(web: TestClient) -> None:
    """Καρτέλα: προσθήκη → αλλαγή → αφαίρεση, με μηνύματα και ιστορικό."""
    html = web.get(URL).text
    token = _csrf(html)
    assert 'action="' + URL + '/components"' in html
    resp = web.post(
        URL + "/components",
        data={"text": "GT 1030 2GB", "kind": "gpu", "csrf_token": token},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == URL + "#systatika"
    card = web.get(URL).text
    assert (
        "Προστέθηκε συστατικό." in card
        and "Προσθήκη συστατικού: Κάρτα γραφικών GT 1030 2GB" in card
    )
    cid = re.search(r'action="' + re.escape(URL) + r'/components/(\d+)"', card)
    assert cid, "λείπει φόρμα αλλαγής τοπικού συστατικού"
    web.post(
        URL + f"/components/{cid.group(1)}",
        data={"text": "GT 1030 4GB", "kind": "gpu", "csrf_token": token},
        follow_redirects=False,
    )
    assert "(πριν: GT 1030 2GB)" in web.get(URL).text
    web.post(
        URL + f"/components/{cid.group(1)}/delete",
        data={"csrf_token": token},
        follow_redirects=False,
    )
    card = web.get(URL).text
    assert (
        "Το συστατικό αφαιρέθηκε." in card
        and "Αφαίρεση συστατικού: Κάρτα γραφικών GT 1030 4GB" in card
    )


def test_official_component_has_no_edit_form(web: TestClient) -> None:
    html = web.get(URL).text
    assert not re.search(r'action="' + re.escape(URL) + r'/components/\d+"', html)  # μόνο τοπικά
    assert len(re.findall(r"/components/\d+/delete", html)) == 4  # αφαίρεση και στα επίσημα


def test_component_error_flash(web: TestClient) -> None:
    token = _csrf(web.get(URL).text)
    web.post(URL + "/components", data={"text": "", "csrf_token": token}, follow_redirects=False)
    assert 'role="alert" class="flash">Γράψτε την περιγραφή' in web.get(URL).text
    assert (
        web.post(
            URL + "/components/999999/delete", data={"csrf_token": token}, follow_redirects=False
        ).status_code
        == 303
    )
