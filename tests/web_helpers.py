"""Βοηθητικά για τα τεστ web: κωδικός δοκιμών, ρολόι, CSRF και σύνδεση."""

import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Location

PW = "σωστό-άλογο-42"
SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample" / "seed_inventory_sample.json"
LAB = "ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 1"
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


class Clock:
    """Ελεγχόμενο ρολόι για τα τεστ αδράνειας."""

    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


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


def location_id(session: Session, name: str) -> int:
    """id χώρου από το επίσημο όνομα (δείγμα απογραφής)."""
    loc_id = session.scalar(select(Location.id).where(Location.official_name == name))
    assert loc_id is not None, name
    return loc_id
