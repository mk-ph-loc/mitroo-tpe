#!/usr/bin/env python3
"""Αντίγραφα ασφαλείας (docs/08 §6). Τρέχει από cron (ημερήσια) και πριν από κάθε ενημέρωση.

Χρήση:
  python3 tools/backup.py create [--label pre-v0.2.0] [--prune]
  python3 tools/backup.py prune
  python3 tools/backup.py list
  python3 tools/backup.py verify <φάκελος>
  python3 tools/backup.py restore <φάκελος> --yes     # ΜΟΝΟ με σταματημένη υπηρεσία
Ρυθμίσεις: --config ή MITROO_CONFIG (paths.db, paths.files, paths.backups, backup.keep_*).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigError, load_settings  # noqa: E402
from app.services.backup import (  # noqa: E402
    BackupError,
    create_backup,
    list_backups,
    prune_backups,
    restore_backup,
    verify_backup,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Αντίγραφα ασφαλείας Μητρώου ΤΠΕ")
    parser.add_argument("--config", type=Path, help="αρχείο ρυθμίσεων")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="νέο αντίγραφο")
    c.add_argument("--label", help="ετικέτα (λατινικά/ψηφία/.-), π.χ. pre-v0.2.0")
    c.add_argument("--prune", action="store_true", help="και καθαρισμός παλιών")
    sub.add_parser("prune", help="διαγραφή όσων δεν κρατούνται")
    sub.add_parser("list", help="λίστα αντιγράφων")
    v = sub.add_parser("verify", help="έλεγχος sha256")
    v.add_argument("path", type=Path)
    r = sub.add_parser("restore", help="επαναφορά (σταματήστε πρώτα την υπηρεσία)")
    r.add_argument("path", type=Path)
    r.add_argument("--yes", action="store_true", help="επιβεβαίωση")
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.config)
        if args.cmd == "create":
            info = create_backup(settings, label=args.label)
            print(f"Αντίγραφο: {info.path}")
            if args.prune:
                for path in prune_backups(settings):
                    print(f"Διαγράφηκε: {path}")
        elif args.cmd == "prune":
            for path in prune_backups(settings):
                print(f"Διαγράφηκε: {path}")
        elif args.cmd == "list":
            for b in list_backups(settings.paths.backups):
                print(f"{b.name}\t{b.created:%d/%m/%Y %H:%M} UTC\t{b.label or ''}")
        elif args.cmd == "verify":
            manifest = verify_backup(args.path)
            print(f"OK — έκδοση {manifest['app_version']}, σχήμα {manifest['schema_revision']}")
        elif args.cmd == "restore":
            if not args.yes:
                print("Η επαναφορά αντικαθιστά τη βάση. Σταματήστε την υπηρεσία και δώστε --yes.")
                return 2
            restore_backup(settings, args.path)
            print(f"Επαναφέρθηκε από {args.path} (η προηγούμενη βάση: *.before-restore)")
    except (ConfigError, BackupError, OSError) as exc:
        print(f"Σφάλμα: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
