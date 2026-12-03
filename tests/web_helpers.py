"""Βοηθητικά για τα τεστ web: κωδικός δοκιμών, ρολόι, CSRF και σύνδεση."""

import re

from fastapi.testclient import TestClient

PW = "σωστό-άλογο-42"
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
