"""Ρυθμίσεις εφαρμογής από `config.yaml` (pydantic-settings).

Σειρά προτεραιότητας (η πρώτη κερδίζει):
  1. ορίσματα στον κώδικα (τεστ),
  2. μεταβλητές περιβάλλοντος `MITROO_<ΕΝΟΤΗΤΑ>__<ΚΛΕΙΔΙ>` (π.χ. `MITROO_APP__SECRET_KEY`),
  3. το αρχείο YAML.

Ποιο αρχείο φορτώνεται: όρισμα `path` → `MITROO_CONFIG` → `./config.yaml` (αν υπάρχει)
→ `/etc/mitroo-tpe/config.yaml`. Σχετικές διαδρομές στο `paths:` λύνονται ως προς
τον φάκελο του αρχείου ρυθμίσεων. Τίποτα site-specific δεν υπάρχει στον κώδικα.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

CONFIG_ENV_VAR = "MITROO_CONFIG"
# Θέση εγκατάστασης κατά το proxmox-lxc-app-kit (docs/02 §4) — όχι στοιχείο του site.
DEFAULT_CONFIG_PATH = Path("/etc/mitroo-tpe/config.yaml")
LOCAL_CONFIG_NAME = "config.yaml"
PLACEHOLDER_SECRETS = {"", "CHANGE-ME"}
MIN_SECRET_LENGTH = 32


class ConfigError(RuntimeError):
    """Λάθος ή ελλιπείς ρυθμίσεις — μήνυμα κατάλληλο για τον διαχειριστή."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppSection(_Section):
    env: Literal["dev", "prod"] = "prod"
    secret_key: SecretStr = SecretStr("")
    session_minutes: int = Field(default=120, ge=5, le=24 * 60)
    base_url: str = "http://localhost:8000"
    public_qr: bool = True
    timezone: str = "Europe/Athens"

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"άγνωστη ζώνη ώρας: {value}") from exc
        return value


class AdminSection(_Section):
    username: str = "admin"
    password_hash: SecretStr = SecretStr("")


class PathsSection(_Section):
    db: Path
    files: Path
    backups: Path

    def resolved(self, base: Path) -> PathsSection:
        """Επιστρέφει αντίγραφο με απόλυτες διαδρομές (σχετικές ως προς `base`)."""
        return PathsSection(
            **{name: (base / value).resolve() for name, value in self.model_dump().items()}
        )


class SchoolSection(_Section):
    name: str = ""
    dde: str = ""
    principal: str = ""
    lab_manager: str = ""


class BackupSection(_Section):
    keep_daily: int = Field(default=14, ge=1)
    keep_weekly: int = Field(default=8, ge=0)


class UploadsSection(_Section):
    max_mb: int = Field(default=15, ge=1, le=500)


class LoggingSection(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    file: Path | None = None  # κενό → μόνο stderr (journald)
    max_kb: int = Field(default=1024, ge=16)
    backups: int = Field(default=5, ge=0)

    @field_validator("level", mode="before")
    @classmethod
    def _upper(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value


class Settings(BaseSettings):
    """Όλες οι ρυθμίσεις της εφαρμογής (βλ. `config.example.yaml`)."""

    model_config = SettingsConfigDict(
        env_prefix="MITROO_",
        env_nested_delimiter="__",
        extra="forbid",
        yaml_file_encoding="utf-8",
    )

    app: AppSection = AppSection()
    admin: AdminSection = AdminSection()
    paths: PathsSection
    school: SchoolSection = SchoolSection()
    backup: BackupSection = BackupSection()
    uploads: UploadsSection = UploadsSection()
    logging: LoggingSection = LoggingSection()
    config_file: Path | None = Field(default=None, exclude=True)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, env_settings, YamlConfigSettingsSource(settings_cls))

    @property
    def is_dev(self) -> bool:
        return self.app.env == "dev"


def find_config_file(path: str | Path | None = None) -> Path:
    """Βρίσκει το αρχείο ρυθμίσεων κατά τη σειρά του docstring της μονάδας."""
    if path is None:
        path = os.environ.get(CONFIG_ENV_VAR) or None
    if path is None:
        local = Path.cwd() / LOCAL_CONFIG_NAME
        path = local if local.is_file() else DEFAULT_CONFIG_PATH
    found = Path(path).expanduser()
    if not found.is_file():
        raise ConfigError(
            f"Δεν βρέθηκε αρχείο ρυθμίσεων: {found}. "
            f"Ορίστε {CONFIG_ENV_VAR} ή αντιγράψτε το config.example.yaml."
        )
    return found.resolve()


def load_settings(path: str | Path | None = None, **overrides: Any) -> Settings:
    """Φορτώνει και ελέγχει τις ρυθμίσεις. Σε σφάλμα σηκώνει `ConfigError`."""
    config_file = find_config_file(path)
    bound = type(
        "BoundSettings",
        (Settings,),
        {"model_config": SettingsConfigDict(**{**Settings.model_config, "yaml_file": config_file})},
    )
    try:
        settings: Settings = bound(**overrides)
    except ValidationError as exc:
        lines = [
            f"  - {'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        ]
        raise ConfigError(f"Λάθος ρυθμίσεις στο {config_file}:\n" + "\n".join(lines)) from exc

    settings = settings.model_copy(
        update={
            "paths": settings.paths.resolved(config_file.parent),
            "config_file": config_file,
        }
    )
    _check_production(settings)
    return settings


def _check_production(settings: Settings) -> None:
    if settings.is_dev:
        return
    secret = settings.app.secret_key.get_secret_value()
    if secret in PLACEHOLDER_SECRETS or len(secret) < MIN_SECRET_LENGTH:
        raise ConfigError(
            "Στην παραγωγή (app.env: prod) το app.secret_key πρέπει να είναι τυχαίο, "
            f"τουλάχιστον {MIN_SECRET_LENGTH} χαρακτήρες (όχι 'CHANGE-ME')."
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Ρυθμίσεις της διεργασίας (φορτώνονται μία φορά)."""
    return load_settings()
