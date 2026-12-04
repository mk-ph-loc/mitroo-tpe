"""M5-T01: χώροι και θέσεις εργαστηρίου (FR-LOC-01/04)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location, Seat
from app.services import locations as ls
from tests.web_helpers import LAB, csrf, location_id


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def test_list_locations(session: Session, seeded: object) -> None:
    """FR-LOC-01: κατάλογος με πλήθος ειδών."""
    rows = ls.list_locations(session)
    assert len(rows) >= 7
    lab = next(r for r in rows if r.location.official_name == LAB)
    assert lab.assets >= 58
    assert lab.seats == 0


def test_create_update_delete(session: Session, seeded: object) -> None:
    loc = ls.create_location(session, {"official_name": "  ΓΡΑΦΕΙΟ   ΔΟΚΙΜΗΣ ", "floor": "1ος"})
    session.commit()
    assert loc.official_name == "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ" and loc.sort > 0 and loc.active
    with pytest.raises(ls.LocationError) as err:
        ls.create_location(session, {"official_name": "γραφειο δοκιμης".upper()})
    assert err.value.field == "official_name"
    with pytest.raises(ls.LocationError):
        ls.create_location(session, {"official_name": ""})
    with pytest.raises(ls.LocationError) as err:
        ls.create_location(session, {"official_name": "Χ", "sort": "abc"})
    assert err.value.field == "sort"
    changes = ls.update_location(
        session, loc, {"official_name": loc.official_name, "display_name": "Γραφείο", "active": "0"}
    )
    session.commit()
    assert set(changes) == {"display_name", "active", "floor"} and not loc.active
    assert (
        ls.update_location(
            session,
            loc,
            {"official_name": loc.official_name, "display_name": "Γραφείο", "active": "0"},
        )
        == {}
    )
    ls.delete_location(session, loc)
    session.commit()
    actions = session.scalars(select(AuditLog.action).where(AuditLog.entity == "location")).all()
    assert list(actions) == ["create", "update", "delete"]


def test_location_in_use_cannot_be_deleted(session: Session, seeded: object) -> None:
    with pytest.raises(ls.LocationError, match="απενεργοποιηθεί"):
        ls.delete_location(session, _lab(session))


def test_parse_labels() -> None:
    assert ls.parse_labels("Θ1-Θ3") == ["Θ1", "Θ2", "Θ3"]
    assert ls.parse_labels("1-3, Καθηγητής; 2") == ["Θ1", "Θ2", "Θ3", "Καθηγητής"]
    assert ls.parse_labels("Π1–Π2") == ["Π1", "Π2"]
    with pytest.raises(ls.LocationError):
        ls.parse_labels("Θ5-Θ2")
    with pytest.raises(ls.LocationError):
        ls.parse_labels("x" * 21)


def test_seats_and_assignment(session: Session, seeded: object) -> None:
    """FR-LOC-04: θέσεις, ανάθεση ειδών (με τα υποστοιχεία), event + audit."""
    parent = session.scalar(select(Asset).where(Asset.subitems.any()))
    assert parent is not None and parent.location_id is not None
    lab = ls.get_location(session, parent.location_id)
    assert lab is not None
    seats = ls.add_seats(session, lab, "Θ1-Θ3")
    assert [s.label for s in seats] == ["Θ1", "Θ2", "Θ3"]
    assert ls.add_seats(session, lab, "Θ2, Θ4") and len(lab.seats) == 4
    session.commit()
    parent = session.scalar(select(Asset).where(Asset.location_id == lab.id, Asset.subitems.any()))
    assert parent is not None
    assert ls.assign_seat(session, parent, seats[0])
    assert not ls.assign_seat(session, parent, seats[0])
    session.commit()
    assert all(s.seat_id == seats[0].id for s in parent.subitems)
    events = session.scalars(
        select(Event).where(Event.asset_id == parent.id, Event.type == "edited")
    ).all()
    assert events[-1].data_json == {"fields": {"seat": [None, "Θ1"]}}
    other = session.scalar(select(Asset).where(Asset.location_id != lab.id))
    assert other is not None
    with pytest.raises(ls.LocationError, match="άλλο χώρο"):
        ls.assign_seat(session, other, seats[1])
    ls.update_seat(session, seats[0], "Θ10", "δίπλα στο παράθυρο")
    with pytest.raises(ls.LocationError, match="Υπάρχει ήδη"):
        ls.update_seat(session, seats[1], "θ10", None)
    assert ls.delete_seat(session, seats[0]) == 1 + len(parent.subitems)
    session.commit()
    assert parent.seat_id is None
    assert [a.code for a in ls.location_assets(session, lab)][0]


def test_migration_0005_keeps_assets(tmp_path: Path) -> None:
    """Η batch migration του `asset` κρατά δεδομένα και περιορισμούς."""
    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "old.db"
    upgrade_schema(db, "0004")
    engine = make_engine(db)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO asset (kt_code, description, quantity, status, created_at, updated_at)"
                " VALUES ('ΚΤ-900001', 'Παλιό', 1, 'unknown', '2026-01-01', '2026-01-01')"
            )
        )
    engine.dispose()
    upgrade_schema(db)
    engine = make_engine(db)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT kt_code, seat_id FROM asset")).all() == [
            ("ΚΤ-900001", None)
        ]
        with pytest.raises(Exception):  # noqa: B017 — CHECK(κωδικός) επιβιώνει
            conn.execute(
                text(
                    "INSERT INTO asset (description, quantity, status, created_at, updated_at)"
                    " VALUES ('Χωρίς κωδικό', 1, 'unknown', '2026-01-01', '2026-01-01')"
                )
            )
    engine.dispose()


# ── web ──


def test_menu_and_index(web: TestClient) -> None:
    page = web.get("/locations")
    assert page.status_code == 200 and LAB in page.text and "Νέος χώρος" in page.text
    assert 'href="/locations"' in web.get("/").text


def test_web_create_and_edit(web: TestClient, web_db: Session) -> None:
    token = csrf(web, "/locations")
    r = web.post("/locations", data={"csrf_token": token, "official_name": LAB})
    assert r.status_code == 422 and "Υπάρχει ήδη" in r.text
    r = web.post(
        "/locations",
        data={"csrf_token": token, "official_name": "ΑΙΘΟΥΣΑ ΤΕΣΤ", "building": "Β"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    url = r.headers["location"]
    page = web.get(url)
    assert "ΑΙΘΟΥΣΑ ΤΕΣΤ" in page.text and "Διαγραφή χώρου" in page.text
    r = web.post(
        url,
        data={
            "csrf_token": csrf(web, url),
            "official_name": "ΑΙΘΟΥΣΑ ΤΕΣΤ 2",
            "display_name": "Τεστ",
            "active": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "Αποθηκεύτηκε" in web.get(url).text
    r = web.post(url, data={"csrf_token": csrf(web, url), "official_name": "", "active": "1"})
    assert r.status_code == 422 and 'aria-invalid="true"' in r.text
    r = web.post(url + "/delete", data={"csrf_token": csrf(web, url)}, follow_redirects=False)
    assert r.headers["location"] == "/locations"
    assert web.get(url).status_code == 404


def test_web_seats_and_assign(web: TestClient, web_db: Session) -> None:
    lab = location_id(web_db, LAB)
    url = f"/locations/{lab}"
    r = web.post(
        url + "/seats",
        data={"csrf_token": csrf(web, url), "labels": "Θ1-Θ12"},
        follow_redirects=False,
    )
    assert r.headers["location"] == url + "#theseis"
    page = web.get(url)
    assert "Προστέθηκαν 12 θέσεις" in page.text and "Ανάθεση ειδών σε θέσεις" in page.text
    seat_ids = [
        s.id
        for s in web_db.scalars(select(Seat).where(Seat.location_id == lab).order_by(Seat.sort))
    ]
    asset = web_db.scalar(
        select(Asset).where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
    )
    assert asset is not None
    r = web.post(
        url + "/assign",
        data={"csrf_token": csrf(web, url), f"seat_{asset.id}": str(seat_ids[4])},
        follow_redirects=False,
    )
    assert r.headers["location"] == url + "#anathesi"
    assert "1 αλλαγές" in web.get(url).text
    web_db.expire_all()
    assert web_db.get(Asset, asset.id).seat_id == seat_ids[4]  # type: ignore[union-attr]
    assert "Θ5" in web.get(f"/assets/{asset.code}").text
    r = web.post(
        url + f"/seats/{seat_ids[4]}",
        data={"csrf_token": csrf(web, url), "action": "delete"},
        follow_redirects=False,
    )
    assert "Η θέση διαγράφηκε (1" in web.get(url).text
    r = web.post(
        url + "/seats",
        data={"csrf_token": csrf(web, url), "labels": "Θ9-Θ1"},
        follow_redirects=False,
    )
    assert "Μη έγκυρο εύρος" in web.get(url).text


def test_web_not_found(web: TestClient) -> None:
    assert web.get("/locations/99999").status_code == 404
