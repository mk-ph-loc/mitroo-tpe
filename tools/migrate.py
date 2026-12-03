#!/usr/bin/env python3
"""Εφαρμογή migrations (`alembic upgrade head`) στη βάση των ρυθμίσεων — FR-SYS-03.

Η εφαρμογή δεν κάνει migrations στην εκκίνηση· τις κάνει το deploy με αυτό το εργαλείο.
Χρήση: python3 tools/migrate.py [--config /etc/mitroo-tpe/config.yaml] [--db αρχείο]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigError, load_settings  # noqa: E402
from app.services.backup import schema_revision  # noqa: E402
from app.services.schema import upgrade_schema  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrations βάσης Μητρώου ΤΠΕ")
    parser.add_argument("--config", type=Path, help="αρχείο ρυθμίσεων")
    parser.add_argument("--db", type=Path, help="αρχείο βάσης (αλλιώς paths.db)")
    args = parser.parse_args(argv)
    try:
        db_path = args.db.resolve() if args.db else load_settings(args.config).paths.db
    except ConfigError as exc:
        print(f"Σφάλμα: {exc}", file=sys.stderr)
        return 1
    before = schema_revision(db_path)
    upgrade_schema(db_path)
    after = schema_revision(db_path)
    print(f"Σχήμα βάσης: {before or '(κενή)'} → {after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
