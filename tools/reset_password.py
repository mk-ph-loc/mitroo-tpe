#!/usr/bin/env python3
"""Επαναφορά/ορισμός κωδικού διαχειριστή (FR-AUTH-01, FR-AUTH-03) — εκτελείται μέσα στο CT.

Χρήση:
  python3 tools/reset_password.py              # ζητά νέο κωδικό (δύο φορές, χωρίς εμφάνιση)
  python3 tools/reset_password.py --generate   # τυχαίος κωδικός, τυπώνεται μία φορά (εγκατάσταση)
  επιλογές: --config αρχείο ρυθμίσεων · --db αρχείο βάσης

Εφαρμόζει πρώτα τις migrations. Όλες οι ενεργές συνδέσεις ακυρώνονται.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigError, load_settings  # noqa: E402
from app.db.session import make_engine, make_session_factory  # noqa: E402
from app.services.auth import PasswordPolicyError, generate_password, set_password  # noqa: E402
from app.services.schema import upgrade_schema  # noqa: E402


def main(argv: list[str] | None = None, prompt: Callable[[str], str] = getpass.getpass) -> int:
    parser = argparse.ArgumentParser(description="Ορισμός κωδικού διαχειριστή")
    parser.add_argument("--generate", action="store_true", help="τυχαίος κωδικός")
    parser.add_argument("--config", type=Path, help="αρχείο ρυθμίσεων")
    parser.add_argument("--db", type=Path, help="αρχείο βάσης (αλλιώς paths.db)")
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.config)
    except ConfigError as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 2
    db_path = args.db.resolve() if args.db else settings.paths.db

    if args.generate:
        password = generate_password()
    else:
        password = prompt("Νέος κωδικός: ")
        if password != prompt("Επιβεβαίωση: "):
            print("✖ Οι κωδικοί δεν ταιριάζουν.", file=sys.stderr)
            return 1

    upgrade_schema(db_path)
    engine = make_engine(db_path)
    try:
        with make_session_factory(engine)() as session, session.begin():
            set_password(session, settings, password, origin="cli")
    except PasswordPolicyError as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"✔ Ορίστηκε κωδικός για τον χρήστη «{settings.admin.username}».")
    if args.generate:
        print(f"  Κωδικός: {password}")
        print("  Σημειώστε τον τώρα — δεν αποθηκεύεται πουθενά σε απλό κείμενο.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
