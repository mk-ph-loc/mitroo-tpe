"""Περιβάλλον Alembic.

Βάση (η πρώτη που υπάρχει): `sqlalchemy.url` στο Config (τεστ/εργαλεία) → `-x db=<αρχείο>`
→ `paths.db` από τις ρυθμίσεις (`MITROO_CONFIG` κ.λπ., βλ. app/config.py).
"""

from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

from app.db.models import Base
from app.db.session import sqlite_url

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    db_arg = context.get_x_argument(as_dictionary=True).get("db")
    if db_arg:
        path = Path(db_arg).expanduser().resolve()
    else:
        from app.config import load_settings

        path = load_settings().paths.db
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite_url(path)


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        # WAL μόνιμα στο αρχείο· foreign keys OFF κατά τις batch migrations (σύσταση Alembic).
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()  # κλείνει τη συναλλαγή που άνοιξαν τα PRAGMA (autobegin)
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
