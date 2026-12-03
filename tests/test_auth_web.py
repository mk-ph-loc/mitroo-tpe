"""Τεστ σύνδεσης/αποσύνδεσης/προστασίας σελίδων (M1-T06 · FR-AUTH-02/03/04, NFR-06)."""

import importlib.util
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.session import make_engine, make_session_factory
from app.main import create_app
from app.services.auth import set_password
from app.services.schema import upgrade_schema
from app.web import security
from app.web.security import SESSION_COOKIE, safe_next

PW = "σωστό-άλογο-42"
NEW_PW = "καινούριος-κωδικός-7"
REPO_ROOT = Path(__file__).resolve().parent.parent
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(security, "now", c)
    return c


@pytest.fixture
def app_settings(settings: Settings) -> Settings:
    """Ρυθμίσεις dev με migrated βάση και κωδικό διαχειριστή."""
    upgrade_schema(settings.paths.db)
    engine = make_engine(settings.paths.db)
    with make_session_factory(engine)() as s, s.begin():
        set_password(s, settings, PW, origin="cli")
    engine.dispose()
    return settings


@pytest.fixture
def client(app_settings: Settings, clock: Clock) -> Iterator[TestClient]:
    with TestClient(create_app(app_settings)) as c:
        yield c


def csrf(client: TestClient, path: str = "/login") -> str:
    m = CSRF_RE.search(client.get(path).text)
    assert m, f"χωρίς csrf_token στο {path}"
    return m.group(1)


def login(client: TestClient, password: str = PW, next: str = "/", username: str = "admin"):  # type: ignore[no-untyped-def]
    token = csrf(client)
    return client.post(
        "/login",
        data={"username": username, "password": password, "next": next, "csrf_token": token},
        follow_redirects=False,
    )


# ── Προστασία σελίδων (FR-AUTH-04) ──


def test_pages_require_login(client: TestClient) -> None:
    """FR-AUTH-04: σελίδα χωρίς σύνδεση → 303 στο /login με next."""
    resp = client.get("/settings/password?x=1", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?next=%2Fsettings%2Fpassword%3Fx%3D1"


def test_unknown_paths_are_also_protected(client: TestClient) -> None:
    """Default-deny: ακόμη και άγνωστη διαδρομή δεν φανερώνει τίποτα χωρίς σύνδεση."""
    assert client.get("/no/such/page", follow_redirects=False).status_code == 303


def test_public_paths(client: TestClient) -> None:
    """FR-AUTH-04: /health και /login ανοιχτά· τα στατικά δεν ζητούν σύνδεση."""
    assert client.get("/health").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/static/x.css", follow_redirects=False).status_code == 404


def test_public_qr_follows_setting(app_settings: Settings, clock: Clock) -> None:
    """Απόφαση 2026-12-03: /qr/ ανοιχτό μόνο όταν app.public_qr = true."""
    assert security.is_public("/qr/ΚΤ-900001", app_settings)
    closed = app_settings.model_copy(
        update={"app": app_settings.app.model_copy(update={"public_qr": False})}
    )
    assert not security.is_public("/qr/ΚΤ-900001", closed)


def test_htmx_and_api_get_401(client: TestClient) -> None:
    """HTMX: 401 + HX-Redirect (όχι σελίδα login μέσα σε fragment)· API: 401 JSON."""
    resp = client.get("/", headers={"HX-Request": "true"}, follow_redirects=False)
    assert resp.status_code == 401
    assert resp.headers["HX-Redirect"].startswith("/login?next=%2F")
    resp = client.get("/api/v1/assets", follow_redirects=False)
    assert resp.status_code == 401 and resp.json()["detail"]


# ── Σύνδεση / αποσύνδεση (FR-AUTH-02) ──


def test_login_success_redirects_to_next(client: TestClient) -> None:
    resp = login(client, next="/settings/password")
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/password"
    page = client.get("/")
    assert page.status_code == 200 and "συνδεδεμένοι" in page.text


@pytest.mark.parametrize(
    ("username", "password"), [("admin", "λάθος-κωδικός"), ("root", PW), ("διαχειριστής", PW)]
)
def test_login_failure(client: TestClient, username: str, password: str) -> None:
    resp = login(client, password=password, username=username)
    assert resp.status_code == 401
    assert "Λάθος όνομα χρήστη ή κωδικός" in resp.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_session_cookie_flags(client: TestClient) -> None:
    """FR-AUTH-02: cookie HttpOnly, SameSite=Lax, με λήξη = session_minutes."""
    resp = login(client)
    cookie = resp.headers["set-cookie"].lower()
    assert cookie.startswith(SESSION_COOKIE)
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "max-age=28800" in cookie  # 480′ στο config.dev.yaml


def test_new_csrf_token_after_login(client: TestClient) -> None:
    """Όχι session fixation: νέο session (και νέο CSRF token) μετά τη σύνδεση."""
    before = csrf(client)
    login(client)
    assert csrf(client, "/settings/password") != before


def test_logout(client: TestClient) -> None:
    login(client)
    token = csrf(client, "/settings/password")
    resp = client.post("/logout", data={"csrf_token": token}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"
    assert client.get("/", follow_redirects=False).status_code == 303
    login(client)
    assert client.get("/logout", follow_redirects=False).status_code == 405  # μόνο POST


def test_logged_in_user_skips_login_page(client: TestClient) -> None:
    login(client)
    resp = client.get("/login?next=/settings/password", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/settings/password"


# ── Αδράνεια (FR-AUTH-02) ──


def test_inactivity_logout(client: TestClient, clock: Clock, app_settings: Settings) -> None:
    """FR-AUTH-02: αυτόματη αποσύνδεση μετά από session_minutes αδράνειας."""
    window = app_settings.app.session_minutes * 60
    login(client)
    clock.t += window * 0.9
    assert client.get("/").status_code == 200  # δραστηριότητα → ανανέωση
    clock.t += window * 0.9
    assert client.get("/").status_code == 200
    clock.t += window + 1
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303 and "expired=1" in resp.headers["location"]
    assert "έληξε" in client.get(resp.headers["location"]).text


# ── CSRF (NFR-06) ──


@pytest.mark.parametrize("token", [None, "λάθος"])
def test_login_requires_csrf(client: TestClient, token: str | None) -> None:
    csrf(client)  # υπάρχει session με token
    data = {"username": "admin", "password": PW}
    if token:
        data["csrf_token"] = token
    assert client.post("/login", data=data, follow_redirects=False).status_code == 403


def test_csrf_header_for_htmx(client: TestClient) -> None:
    """HTMX στέλνει το token στο header X-CSRF-Token."""
    login(client)
    token = csrf(client, "/settings/password")
    resp = client.post("/logout", headers={"X-CSRF-Token": token}, follow_redirects=False)
    assert resp.status_code == 303
    login(client)
    resp = client.post("/logout", headers={"X-CSRF-Token": "x"}, follow_redirects=False)
    assert resp.status_code == 403


# ── Ανακατευθύνσεις ──


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/assets?loc=1", "/assets?loc=1"),
        ("//evil.example.org/x", "/"),
        ("/\\evil.example.org", "/"),
        ("http://evil.example.org", "/"),
        ("javascript:alert(1)", "/"),
        ("", "/"),
        (None, "/"),
    ],
)
def test_safe_next(target: str | None, expected: str) -> None:
    """Όχι open redirect μετά τη σύνδεση."""
    assert safe_next(target) == expected


def test_login_ignores_external_next(client: TestClient) -> None:
    resp = login(client, next="//evil.example.org/")
    assert resp.headers["location"] == "/"


# ── Περιορισμός προσπαθειών ──


def test_login_throttling(client: TestClient) -> None:
    for _ in range(5):
        assert login(client, password="λάθος-κωδικός").status_code == 401
    resp = login(client)  # ακόμη και ο σωστός κωδικός μπλοκάρεται προσωρινά
    assert resp.status_code == 429 and "Πολλές αποτυχημένες" in resp.text


# ── Αλλαγή κωδικού (FR-AUTH-03) ──


def _change(client: TestClient, current: str, new: str, confirm: str | None = None):  # type: ignore[no-untyped-def]
    token = csrf(client, "/settings/password")
    return client.post(
        "/settings/password",
        data={"current": current, "new": new, "confirm": confirm or new, "csrf_token": token},
    )


@pytest.mark.parametrize(
    ("current", "new", "confirm", "message"),
    [
        ("λάθος", NEW_PW, None, "τρέχων κωδικός"),
        (PW, NEW_PW, NEW_PW + "x", "δεν ταιριάζουν"),
        (PW, "short", None, "10 χαρακτήρες"),
    ],
)
def test_password_change_errors(
    client: TestClient, current: str, new: str, confirm: str | None, message: str
) -> None:
    login(client)
    resp = _change(client, current, new, confirm)
    assert resp.status_code == 400 and message in resp.text


def test_password_change_logs_out_other_sessions(app_settings: Settings, clock: Clock) -> None:
    """FR-AUTH-03: αλλαγή κωδικού· η τρέχουσα συνεδρία μένει, οι άλλες αποσυνδέονται."""
    app = create_app(app_settings)
    with TestClient(app) as me, TestClient(app) as other:
        login(me)
        login(other)
        resp = _change(me, PW, NEW_PW)
        assert resp.status_code == 200 and "Ο κωδικός άλλαξε" in resp.text
        assert me.get("/").status_code == 200
        assert other.get("/", follow_redirects=False).status_code == 303
        assert login(other).status_code == 401
        assert login(other, password=NEW_PW).status_code == 303


# ── CLI επαναφοράς (FR-AUTH-03) ──


def _load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "reset_password", REPO_ROOT / "tools" / "reset_password.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_reset_password_logs_everyone_out(
    client: TestClient, app_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-AUTH-03: επαναφορά με εντολή CLI· οι ενεργές συνδέσεις ακυρώνονται."""
    login(client)
    cli = _load_cli()
    cfg = str(app_settings.config_file)
    answers = iter([NEW_PW, NEW_PW])
    assert cli.main(["--config", cfg], prompt=lambda _p: next(answers)) == 0
    assert client.get("/", follow_redirects=False).status_code == 303
    assert login(client, password=NEW_PW).status_code == 303


def test_cli_generate_and_errors(
    client: TestClient, app_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    cli = _load_cli()
    cfg = str(app_settings.config_file)
    assert cli.main(["--config", cfg, "--generate"]) == 0
    generated = re.search(r"Κωδικός: (\S+)", capsys.readouterr().out)
    assert generated and login(client, password=generated.group(1)).status_code == 303
    answers = iter(["ένας-κωδικός-1", "άλλος-κωδικός-2"])
    assert cli.main(["--config", cfg], prompt=lambda _p: next(answers)) == 1
    answers = iter(["short", "short"])
    assert cli.main(["--config", cfg], prompt=lambda _p: next(answers)) == 1
    assert "10" in capsys.readouterr().err
