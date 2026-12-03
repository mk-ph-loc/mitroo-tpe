"""Κοινά fixtures: απομονωμένες ρυθμίσεις ανά τεστ (χωρίς /etc, χωρίς MITROO_*)."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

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
