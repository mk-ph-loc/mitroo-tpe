"""Τεστ φόρτωσης ρυθμίσεων (M1-T02 · NFR-06: ρυθμίσεις μόνο από config.yaml)."""

import re
from pathlib import Path

import pytest

from app.config import (
    CONFIG_ENV_VAR,
    ConfigError,
    Settings,
    find_config_file,
    get_settings,
    load_settings,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STRONG_SECRET = "x" * 40


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_dev_config_loads(settings: Settings, config_file: Path) -> None:
    """NFR-06: το config.dev.yaml φορτώνεται και οι σχετικές διαδρομές γίνονται απόλυτες."""
    assert settings.is_dev
    assert settings.config_file == config_file.resolve()
    base = config_file.parent.resolve()
    assert settings.paths.db == base / "var" / "mitroo.db"
    assert settings.paths.files == base / "var" / "files"
    assert all(p.is_absolute() for p in settings.paths.model_dump().values())
    assert settings.app.timezone == "Europe/Athens"
    assert settings.logging.level == "DEBUG"


def test_example_config_loads_with_secret_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """NFR-06: το config.example.yaml είναι έγκυρο· το secret δίνεται από περιβάλλον."""
    monkeypatch.setenv("MITROO_APP__SECRET_KEY", STRONG_SECRET)
    s = load_settings(REPO_ROOT / "config.example.yaml")
    assert s.app.env == "prod"
    assert s.app.secret_key.get_secret_value() == STRONG_SECRET
    assert s.paths.db == Path("/var/lib/mitroo-tpe/mitroo.db")
    assert s.logging.file is None


def test_prod_rejects_placeholder_secret() -> None:
    """NFR-06: στην παραγωγή απορρίπτεται το 'CHANGE-ME' ως secret_key."""
    with pytest.raises(ConfigError, match="secret_key"):
        load_settings(REPO_ROOT / "config.example.yaml")


def test_env_overrides_nested_value(monkeypatch: pytest.MonkeyPatch, config_file: Path) -> None:
    """Οι μεταβλητές MITROO_<ΕΝΟΤΗΤΑ>__<ΚΛΕΙΔΙ> υπερισχύουν του YAML."""
    monkeypatch.setenv("MITROO_APP__SESSION_MINUTES", "30")
    monkeypatch.setenv("MITROO_LOGGING__LEVEL", "warning")
    s = load_settings(config_file)
    assert s.app.session_minutes == 30
    assert s.logging.level == "WARNING"


def test_unknown_key_is_rejected(config_file: Path) -> None:
    """Τυπογραφικό λάθος σε κλειδί → σαφές σφάλμα με τη θέση του."""
    text = config_file.read_text(encoding="utf-8").replace("session_minutes", "sesion_minutes")
    _write(config_file, text)
    with pytest.raises(ConfigError, match=r"app\.sesion_minutes"):
        load_settings(config_file)


def test_invalid_timezone_is_rejected(monkeypatch: pytest.MonkeyPatch, config_file: Path) -> None:
    monkeypatch.setenv("MITROO_APP__TIMEZONE", "Europe/Atlantis")
    with pytest.raises(ConfigError, match="timezone"):
        load_settings(config_file)


def test_missing_paths_section_is_rejected(tmp_path: Path) -> None:
    cfg = _write(tmp_path / "c.yaml", "app:\n  env: dev\n")
    with pytest.raises(ConfigError, match="paths"):
        load_settings(cfg)


def test_config_file_from_env_var(monkeypatch: pytest.MonkeyPatch, config_file: Path) -> None:
    """Το MITROO_CONFIG δείχνει το αρχείο· το get_settings το χρησιμοποιεί."""
    monkeypatch.setenv(CONFIG_ENV_VAR, str(config_file))
    assert find_config_file() == config_file.resolve()
    assert get_settings().config_file == config_file.resolve()


def test_local_config_yaml_in_cwd(tmp_path: Path, config_file: Path) -> None:
    """Χωρίς MITROO_CONFIG, χρησιμοποιείται το ./config.yaml αν υπάρχει."""
    local = _write(tmp_path / "config.yaml", config_file.read_text(encoding="utf-8"))
    assert find_config_file() == local.resolve()


def test_missing_config_file_gives_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Δεν βρέθηκε"):
        find_config_file(tmp_path / "nope.yaml")


def test_secrets_not_in_repr(settings: Settings) -> None:
    """Το secret_key δεν εμφανίζεται σε repr/logs."""
    assert "dev-only-not-secret" not in repr(settings)


def test_no_hardcoded_site_values_in_app() -> None:
    """Κανένα hardcoded IP ή διαδρομή δεδομένων στον κώδικα (μόνο στο config)."""
    ip = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
    data_paths = re.compile(r"/(?:var|opt|srv|home)/")
    for py in (REPO_ROOT / "app").rglob("*.py"):
        text = py.read_text(encoding="utf-8")
        assert not ip.search(text), f"IP στο {py}"
        assert not data_paths.search(text), f"διαδρομή δεδομένων στο {py}"
