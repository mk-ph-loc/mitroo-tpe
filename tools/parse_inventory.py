#!/usr/bin/env python3
"""Εκτύπωση απογραφής Κτηματολογίου (PDF ή κείμενο `pdftotext -layout`) → JSON/CSV για το seed.

Χρήση:
  python3 tools/parse_inventory.py απογραφή.pdf private/seed/seed_inventory
  python3 tools/parse_inventory.py layout.txt   private/seed/seed_inventory
Γράφει `<prefix>.json` (δομή του seed — βλ. tools/seed_db.py) και `<prefix>.csv`, και τυπώνει
την αναφορά ποιότητας. Η ανάλυση ζει στο `app/importers/pdf_ktimatologio.py` (M4-T02).
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain.categorize import categorize  # noqa: E402
from app.importers.pdf_ktimatologio import ParseError, parse_layout, parse_pdf  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(__doc__)
        return 2
    source, prefix = Path(args[0]), Path(args[1])
    try:
        data = source.read_bytes()
        parsed = parse_pdf(data) if data.startswith(b"%PDF") else parse_layout(data.decode("utf-8"))
    except (OSError, ParseError, UnicodeDecodeError) as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    seed = parsed.to_seed()
    for item in seed["items"]:
        item["category"] = categorize(item["description"], " ".join(item["extra"]))
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(
        json.dumps(seed, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    with prefix.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "code",
                "description_full",
                "category",
                "location",
                "quantity",
                "status",
                "components",
                "subitems",
                "serial_candidate",
            ]
        )
        for i in seed["items"]:
            writer.writerow(
                [
                    i["code"],
                    i["description_full"],
                    i["category"],
                    i["location"],
                    i["quantity"],
                    i["status_text"],
                    " | ".join(i["components"]),
                    " | ".join(f"{s['code']} {s['description']}" for s in i["subitems"]),
                    i["serial_candidate"],
                ]
            )
    when = f"{parsed.inventory_date:%d/%m/%Y}"
    counts = f"{len(parsed.items)} είδη, {parsed.row_count} κωδικοί"
    print(f"Απογραφή {parsed.inventory_no} {when} — {counts}")
    for line in parsed.quality.lines():
        print("  " + line)
    for name, n in parsed.quality.per_location.most_common():
        print(f"  {n:4d}  {name}")
    print(f"✔ {prefix.with_suffix('.json')}")
    return 0 if parsed.quality.complete else 3


if __name__ == "__main__":
    raise SystemExit(main())
