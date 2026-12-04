"""M5-T02: σχεδιαγράμματα χώρων/κτιρίου, καθαρισμός SVG (FR-LOC-02, NFR-06, ADR-0014)."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuditLog, FloorPlan, Location
from app.domain.plans import (
    SVG_CONTENT_TYPE,
    jpeg_size,
    png_size,
    prepare_plan,
    safe_css,
    sanitize_svg,
)
from app.domain.uploads import UploadError
from app.services import locations as ls
from app.services import plans
from tests.test_attachments import SECRET, make_jpeg, make_png
from tests.web_helpers import LAB, csrf, location_id

SVG = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="1000" height="830" onload="alert(1)" inkscape:version="1.3">
  <metadata><author>Κάποιος Συντάκτης</author></metadata>
  <script>alert('x')</script>
  <style>.w { fill: #eee } @import url(http://evil.example/x.css);</style>
  <defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient></defs>
  <rect id="room" x="60" y="80" width="880" height="640" fill="url(#g)" stroke="#334"
        onclick="steal()" style="stroke-width:8"/>
  <rect x="0" y="0" width="5" height="5" style="fill:url(http://evil.example/p.png)"/>
  <g id="seat-T1"><text x="116" y="595" xml:space="preserve">Θ1 · LTSP</text></g>
  <use xlink:href="#room"/><use href="http://evil.example/s.svg#a"/>
  <a href="javascript:alert(1)"><text>σύνδεσμος</text></a>
  <foreignObject><div xmlns="http://www.w3.org/1999/xhtml">html</div></foreignObject>
  <image href="data:image/png;base64,AAAA" width="1" height="1"/>
  <text>πριν<script>x</script>μετά</text>
</svg>
""".encode()


def test_sanitize_svg_removes_active_content() -> None:
    """NFR-06: χωρίς script/on*/εξωτερικά href/url, χωρίς μεταδεδομένα· κρατά σχήματα/κείμενα."""
    content, width, height = sanitize_svg(SVG)
    text = content.decode()
    assert (width, height) == (1000, 830) and 'viewBox="0 0 1000 830"' in text
    for bad in (
        "script",
        "onload",
        "onclick",
        "alert",
        "evil.example",
        "javascript",
        "foreignObject",
        "<image",
        "metadata",
        "Συντάκτης",
        "inkscape",
        "DOCTYPE",
        "@import",
    ):
        assert bad not in text, bad
    assert 'fill="url(#g)"' in text and 'style="stroke-width:8"' in text
    assert "Θ1 · LTSP" in text and 'xlink:href="#room"' in text
    assert "πρινμετά" in text  # κείμενο γύρω από αφαιρεμένο στοιχείο
    assert "linearGradient" in text
    # Το αποτέλεσμα ξαναπερνά τον καθαρισμό χωρίς αλλαγή (σταθερό).
    assert sanitize_svg(content)[0] == content


@pytest.mark.parametrize(
    "data, message",
    [
        (
            b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">&a;</svg>',
            "ENTITY",
        ),
        (
            b'<!DOCTYPE svg SYSTEM "file:///etc/passwd" [ ]>'
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>',
            "DOCTYPE",
        ),
        (b"<svg><rect/></svg>", "namespace"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>', "viewBox"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 0 5"/>', "viewBox"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 5 5"><rect></svg>', "Άκυρο"),
    ],
)
def test_sanitize_svg_rejects(data: bytes, message: str) -> None:
    """XXE/«billion laughs» και άκυρα SVG απορρίπτονται."""
    with pytest.raises(UploadError, match=message):
        sanitize_svg(data)


def test_safe_css() -> None:
    assert safe_css("fill:url(#a); stroke: red")
    assert not safe_css("fill:url( 'http://x/y' )")
    assert not safe_css("background:url(data:image/png;base64,AA)")
    assert not safe_css("x: expression(alert(1))")
    assert not safe_css("@import 'a.css'")
    assert not safe_css("fill: u\\72l(http://x)")


def test_prepare_plan_types() -> None:
    """FR-LOC-02: PNG/JPEG χωρίς μεταδεδομένα και με διαστάσεις· PDF/HTML όχι."""
    png = prepare_plan(make_png())
    assert png.content_type == "image/png" and (png.width, png.height) == (1, 1)
    assert SECRET not in png.content
    jpeg_data = make_jpeg()
    sof = b"\xff\xc0\x00\x11\x08\x02\x58\x03\x20\x03" + bytes(9)
    jpeg_data = jpeg_data.replace(b"\xff\xda", sof + b"\xff\xda", 1)
    jpeg = prepare_plan(jpeg_data)
    assert (jpeg.width, jpeg.height) == (800, 600) and SECRET not in jpeg.content
    svg = prepare_plan(b"\xef\xbb\xbf\n" + SVG)
    assert svg.is_svg and svg.content_type == SVG_CONTENT_TYPE and svg.extension == ".svg"
    for data in (b"%PDF-1.4 ...", b"<html><body>x</body></html>", b"GIF89a"):
        with pytest.raises(UploadError, match="PNG, JPEG ή SVG"):
            prepare_plan(data)
    with pytest.raises(UploadError):
        prepare_plan(b"")
    with pytest.raises(UploadError):
        png_size(b"\x89PNG\r\n\x1a\n" + bytes(20))
    with pytest.raises(UploadError):
        jpeg_size(make_jpeg())  # χωρίς SOF


# ── service ──


def _lab(session: Session) -> Location:
    loc = ls.get_location(session, location_id(session, LAB))
    assert loc is not None
    return loc


def test_save_replace_delete(session: Session, seeded: object, settings: Settings) -> None:
    """FR-LOC-02: ένα σχεδιάγραμμα ανά χώρο + ένα κτιρίου· αντικατάσταση, διαγραφή, audit."""
    lab = _lab(session)
    plan, old = plans.save_plan(session, settings, lab, "C:\\x\\κάτοψη.svg", SVG)
    session.commit()
    assert old is None and plan.original_name == "κάτοψη.svg" and plan.location_id == lab.id
    path = plans.file_path(settings, plan)
    assert path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o640
    assert b"script" not in path.read_bytes()
    with pytest.raises(UploadError, match="ίδιο"):
        plans.save_plan(session, settings, lab, "ξανά.svg", SVG)
    session.rollback()

    building, _ = plans.save_plan(session, settings, None, "κτίριο.png", make_png())
    session.commit()
    assert building.location_id is None and plans.get_plan(session, None) is building
    assert plans.get_plan(session, lab) is plan

    new, old_path = plans.save_plan(session, settings, lab, "νέα.png", make_png(False))
    session.commit()
    assert old_path == path and plans.get_plan(session, lab) is new
    assert session.scalar(select(FloorPlan).where(FloorPlan.id == plan.id)) is None

    removed = plans.delete_plan(session, settings, lab)
    session.commit()
    assert removed == plans.file_path(settings, new) and plans.get_plan(session, lab) is None
    with pytest.raises(UploadError):
        plans.delete_plan(session, settings, lab)
    actions = session.scalars(select(AuditLog.action).where(AuditLog.entity == "floor_plan")).all()
    assert list(actions) == ["create", "create", "update", "delete"]


def test_size_limit(session: Session, seeded: object, settings: Settings) -> None:
    big = SVG + b" " * (plans.max_bytes(settings) + 1)
    with pytest.raises(UploadError, match="MB"):
        plans.save_plan(session, settings, _lab(session), "big.svg", big)


def test_deleting_location_removes_plan(
    session: Session, seeded: object, settings: Settings
) -> None:
    """Η διαγραφή χώρου διαγράφει και το σχεδιάγραμμά του (όχι «γίνεται» σχέδιο κτιρίου)."""
    loc = ls.create_location(session, {"official_name": "ΑΙΘΟΥΣΑ ΣΧΕΔΙΟΥ"})
    session.flush()
    plans.save_plan(session, settings, loc, "a.png", make_png())
    session.commit()
    ls.delete_location(session, loc)
    session.commit()
    assert session.scalars(select(FloorPlan)).all() == []


def test_migration_0006(tmp_path: Path) -> None:
    from sqlalchemy import inspect

    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "m.db"
    upgrade_schema(db, "0005")
    upgrade_schema(db)
    engine = make_engine(db)
    cols = {c["name"] for c in inspect(engine).get_columns("floor_plan")}
    engine.dispose()
    assert {"location_id", "stored_name", "width", "height", "sha256"} <= cols


# ── web ──


def test_web_location_plan(web: TestClient, web_db: Session) -> None:
    """FR-LOC-02: ανέβασμα, προβολή με αυστηρό CSP, λήψη, αντικατάσταση, διαγραφή."""
    url = f"/locations/{location_id(web_db, LAB)}"
    page = web.get(url)
    assert 'id="sxediagramma"' in page.text and 'enctype="multipart/form-data"' in page.text
    token = csrf(web, url)
    r = web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("κάτοψη.svg", SVG, "image/svg+xml")},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == url + "#sxediagramma"
    page = web.get(url)
    assert "αποθηκεύτηκε" in page.text and "κάτοψη.svg" in page.text
    plan = web_db.scalar(select(FloorPlan))
    assert plan is not None
    src = f"/plans/{plan.id}"
    assert src + "?v=" in page.text
    f = web.get(src)
    assert f.status_code == 200 and f.headers["content-type"].startswith("image/svg+xml")
    csp = f.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "sandbox" in csp
    assert f.headers["x-content-type-options"] == "nosniff"
    assert b"script" not in f.content and "Θ1" in f.text
    assert "attachment" in web.get(src + "?download=1").headers["content-disposition"]
    assert "✓" in web.get("/locations").text

    r = web.post(
        url + "/plan",
        data={"csrf_token": token},
        files={"file": ("ιός.pdf", b"%PDF-1.4", "application/pdf")},
        follow_redirects=False,
    )
    assert "PNG, JPEG ή SVG" in web.get(url).text
    r = web.post(url + "/plan/delete", data={"csrf_token": token}, follow_redirects=False)
    assert r.status_code == 303 and "Δεν υπάρχει σχεδιάγραμμα" in web.get(url).text
    assert web.get(src).status_code == 404


def test_web_building_plan(web: TestClient) -> None:
    token = csrf(web, "/locations")
    r = web.post(
        "/locations/building-plan",
        data={"csrf_token": token},
        files={"file": ("κτίριο.png", make_png(), "image/png")},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/locations#sxediagramma"
    page = web.get("/locations")
    assert "Γενικό σχεδιάγραμμα κτιρίου" in page.text and "κτίριο.png" in page.text
    assert "content-security-policy" in web.get("/plans/1").headers
    r = web.post("/locations/building-plan", data={"csrf_token": token}, follow_redirects=False)
    assert "Επιλέξτε αρχείο" in web.get("/locations").text
    web.post("/locations/building-plan/delete", data={"csrf_token": token})
    assert "Δεν υπάρχει γενικό σχεδιάγραμμα" in web.get("/locations").text


def test_web_plan_requires_login_and_csrf(web: TestClient, client: TestClient) -> None:
    assert client.get("/plans/1", follow_redirects=False).status_code in (303, 401)
    r = web.post("/locations/building-plan", files={"file": ("a.png", make_png(), "image/png")})
    assert r.status_code == 403
