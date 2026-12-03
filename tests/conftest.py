"""Κοινά fixtures: απομονωμένες ρυθμίσεις ανά τεστ (χωρίς /etc, χωρίς MITROO_*)."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import Settings, get_settings, load_settings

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


def alembic_config(db_path: Path) -> AlembicConfig:
    """Config Alembic που δείχνει σε συγκεκριμένο αρχείο βάσης (χωρίς αλλαγή logging)."""
    from app.db.session import sqlite_url

    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(db_path))
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Κενή βάση με εφαρμοσμένες όλες τις migrations (`alembic upgrade head`)."""
    from alembic import command

    path = tmp_path / "db" / "test.db"
    path.parent.mkdir()
    command.upgrade(alembic_config(path), "head")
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
