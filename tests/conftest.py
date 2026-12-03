"""Κοινά fixtures: απομονωμένες ρυθμίσεις ανά τεστ (χωρίς /etc, χωρίς MITROO_*)."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import Settings, get_settings, load_settings
from app.services.schema import upgrade_schema
from app.services.seed import SeedReport, seed_inventory
from tests.web_helpers import PW, SAMPLE, Clock, login

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Καθαρό περιβάλλον: χωρίς μεταβλητές MITROO_*, cwd σε προσωρινό φάκελο."""
    for key in list(os.environ):
        if key.startswith("MITROO_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    """Αντίγραφο του config.dev.yaml σε προσωρινό φάκελο."""
    target = tmp_path / "cfg" / "config.yaml"
    target.parent.mkdir()
    target.write_text((REPO_ROOT / "config.dev.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return target


@pytest.fixture
def settings(config_file: Path) -> Settings:
    return load_settings(config_file)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Κενή βάση με εφαρμοσμένες όλες τις migrations (`alembic upgrade head`)."""
    path = tmp_path / "db" / "test.db"
    upgrade_schema(path)
    return path


@pytest.fixture
def engine(db_path: Path) -> Iterator[Engine]:
    from app.db.session import make_engine

    eng = make_engine(db_path)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    from app.db.session import make_session_factory

    with make_session_factory(engine)() as s:
        yield s


# ── Εφαρμογή web (M1-T06/T07) ──


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    from app.web import security

    c = Clock()
    monkeypatch.setattr(security, "now", c)
    return c


@pytest.fixture
def app_settings(settings: Settings) -> Settings:
    """Ρυθμίσεις dev με migrated βάση και κωδικό διαχειριστή."""
    from app.db.session import make_engine, make_session_factory
    from app.services.auth import set_password

    upgrade_schema(settings.paths.db)
    eng = make_engine(settings.paths.db)
    with make_session_factory(eng)() as s, s.begin():
        set_password(s, settings, PW, origin="cli")
    eng.dispose()
    return settings


@pytest.fixture
def client(app_settings: Settings, clock: Clock) -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app(app_settings)) as c:
        yield c


# ── Με το ανωνυμοποιημένο δείγμα απογραφής (M1-T08/T09) ──


@pytest.fixture
def seeded(session: Session) -> SeedReport:
    """Βάση με το δείγμα (233 είδη + 4 υποστοιχεία)."""
    with session.begin():
        report = seed_inventory(session, SAMPLE)
    return report


@pytest.fixture
def seeded_settings(app_settings: Settings) -> Settings:
    from app.db.session import make_engine, make_session_factory

    eng = make_engine(app_settings.paths.db)
    with make_session_factory(eng)() as s, s.begin():
        seed_inventory(s, SAMPLE)
    eng.dispose()
    return app_settings


@pytest.fixture
def web(seeded_settings: Settings, clock: Clock) -> Iterator[TestClient]:
    """Συνδεδεμένος client σε εφαρμογή με το δείγμα."""
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as c:
        assert login(c).status_code == 303
        yield c


@pytest.fixture
def web_db(seeded_settings: Settings) -> Iterator[Session]:
    """Session στη βάση της εφαρμογής του `web`."""
    from app.db.session import make_engine, make_session_factory

    eng = make_engine(seeded_settings.paths.db)
    with make_session_factory(eng)() as s:
        yield s
    eng.dispose()
