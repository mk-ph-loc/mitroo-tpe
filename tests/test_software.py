"""M6-T04: λογισμικό & εικόνες ΛΣ (FR-TEC-04, αναφορά R10)."""

from __future__ import annotations

import io
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location, SoftwareInstall
from app.domain.software import (
    join_platforms,
    normalize_url,
    platform_labels,
    split_codes,
    split_platforms,
)
from app.services import locations as ls
from app.services import software as sv
from app.services.assets import describe_event
from tests.web_helpers import LAB, csrf, location_id


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


# ── domain ──


def test_domain_helpers() -> None:
    """FR-TEC-04: πλατφόρμες, σύνδεσμοι, κωδικοί από ελεύθερο κείμενο."""
    assert join_platforms(["web", "windows", "x", "linux"]) == "windows,linux,web"
    assert join_platforms([]) is None
    assert split_platforms("linux,κάτι,windows") == ["linux", "windows"]
    assert split_platforms(None) == []
    assert platform_labels("windows,linux") == "Windows, Linux"
    assert normalize_url(" https://scratch.mit.edu ") == "https://scratch.mit.edu"
    assert normalize_url("") is None
    for bad in ("javascript:alert(1)", "ftp://x", "www.example.com", "https://" + "a" * 600):
        with pytest.raises(ValueError):
            normalize_url(bad)
    assert split_codes("ΚΤ-900001, ΚΤ-900002\nΚΤ-900001;ΤΟΠ-0001") == [
        "ΚΤ-900001",
        "ΚΤ-900002",
        "ΤΟΠ-0001",
    ]


# ── service ──


def test_catalog_crud_and_validation(session: Session, seeded: object) -> None:
    """FR-TEC-04: όνομα+έκδοση μοναδικά, άδεια, πλατφόρμες, σύνδεσμος, audit."""
    with pytest.raises(sv.SoftwareError) as exc:
        sv.create_software(session, {"name": " "}, [])
    assert exc.value.field == "name"
    with pytest.raises(sv.SoftwareError) as exc:
        sv.create_software(session, {"name": "X", "url": "javascript:x"}, [])
    assert exc.value.field == "url"
    with pytest.raises(sv.SoftwareError) as exc:
        sv.create_software(session, {"name": "X", "license": "pirated"}, [])
    assert exc.value.field == "license"

    scratch = sv.create_software(
        session,
        {
            "name": "Scratch",
            "version": "3.29",
            "course": "Πληροφορική Α΄",
            "license": "open_source",
        },
        ["windows", "linux"],
    )
    session.commit()
    assert scratch.platforms == "windows,linux" and sv.software_label(scratch) == "Scratch 3.29"
    with pytest.raises(sv.SoftwareError):  # ίδιο όνομα+έκδοση χωρίς πεζά-κεφαλαία
        sv.create_software(session, {"name": "scratch", "version": "3.29"}, [])
    other = sv.create_software(session, {"name": "Scratch", "version": "2.0"}, [])
    changed = sv.update_software(
        session,
        scratch,
        {"name": "Scratch", "version": "3.29", "course": "Πληροφορική Β΄"},
        ["linux"],
    )
    assert set(changed) == {"Πλατφόρμες", "Μάθημα / χρήση"}
    same = {"name": "Scratch", "version": "3.29", "course": "Πληροφορική Β΄"}
    assert sv.update_software(session, scratch, same, ["linux"]) == []
    session.commit()
    with pytest.raises(sv.SoftwareError):
        sv.update_software(session, other, {"name": "Scratch", "version": "3.29"}, [])
    session.rollback()

    rows = sv.list_software(session, sv.SoftwareFilters())
    assert [sv.software_label(r.software) for r in rows] == ["Scratch 2.0", "Scratch 3.29"]
    assert [
        r.software.id for r in sv.list_software(session, sv.SoftwareFilters(platform="linux"))
    ] == [scratch.id]
    assert sv.list_software(session, sv.SoftwareFilters(q="πληροφορικη β"))[0].software is scratch
    assert sv.SoftwareFilters.from_query({"platform": "dos", "license": "x"}).platform is None
    sv.delete_software(session, other)
    session.commit()
    actions = session.scalars(select(AuditLog.action).where(AuditLog.entity == "software")).all()
    assert sorted(actions) == ["create", "create", "delete", "update"]


def test_images_stations_installs(session: Session, seeded: object) -> None:
    """FR-TEC-04: εικόνες, σταθμοί, εγκαταστάσεις σε εικόνα ή είδος, γεγονότα στο ιστορικό."""
    lab = _lab(session)
    stations = ls.location_assets(session, lab)[:3]
    a, b, c = stations
    ltsp = sv.create_image(session, {"name": "LTSP Ubuntu 24.04", "kind": "ltsp"})
    win = sv.create_image(session, {"name": "Windows 10 εργαστηρίου", "kind": "windows"})
    with pytest.raises(sv.SoftwareError):
        sv.create_image(session, {"name": "ltsp ubuntu 24.04"})
    with pytest.raises(sv.SoftwareError) as exc:
        sv.create_image(session, {"name": "X", "built_at": "99/99/2026"})
    assert exc.value.field == "built_at"
    scratch = sv.create_software(session, {"name": "Scratch"}, ["linux"])
    gimp = sv.create_software(session, {"name": "GIMP"}, ["linux", "windows"])
    office = sv.create_software(session, {"name": "LibreOffice"}, ["windows"])

    assert sv.install_on_image(session, scratch, ltsp, {}) is not None
    assert sv.install_on_image(session, scratch, ltsp, {}) is None  # ήδη
    sv.install_on_image(session, gimp, ltsp, {"installed_at": "01/09/2026"})
    sv.install_on_image(session, office, win, {})
    assert sv.assign_image(session, ltsp, [a, b, c]) == 3
    assert sv.assign_image(session, ltsp, [a]) == 0
    assert sv.assign_image(session, win, [a]) == 1  # dual boot
    assert sv.install_on_assets(session, gimp, [a, b], {"notes": "νεότερη"}) == 2
    session.commit()

    soft_a = sv.asset_software(session, a)
    assert [i.name for i in soft_a.images] == ["LTSP Ubuntu 24.04", "Windows 10 εργαστηρίου"]
    items = {i.software.name: i.source for i in soft_a.items}
    assert items == {
        "GIMP": "απευθείας",
        "LibreOffice": "Windows 10 εργαστηρίου",
        "Scratch": "LTSP Ubuntu 24.04",
    }
    assert sv.asset_software(session, ls.location_assets(session, lab)[5]).empty

    event = session.scalars(
        select(Event).where(Event.asset_id == a.id).order_by(Event.id.desc())
    ).first()
    assert event is not None and describe_event(session, event) == "Εγκατάσταση λογισμικού: GIMP"
    img_event = session.scalars(
        select(Event).where(Event.asset_id == c.id).order_by(Event.id.desc())
    ).first()
    assert img_event is not None
    assert describe_event(session, img_event) == "Προσθήκη εικόνας ΛΣ: LTSP Ubuntu 24.04"

    row = next(r for r in sv.list_software(session, sv.SoftwareFilters()) if r.software is gimp)
    assert row.stations == 3 and [i.name for i in row.images] == ["LTSP Ubuntu 24.04"]

    with pytest.raises(sv.SoftwareError):
        sv.delete_software(session, gimp)
    with pytest.raises(sv.SoftwareError):
        sv.delete_image(session, ltsp)
    sv.unassign_image(session, win, a)
    with pytest.raises(sv.SoftwareError):
        sv.unassign_image(session, win, a)
    sv.delete_image(session, win)  # χωρίς σταθμούς — φεύγει και το λογισμικό της
    inst = next(i for i in gimp.installs if i.asset_id == b.id)
    sv.remove_install(session, inst)
    session.commit()
    last = session.scalars(
        select(Event).where(Event.asset_id == b.id).order_by(Event.id.desc())
    ).first()
    assert last is not None and describe_event(session, last) == "Απεγκατάσταση λογισμικού: GIMP"
    assert (
        session.scalar(select(SoftwareInstall).where(SoftwareInstall.software_id == office.id))
        is None
    )

    # Περιορισμοί βάσης: ακριβώς ένας στόχος, μία εγκατάσταση ανά ζεύγος.
    session.add(SoftwareInstall(software=scratch))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
    session.add(SoftwareInstall(software_id=gimp.id, asset_id=a.id))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_resolve_assets(session: Session, seeded: object) -> None:
    """Επιλογή ειδών με κωδικούς ή με χώρο (κύρια, μη αποσυρμένα, προαιρετικά κατηγορία)."""
    lab = _lab(session)
    main = ls.location_assets(session, lab)
    picked = sv.resolve_assets(session, {"codes": f"{main[0].code.lower()} {main[1].code}"})
    assert [x.id for x in picked] == sorted(
        [main[0].id, main[1].id], key=lambda i: session.get(Asset, i).code
    )  # type: ignore[union-attr]
    with pytest.raises(sv.SoftwareError) as exc:
        sv.resolve_assets(session, {"codes": "ΚΤ-999999 σκουπίδι"})
    assert exc.value.field == "codes" and "ΚΤ-999999" in str(exc.value)
    with pytest.raises(sv.SoftwareError):
        sv.resolve_assets(session, {})
    whole = sv.resolve_assets(session, {"location": str(lab.id)})
    assert all(x.location_id == lab.id and x.parent_asset_id is None for x in whole)
    cat = main[0].category_id
    only = sv.resolve_assets(session, {"location": str(lab.id), "category": str(cat)})
    assert only and all(x.category_id == cat for x in only) and len(only) <= len(whole)


def test_r10_matrix_and_export(session: Session, seeded: object) -> None:
    """R10: σταθμοί × λογισμικό με πηγή (απευθείας / εικόνα), φίλτρο χώρου, XLSX."""
    lab = _lab(session)
    a, b = ls.location_assets(session, lab)[:2]
    ls.add_seats(session, lab, "Θ1-Θ2")
    seats = {s.label: s for s in lab.seats}
    ls.assign_seat(session, b, seats["Θ1"])
    ls.assign_seat(session, a, seats["Θ2"])
    other = ls.create_location(session, {"official_name": "ΑΙΘΟΥΣΑ ΔΟΚΙΜΗΣ"})
    elsewhere = next(x for x in ls.location_assets(session, lab)[2:] if x.parent_asset_id is None)
    from app.services.asset_actions import move_assets

    move_assets(session, [elsewhere], other.id)
    img = sv.create_image(session, {"name": "LTSP"})
    scratch = sv.create_software(session, {"name": "Scratch"}, [])
    gimp = sv.create_software(session, {"name": "GIMP", "version": "2.10"}, [])
    sv.install_on_image(session, scratch, img, {})
    sv.assign_image(session, img, [a, b, elsewhere])
    sv.install_on_assets(session, gimp, [a], {})
    sv.install_on_assets(session, scratch, [a], {})
    session.commit()

    report = sv.build_r10(session, lab.id)
    assert [st.asset.id for st in report.stations] == [b.id, a.id]  # σειρά θέσεων
    assert [st.seat for st in report.stations] == ["Θ1", "Θ2"]
    assert [sv.software_label(s) for s in report.software] == ["GIMP 2.10", "Scratch"]
    st_b, st_a = report.stations
    assert report.mark(st_a, scratch) == "●Ε" and report.mark(st_b, scratch) == "Ε"
    assert report.mark(st_a, gimp) == "●" and report.mark(st_b, gimp) == ""
    assert st_a.sources[scratch.id] == "απευθείας + LTSP"
    assert report.coverage(scratch) == 2 and report.coverage(gimp) == 1
    assert len(sv.build_r10(session, None).stations) == 3

    from app.exporters.xlsx import to_xlsx

    wb = load_workbook(io.BytesIO(to_xlsx(sv.export_r10(report, "04/12/2026 12:00"))))
    assert wb["Ανά σταθμό"].max_row == 1 + 3  # b: Scratch · a: GIMP, Scratch
    matrix = [[c.value for c in r] for r in wb["Πίνακας"].iter_rows()]
    assert matrix[0][2].startswith("Θ1") and matrix[1][:2] == ["GIMP", "2.10"]
    assert matrix[2][2:] == ["Ε", "●Ε", 2]
    assert [r[0].value for r in wb["Εικόνες"].iter_rows(min_row=2)] == ["LTSP"]


def test_migration_0009(tmp_path: Path) -> None:
    from sqlalchemy import inspect

    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "m.db"
    upgrade_schema(db, "0008")
    upgrade_schema(db)
    engine = make_engine(db)
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    cols = {c["name"] for c in insp.get_columns("software_install")}
    indexes = {i["name"] for i in insp.get_indexes("software_install")}
    engine.dispose()
    assert {"software", "os_image", "asset_image", "software_install"} <= tables
    assert {"software_id", "asset_id", "os_image_id", "installed_at"} <= cols
    assert {"uq_software_install_asset", "uq_software_install_image"} <= indexes


# ── web ──


def test_web_software_flow(web: TestClient, web_db: Session) -> None:
    """FR-TEC-04: μενού «Εργαστήριο», κατάλογος, εικόνα, σταθμοί, καρτέλα, R10."""
    assert web.get("/lab", follow_redirects=False).headers["location"] == "/lab/software"
    page = web.get("/lab/software")
    assert page.status_code == 200 and "Κανένα λογισμικό" in page.text
    token = csrf(web, "/lab/software/new")
    r = web.post(
        "/lab/software/new",
        data={"csrf_token": token, "name": "Scratch", "url": "javascript:alert(1)"},
    )
    assert r.status_code == 422 and 'aria-invalid="true"' in r.text
    r = web.post(
        "/lab/software/new",
        data={
            "csrf_token": token,
            "name": "Scratch",
            "version": "3.29",
            "platforms": ["linux", "windows"],
            "install_hint": "sudo apt install scratch",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    sw_url = r.headers["location"]
    detail = web.get(sw_url).text
    assert "Scratch 3.29" in detail and "Windows, Linux" in detail and "sudo apt install" in detail

    r = web.post("/lab/images", data={"csrf_token": token, "name": ""})
    assert r.status_code == 422
    r = web.post(
        "/lab/images",
        data={"csrf_token": token, "name": "LTSP Ubuntu 24.04", "kind": "ltsp"},
        follow_redirects=False,
    )
    img_url = r.headers["location"]
    img_id = img_url.rsplit("/", 1)[1]
    sw_id = sw_url.rsplit("/", 1)[1]
    r = web.post(
        f"{img_url}/software",
        data={"csrf_token": token, "software": [sw_id]},
        follow_redirects=False,
    )
    assert r.headers["location"].endswith("#logismiko")
    lab = location_id(web_db, LAB)
    r = web.post(
        f"{img_url}/stations",
        data={"csrf_token": token, "location": str(lab)},
        follow_redirects=False,
    )
    page = web.get(r.headers["location"]).text
    assert "Σταθμοί:" in page and "νέοι" in page
    r = web.post(f"{img_url}/stations", data={"csrf_token": token, "codes": "ΚΤ-999999"})
    assert "Άγνωστοι κωδικοί" in r.text

    asset = web_db.scalar(
        select(Asset)
        .where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
        .order_by(Asset.id)
    )
    assert asset is not None
    card = web.get(f"/assets/{asset.code}").text
    assert "LTSP Ubuntu 24.04" in card and "εικόνα «LTSP Ubuntu 24.04»" in card
    assert ' style="' not in card and "onclick" not in card

    r = web.post(
        "/lab/software/new",
        data={"csrf_token": token, "name": "GIMP", "platforms": ["linux"]},
        follow_redirects=False,
    )
    gimp_id = r.headers["location"].rsplit("/", 1)[1]
    r = web.post(
        f"/assets/{asset.code}/software",
        data={"csrf_token": token, "software": gimp_id, "installed_at": "2026-12-01"},
        follow_redirects=False,
    )
    assert r.headers["location"].endswith("#logismiko")
    card = web.get(f"/assets/{asset.code}").text
    assert "Εγκαταστάθηκε το «GIMP»" in card and "απεγκατάσταση" in card
    assert "Εγκατάσταση λογισμικού: GIMP" in card  # ιστορικό
    print_card = web.get(f"/assets/{asset.code}/card").text
    assert "LTSP Ubuntu 24.04" in print_card and "GIMP" in print_card

    r10 = web.get(f"/lab/r10?loc={lab}")
    assert r10.status_code == 200 and "Πίνακας λογισμικό × σταθμός" in r10.text
    assert "●" in r10.text and "Ε</td>" in r10.text
    x = web.get(f"/lab/r10.xlsx?loc={lab}")
    assert x.status_code == 200 and "logismiko" in x.headers["content-disposition"]
    assert web.get("/lab/r10.csv").status_code == 200
    assert 'href="/lab/r10"' in web.get("/reports").text

    # Διαγραφές: λογισμικό με εγκαταστάσεις δεν διαγράφεται, εικόνα με σταθμούς επίσης.
    r = web.post(f"{sw_url}/delete", data={"csrf_token": token}, follow_redirects=False)
    assert r.headers["location"] == sw_url
    r = web.post(f"{img_url}/delete", data={"csrf_token": token}, follow_redirects=False)
    assert r.headers["location"] == img_url
    r = web.post(
        f"{img_url}/stations/{asset.id}/delete",
        data={"csrf_token": token, "return_to": f"/assets/{asset.code}#logismiko"},
        follow_redirects=False,
    )
    assert unquote(r.headers["location"]) == f"/assets/{asset.code}#logismiko"
    assert web.get(f"/lab/images/{img_id}").status_code == 200
    assert web.get("/lab/software/99999").status_code == 404
    assert web.get("/lab/images/99999").status_code == 404
    assert "Εικόνες ΛΣ" in web.get("/lab/images").text
