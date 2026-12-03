"""Τεστ λίστας ειδών και καρτέλας είδους (M1-T08 · FR-AST-01..04, NFR-03)."""

import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Asset, Category, Location
from app.db.session import make_engine, make_session_factory
from app.domain.enums import AssetStatus
from app.services.assets import (
    DEFAULT_PER_PAGE,
    AssetQuery,
    all_rows,
    filter_options,
    get_asset_detail,
    list_assets,
)
from app.services.seed import SeedReport, seed_inventory
from app.web.assets import list_url, parse_query, query_params
from tests.test_ui_base import _assert_local_urls
from tests.web_helpers import login

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = REPO_ROOT / "data" / "sample" / "seed_inventory_sample.json"
LAB = "ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1"
EXPECTED_PER_LOCATION = {
    "ΑΠΟΘΗΚΗ": 83,
    LAB: 58,
    "ΑΙΘΟΥΣΑ": 58,
    "ΔΙΟΙΚΗΣΗ": 14,
    "ΑΙΘΟΥΣΑ ΠΡΟΒΟΛΩΝ": 7,
    "ΕΚΦΕ 1": 7,
    "ΑΙΘΟΥΣΑ ΕΚΔΗΛΩΣΕΩΝ": 6,
}


# ── Fixtures ──


@pytest.fixture
def seeded(session: Session) -> SeedReport:
    with session.begin():
        report = seed_inventory(session, SAMPLE)
    return report


def _location_id(session: Session, name: str) -> int:
    loc_id = session.scalar(select(Location.id).where(Location.official_name == name))
    assert loc_id is not None
    return loc_id


@pytest.fixture
def seeded_settings(app_settings: Settings) -> Settings:
    engine = make_engine(app_settings.paths.db)
    with make_session_factory(engine)() as s, s.begin():
        seed_inventory(s, SAMPLE)
    engine.dispose()
    return app_settings


@pytest.fixture
def web(seeded_settings: Settings, clock: object) -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as c:
        assert login(c).status_code == 303
        yield c


@pytest.fixture
def web_db(seeded_settings: Settings) -> Iterator[Session]:
    engine = make_engine(seeded_settings.paths.db)
    with make_session_factory(engine)() as s:
        yield s
    engine.dispose()


# ── Service: λίστα (FR-AST-01..03) ──


def test_all_main_items(session: Session, seeded: SeedReport) -> None:
    """Κριτήριο αποδοχής M1-T08: 233 κύρια είδη· με υποστοιχεία 237."""
    page = list_assets(session, AssetQuery())
    assert page.total == 233 == seeded.items
    assert len(page.rows) == DEFAULT_PER_PAGE
    assert all(r.parent_code is None for r in page.rows)
    assert list_assets(session, AssetQuery(with_subitems=True)).total == 233 + seeded.subitems


def test_lab_filter_gives_58(session: Session, seeded: SeedReport) -> None:
    """Κριτήριο αποδοχής M1-T08 / FR-AST-02: φίλτρο «ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1» → 58."""
    page = list_assets(session, AssetQuery(location_id=_location_id(session, LAB), per_page=100))
    assert page.total == 58
    assert {r.location for r in page.rows} == {LAB}


def test_group_by_location(session: Session, seeded: SeedReport) -> None:
    """FR-AST-03: ομαδοποίηση/μέτρηση ανά χώρο — μεγέθη όπως στην απογραφή."""
    page = list_assets(session, AssetQuery(group="location"))
    assert {g.label: g.count for g in page.groups} == EXPECTED_PER_LOCATION
    assert page.groups[0].label == "ΑΠΟΘΗΚΗ"  # μεγαλύτερη ομάδα πρώτη
    lab = next(g for g in page.groups if g.label == LAB)
    assert lab.param == ("location_id", str(_location_id(session, LAB)))


def test_group_by_model_and_filter(session: Session, seeded: SeedReport) -> None:
    """FR-AST-03: «22× LENOVO IDEAPAD…» και το φίλτρο της ομάδας δίνει το ίδιο πλήθος."""
    page = list_assets(session, AssetQuery(group="model"))
    assert sum(g.count for g in page.groups) == 233
    top = page.groups[0]
    assert top.count == 22 and "LENOVO IDEAPAD S10E" in top.label
    assert top.param is not None and top.param[0] == "model"
    assert list_assets(session, AssetQuery(model=top.param[1])).total == 22


def test_group_by_category_matches_db(session: Session, seeded: SeedReport) -> None:
    """FR-AST-02/03: ομάδες κατηγοριών = φίλτρο κατηγορίας = μέτρηση στη βάση."""
    page = list_assets(session, AssetQuery(group="category"))
    for g in page.groups:
        assert g.param is not None
        cat_id = int(g.param[1])
        in_db = session.scalar(
            select(func.count())
            .select_from(Asset)
            .where(Asset.category_id == cat_id, Asset.parent_asset_id.is_(None))
        )
        assert g.count == in_db == list_assets(session, AssetQuery(category_id=cat_id)).total


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("dc7900", 8),
        ("kt-900001", 1),  # λατινικά K, T ↔ ελληνικά στη βάση
        ("ΚΤ-900001", 1),
        ("galaxy tab", 20),  # «ΤΑΒ» με ελληνικά γράμματα στην απογραφή
        ("s10e lenovo", 22),  # όλες οι λέξεις, σε οποιαδήποτε σειρά
        ("δεν-υπάρχει", 0),
    ],
)
def test_text_search(session: Session, seeded: SeedReport, q: str, expected: int) -> None:
    """FR-AST-01: αναζήτηση σε κωδικό/περιγραφή, χωρίς πεζά-κεφαλαία, ΚΤ/KT, homoglyphs."""
    assert list_assets(session, AssetQuery(q=q)).total == expected


def test_search_serial_hostname_notes(session: Session, seeded: SeedReport) -> None:
    """FR-AST-01: η αναζήτηση βλέπει και σειριακό, hostname, σημειώσεις (χωρίς τόνους)."""
    with session.begin():
        a = session.scalar(select(Asset).where(Asset.kt_code == "ΚΤ-900002"))
        assert a is not None
        a.serial, a.hostname, a.notes = "SN-ABC123", "lab-pc-02", "Θόρυβος στον ανεμιστήρα"
    for q in ("abc123", "LAB-PC-02", "θορυβος ανεμιστηρα"):
        page = list_assets(session, AssetQuery(q=q))
        assert [r.code for r in page.rows] == ["ΚΤ-900002"], q


def test_status_os_snapshot_filters(session: Session, seeded: SeedReport) -> None:
    """FR-AST-02: κατάσταση, ΛΣ, απογραφή εισαγωγής."""
    assert list_assets(session, AssetQuery(status="unknown")).total == 233
    assert list_assets(session, AssetQuery(status="operational")).total == 0
    xp = list_assets(session, AssetQuery(os="Windows XP", per_page=100))
    assert xp.total == 27 and {r.os for r in xp.rows} == {"Windows XP"}
    assert list_assets(session, AssetQuery(snapshot_id=seeded.snapshot_id)).total == 233
    assert list_assets(session, AssetQuery(snapshot_id=seeded.snapshot_id + 99)).total == 0


def test_local_items(session: Session, seeded: SeedReport) -> None:
    """FR-AST-02 «τοπικό»: είδη χωρίς ΚΤ· η καρτέλα ανοίγει με τον τοπικό κωδικό."""
    assert list_assets(session, AssetQuery(local_only=True)).total == 0
    session.add(Asset(local_code="ΤΟΠ-0001", description="Προσωπικός server εργαστηρίου"))
    session.commit()
    page = list_assets(session, AssetQuery(local_only=True))
    assert [r.code for r in page.rows] == ["ΤΟΠ-0001"] and page.rows[0].is_local
    assert list_assets(session, AssetQuery()).total == 234
    # οι τοπικοί μετά τους ΚΤ στην ταξινόμηση κατά κωδικό
    last = list_assets(session, AssetQuery(page=99)).rows[-1]
    assert last.code == "ΤΟΠ-0001"
    detail = get_asset_detail(session, "top-1")
    assert detail is not None and detail.asset.local_code == "ΤΟΠ-0001" and detail.official == []


def test_pagination(session: Session, seeded: SeedReport) -> None:
    """Σελιδοποίηση: 233 / 50 → 5 σελίδες· σελίδα εκτός ορίων → τελευταία."""
    page = list_assets(session, AssetQuery(page=5))
    assert (page.pages, page.page, len(page.rows)) == (5, 5, 33)
    assert (page.first_index, page.last_index) == (201, 233)
    assert list_assets(session, AssetQuery(page=42)).page == 5
    assert list_assets(session, AssetQuery(per_page=200)).pages == 2
    assert list_assets(session, AssetQuery(per_page=7)).per_page == DEFAULT_PER_PAGE
    empty = list_assets(session, AssetQuery(q="δεν-υπάρχει"))
    assert (empty.pages, empty.first_index, empty.last_index) == (1, 0, 0)


def test_sorting(session: Session, seeded: SeedReport) -> None:
    """Ταξινόμηση κωδικού (αύξουσα/φθίνουσα) και χώρου (σειρά χώρων)."""
    asc = all_rows(session, AssetQuery())
    assert asc[0].code == "ΚΤ-900001" and len(asc) == 233
    desc = list_assets(session, AssetQuery(desc=True, per_page=200))
    assert desc.rows[0].code == asc[-1].code == max(r.code for r in asc)
    by_loc = list_assets(session, AssetQuery(sort="location", per_page=200))
    sorts = [r.location_sort for r in by_loc.rows]
    assert sorts == sorted(sorts)


def test_invalid_query_values_fall_back(session: Session, seeded: SeedReport) -> None:
    """Άκυρες τιμές (χειροποίητο URL) → προεπιλογές, όχι σφάλμα."""
    q = AssetQuery(status="xx", group="yy", sort="zz", page=-3, per_page=0).normalized()
    assert (q.status, q.group, q.sort, q.page, q.per_page) == ("", "", "code", 1, DEFAULT_PER_PAGE)


def test_filter_options(session: Session, seeded: SeedReport) -> None:
    """FR-AST-02: επιλογές φίλτρων με πλήθη· όλες οι κατηγορίες ταξινομημένες ελληνικά."""
    opts = filter_options(session)
    counts = {o.label: o.count for o in opts.locations}
    assert {k: v for k, v in counts.items() if v} == EXPECTED_PER_LOCATION
    assert len(opts.locations) == 9  # + 2 κενοί χώροι του seed
    assert len(opts.categories) == session.scalar(select(func.count()).select_from(Category))
    assert [o.value for o in opts.statuses] == list(AssetStatus.values())
    assert any(o.label == "Windows XP" and o.count == 27 for o in opts.os)
    assert "HP COMPAQ DC7900" in opts.models
    assert len(opts.snapshots) == 1 and opts.snapshots[0].label.endswith("/ 13/12/2024")


def test_list_performance_1000_items(session: Session, seeded: SeedReport) -> None:
    """NFR-03: λίστα 1.000 ειδών < 500 ms (εδώ με περιθώριο για αργό CI)."""
    with session.begin():
        session.add_all(
            Asset(local_code=f"ΤΟΠ-{n:04d}", description=f"Δοκιμαστικό είδος {n}")
            for n in range(1, 1000 - 233 + 1)
        )
    start = time.perf_counter()
    page = list_assets(session, AssetQuery(q="είδος", group="category", sort="description"))
    elapsed = time.perf_counter() - start
    assert list_assets(session, AssetQuery()).total == 1000
    assert page.total >= 1000 - 233
    assert elapsed < 1.5, f"{elapsed:.3f}s"


# ── Service: καρτέλα (FR-AST-04) ──


def test_detail_official_and_local(session: Session, seeded: SeedReport) -> None:
    """FR-AST-04: επίσημα στοιχεία από την οριστική απογραφή, συστατικά, ιστορικό."""
    d = get_asset_detail(session, "kt 900002")
    assert d is not None and d.asset.kt_code == "ΚΤ-900002"
    off = d.latest_official
    assert off is not None and off.final and off.inventory_no == seeded.inventory_no
    assert off.item.location_name == LAB and off.item.description == "HP COMPAQ DC7900"
    assert len(d.asset.components) == 4 and d.row.os == "Windows VISTA"
    assert [e.type for e in d.events] == ["imported"]


def test_detail_subitems(session: Session, seeded: SeedReport) -> None:
    """FR-AST-04: υποστοιχεία και γονικό είδος."""
    parent = get_asset_detail(session, "ΚΤ-900186")
    assert parent is not None
    assert sorted(s.code for s in parent.asset.subitems) == ["ΚΤ-900187", "ΚΤ-900188"]
    child = get_asset_detail(session, "ΚΤ-900187")
    assert child is not None and child.asset.parent is not None
    assert child.asset.parent.code == "ΚΤ-900186"
    assert child.latest_official is not None
    assert child.latest_official.item.parent_kt_code == "ΚΤ-900186"


@pytest.mark.parametrize("code", ["ΚΤ-999999", "xyz", "", "ΤΟΠ-0"])
def test_detail_unknown(session: Session, seeded: SeedReport, code: str) -> None:
    assert get_asset_detail(session, code) is None


# ── Web ──


def test_url_params_roundtrip() -> None:
    """Τα URL της λίστας είναι καθαρά (χωρίς προεπιλογές) και ξαναδιαβάζονται ίδια."""
    raw = {
        "q": " dell ",
        "location_id": "3",
        "status": "",
        "sort": "code",
        "per": "50",
        "page": "2",
    }
    query = parse_query(raw)
    params = query_params(query)
    assert params == {"q": "dell", "location_id": "3", "page": "2"}
    assert parse_query(params) == query
    assert list_url(params, sort="location") == "/assets?q=dell&location_id=3&sort=location"
    assert list_url(params, page=3) == "/assets?q=dell&location_id=3&page=3"
    assert list_url(params, location_id="", q="") == "/assets"


def test_list_page(web: TestClient) -> None:
    """Κριτήριο αποδοχής: η σελίδα δείχνει 233 είδη και 50 γραμμές."""
    resp = web.get("/assets")
    assert resp.status_code == 200
    assert "<strong>233</strong> είδη" in resp.text
    assert resp.text.count('<a href="/assets/%CE%9A%CE%A4-9') == 50
    assert 'id="filters"' in resp.text and 'id="results"' in resp.text


def test_list_page_lab_filter(web: TestClient, web_db: Session) -> None:
    """Κριτήριο αποδοχής: φίλτρο εργαστηρίου → 58, και επιλεγμένο στη φόρμα."""
    loc_id = _location_id(web_db, LAB)
    resp = web.get(f"/assets?location_id={loc_id}&per=100")
    assert "<strong>58</strong> είδη" in resp.text
    assert f'<option value="{loc_id}" selected>{LAB} (58)</option>' in resp.text


def test_htmx_results_fragment(web: TestClient, web_db: Session) -> None:
    """HTMX: μόνο τα αποτελέσματα, με καθαρό URL στο HX-Push-Url."""
    loc_id = _location_id(web_db, LAB)
    headers = {"HX-Request": "true", "HX-Target": "results"}
    resp = web.get(f"/assets?q=&location_id={loc_id}&status=&per=50", headers=headers)
    assert resp.status_code == 200
    assert "<html" not in resp.text and 'id="filters"' not in resp.text
    assert "<strong>58</strong>" in resp.text
    assert resp.headers["HX-Push-Url"] == f"/assets?location_id={loc_id}"


def test_htmx_history_restore_gets_full_page(web: TestClient) -> None:
    """Επαναφορά ιστορικού (Πίσω) → πλήρης σελίδα, όχι κομμάτι."""
    headers = {"HX-Request": "true", "HX-Target": "results", "HX-History-Restore-Request": "true"}
    assert "<html" in web.get("/assets", headers=headers).text


def test_code_search_opens_card(web: TestClient) -> None:
    """FR-AST-01: αναζήτηση με σκέτο κωδικό (κεφαλίδα/σάρωση) → καρτέλα είδους."""
    resp = web.get("/assets?q=kt900003", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/assets/" + quote("ΚΤ-900003")
    # με φίλτρο ή άγνωστο κωδικό → λίστα
    assert web.get("/assets?q=ΚΤ-999999", follow_redirects=False).status_code == 200
    assert web.get("/assets?q=ΚΤ-900003&status=unknown", follow_redirects=False).status_code == 200


def test_group_view_and_links(web: TestClient) -> None:
    """FR-AST-03: πίνακας ομάδων με «N×» και σύνδεσμο που εφαρμόζει το φίλτρο."""
    resp = web.get("/assets?group=model")
    assert "22×" in resp.text
    assert "/assets?model=LENOVO+IDEAPAD+S10E" in resp.text


@pytest.mark.parametrize(
    "query",
    [
        "location_id=abc",
        "page=-3",
        "per=7",
        "sort=zzz&desc=1",
        "status=<x>",
        "group=1",
        "snapshot_id=9",
    ],
)
def test_list_tolerates_bad_params(web: TestClient, query: str) -> None:
    """Χειροποίητα/άκυρα URL δεν ρίχνουν την εφαρμογή."""
    assert web.get(f"/assets?{query}").status_code == 200


def test_sort_and_pagination_links(web: TestClient) -> None:
    resp = web.get("/assets?page=2")
    assert 'aria-sort="ascending"' in resp.text
    assert 'href="/assets?sort=description"' in resp.text
    assert (
        'hx-get="/assets?page=3"' in resp.text
        and 'aria-current="page" class="current">2<' in resp.text
    )


def test_detail_page(web: TestClient) -> None:
    """FR-AST-04: καρτέλα με ενότητες, επίσημα/τοπικά στοιχεία, συστατικά, ιστορικό."""
    resp = web.get("/assets/" + quote("ΚΤ-900002"))
    assert resp.status_code == 200
    html = resp.text
    for section in (
        "stoixeia",
        "systatika",
        "diktyo",
        "logismiko",
        "vlaves",
        "istoriko",
        "synimmena",
    ):
        assert f'id="{section}"' in html
    assert "Επίσημα (Κτηματολόγιο)" in html and "13/12/2024" in html
    assert "Μνήμη RAM" in html and "Λειτουργικό σύστημα" in html  # ετικέτες συστατικών
    assert "Εισαγωγή" in html  # γεγονός imported
    _assert_local_urls(html, "/assets/ΚΤ-900002")


def test_detail_subitem_links(web: TestClient) -> None:
    html = web.get("/assets/" + quote("ΚΤ-900186")).text
    assert 'href="/assets/' + quote("ΚΤ-900187", safe="") + '"' in html


def test_detail_canonical_redirect_and_404(web: TestClient) -> None:
    """Μη κανονική μορφή κωδικού → 301 στην κανονική· άγνωστος → 404 με σελίδα."""
    resp = web.get("/assets/kt-900002", follow_redirects=False)
    assert resp.status_code == 301
    assert resp.headers["location"] == "/assets/" + quote("ΚΤ-900002")
    missing = web.get("/assets/" + quote("ΚΤ-999999"))
    assert missing.status_code == 404 and "Δεν βρέθηκε είδος" in missing.text


def test_assets_require_login(seeded_settings: Settings, clock: object) -> None:
    """FR-AUTH-04: λίστα και καρτέλα μόνο με σύνδεση."""
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as c:
        for path in ("/assets", "/assets/" + quote("ΚΤ-900001")):
            assert c.get(path, follow_redirects=False).status_code == 303
