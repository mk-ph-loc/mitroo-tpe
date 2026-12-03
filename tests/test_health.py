"""Τεστ για το `/health` και την έκδοση της εφαρμογής (M1-T01)."""

import re

from fastapi.testclient import TestClient

import app as app_pkg
from app.config import Settings
from app.main import create_app


def test_health_returns_ok_and_version(settings: Settings) -> None:
    """FR-SYS-07: το `/health` επιστρέφει `{"ok": true, "version": …}`."""
    resp = TestClient(create_app(settings)).get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "version": app_pkg.__version__}


def test_health_open_without_login(settings: Settings) -> None:
    """FR-AUTH-04: το `/health` είναι προσβάσιμο χωρίς σύνδεση/cookies."""
    client = TestClient(create_app(settings))
    client.cookies.clear()
    resp = client.get("/health", follow_redirects=False)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")


def test_version_is_pep440() -> None:
    """FR-SYS-07: η έκδοση (μοναδική πηγή `app/__init__.py`) είναι έγκυρη PEP 440."""
    assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?", app_pkg.__version__)


def test_api_docs_disabled(settings: Settings) -> None:
    """NFR-06: χωρίς δημόσια τεκμηρίωση API (/docs, /openapi.json)."""
    client = TestClient(create_app(settings))
    for path in ("/docs", "/openapi.json", "/redoc"):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code in (303, 404)  # χωρίς σύνδεση → /login· ποτέ 200
        assert "openapi" not in resp.text


def test_app_keeps_settings(settings: Settings) -> None:
    """Η εφαρμογή κρατά τις ρυθμίσεις στο `app.state` για τα routers."""
    assert create_app(settings).state.settings is settings
