"""Τεστ βάσης UI (M1-T07): τοπικοί πόροι, CSP, μενού, αναζήτηση, εκτύπωση, ημερομηνίες."""

import hashlib
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web.deps import STATIC_DIR, TEMPLATES_DIR, format_date
from app.web.menu import MAIN_MENU, SEARCH_ACTION, active_key
from app.web.security import SECURITY_HEADERS
from tests.web_helpers import login

HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"
URL_ATTRS = {"src", "href", "action", "formaction", "hx-get", "hx-post", "hx-put", "hx-delete"}
PAGES = ["/", "/assets", "/assets?q=dell", "/settings/password"]

TEMPLATE_FILES = sorted(TEMPLATES_DIR.rglob("*.html"))
CSS_FILES = sorted((STATIC_DIR / "css").glob("*.css"))


class _Collector(HTMLParser):
    """Μαζεύει tags/attributes και inline scripts/styles από μια σελίδα."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.inline_code: list[str] = []
        self._in: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: v or "" for k, v in attrs}
        self.tags.append((tag, values))
        if tag in {"script", "style"}:
            self._in = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == self._in:
            self._in = None

    def handle_data(self, data: str) -> None:
        if self._in and data.strip():
            self.inline_code.append(data)


def parse(html: str) -> _Collector:
    c = _Collector()
    c.feed(html)
    return c


@pytest.fixture
def user(client: TestClient) -> TestClient:
    assert login(client).status_code == 303
    return client


# ── Κανένας εξωτερικός πόρος (NFR-02) ──


def test_templates_and_css_exist() -> None:
    """NFR-02: βρέθηκαν τα αρχεία που ελέγχονται (αλλιώς τα επόμενα τεστ δεν λένε τίποτα)."""
    names = {p.name for p in CSS_FILES}
    assert {"app.css", "print.css"} <= names
    assert TEMPLATES_DIR / "base.html" in TEMPLATE_FILES


@pytest.mark.parametrize("path", TEMPLATE_FILES + CSS_FILES, ids=lambda p: p.name)
def test_no_external_urls_in_sources(path: Path) -> None:
    """NFR-02: κανένα template/CSS δεν αναφέρει http(s):// ή protocol-relative //host."""
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"https?://", text, re.IGNORECASE), path
    assert not re.search(r"""(?:=\s*["']|url\(\s*["']?)//""", text), path
    assert "@import" not in text, path


@pytest.mark.parametrize("path", TEMPLATE_FILES, ids=lambda p: p.name)
def test_templates_have_no_inline_code(path: Path) -> None:
    """NFR-02/NFR-06: χωρίς inline <script>/<style>/style=/on*= — αλλιώς τα μπλοκάρει το CSP."""
    text = path.read_text(encoding="utf-8")
    page = parse(text)
    assert not page.inline_code, path
    for _tag, attrs in page.tags:
        assert "style" not in attrs, path
        assert not [a for a in attrs if a.startswith("on") or a.startswith("hx-on")], path


def _assert_local_urls(html: str, path: str) -> None:
    for tag, attrs in parse(html).tags:
        for name, value in attrs.items():
            if name in URL_ATTRS and value:
                ok = value.startswith(("/", "#")) and not value.startswith("//")
                assert ok, (path, tag, name, value)


def test_login_page_references_only_local_urls(client: TestClient) -> None:
    """NFR-02: η σελίδα σύνδεσης (χωρίς session) δεν φορτώνει τίποτα εξωτερικό."""
    resp = client.get("/login")
    assert resp.status_code == 200
    _assert_local_urls(resp.text, "/login")


@pytest.mark.parametrize("path", PAGES)
def test_rendered_pages_reference_only_local_urls(user: TestClient, path: str) -> None:
    """NFR-02: κάθε src/href/action είναι τοπικός (/…, #…) — καμία κλήση στο internet."""
    resp = user.get(path)
    assert resp.status_code == 200
    _assert_local_urls(resp.text, path)


def test_static_assets_are_served_publicly(client: TestClient) -> None:
    """NFR-02: CSS, htmx και favicon σερβίρονται τοπικά, και χωρίς σύνδεση (σελίδα login)."""
    for path, ctype in [
        ("/static/css/app.css", "text/css"),
        ("/static/css/print.css", "text/css"),
        ("/static/js/htmx.min.js", "javascript"),
        ("/static/js/app.js", "javascript"),
        ("/static/js/plan-editor.js", "javascript"),
        ("/static/img/favicon.svg", "image/svg+xml"),
        ("/favicon.ico", "image/svg+xml"),
    ]:
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert ctype in resp.headers["content-type"], path


def test_htmx_is_the_pinned_local_copy(client: TestClient) -> None:
    """NFR-02: το htmx είναι το αρχείο του VENDOR.md (έκδοση 2.0.11, χωρίς αλλαγές)."""
    body = client.get("/static/js/htmx.min.js").content
    assert hashlib.sha256(body).hexdigest() == HTMX_SHA256
    assert HTMX_SHA256 in (STATIC_DIR / "js" / "VENDOR.md").read_text(encoding="utf-8")


def test_static_path_traversal_is_blocked(client: TestClient) -> None:
    """NFR-06: το /static δεν δίνει αρχεία έξω από τον φάκελο."""
    for path in ("/static/../config.py", "/static/%2e%2e/config.py", "/static/..%2fconfig.py"):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code in {303, 404}, path  # 303: κανονικοποιήθηκε σε μη δημόσια σελίδα
        assert "pydantic" not in resp.text, path


# ── Headers ασφαλείας (NFR-06, ADR-0011) ──


@pytest.mark.parametrize("path", ["/login", "/health", "/static/css/app.css", "/assets"])
def test_security_headers_everywhere(client: TestClient, path: str) -> None:
    """NFR-02/06: CSP self-only σε κάθε απάντηση — και στην ανακατεύθυνση προς login."""
    resp = client.get(path, follow_redirects=False)
    for name, value in SECURITY_HEADERS.items():
        assert resp.headers.get(name) == value, (path, name)
    csp = resp.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp


# ── Βάση σελίδας ──


def test_base_loads_local_css_js_and_print(user: TestClient) -> None:
    """NFR-02: app.css, print.css (media=print) και htmx από /static, με ασφαλή htmx-config."""
    page = parse(user.get("/").text)
    links = {a.get("href"): a for t, a in page.tags if t == "link"}
    assert links["/static/css/app.css"]["rel"] == "stylesheet"
    assert links["/static/css/print.css"]["media"] == "print"
    scripts = [a["src"] for t, a in page.tags if t == "script"]
    assert scripts == ["/static/js/htmx.min.js", "/static/js/app.js"]
    meta = next(a for t, a in page.tags if t == "meta" and a.get("name") == "htmx-config")
    assert '"includeIndicatorStyles": false' in meta["content"]
    assert '"selfRequestsOnly": true' in meta["content"]


def test_body_sends_csrf_header_for_htmx(user: TestClient) -> None:
    """NFR-06: το <body> δίνει στο HTMX το ίδιο CSRF token με τις φόρμες."""
    html = user.get("/").text
    page = parse(html)
    body = next(a for t, a in page.tags if t == "body")
    form_token = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert form_token
    assert body["hx-headers"] == f'{{"X-CSRF-Token": "{form_token.group(1)}"}}'


def test_login_page_has_no_menu(client: TestClient) -> None:
    """FR-AUTH-04: χωρίς σύνδεση δεν εμφανίζονται μενού, αναζήτηση και token HTMX."""
    page = parse(client.get("/login").text)
    tags = [t for t, _ in page.tags]
    assert "nav" not in tags
    assert not any(a.get("role") == "search" for _, a in page.tags)
    body = next(a for t, a in page.tags if t == "body")
    assert "hx-headers" not in body


def test_logout_form_in_menu(user: TestClient) -> None:
    """FR-AUTH-02: η αποσύνδεση είναι φόρμα POST με csrf_token (όχι σύνδεσμος GET)."""
    html = user.get("/").text
    assert re.search(
        r'<form method="post" action="/logout"[^>]*>\s*<input type="hidden" name="csrf_token"', html
    )


# ── Μενού ──


def test_menu_sections_match_screen_map() -> None:
    """docs/05 §1: οι ενότητες του κύριου μενού με τη σειρά τους."""
    assert [m.label for m in MAIN_MENU] == [
        "Αρχική",
        "Εξοπλισμός",
        "Χώροι",
        "Εργαστήριο",
        "Απογραφές",
        "Τεχνικά",
        "Διοικητικά",
        "Αναφορές",
        "Σύστημα",
    ]
    assert all(m.ready or m.milestone for m in MAIN_MENU)


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("/", "home"),
        ("/assets", "assets"),
        ("/assets/ΚΤ-900001", "assets"),
        ("/assetsx", None),
        ("/inventory/3/diff", "inventory"),
        ("/settings/password", None),
        ("/login", None),
    ],
)
def test_active_key(path: str, key: str | None) -> None:
    """Η ενεργή ενότητα βγαίνει από το πρόθεμα της διαδρομής (όχι από απλό startswith)."""
    assert active_key(path) == key


def test_menu_marks_active_and_disabled(user: TestClient) -> None:
    """Η ενεργή ενότητα έχει aria-current· οι μη έτοιμες δεν είναι σύνδεσμοι."""
    page = parse(user.get("/assets").text)
    current = [a.get("href") for t, a in page.tags if t == "a" and a.get("aria-current") == "page"]
    assert current == ["/assets"]
    hrefs = {a.get("href") for t, a in page.tags if t == "a"}
    for item in MAIN_MENU:
        assert (item.href in hrefs) == item.ready, item.key
    disabled = [a for t, a in page.tags if t == "span" and a.get("aria-disabled") == "true"]
    assert len(disabled) == sum(not m.ready for m in MAIN_MENU)


def test_ready_menu_items_have_pages(user: TestClient) -> None:
    """Κάθε ενεργό στοιχείο του μενού ανοίγει σελίδα (όχι 404)."""
    for item in MAIN_MENU:
        if item.ready:
            assert user.get(item.href).status_code == 200, item.href


def test_menu_works_without_javascript(user: TestClient) -> None:
    """NFR-05: στο κινητό το μενού ανοίγει με checkbox+label (CSS), χωρίς JS."""
    html = user.get("/").text
    assert '<input type="checkbox" id="nav-toggle" class="nav-toggle">' in html
    assert '<label for="nav-toggle"' in html
    css = (STATIC_DIR / "css" / "app.css").read_text(encoding="utf-8")
    assert ".nav-toggle:checked ~ .mainnav" in css
    assert "@media (max-width" in css


# ── Αναζήτηση (FR-AST-01) ──


def test_search_form_targets_asset_list(user: TestClient) -> None:
    """FR-AST-01: η αναζήτηση της κεφαλίδας είναι GET στη λίστα ειδών με πεδίο q."""
    page = parse(user.get("/").text)
    form = next(a for t, a in page.tags if t == "form" and a.get("role") == "search")
    assert form["action"] == SEARCH_ACTION == "/assets"
    assert form["method"] == "get"
    field = next(a for t, a in page.tags if t == "input" and a.get("id") == "top-search")
    assert field["name"] == "q" and field["type"] == "search"


def test_search_keeps_greek_query(user: TestClient) -> None:
    """FR-AST-01, NFR-04: το ελληνικό κείμενο αναζήτησης επιστρέφει στο πεδίο."""
    resp = user.get("/assets", params={"q": "Οθόνη ΚΤ-900001"})
    assert resp.status_code == 200
    field = next(
        a for t, a in parse(resp.text).tags if t == "input" and a.get("id") == "top-search"
    )
    assert field["value"] == "Οθόνη ΚΤ-900001"


def test_search_query_is_escaped(user: TestClient) -> None:
    """NFR-06: το q εμφανίζεται escaped (όχι XSS)."""
    resp = user.get("/assets", params={"q": '"><script>alert(1)</script>'})
    assert "<script>alert(1)</script>" not in resp.text
    assert "&lt;script&gt;" in resp.text


# ── Εκτύπωση ──


def test_print_css_hides_chrome_and_sets_a4() -> None:
    """Το print.css: A4, κρύβει κεφαλίδα/μενού/κουμπιά, επαναλαμβάνει κεφαλίδες πινάκων."""
    css = (STATIC_DIR / "css" / "print.css").read_text(encoding="utf-8")
    assert re.search(r"@page\s*\{[^}]*size:\s*A4", css)
    for selector in (".topbar", ".mainnav", ".footer", ".no-print"):
        assert selector in css
    assert "display: table-header-group" in css


# ── Ημερομηνίες (CLAUDE.md: αποθήκευση UTC, εμφάνιση dd/mm/yyyy, Europe/Athens) ──


@pytest.mark.parametrize(
    ("value", "with_time", "expected"),
    [
        (None, False, ""),
        (date(2024, 12, 13), False, "13/12/2024"),
        (datetime(2024, 12, 13, 22, 30), False, "14/12/2024"),  # naive = UTC → +2
        (datetime(2024, 12, 13, 22, 30, tzinfo=UTC), True, "14/12/2024 00:30"),
        (datetime(2025, 7, 1, 9, 5, tzinfo=UTC), True, "01/07/2025 12:05"),  # θερινή ώρα +3
    ],
)
def test_format_date(value: date | datetime | None, with_time: bool, expected: str) -> None:
    """Εμφάνιση ημερομηνιών σε dd/mm/yyyy στη ζώνη Europe/Athens."""
    assert format_date(value, "Europe/Athens", with_time=with_time) == expected


def test_date_filters_in_templates(client: TestClient) -> None:
    """Τα φίλτρα `date`/`datetime` των templates χρησιμοποιούν τη ζώνη του config."""
    from app.web.deps import templates

    tpl = templates.env.from_string("{{ d|date }} {{ d|datetime }}")
    assert tpl.render(d=datetime(2024, 12, 13, 22, 30, tzinfo=UTC)) == "14/12/2024 14/12/2024 00:30"
