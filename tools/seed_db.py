#!/usr/bin/env python3
"""Αρχικοποίηση της βάσης από την απογραφή εκκίνησης (M1-T05 · docs/03 §5).

Χρήση:
  python3 tools/seed_db.py --sample                       # ανωνυμοποιημένο δείγμα (dev/τεστ)
  python3 tools/seed_db.py --source private/seed/seed_inventory.json
  python3 tools/seed_db.py --sample --db /tmp/dokimi.db   # άλλη βάση (αλλιώς paths.db του config)

Εφαρμόζει πρώτα τις migrations (alembic upgrade head). Αρνείται αν η βάση έχει ήδη δεδομένα.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigError, load_settings  # noqa: E402
from app.db.session import make_engine, make_session_factory  # noqa: E402
from app.services.schema import upgrade_schema  # noqa: E402
from app.services.seed import SeedError, seed_inventory  # noqa: E402

SAMPLE = ROOT / "data" / "sample" / "seed_inventory_sample.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Αρχικοποίηση βάσης από seed απογραφής")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--source", type=Path, help="JSON του parse_inventory.py")
    src.add_argument("--sample", action="store_true", help="το ανωνυμοποιημένο δείγμα του repo")
    parser.add_argument("--db", type=Path, help="αρχείο βάσης (αλλιώς paths.db των ρυθμίσεων)")
    parser.add_argument("--config", type=Path, help="αρχείο ρυθμίσεων (αλλιώς MITROO_CONFIG κ.λπ.)")
    args = parser.parse_args(argv)

    try:
        db_path = args.db.resolve() if args.db else load_settings(args.config).paths.db
    except ConfigError as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 2
    source = SAMPLE if args.sample else args.source.resolve()

    upgrade_schema(db_path)
    engine = make_engine(db_path)
    try:
        with make_session_factory(engine)() as session, session.begin():
            report = seed_inventory(session, source)
    except SeedError as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"✔ Βάση: {db_path}")
    print("\n".join(report.lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
