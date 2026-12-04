"""M6-T01: βλάβες/αιτήματα τεχνικής υποστήριξης (FR-TEC-01)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location, Ticket
from app.domain.enums import AssetStatus, TicketStatus
from app.domain.tickets import (
    action_label,
    can_transition,
    cost_input,
    format_cost,
    parse_cost,
)
from app.services import locations as ls
from app.services import tickets as ts
from tests.web_helpers import LAB, csrf, location_id


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def _asset(session: Session, lab: Location) -> Asset:
    asset = ls.location_assets(session, lab)[0]
    return asset


# ── domain ──


def test_transitions() -> None:
    """FR-TEC-01: Ανοιχτή → Σε εξέλιξη → Επιλύθηκε· ακύρωση· επανάνοιγμα."""
    assert can_transition("open", "in_progress") and can_transition("open", "resolved")
    assert can_transition("in_progress", "resolved") and can_transition("in_progress", "cancelled")
    assert can_transition("resolved", "open") and can_transition("cancelled", "open")
    assert not can_transition("resolved", "in_progress")
    assert not can_transition("open", "open") and not can_transition("x", "open")
    assert action_label("resolved", "open") == "Επανάνοιγμα"
    assert action_label("open", "resolved") == "Επίλυση"
    assert action_label("open", "cancelled") == "Ακύρωση"


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("45", 4500),
        ("45,5", 4550),
        ("45,50", 4550),
        ("45.50", 4550),
        ("1.234,56", 123456),
        ("1.234", 123400),
        ("€ 30", 3000),
        ("0,05", 5),
        ("", None),
        (None, None),
    ],
)
def test_parse_cost(text: str | None, cents: int | None) -> None:
    assert parse_cost(text) == cents


@pytest.mark.parametrize("bad", ["-5", "abc", "1,234,5", "12,345", "99999999999"])
def test_parse_cost_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_cost(bad)


def test_format_cost() -> None:
    assert format_cost(123456) == "1.234,56 €"
    assert format_cost(5) == "0,05 €" and format_cost(None) == ""
    assert cost_input(4550) == "45,50" and cost_input(None) == ""


# ── service ──


def test_ticket_lifecycle_for_asset(session: Session, seeded: object) -> None:
    """FR-TEC-01: άνοιγμα από είδος (κατάσταση «Με βλάβη»), σε εξέλιξη, επίλυση με κόστος."""
    lab = _lab(session)
    asset = _asset(session, lab)
    target = ts.resolve_target(session, asset_code=asset.code.lower().replace("-", ""))
    assert target.asset is asset and target.location is lab
    ticket = ts.create_ticket(
        session,
        target,
        {
            "title": "  Δεν ανάβει  ",
            "description": "Γραμμή 1\r\nΓραμμή 2",
            "priority": "high",
            "handler": "keplinet",
            "external_ref": "HD-77",
            "asset_status": "faulty",
        },
    )
    session.commit()
    assert ticket.title == "Δεν ανάβει" and ticket.description == "Γραμμή 1\nΓραμμή 2"
    assert ticket.status == "open" and ticket.location_id == lab.id
    assert asset.status == AssetStatus.FAULTY.value
    types = [e.type for e in asset.events[-2:]]
    assert types == ["ticket", "status"]
    assert asset.events[-2].data_json["action"] == "opened"
    assert ts.open_count(session) == 1

    ts.change_status(session, ticket, "in_progress", {"note": "Στάλθηκε", "asset_status": "repair"})
    session.commit()
    assert asset.status == "repair" and ticket.resolved_at is None
    with pytest.raises(ts.TicketError, match="δεν επιτρέπεται"):
        ts.change_status(session, ticket, "in_progress", {})
    with pytest.raises(ts.TicketError, match="Κόστος"):
        ts.change_status(session, ticket, "resolved", {"cost": "πολλά"})
    session.rollback()

    ts.change_status(
        session,
        ticket,
        "resolved",
        {"resolution": "Νέο τροφοδοτικό", "cost": "35,90", "asset_status": "operational"},
    )
    session.commit()
    assert ticket.status == "resolved" and ticket.resolved_at is not None
    assert ticket.cost_cents == 3590 and ticket.resolution == "Νέο τροφοδοτικό"
    assert asset.status == "operational" and ts.open_count(session) == 0
    notes = [(n.status_from, n.status_to, n.text) for n in ticket.notes]
    assert notes == [
        ("open", "in_progress", "Στάλθηκε"),
        ("in_progress", "resolved", "Νέο τροφοδοτικό"),
    ]
    ts.add_note(session, ticket, "Εγγύηση 6 μηνών")
    with pytest.raises(ts.TicketError):
        ts.add_note(session, ticket, "   ")
    ts.change_status(session, ticket, "open", {})
    session.commit()
    assert ticket.resolved_at is None and ticket.status == "open"

    actions = session.scalars(
        select(AuditLog.action).where(AuditLog.entity == "ticket").order_by(AuditLog.id)
    ).all()
    assert list(actions) == ["create", "status", "status", "note", "status"]
    events = session.scalars(
        select(Event).where(Event.asset_id == asset.id, Event.type == "ticket")
    ).all()
    assert [e.data_json.get("to") for e in events] == [None, "in_progress", "resolved", "open"]


def test_update_and_validation(session: Session, seeded: object) -> None:
    """Επεξεργασία στοιχείων με audit μόνο για ό,τι άλλαξε· επικύρωση πεδίων."""
    ticket = ts.create_ticket(session, ts.Target(), {"title": "Πέφτει το δίκτυο"})
    assert ticket.asset is None and ticket.location is None
    assert ts.update_ticket(session, ticket, {"title": "Πέφτει το δίκτυο"}) == []
    changed = ts.update_ticket(
        session, ticket, {"title": "Πέφτει το Wi-Fi", "handler": "helpdesk", "cost": "10"}
    )
    assert changed == ["Τίτλος", "Φορέας", "Κόστος"] and ticket.cost_cents == 1000
    for form, field in [
        ({"title": ""}, "title"),
        ({"title": "x", "priority": "max"}, "priority"),
        ({"title": "x", "handler": "nasa"}, "handler"),
        ({"title": "x" * 201}, "title"),
        ({"title": "x", "external_ref": "r" * 101}, "external_ref"),
    ]:
        with pytest.raises(ts.TicketError) as exc:
            ts.update_ticket(session, ticket, form)
        assert exc.value.field == field
    with pytest.raises(ts.TicketError):
        ts.resolve_target(session, asset_code="ΚΤ-999999")
    with pytest.raises(ts.TicketError):
        ts.resolve_target(session, seat_id=999999)


def test_seat_location_targets_and_lists(session: Session, seeded: object) -> None:
    """Βλάβη θέσης/χώρου, φίλτρα λίστας, ταξινόμηση, χώρος με βλάβες δεν διαγράφεται."""
    lab = _lab(session)
    seat = ls.add_seats(session, lab, "Θ1")[0]
    empty = ls.create_location(session, {"official_name": "ΑΠΟΘΗΚΗ ΔΟΚΙΜΗΣ"})
    t_seat = ts.create_ticket(
        session, ts.resolve_target(session, seat_id=seat.id), {"title": "Χαλασμένη πρίζα"}
    )
    t_loc = ts.create_ticket(
        session,
        ts.resolve_target(session, location_id=empty.id),
        {"title": "Διαρροή", "priority": "urgent", "handler": "municipality"},
    )
    t_done = ts.create_ticket(session, ts.Target(), {"title": "Παλιό"})
    ts.change_status(session, t_done, "cancelled", {})
    session.commit()
    assert t_seat.seat is seat and t_seat.location is lab
    assert ts.Target(None, seat, lab).label.startswith("Θέση Θ1")

    active = ts.list_tickets(session, ts.TicketFilters())
    assert [t.id for t in active] == [t_loc.id, t_seat.id]  # επείγουσα πρώτη
    every = ts.list_tickets(session, ts.TicketFilters.from_query({"scope": "all"}))
    assert len(every) == 3 and every[-1].id == t_done.id
    by_loc = ts.TicketFilters.from_query({"location_id": str(lab.id), "scope": "all"})
    assert [t.id for t in ts.list_tickets(session, by_loc)] == [t_seat.id]
    by_handler = ts.TicketFilters.from_query({"handler": "municipality"})
    assert [t.id for t in ts.list_tickets(session, by_handler)] == [t_loc.id]
    assert [t.id for t in ts.list_tickets(session, ts.TicketFilters(q="πριζα"))] == [t_seat.id]
    assert [t.id for t in ts.list_tickets(session, ts.TicketFilters(q=str(t_loc.id)))] == [t_loc.id]
    assert ts.status_counts(session) == {
        "open": 2,
        "in_progress": 0,
        "resolved": 0,
        "cancelled": 1,
    }
    assert [t.id for t in ts.location_open_tickets(session, lab)] == [t_seat.id]
    assert ls.is_in_use(session, empty)
    with pytest.raises(ls.LocationError):
        ls.delete_location(session, empty)


def test_migration_0007(tmp_path: Path) -> None:
    from sqlalchemy import inspect

    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "m.db"
    upgrade_schema(db, "0006")
    upgrade_schema(db)
    engine = make_engine(db)
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("ticket")}
    note_cols = {c["name"] for c in insp.get_columns("ticket_note")}
    engine.dispose()
    assert {"asset_id", "seat_id", "status", "handler", "cost_cents", "resolved_at"} <= cols
    assert {"ticket_id", "status_from", "status_to", "text"} <= note_cols


# ── web ──


def test_web_ticket_flow(web: TestClient, web_db: Session) -> None:
    """FR-TEC-01: άνοιγμα από καρτέλα είδους, λίστα, ενέργειες, σημειώσεις, επεξεργασία."""
    asset = web_db.scalar(select(Asset).where(Asset.kt_code.is_not(None)).order_by(Asset.id))
    assert asset is not None
    card = web.get(f"/assets/{asset.code}").text
    assert "Καμία βλάβη." in card and "/tech/tickets/new?asset=" in card
    page = web.get(f"/tech/tickets/new?asset={asset.code}")
    assert page.status_code == 200 and asset.code in page.text
    assert '<option value="faulty" selected>' in page.text
    token = csrf(web, "/tech/tickets/new")
    r = web.post(
        "/tech/tickets/new",
        data={"csrf_token": token, "asset": asset.code, "title": ""},
        follow_redirects=False,
    )
    assert r.status_code == 422 and "υποχρεωτικός" in r.text and 'aria-invalid="true"' in r.text
    r = web.post(
        "/tech/tickets/new",
        data={
            "csrf_token": token,
            "asset": asset.code,
            "title": "Θόρυβος ανεμιστήρα",
            "handler": "vendor",
            "asset_status": "faulty",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    url = r.headers["location"]
    tid = int(url.rsplit("/", 1)[1])
    detail = web.get(url).text
    assert "καταχωρίστηκε" in detail and "Θόρυβος ανεμιστήρα" in detail
    assert "Προμηθευτής" in detail and ">Σε εξέλιξη</summary>" in detail
    assert ' style="' not in detail and "onclick" not in detail
    web_db.expire_all()
    assert web_db.get(Asset, asset.id).status == "faulty"  # type: ignore[union-attr]

    r = web.post(
        url + "/status",
        data={"csrf_token": token, "new": "resolved", "resolution": "Καθάρισμα", "cost": "12,5"},
        follow_redirects=False,
    )
    assert r.headers["location"] == url + "#xronologio"
    detail = web.get(url).text
    assert "Επιλύθηκε" in detail and "12,50 €" in detail and "Επανάνοιγμα" in detail
    r = web.post(url + "/status", data={"csrf_token": token, "new": "cancelled"})
    assert "δεν επιτρέπεται" in r.text
    web.post(url + "/notes", data={"csrf_token": token, "note": "Ρωτήθηκε ο προμηθευτής"})
    assert "Ρωτήθηκε ο προμηθευτής" in web.get(url).text
    r = web.post(url, data={"csrf_token": token, "title": "x", "cost": "abc"})
    assert r.status_code == 422 and "Μη έγκυρο ποσό" in r.text
    r = web.post(
        url,
        data={"csrf_token": token, "title": "Θόρυβος", "handler": "vendor", "cost": "12,50"},
        follow_redirects=False,
    )
    assert "Αλλαγές: Τίτλος." in web.get(url).text

    listing = web.get("/tech/tickets?scope=all").text
    assert f'href="/tech/tickets/{tid}"' in listing and "12,50 €" in listing
    assert f'href="/tech/tickets/{tid}"' not in web.get("/tech/tickets").text  # μόνο ενεργές
    card = web.get(f"/assets/{asset.code}").text
    assert "Βλάβες (1)" in card and f"Βλάβη #{tid}" in card  # ιστορικό
    assert "Θόρυβος" in web.get(f"/assets/{asset.code}/card").text
    assert web.get("/tech", follow_redirects=False).headers["location"] == "/tech/tickets"
    assert web.get("/tech/tickets/999999").status_code == 404
    assert web.get("/tech/tickets/new?seat=999999").status_code == 404


def test_web_location_and_home(web: TestClient, web_db: Session) -> None:
    """Βλάβη θέσης από τη σελίδα του χώρου· ενεργές βλάβες στον χώρο και στην αρχική."""
    lab = location_id(web_db, LAB)
    url = f"/locations/{lab}"
    token = csrf(web, url)
    web.post(url + "/seats", data={"csrf_token": token, "labels": "Θ3"}, follow_redirects=False)
    page = web.get(url).text
    m = re.search(r'href="/tech/tickets/new\?seat=(\d+)"', page)
    assert m and f"/tech/tickets/new?location={lab}" in page
    form = web.get(f"/tech/tickets/new?seat={m.group(1)}").text
    assert "Θέση Θ3" in form and 'name="seat"' in form
    r = web.post(
        "/tech/tickets/new",
        data={"csrf_token": token, "seat": m.group(1), "title": "Κουνιέται το γραφείο"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "Ενεργές βλάβες (1)" in web.get(url).text
    home = web.get("/").text
    assert re.search(r'href="/tech/tickets"><strong>1</strong>', home)
    ticket = web_db.scalar(select(Ticket))
    assert ticket is not None and ticket.status == TicketStatus.OPEN.value
