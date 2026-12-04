"""M6-T02: Βιβλίο Συμβάντων (FR-TEC-02, αναφορά R09)."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, Event, Location
from app.services import asset_actions
from app.services import event_log as el
from app.services import locations as ls
from app.services import tickets as ts
from tests.web_helpers import LAB, csrf, location_id

TZ = "Europe/Athens"
TODAY = date(2026, 12, 4)


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def _scenario(session: Session) -> tuple[Asset, Location, Location, ts.Ticket]:
    """Βλάβη σε είδος (με αλλαγή κατάστασης), επίλυση με κόστος, σημείωση, μετακίνηση."""
    lab = _lab(session)
    store = ls.create_location(session, {"official_name": "ΑΠΟΘΗΚΗ ΔΟΚΙΜΗΣ"})
    asset = ls.location_assets(session, lab)[0]
    ticket = ts.create_ticket(
        session,
        ts.resolve_target(session, asset_code=asset.code),
        {"title": "Δεν ανάβει", "external_ref": "HD-77", "asset_status": "faulty"},
    )
    ts.change_status(session, ticket, "resolved", {"resolution": "Νέο τροφοδοτικό", "cost": "35"})
    ts.add_note(session, ticket, "Κρατήθηκε το παλιό τροφοδοτικό")
    asset_actions.move_assets(session, [asset], store.id, "Για έλεγχο")
    session.commit()
    return asset, lab, store, ticket


# ── φίλτρα ──


def test_filters_from_query() -> None:
    """FR-TEC-02: προεπιλογή σχολικό έτος, κενό «από» = χωρίς όριο, έλεγχος ημερομηνιών."""
    assert el.school_year_start(date(2026, 12, 4)) == date(2026, 9, 1)
    assert el.school_year_start(date(2027, 3, 1)) == date(2026, 9, 1)
    assert el.school_year_start(date(2026, 9, 1)) == date(2026, 9, 1)

    f = el.LogFilters.from_query({}, TODAY)
    assert f.date_from == date(2026, 9, 1) and f.date_to is None
    assert f.kinds == list(el.DEFAULT_KINDS) and "import" not in f.kinds
    assert not f.newest_first and not f.errors

    f = el.LogFilters.from_query(
        {"from": "", "to": "04/12/2026", "kind": ["status", "ticket", "x"], "order": "desc"},
        TODAY,
    )
    assert f.date_from is None and f.date_to == TODAY
    assert f.kinds == ["ticket", "status"] and f.newest_first
    assert f.period_label() == "αρχή – 04/12/2026"

    f = el.LogFilters.from_query({"from": "31/02/2026", "to": "2026-08-01"}, TODAY)
    assert "from" in f.errors and f.date_from == date(2026, 9, 1)
    assert "to" in f.errors and f.date_to is None  # λήξη πριν από την έναρξη

    start, end = el.LogFilters(date_from=TODAY, date_to=TODAY).bounds(TZ)
    assert start is not None and end is not None
    assert (start.hour, end - start) == (22, timedelta(days=1))  # 00:00 Αθήνας = 22:00 UTC
    qs = el.LogFilters(date_from=TODAY, location_id=3, kinds=["moved"], q="ΚΤ").query_string()
    assert qs == "from=2026-12-04&to=&loc=3&kind=moved&q=%CE%9A%CE%A4"


# ── service ──


def test_build_log_merges_events_and_tickets(session: Session, seeded: object) -> None:
    """FR-TEC-02: γεγονότα + βλάβες με χρονολογική σειρά, χωρίς διπλή εγγραφή της βλάβης."""
    asset, lab, store, ticket = _scenario(session)
    assert session.scalar(select(Event).where(Event.type == "ticket")) is not None

    log = el.build_log(session, el.LogFilters(), TZ)
    kinds = [e.kind for e in log.entries]
    assert "import" not in kinds  # οι εισαγωγές του seed εκτός προεπιλογής
    assert [e.ts for e in log.entries] == sorted(e.ts for e in log.entries)
    tickets = [e for e in log.entries if e.kind == "ticket"]
    assert [e.title for e in tickets] == [
        f"Βλάβη #{ticket.id} — άνοιγμα",
        f"Βλάβη #{ticket.id} — Ανοιχτή → Επιλύθηκε",
        f"Βλάβη #{ticket.id} — σημείωση",
    ]
    assert "HD-77" in tickets[0].detail and "35,00 €" in tickets[1].detail
    assert "Νέο τροφοδοτικό" in tickets[1].detail
    assert all(e.asset is asset and e.location is lab for e in tickets)
    assert log.counts == {"ticket": 3, "moved": 1, "status": 1}
    status = [e for e in log.entries if e.kind == "status"]
    assert "Βλάβη #" in status[0].detail  # σημείωση της αλλαγής κατάστασης
    moved = next(e for e in log.entries if e.kind == "moved")
    assert moved.location is store and "Για έλεγχο" in moved.detail

    newest = el.build_log(session, el.LogFilters(newest_first=True), TZ)
    assert newest.entries == list(reversed(log.entries))

    # φίλτρο χώρου: η μετακίνηση φαίνεται και στον παλιό και στον νέο χώρο
    # και η αλλαγή κατάστασης δείχνει τον χώρο εκείνης της στιγμής (πριν από τη μετακίνηση)
    assert status[0].location is lab
    in_store = el.build_log(session, el.LogFilters(location_id=store.id), TZ)
    assert [e.kind for e in in_store.entries] == ["moved"]
    in_lab = el.build_log(session, el.LogFilters(location_id=lab.id), TZ)
    assert in_lab.counts == {"ticket": 3, "moved": 1, "status": 1}

    only = el.build_log(session, el.LogFilters(kinds=["moved"]), TZ)
    assert [e.kind for e in only.entries] == ["moved"]
    with_import = el.build_log(session, el.LogFilters(date_from=None, kinds=["import"]), TZ)
    assert with_import.entries and all(e.kind == "import" for e in with_import.entries)

    assert el.build_log(session, el.LogFilters(q="hd-77"), TZ).counts == {"ticket": 3}
    assert el.build_log(session, el.LogFilters(q="τροφοδοτικο"), TZ).counts == {"ticket": 2}
    future = el.LogFilters(date_from=date.today() + timedelta(days=2))
    assert el.build_log(session, future, TZ).entries == []
    past = el.LogFilters(date_from=date(2020, 1, 1), date_to=date(2020, 12, 31))
    assert el.build_log(session, past, TZ).entries == []


def test_general_ticket_and_export(session: Session, seeded: object) -> None:
    """R09: εξαγωγή XLSX με όλες τις γραμμές, φύλλο ανά τύπο και κριτήρια."""
    general = ts.create_ticket(session, ts.Target(), {"title": "Πτώση δικτύου"})
    ts.change_status(session, general, "cancelled", {"note": "Επανήλθε"})
    session.commit()
    log = el.build_log(session, el.LogFilters(kinds=["ticket"]), TZ)
    assert [e.what for e in log.entries] == ["Γενικό αίτημα", "Γενικό αίτημα"]
    assert log.entries[0].location_name == "" and log.entries[0].code == ""

    from app.exporters.xlsx import to_xlsx

    wb = load_workbook(io.BytesIO(to_xlsx(el.export_log(log, "04/12/2026 10:00", TZ))))
    ws = wb["Βιβλίο Συμβάντων"]
    assert ws.max_row == 3 and ws["C2"].value == f"Βλάβη #{general.id} — άνοιγμα"
    assert ws["A2"].number_format.startswith("DD/MM/YYYY")
    assert [[c.value for c in r] for r in wb["Ανά τύπο"].iter_rows(min_row=2)] == [["Βλάβες", 2]]
    criteria = {r[0].value: r[1].value for r in wb["Κριτήρια"].iter_rows()}
    assert criteria["Τύποι"] == "Βλάβες" and criteria["Συμβάντα"] == "2"


# ── web ──


def test_web_event_log(web: TestClient, web_db: Session) -> None:
    """FR-TEC-02: σελίδα, φίλτρα, εκτύπωση, XLSX/CSV, R09 στον κατάλογο αναφορών."""
    asset = web_db.scalar(select(Asset).where(Asset.kt_code.is_not(None)).order_by(Asset.id))
    assert asset is not None
    token = csrf(web, "/tech/tickets/new")
    r = web.post(
        "/tech/tickets/new",
        data={"csrf_token": token, "asset": asset.code, "title": "Οθόνη τρεμοπαίζει"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    page = web.get("/tech/log")
    assert page.status_code == 200
    text = page.text
    assert "Βιβλίο Συμβάντων" in text and "Οθόνη τρεμοπαίζει" in text
    assert "άνοιγμα" in text and asset.code in text and 'class="log-day"' in text
    assert "Ο/Η υπεύθυνος/η εργαστηρίου" in text  # υπογραφή στην εκτύπωση
    assert "/tech/log.xlsx?from=" in text and "data-print" in text
    assert ' style="' not in text and "onclick" not in text

    bad = web.get("/tech/log?from=99/99/2026")
    assert bad.status_code == 422 and 'aria-invalid="true"' in bad.text

    empty = web.get("/tech/log?kind=campaign")
    assert "Κανένα συμβάν" in empty.text

    x = web.get("/tech/log.xlsx?from=&kind=ticket")
    assert x.status_code == 200 and "vivlio-symvanton" in x.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(x.content))["Βιβλίο Συμβάντων"]
    assert ws.max_row == 2 and ws["E2"].value.startswith(asset.code)

    c = web.get("/tech/log.csv?from=&kind=ticket")
    rows = list(csv.reader(io.StringIO(c.content.decode("utf-8-sig")), delimiter=";"))
    assert rows[0][0] == "Ημερομηνία" and "Οθόνη τρεμοπαίζει" in rows[1][6]

    assert 'href="/tech/log"' in web.get("/reports").text
    assert 'href="/tech/log"' in web.get("/tech/tickets").text
