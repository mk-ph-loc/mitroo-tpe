"""Εφαρμογή migrations από κώδικα (FR-SYS-03): χρησιμοποιείται από εργαλεία, τεστ και deploy."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig

from app.db.session import sqlite_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def alembic_config(db_path: Path) -> AlembicConfig:
    """Config Alembic για συγκεκριμένο αρχείο βάσης (χωρίς αλλαγή του logging της εφαρμογής)."""
    cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(db_path))
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_schema(db_path: Path, revision: str = "head") -> None:
    """`alembic upgrade head` στη δοσμένη βάση (δημιουργεί το αρχείο/φάκελο αν λείπει)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(db_path), revision)
