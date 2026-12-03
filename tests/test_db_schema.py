"""Τεστ σχήματος και migrations (M1-T03 · FR-SYS-03, ADR-0002)."""

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text

from app.db.models import Base
from app.db.session import sqlite_url
from app.services.schema import alembic_config

CORE_TABLES = {
    "setting",
    "location",
    "category",
    "category_rule",
    "asset",
    "component",
    "snapshot",
    "snapshot_item",
    "event",
    "audit_log",
}
TRIGGERS = {
    "trg_snapshot_final_no_update",
    "trg_snapshot_final_no_delete",
    "trg_snapshot_item_final_no_insert",
    "trg_snapshot_item_final_no_update",
    "trg_snapshot_item_final_no_delete",
}


def test_upgrade_head_on_empty_db_creates_core_tables(engine: Engine) -> None:
    """FR-SYS-03: `alembic upgrade head` σε κενή βάση δημιουργεί τους 10 πίνακες πυρήνα."""
    assert set(inspect(engine).get_table_names()) >= CORE_TABLES


def test_single_head_and_db_at_head(engine: Engine) -> None:
    """FR-SYS-03: μία μόνο κεφαλή migrations και η βάση βρίσκεται σε αυτή."""
    heads = ScriptDirectory.from_config(alembic_config(Path("x.db"))).get_heads()
    assert len(heads) == 1
    with engine.connect() as conn:
        assert MigrationContext.configure(conn).get_current_revision() == heads[0]


def test_migrations_match_models(engine: Engine) -> None:
    """Οι migrations και τα models συμφωνούν (το autogenerate δεν βρίσκει διαφορές)."""
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(ctx, Base.metadata) == []


def test_immutability_triggers_exist_at_head(engine: Engine) -> None:
    """ADR-0003/0009: τα triggers υπάρχουν στο head (π.χ. δεν χάθηκαν σε batch migration)."""
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
        assert {r[0] for r in rows} >= TRIGGERS


def test_downgrade_base_and_upgrade_again(db_path: Path) -> None:
    """FR-SYS-03: οι migrations αναστρέφονται και ξαναεφαρμόζονται καθαρά."""
    cfg = alembic_config(db_path)
    command.downgrade(cfg, "base")
    eng = create_engine(sqlite_url(db_path))
    assert set(inspect(eng).get_table_names()) == {"alembic_version"}
    command.upgrade(cfg, "head")
    assert set(inspect(eng).get_table_names()) >= CORE_TABLES
    eng.dispose()


def test_sqlite_pragmas(engine: Engine) -> None:
    """ADR-0002: SQLite σε WAL, με ενεργά foreign keys και busy timeout."""
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
