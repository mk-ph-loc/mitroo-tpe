"""M5-T03: τοποθέτηση θέσεων/ειδών στο σχεδιάγραμμα με σχετικές συντεταγμένες (FR-LOC-03)."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Asset, AuditLog, Event, FloorPlan, Location, Seat
from app.domain.plans import aspect_changed, format_coord, parse_coord
from app.services import locations as ls
from app.services import plan_positions as pp
from app.services import plans
from tests.test_plans import SVG
from tests.web_helpers import LAB, csrf, location_id


def _svg(width: int, height: int) -> bytes:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<rect width="{width // 100}" height="9"/></svg>'
    ).encode()


WIDE_SVG = _svg(2000, 500)
SAME_RATIO_SVG = _svg(1000, 250)


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def test_parse_and_format_coord() -> None:
    """FR-LOC-03: σχετικές συντεταγμένες 0–1, κόμμα ως υποδιαστολή, κενό = εκτός σχεδίου."""
    assert parse_coord("0,25") == 0.25
    assert parse_coord(" 1 ") == 1.0
    assert parse_coord("0.123456") == 0.1235
    assert parse_coord("") is None and parse_coord(None) is None
    for bad in ("-0.1", "1.01", "abc", "nan", "inf"):
        with pytest.raises(ValueError):
            parse_coord(bad)
    assert format_coord(0.5) == "0.5" and format_coord(1.0) == "1" and format_coord(None) == ""
    assert format_coord(0.0) == "0"


def test_aspect_changed() -> None:
    """Προειδοποίηση όταν το νέο σχέδιο έχει άλλη αναλογία πλευρών."""
    assert not aspect_changed((1000, 830), (500, 415))
    assert not aspect_changed((1000, 830), (1010, 830))
    assert aspect_changed((1000, 830), (2000, 500))
    assert not aspect_changed((0, 830), (2000, 500))


def test_markers_save_and_clear(session: Session, seeded: object) -> None:
    """FR-LOC-03/04: σημάδια = θέσεις + κύρια είδη χωρίς θέση· event/audit· ατομική αποθήκευση."""
    lab = _lab(session)
    seats = ls.add_seats(session, lab, "Θ1-Θ3")
    assets = ls.location_assets(session, lab)
    seated, free = assets[0], assets[1]
    ls.assign_seat(session, seated, seats[0])
    session.commit()

    markers = pp.markers(session, lab)
    keys = [m.key for m in markers]
    assert keys[:3] == [f"seat-{s.id}" for s in seats]
    assert f"asset-{seated.id}" not in keys and f"asset-{free.id}" in keys
    assert markers[0].title == f"Θέση Θ1: {seated.code}" and not markers[0].placed

    form = {
        f"x_seat-{seats[0].id}": "0,1",
        f"y_seat-{seats[0].id}": "0.2",
        f"x_asset-{free.id}": "0.75",
        f"y_asset-{free.id}": "0.5",
        f"x_seat-{seats[1].id}": "",
        f"y_seat-{seats[1].id}": "",
        "x_seat-999999": "0.5",  # άγνωστο κλειδί αγνοείται
    }
    assert pp.save_positions(session, lab, form) == 2
    session.commit()
    assert (seats[0].plan_x, seats[0].plan_y) == (0.1, 0.2)
    assert (free.plan_x, free.plan_y) == (0.75, 0.5)
    assert pp.placed_count(session, lab) == 2
    event = session.scalars(
        select(Event).where(Event.asset_id == free.id).order_by(Event.id.desc())
    ).first()
    assert event is not None and event.data_json == {"fields": {"plan": [None, "0.75, 0.5"]}}
    audit = session.scalars(select(AuditLog).where(AuditLog.entity == "seat")).all()
    assert audit[-1].after_json == {"label": "Θ1", "plan": [0.1, 0.2]}
    assert pp.save_positions(session, lab, form) == 0  # χωρίς αλλαγή, χωρίς event

    bad = {
        f"x_seat-{seats[0].id}": "0.9",
        f"y_seat-{seats[0].id}": "0.9",
        f"x_asset-{free.id}": "1.5",
        f"y_asset-{free.id}": "0",
    }
    with pytest.raises(ls.LocationError, match=free.code):
        pp.save_positions(session, lab, bad)
    session.rollback()
    with pytest.raises(ls.LocationError, match="και τις δύο"):
        pp.save_positions(session, lab, {f"x_seat-{seats[0].id}": "0.9"})
    session.rollback()
    assert seats[0].plan_x == 0.1  # τίποτα δεν άλλαξε

    assert pp.clear_positions(session, lab) == 2
    session.commit()
    assert pp.placed_count(session, lab) == 0
    assert seats[0].plan_x is None and free.plan_y is None


def test_web_plan_editor(web: TestClient, web_db: Session) -> None:
    """FR-LOC-03: η ενότητα εμφανίζεται με σχέδιο, φόρμα χωρίς JS, αποθήκευση/σφάλμα/καθαρισμός."""
    lab = location_id(web_db, LAB)
    url = f"/locations/{lab}"
    assert 'id="topothetisi"' not in web.get(url).text
    token = csrf(web, url)
    web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("κάτοψη.svg", SVG, "image/svg+xml")},
        follow_redirects=False,
    )
    web.post(url + "/seats", data={"csrf_token": token, "labels": "Θ1-Θ2"}, follow_redirects=False)
    page = web.get(url).text
    assert 'id="topothetisi"' in page and "/static/js/plan-editor.js" in page
    assert ' style="' not in page and "onclick" not in page  # CSP
    seat = web_db.scalar(select(Seat).where(Seat.location_id == lab, Seat.label == "Θ1"))
    assert seat is not None
    assert f'name="x_seat-{seat.id}"' in page
    asset_key = re.search(r'name="x_(asset-\d+)"', page)
    assert asset_key is not None

    r = web.post(
        url + "/positions",
        data={
            "csrf_token": token,
            "action": "save",
            f"x_seat-{seat.id}": "0.3",
            f"y_seat-{seat.id}": "0.6",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == url + "#topothetisi"
    page = web.get(url).text
    assert "1 αλλαγές" in page and 'value="0.3"' in page
    web_db.expire_all()
    assert (seat.plan_x, seat.plan_y) == (0.3, 0.6)

    web.post(
        url + "/positions",
        data={"csrf_token": token, f"x_seat-{seat.id}": "2", f"y_seat-{seat.id}": "0"},
        follow_redirects=False,
    )
    assert "πρέπει να είναι από 0 έως 1" in web.get(url).text

    # Νέο σχέδιο με άλλη αναλογία πλευρών → προειδοποίηση· με ίδια → κανονικό μήνυμα.
    web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("φαρδύ.svg", WIDE_SVG, "image/svg+xml")},
        follow_redirects=False,
    )
    assert "άλλαξε η αναλογία πλευρών" in web.get(url).text
    web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("ίδια.svg", SAME_RATIO_SVG, "image/svg+xml")},
        follow_redirects=False,
    )
    assert "άλλαξε η αναλογία" not in web.get(url).text

    r = web.post(
        url + "/positions", data={"csrf_token": token, "action": "clear"}, follow_redirects=False
    )
    assert "Αφαιρέθηκαν 1 σημάδια" in web.get(url).text
    web_db.expire_all()
    assert seat.plan_x is None
    assert (
        web.post(
            url.replace(str(lab), "999999") + "/positions", data={"csrf_token": token}
        ).status_code
        == 404
    )


def test_asset_history_shows_plan_change(web: TestClient, web_db: Session) -> None:
    """Η αλλαγή θέσης είδους στο σχέδιο φαίνεται στο ιστορικό της καρτέλας."""
    lab = location_id(web_db, LAB)
    url = f"/locations/{lab}"
    token = csrf(web, url)
    asset = web_db.scalar(
        select(Asset).where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
    )
    assert asset is not None
    web.post(
        url + "/positions",
        data={"csrf_token": token, f"x_asset-{asset.id}": "0.4", f"y_asset-{asset.id}": "0.4"},
        follow_redirects=False,
    )
    assert "Θέση στο σχέδιο" in web.get(f"/assets/{asset.code}").text


def test_floor_map_service(session: Session, seeded: object, settings: Settings) -> None:
    """FR-LOC-05: σημάδια σε μονάδες σχεδίου, κωδικοί ανά θέση (έως 3 + «+n»), πίνακας."""
    lab = _lab(session)
    empty = pp.floor_map(session, lab)
    assert empty.plan is None and empty.pins == [] and empty.seats == []
    plans.save_plan(session, settings, lab, "κάτοψη.svg", SVG)  # 1000 × 830
    seats = ls.add_seats(session, lab, "Θ1-Θ2")
    assets = ls.location_assets(session, lab)
    for a in assets[:5]:
        ls.assign_seat(session, a, seats[0])
    pp.save_positions(
        session, lab, {f"x_seat-{seats[0].id}": "0.5", f"y_seat-{seats[0].id}": "0.25"}
    )
    session.commit()
    fm = pp.floor_map(session, lab)
    assert (fm.width, fm.height) == (1000, 830) and fm.radius == 16.0
    assert len(fm.pins) == 1
    pin = fm.pins[0]
    assert (pin.cx, pin.cy) == (500.0, 207.5)
    assert pin.codes == [a.code for a in assets[:3]] and pin.more == 2
    assert [r.marker.label for r in fm.seats] == ["Θ1", "Θ2"]
    assert len(fm.seats[0].assets) == 5 and fm.seats[1].assets == []
    assert len(fm.unseated) == len(assets) - 5 and fm.unplaced == 1 + len(fm.unseated)


def test_web_floor_map(web: TestClient, web_db: Session) -> None:
    """FR-LOC-05: εκτυπώσιμη κάτοψη με αριθμούς θέσεων και κωδικούς ΚΤ, χωρίς inline style."""
    lab = location_id(web_db, LAB)
    url = f"/locations/{lab}"
    assert f'href="{url}/map"' in web.get(url).text
    page = web.get(url + "/map").text
    assert "Χάρτης θέσεων" in page and "δεν έχει σχεδιάγραμμα" in page
    token = csrf(web, url)
    web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("κάτοψη.svg", SVG, "image/svg+xml")},
        follow_redirects=False,
    )
    web.post(url + "/seats", data={"csrf_token": token, "labels": "Θ1-Θ2"}, follow_redirects=False)
    seat = web_db.scalar(select(Seat).where(Seat.location_id == lab, Seat.label == "Θ1"))
    asset = web_db.scalar(
        select(Asset).where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
    )
    assert seat is not None and asset is not None
    web.post(
        url + "/assign",
        data={"csrf_token": token, f"seat_{asset.id}": str(seat.id)},
        follow_redirects=False,
    )
    web.post(
        url + "/positions",
        data={"csrf_token": token, f"x_seat-{seat.id}": "0.2", f"y_seat-{seat.id}": "0.5"},
        follow_redirects=False,
    )
    page = web.get(url + "/map").text
    plan = web_db.scalar(select(FloorPlan))
    assert plan is not None
    assert f'<image href="/plans/{plan.id}?v=' in page and 'viewBox="0 0 1000.0 830.0"' in page
    assert 'class="pin k-seat"' in page and ">Θ1</text>" in page
    assert f">{asset.code}</text>" in page
    assert re.search(r"\d+ σημάδια δεν έχουν τοποθετηθεί", page)
    assert ' style="' not in page and "<script>" not in page
    without = web.get(url + "/map?codes=0").text
    assert f">{asset.code}</text>" not in without and f">{asset.code}</td>" in without
    assert web.get("/locations/999999/map").status_code == 404
