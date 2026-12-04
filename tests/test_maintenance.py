"""M6-T03: πρόγραμμα συντήρησης (FR-TEC-03, Π12)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Category, Location, MaintenanceLog, MaintenanceTask
from app.domain.maintenance import (
    SUGGESTED,
    DueState,
    due_state,
    due_text,
    interval_label,
    next_due_after,
    parse_every_days,
)
from app.services import event_log as el
from app.services import locations as ls
from app.services import maintenance as ms
from tests.web_helpers import LAB, csrf, location_id

TZ = "Europe/Athens"
TODAY = date(2026, 12, 4)


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def _local_today() -> date:
    return datetime.now(ZoneInfo(TZ)).date()


# ── domain ──


def test_domain_intervals_and_states() -> None:
    """FR-TEC-03: συχνότητα, επόμενη ημερομηνία από την εκτέλεση, κατάσταση προθεσμίας."""
    assert interval_label(30) == "Μηνιαία" and interval_label(None) == "Μία φορά"
    assert interval_label(1) == "Κάθε ημέρα" and interval_label(45) == "Κάθε 45 ημέρες"
    assert parse_every_days(" 90 ") == 90
    assert parse_every_days("") is None and parse_every_days("0") is None
    for bad in ("-3", "μηνιαία", "3651", "2.5"):
        with pytest.raises(ValueError):
            parse_every_days(bad)
    assert next_due_after(TODAY, 30) == date(2027, 1, 3)
    assert next_due_after(TODAY, None) is None

    assert due_state(TODAY - timedelta(days=1), True, TODAY) is DueState.OVERDUE
    assert due_state(TODAY, True, TODAY) is DueState.TODAY
    assert due_state(TODAY + timedelta(days=7), True, TODAY) is DueState.SOON
    assert due_state(TODAY + timedelta(days=8), True, TODAY) is DueState.SCHEDULED
    assert due_state(TODAY, False, TODAY) is DueState.INACTIVE
    assert due_state(None, True, TODAY) is DueState.INACTIVE
    assert DueState.OVERDUE.label == "Εκπρόθεσμη"

    assert due_text(TODAY, TODAY) == "σήμερα"
    assert due_text(TODAY + timedelta(days=1), TODAY) == "αύριο"
    assert due_text(TODAY - timedelta(days=1), TODAY) == "χθες"
    assert due_text(TODAY + timedelta(days=5), TODAY) == "σε 5 ημέρες"
    assert due_text(TODAY - timedelta(days=12), TODAY) == "πριν από 12 ημέρες"
    assert due_text(None, TODAY) == ""
    assert len({t for t, _, _ in SUGGESTED}) == len(SUGGESTED)


# ── service ──


def test_create_validate_and_targets(session: Session, seeded: object) -> None:
    """FR-TEC-03: επικύρωση, το πολύ ένας στόχος (είδος/χώρος/κατηγορία), audit."""
    lab = _lab(session)
    asset = ls.location_assets(session, lab)[0]
    category = session.scalars(select(Category)).first()
    assert category is not None
    base = {"title": "Ενημερώσεις", "every_days": "30", "next_due": "04/12/2026"}

    cases = [
        ({**base, "title": " "}, "title"),
        ({**base, "every_days": "x"}, "every_days"),
        ({**base, "next_due": ""}, "next_due"),
        ({**base, "next_due": "32/12/2026"}, "next_due"),
        ({**base, "asset": asset.code, "location": str(lab.id)}, "target"),
        ({**base, "asset": "ΚΤ-999999"}, "asset"),
        ({**base, "location": "99999"}, "location"),
        ({**base, "category": "abc"}, "category"),
    ]
    for form, field in cases:
        with pytest.raises(ms.MaintenanceError) as exc:
            ms.create_task(session, form, TODAY)
        assert exc.value.field == field, form

    general = ms.create_task(session, base, TODAY)
    on_asset = ms.create_task(session, {**base, "asset": asset.code.lower()}, TODAY)
    on_lab = ms.create_task(session, {**base, "location": str(lab.id), "every_days": ""}, TODAY)
    on_cat = ms.create_task(session, {**base, "category": str(category.id)}, TODAY)
    session.commit()
    assert ms.target_label(general) == "Γενική"
    assert ms.target_label(on_asset).startswith(asset.code)
    assert ms.target_label(on_lab) == LAB and on_lab.every_days is None
    assert ms.target_label(on_cat) == f"Όλα: {category.name}"
    assert general.next_due == TODAY and general.active
    assert ms.asset_tasks(session, asset) == [on_asset]
    audit = session.scalar(
        select(AuditLog).where(
            AuditLog.entity == "maintenance_task", AuditLog.entity_id == str(general.id)
        )
    )
    assert audit is not None and audit.action == "create"

    # Ο περιορισμός ισχύει και στη βάση.
    on_cat.asset_id = asset.id
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_complete_recurring_and_one_off(session: Session, seeded: object) -> None:
    """FR-TEC-03: ολοκλήρωση → ιστορικό, νέα προθεσμία από την ημερομηνία εκτέλεσης."""
    task = ms.create_task(
        session, {"title": "Antivirus", "every_days": "30", "next_due": "2026-11-20"}, TODAY
    )
    log = ms.complete_task(session, task, {"note": "Όλα ενημερωμένα"}, TODAY, TZ)
    assert task.next_due == date(2027, 1, 3) and task.active
    assert log.note == "Όλα ενημερωμένα"
    assert abs((datetime.now(UTC) - log.done_at).total_seconds()) < 60

    past = ms.complete_task(session, task, {"done_on": "01/12/2026"}, TODAY, TZ)
    assert task.next_due == date(2026, 12, 31)
    local = past.done_at.astimezone(ZoneInfo(TZ))
    assert (local.date(), local.hour) == (date(2026, 12, 1), 12)
    with pytest.raises(ms.MaintenanceError) as exc:
        ms.complete_task(session, task, {"done_on": "05/12/2026"}, TODAY, TZ)
    assert exc.value.field == "done_on"
    session.commit()
    session.refresh(task)
    assert [entry.id for entry in task.logs] == [log.id, past.id]  # νεότερη πρώτη

    once = ms.create_task(session, {"title": "Εγκατάσταση UPS", "next_due": "04/12/2026"}, TODAY)
    ms.complete_task(session, once, {}, TODAY, TZ)
    assert not once.active and once.next_due is None
    actions = session.scalars(
        select(AuditLog.action).where(
            AuditLog.entity == "maintenance_task", AuditLog.entity_id == str(task.id)
        )
    ).all()
    assert actions.count("done") == 2

    with pytest.raises(ms.MaintenanceError):
        ms.delete_task(session, task)  # έχει ιστορικό
    fresh = ms.create_task(session, {"title": "Δοκιμή", "next_due": "04/12/2026"}, TODAY)
    ms.delete_task(session, fresh)
    session.commit()
    assert session.get(MaintenanceTask, fresh.id) is None


def test_update_lists_and_suggested(session: Session, seeded: object) -> None:
    """FR-TEC-03: επεξεργασία, ομάδες προθεσμιών, αρχική, Π12, προτεινόμενες."""
    over = ms.create_task(session, {"title": "Β εκπρόθεσμη", "next_due": "2026-11-01"}, TODAY)
    soon = ms.create_task(session, {"title": "Γ προσεχώς", "next_due": "2026-12-08"}, TODAY)
    later = ms.create_task(session, {"title": "Α αργότερα", "next_due": "2027-02-01"}, TODAY)
    form = {"title": "Α αργότερα", "next_due": "2027-02-01", "every_days": "365", "active": ""}
    assert set(ms.update_task(session, later, form, TODAY)) == {
        "Συχνότητα (ημέρες)",
        "Ενεργή",
    }
    assert ms.update_task(session, later, form, TODAY) == []
    session.commit()
    with pytest.raises(ms.MaintenanceError):  # ενεργή χωρίς ημερομηνία
        ms.update_task(session, later, {**form, "active": "1", "next_due": ""}, TODAY)
    session.rollback()
    assert not later.active and later.every_days == 365

    groups = ms.grouped_tasks(session, TODAY)
    assert [(state, [r.task.id for r in rows]) for state, rows in groups] == [
        (DueState.OVERDUE, [over.id]),
        (DueState.SOON, [soon.id]),
        (DueState.INACTIVE, [later.id]),
    ]
    assert [r.task.id for r in ms.due_tasks(session, TODAY)] == [over.id, soon.id]
    assert [r.task.id for r in ms.checklist(session, TODAY, date(2026, 12, 5))] == [over.id]
    assert [r.task.id for r in ms.checklist(session, TODAY, None)] == [over.id, soon.id]
    assert ms.grouped_tasks(session, TODAY)[0][1][0].last_done is None

    first = SUGGESTED[0][0]
    available = ms.suggested_available(session)
    assert len(available) == len(SUGGESTED) and available[0] == (first, "Μηνιαία")
    assert ms.add_suggested(session, [first, SUGGESTED[1][0], "άγνωστη"], TODAY) == 2
    assert ms.add_suggested(session, [first.upper()], TODAY) == 0  # υπάρχει ήδη
    session.commit()
    assert len(ms.suggested_available(session)) == len(SUGGESTED) - 2
    added = session.scalar(select(MaintenanceTask).where(MaintenanceTask.title == first))
    assert added is not None and added.every_days == 30 and added.next_due == TODAY


def test_event_log_includes_maintenance(session: Session, seeded: object) -> None:
    """FR-TEC-02/03: οι ολοκληρώσεις στο Βιβλίο Συμβάντων, με φίλτρο χώρου."""
    lab = _lab(session)
    asset = ls.location_assets(session, lab)[0]
    on_lab = ms.create_task(
        session, {"title": "Καθαρισμός", "location": str(lab.id), "next_due": "04/12/2026"}, TODAY
    )
    on_asset = ms.create_task(
        session, {"title": "Έλεγχος δίσκου", "asset": asset.code, "next_due": "04/12/2026"}, TODAY
    )
    general = ms.create_task(session, {"title": "Γενικό", "next_due": "04/12/2026"}, TODAY)
    today = _local_today()
    for task in (on_lab, on_asset, general):
        ms.complete_task(session, task, {"note": f"ok {task.title}"}, today, TZ)
    session.commit()

    log = el.build_log(session, el.LogFilters(kinds=["maintenance"]), TZ)
    titles = {e.title for e in log.entries}
    assert titles == {"Συντήρηση: Καθαρισμός", "Συντήρηση: Έλεγχος δίσκου", "Συντήρηση: Γενικό"}
    by_title = {e.title: e for e in log.entries}
    assert by_title["Συντήρηση: Γενικό"].what == "Γενική"
    assert by_title["Συντήρηση: Έλεγχος δίσκου"].asset is asset
    assert by_title["Συντήρηση: Καθαρισμός"].what == LAB
    assert "maintenance" in el.DEFAULT_KINDS
    in_lab = el.build_log(session, el.LogFilters(kinds=["maintenance"], location_id=lab.id), TZ)
    assert {e.title for e in in_lab.entries} == titles - {"Συντήρηση: Γενικό"}
    assert el.build_log(session, el.LogFilters(q="ok γενικο"), TZ).counts == {"maintenance": 1}


def test_migration_0008(tmp_path: Path) -> None:
    from sqlalchemy import inspect

    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "m.db"
    upgrade_schema(db, "0007")
    upgrade_schema(db)
    engine = make_engine(db)
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("maintenance_task")}
    log_cols = {c["name"] for c in insp.get_columns("maintenance_log")}
    engine.dispose()
    assert {"asset_id", "location_id", "category_id", "every_days", "next_due", "active"} <= cols
    assert {"task_id", "done_at", "note"} <= log_cols


# ── web ──


def test_web_maintenance_flow(web: TestClient, web_db: Session) -> None:
    """FR-TEC-03: προτεινόμενες, νέα, ολοκλήρωση, επεξεργασία, Π12, αρχική, καρτέλα είδους."""
    page = web.get("/tech/maintenance")
    assert page.status_code == 200 and "Δεν υπάρχει ακόμη καμία εργασία" in page.text
    assert "Προτεινόμενες εργασίες (Π12)" in page.text
    token = csrf(web, "/tech/maintenance")
    first, second = SUGGESTED[0][0], SUGGESTED[1][0]
    r = web.post(
        "/tech/maintenance/suggested",
        data={"csrf_token": token, "title": [first, second]},
        follow_redirects=False,
    )
    assert r.status_code == 303
    page = web.get("/tech/maintenance").text
    assert "Προστέθηκαν 2 εργασίες" in page and first in page and ">Σήμερα" in page
    assert ' style="' not in page and "onclick" not in page

    r = web.post("/tech/maintenance/new", data={"csrf_token": token, "title": ""})
    assert r.status_code == 422 and 'aria-invalid="true"' in r.text

    asset = web_db.scalar(select(Asset).where(Asset.kt_code.is_not(None)).order_by(Asset.id))
    assert asset is not None
    new_page = web.get(f"/tech/maintenance/new?asset={asset.code}")
    assert new_page.status_code == 200 and f'value="{asset.code}"' in new_page.text
    r = web.post(
        "/tech/maintenance/new",
        data={
            "csrf_token": token,
            "title": "Έλεγχος ανεμιστήρα",
            "every_days": "90",
            "next_due": "2020-01-01",
            "asset": asset.code,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    task = web_db.scalar(
        select(MaintenanceTask).where(MaintenanceTask.title == "Έλεγχος ανεμιστήρα")
    )
    assert task is not None
    page = web.get("/tech/maintenance").text
    assert "Εκπρόθεσμη" in page and "Έλεγχος ανεμιστήρα" in page

    home = web.get("/").text
    assert "Έλεγχος ανεμιστήρα" in home and "εκπρόθεσμη από 01/01/2020" in home
    card = web.get(f"/assets/{asset.code}").text
    assert 'id="syntirisi"' in card and "Έλεγχος ανεμιστήρα" in card

    r = web.post(
        f"/tech/maintenance/{task.id}/done",
        data={"csrf_token": token, "note": "Καθαρίστηκε", "return_to": "/tech/maintenance"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/tech/maintenance"
    page = web.get("/tech/maintenance").text
    assert "Ολοκληρώθηκε: «Έλεγχος ανεμιστήρα»" in page
    r = web.post(
        f"/tech/maintenance/{task.id}/done",
        data={"csrf_token": token, "return_to": "https://evil.example/"},
        follow_redirects=False,
    )
    assert r.headers["location"] == f"/tech/maintenance/{task.id}#istoriko"

    detail = web.get(f"/tech/maintenance/{task.id}")
    assert detail.status_code == 200 and "Καθαρίστηκε" in detail.text
    assert "Διαγραφή εργασίας" not in detail.text  # έχει ιστορικό
    web_db.expire_all()
    assert len(web_db.scalars(select(MaintenanceLog)).all()) == 2

    r = web.post(
        f"/tech/maintenance/{task.id}",
        data={
            "csrf_token": token,
            "title": "Έλεγχος ανεμιστήρα CPU",
            "every_days": "90",
            "next_due": "2027-03-01",
            "active": "1",
            "asset": asset.code,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "Αλλαγές: Εργασία, Επόμενη εκτέλεση." in web.get(r.headers["location"]).text
    r = web.post(f"/tech/maintenance/{task.id}", data={"csrf_token": token, "active": "1"})
    assert r.status_code == 422 and "Γράψτε την εργασία" in r.text
    r = web.post(  # απενεργοποίηση: χωρίς «active», η ημερομηνία δεν είναι υποχρεωτική
        f"/tech/maintenance/{task.id}",
        data={"csrf_token": token, "title": "Έλεγχος ανεμιστήρα CPU", "every_days": "90"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "Ανενεργή" in web.get(r.headers["location"]).text

    sheet = web.get("/tech/maintenance/checklist?until=").text
    assert "Λίστα ελέγχου συντήρησης" in sheet and first in sheet and "☐" in sheet
    assert "Έλεγχος ανεμιστήρα" not in sheet  # μόλις απενεργοποιήθηκε
    assert web.get("/tech/maintenance/checklist").status_code == 200

    log = web.get("/tech/log?kind=maintenance&from=").text
    assert "Συντήρηση: Έλεγχος ανεμιστήρα" in log and "Καθαρίστηκε" in log

    other = web_db.scalar(select(MaintenanceTask).where(MaintenanceTask.title == second))
    assert other is not None
    r = web.post(
        f"/tech/maintenance/{other.id}/delete", data={"csrf_token": token}, follow_redirects=False
    )
    assert r.headers["location"] == "/tech/maintenance"
    nf = web.get(f"/tech/maintenance/{other.id}")
    assert nf.status_code == 404 and "εργασία συντήρησης" in nf.text
    assert re.search(r'href="/tech/maintenance"', web.get("/tech/tickets").text)
