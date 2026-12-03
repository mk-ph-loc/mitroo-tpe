"""Τεστ για το `/health` και την έκδοση της εφαρμογής (M1-T01)."""

import re

from fastapi.testclient import TestClient

import app as app_pkg
from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_returns_ok_and_version() -> None:
    """FR-SYS-07: το `/health` επιστρέφει `{"ok": true, "version": …}`."""
    resp = _client().get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "version": app_pkg.__version__}


def test_health_open_without_login() -> None:
    """FR-AUTH-04: το `/health` είναι προσβάσιμο χωρίς σύνδεση/cookies."""
    client = _client()
    client.cookies.clear()
    resp = client.get("/health", follow_redirects=False)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")


def test_version_is_pep440() -> None:
    """FR-SYS-07: η έκδοση (μοναδική πηγή `app/__init__.py`) είναι έγκυρη PEP 440."""
    assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?", app_pkg.__version__)


def test_api_docs_disabled() -> None:
    """NFR-06: χωρίς δημόσια τεκμηρίωση API (/docs, /openapi.json)."""
    client = _client()
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
