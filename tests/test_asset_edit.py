"""Τεστ επεξεργασίας τοπικών πεδίων (M2-T01 · FR-AST-05, FR-SYS-05)."""

import re
from datetime import date
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Category, Event
from app.domain import fields as f
from app.services.asset_edit import (
    ConcurrentEditError,
    apply_edit,
    form_values,
    validate,
    version_token,
)
from app.services.seed import SeedReport

CODE = "ΚΤ-900002"
URL = "/assets/" + quote(CODE)


# ── Domain: κανονικοποίηση πεδίων ──


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("aa-bb-cc-dd-ee-ff", "AA:BB:CC:DD:EE:FF"),
        ("AABB.CCDD.EEFF", "AA:BB:CC:DD:EE:FF"),
        ("aabbccddeeff", "AA:BB:CC:DD:EE:FF"),
        (" aa:bb:cc:dd:ee:ff ", "AA:BB:CC:DD:EE:FF"),
        ("", None),
    ],
)
def test_normalize_mac(raw: str, expected: str | None) -> None:
    """FR-AST-05: MAC σε κανονική μορφή από τις συνηθισμένες γραφές."""
    assert f.normalize_mac(raw) == expected


@pytest.mark.parametrize(
    "raw", ["aa:bb:cc", "zz:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff:00", "αβ:bb:cc:dd:ee:ff"]
)
def test_invalid_mac(raw: str) -> None:
    with pytest.raises(f.FieldError, match="MAC"):
        f.normalize_mac(raw)


def test_ip_hostname_year_date_tags() -> None:
    """FR-AST-05: IP, hostname (RFC 1123), έτος, ημερομηνία ηη/μμ/εεεε ή ISO, ετικέτες."""
    assert f.normalize_ip(" 192.0.2.25 ") == "192.0.2.25"
    assert f.normalize_ip("2001:DB8::1") == "2001:db8::1"
    with pytest.raises(f.FieldError):
        f.normalize_ip("192.0.2.256")
    assert f.normalize_hostname("LAB-PC-05.") == "lab-pc-05"
    assert f.normalize_hostname("srv.lab.local") == "srv.lab.local"
    for bad in ("εργαστήριο", "-pc", "pc_05", "a" * 64):
        with pytest.raises(f.FieldError):
            f.normalize_hostname(bad)
    today = date(2026, 12, 4)
    assert f.parse_year("2019", today) == 2019
    for bad in ("1979", "2028", "δύο", "20.5"):
        with pytest.raises(f.FieldError):
            f.parse_year(bad, today)
    assert f.parse_date("31/12/2027") == date(2027, 12, 31)
    assert f.parse_date("1.2.2027") == date(2027, 2, 1)
    assert f.parse_date("2027-12-31") == date(2027, 12, 31)
    with pytest.raises(f.FieldError, match="Μη υπαρκτή"):
        f.parse_date("30/02/2027")
    with pytest.raises(f.FieldError, match="ηη/μμ/εεεε"):
        f.parse_date("Δεκ 2027")
    assert f.normalize_tags(" προβολή, Δάνειο;  προβολή ,, ΔΑΝΕΙΟ ") == "προβολή, Δάνειο"
    assert f.split_tags("προβολή, Δάνειο") == ["προβολή", "Δάνειο"]
    assert f.normalize_tags(" , ") is None


def test_text_fields() -> None:
    assert f.optional_text("  κάτι   εδώ ", 20) == "κάτι εδώ"
    with pytest.raises(f.FieldError, match="Έως 5"):
        f.optional_text("123456", 5)
    assert f.multiline_text("  γραμμή 1 \r\n\r\n  γραμμή   2  ", 100) == "γραμμή 1\n\nγραμμή 2"
    assert f.normalize_serial(" sn-abc123 ") == "SN-ABC123"


# ── Service ──


def _asset(session: Session, code: str = CODE) -> Asset:
    asset = session.scalar(select(Asset).where(Asset.kt_code == code))
    assert asset is not None
    return asset


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_apply_edit_writes_event_and_audit(session: Session, seeded: SeedReport) -> None:
    """FR-AST-05/FR-SYS-05: μία αλλαγή → ένα event `edited` και ένα audit_log με παλιά → νέα."""
    asset = _asset(session)
    form = form_values(asset) | {
        "hostname": "LAB-PC-02",
        "mac": "aa-bb-cc-dd-ee-02",
        "warranty_until": "31/12/2027",
    }
    values, errors = validate(session, asset, form)
    assert errors == {}
    events, audits = _count(session, Event), _count(session, AuditLog)
    changes = apply_edit(session, asset, values, version_token(asset))
    session.commit()
    assert {c.field for c in changes} == {"hostname", "mac", "warranty_until"}
    assert asset.hostname == "lab-pc-02" and asset.warranty_until == date(2027, 12, 31)
    assert _count(session, Event) == events + 1 and _count(session, AuditLog) == audits + 1
    event = session.scalars(select(Event).order_by(Event.id.desc())).first()
    assert event is not None and event.type == "edited" and event.origin == "ui"
    assert event.data_json["fields"]["mac"] == [None, "AA:BB:CC:DD:EE:02"]
    audit = session.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert audit is not None and audit.entity == "asset" and audit.action == "update"
    assert audit.before_json == {
        "code": CODE,
        "hostname": None,
        "mac": None,
        "warranty_until": None,
    }
    assert audit.after_json["warranty_until"] == "2027-12-31"


def test_no_changes_no_records(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session)
    values, errors = validate(session, asset, form_values(asset))
    assert errors == {}
    events = _count(session, Event)
    assert apply_edit(session, asset, values, version_token(asset)) == []
    assert _count(session, Event) == events


def test_validate_reports_field_errors(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session)
    form = form_values(asset) | {
        "mac": "λάθος",
        "ip": "1.2.3",
        "acquired_year": "1900",
        "category_id": "999",
    }
    _, errors = validate(session, asset, form)
    assert set(errors) == {"mac", "ip", "acquired_year", "category_id"}


def test_unique_hostname_and_mac(session: Session, seeded: SeedReport) -> None:
    """MAC και hostname δεν επαναλαμβάνονται σε δύο είδη (συνήθως λάθος αντιγραφής)."""
    first = _asset(session, "ΚΤ-900003")
    values, _ = validate(
        session, first, form_values(first) | {"hostname": "lab-pc-03", "mac": "AA:BB:CC:DD:EE:03"}
    )
    apply_edit(session, first, values, None)
    session.commit()
    other = _asset(session)
    _, errors = validate(
        session, other, form_values(other) | {"hostname": "LAB-PC-03", "mac": "aabbccddee03"}
    )
    assert errors["hostname"] == errors["mac"] == "Χρησιμοποιείται ήδη από το ΚΤ-900003."
    # το ίδιο είδος μπορεί να ξανααποθηκεύσει τις δικές του τιμές
    _, own = validate(session, first, form_values(first))
    assert own == {}


def test_concurrent_edit_is_rejected(session: Session, seeded: SeedReport) -> None:
    """Optimistic locking: φόρμα ανοιγμένη πριν από άλλη αποθήκευση → απόρριψη."""
    asset = _asset(session)
    old_version = version_token(asset)
    values, _ = validate(session, asset, form_values(asset) | {"serial": "A1"})
    apply_edit(session, asset, values, old_version)
    session.commit()
    assert version_token(asset) != old_version
    values, _ = validate(session, asset, form_values(asset) | {"serial": "B2"})
    with pytest.raises(ConcurrentEditError):
        apply_edit(session, asset, values, old_version)


def test_category_change(session: Session, seeded: SeedReport) -> None:
    asset = _asset(session)
    target = session.scalar(select(Category).where(Category.name == "Server"))
    assert target is not None and asset.category_id != target.id
    values, errors = validate(session, asset, form_values(asset) | {"category_id": str(target.id)})
    assert not errors
    [change] = apply_edit(session, asset, values, None)
    assert change.label == "Κατηγορία" and asset.category_id == target.id


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def _form(html: str) -> dict[str, str]:
    data = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', html))
    data["notes"] = ""
    sel = re.search(r'name="category_id".*?<option value="(\d+)" selected', html, re.S)
    data["category_id"] = sel.group(1) if sel else ""
    return data


def test_edit_form_prefilled(web: TestClient) -> None:
    """FR-AST-05: η φόρμα ανοίγει με τις τρέχουσες τιμές, CSRF και σήμα έκδοσης."""
    resp = web.get(URL + "/edit")
    assert resp.status_code == 200
    html = resp.text
    assert 'name="version" value="' in html and 'name="csrf_token"' in html
    assert re.search(r'<option value="\d+" selected>Σταθμός εργασίας</option>', html)
    assert 'href="' + URL + '/edit"' in web.get(URL).text  # κουμπί από την καρτέλα


def test_edit_submit_and_history(web: TestClient) -> None:
    """Αποθήκευση → 303 στην καρτέλα με μήνυμα· το ιστορικό δείχνει παλιά → νέα τιμή."""
    html = web.get(URL + "/edit").text
    data = _form(html) | {
        "hostname": "LAB-PC-02",
        "notes": "Θόρυβος\nστον ανεμιστήρα",
        "csrf_token": _csrf(html),
    }
    resp = web.post(URL + "/edit", data=data, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == URL + "?saved=1#stoixeia"
    card = web.get(URL + "?saved=1").text
    assert "Οι αλλαγές αποθηκεύτηκαν." in card
    assert "Hostname: — → lab-pc-02" in card and "Επεξεργασία" in card
    assert "Θόρυβος" in card


def test_edit_submit_without_changes(web: TestClient) -> None:
    html = web.get(URL + "/edit").text
    resp = web.post(
        URL + "/edit", data=_form(html) | {"csrf_token": _csrf(html)}, follow_redirects=False
    )
    assert resp.headers["location"].endswith("?saved=0#stoixeia")


def test_edit_validation_errors_keep_input(web: TestClient) -> None:
    """Σφάλματα → 422, μήνυμα δίπλα στο πεδίο, οι τιμές του χρήστη μένουν."""
    html = web.get(URL + "/edit").text
    data = _form(html) | {"mac": "λάθος-mac", "serial": "SN-KEEP", "csrf_token": _csrf(html)}
    resp = web.post(URL + "/edit", data=data)
    assert resp.status_code == 422
    assert 'aria-invalid="true" aria-describedby="e-mac"' in resp.text
    assert "Μη έγκυρη διεύθυνση MAC" in resp.text
    assert 'value="SN-KEEP"' in resp.text and 'value="λάθος-mac"' in resp.text


def test_edit_conflict(web: TestClient) -> None:
    """Δύο καρτέλες: η δεύτερη αποθήκευση με παλιό σήμα → 409 και ειδοποίηση."""
    html = web.get(URL + "/edit").text
    base = _form(html) | {"csrf_token": _csrf(html)}
    assert (
        web.post(URL + "/edit", data=base | {"serial": "A1"}, follow_redirects=False).status_code
        == 303
    )
    resp = web.post(URL + "/edit", data=base | {"serial": "B2"})
    assert resp.status_code == 409 and "άλλαξε στο μεταξύ" in resp.text
    assert 'value="B2"' in resp.text  # η εισαγωγή του χρήστη δεν χάνεται


def test_edit_requires_csrf(web: TestClient) -> None:
    """NFR-06: POST χωρίς CSRF → 403."""
    html = web.get(URL + "/edit").text
    resp = web.post(URL + "/edit", data=_form(html) | {"csrf_token": "λάθος"})
    assert resp.status_code == 403


def test_edit_unknown_and_canonical(web: TestClient) -> None:
    assert web.get("/assets/" + quote("ΚΤ-999999") + "/edit").status_code == 404
    resp = web.get("/assets/kt900002/edit", follow_redirects=False)
    assert resp.status_code == 301 and resp.headers["location"] == URL + "/edit"
