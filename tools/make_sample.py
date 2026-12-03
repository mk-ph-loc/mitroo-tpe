#!/usr/bin/env python3
"""Παράγει ανωνυμοποιημένο δείγμα από την πραγματική απογραφή (private/ → data/sample, tests/fixtures).

- Επωνυμία μονάδας → «ΗΜΕΡΗΣΙΟ ΓΥΜΝΑΣΙΟ ΔΟΚΙΜΩΝ»
- Αριθμός απογραφής → 999
- Κωδικοί ΚΤ → ΚΤ-9nnnnn (σταθερή αντιστοίχιση με τη σειρά εμφάνισης)
- Σειριακοί (≥8 αλφαριθμητικά με ψηφίο σε δική τους γραμμή, ή ≥10 μέσα σε περιγραφή) → SNnnnnnnnn
- Αφαιρείται το μπλοκ ψηφιακής υπογραφής

Χρήση: python3 tools/make_sample.py [private/seed/inventory_847_layout.txt]
Η αντιστοίχιση πραγματικός→δείγμα γράφεται ΜΟΝΟ στο private/sample_map.csv.
"""
from __future__ import annotations

import csv
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "private" / "seed" / "inventory_847_layout.txt"
OUT_FIX = ROOT / "tests" / "fixtures" / "inventory_sample_layout.txt"
OUT_SAMPLE = ROOT / "data" / "sample" / "seed_inventory_sample"
MAP = ROOT / "private" / "sample_map.csv"

SIGN_START = re.compile(r"^(Ψηφιακά|υπογεγραμμένο|από\s|Ημερομηνία)")
SIGN_FULL = re.compile(r"^(\d{4}\.\d{2}\.\d{2}|\d{1,2}:\d{2}(:\d{2})?\s*[+-]?[\d']*|[A-ZΑ-Ω]+)$")
SCHOOL = re.compile(r"^(\s*)(ΗΜΕΡΗΣΙΟ|ΕΣΠΕΡΙΝΟ|ΓΥΜΝΑΣΙΟ|ΓΕΝΙΚΟ ΛΥΚΕΙΟ|ΕΠΑΛ|ΛΥΚΕΙΟ)\b.*?(\s+στις\s+\d{2}/\d{2}/\d{4})")
CODE = re.compile(r"ΚΤ-(\d{6})")
SERIAL = re.compile(r"\b(?=[0-9A-Z]*\d)[0-9A-Z]{8,}\b")
LONG_SERIAL = re.compile(r"\b(?=[0-9A-Z]*\d)[0-9A-Z]{10,}\b")


def main() -> int:
    if not SRC.exists():
        sys.exit(f"Δεν βρέθηκε {SRC}")
    codes: dict[str, str] = {}
    serials: dict[str, str] = {}

    def map_code(m: re.Match) -> str:
        real = m.group(1)
        if real not in codes:
            codes[real] = f"9{len(codes) + 1:05d}"
        return f"ΚΤ-{codes[real]}"

    def map_serial(m: re.Match) -> str:
        real = m.group(0)
        if real not in serials:
            serials[real] = f"SN{len(serials) + 1:08d}"
        return serials[real]

    out = []
    for line in SRC.read_text(encoding="utf-8").splitlines():
        if not line.startswith(" ") and line.strip() and (SIGN_START.match(line) or SIGN_FULL.match(line.strip())):
            continue
        line = SCHOOL.sub(lambda m: f"{m.group(1)}ΗΜΕΡΗΣΙΟ ΓΥΜΝΑΣΙΟ ΔΟΚΙΜΩΝ{m.group(3)}", line)
        line = re.sub(r"Απογραφή:\s*\d+", "Απογραφή: 999", line)
        line = CODE.sub(map_code, line)
        if SERIAL.fullmatch(line.strip()):          # σειριακός σε δική του γραμμή
            line = SERIAL.sub(map_serial, line)
        else:                                        # μακρύς σειριακός μέσα στην περιγραφή
            line = LONG_SERIAL.sub(map_serial, line)
        out.append(line)

    OUT_FIX.parent.mkdir(parents=True, exist_ok=True)
    OUT_FIX.write_text("\n".join(out) + "\n", encoding="utf-8")
    OUT_SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / "tools" / "parse_inventory.py"), str(OUT_FIX), str(OUT_SAMPLE)], check=True)
    MAP.parent.mkdir(parents=True, exist_ok=True)
    with MAP.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["kind", "real", "sample"])
        w.writerows(("code", f"ΚΤ-{r}", f"ΚΤ-{s}") for r, s in codes.items())
        w.writerows(("serial", r, s) for r, s in serials.items())
    print(f"✔ {len(codes)} κωδικοί, {len(serials)} σειριακοί ανωνυμοποιήθηκαν → {OUT_FIX.relative_to(ROOT)}, {OUT_SAMPLE.relative_to(ROOT)}.json/.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
