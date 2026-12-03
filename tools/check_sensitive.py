#!/usr/bin/env python3
"""Έλεγχος ευαίσθητων στοιχείων πριν από commit/push.

Απορρίπτει αρχεία που περιέχουν:
  1. Απαγορευμένους όρους (ονόματα σχολείου, προσώπων, λογαριασμών). Οι όροι ΔΕΝ υπάρχουν
     στο repo (ούτε ως hash — το repo είναι δημόσιο). Πηγές:
       - τοπικά: private/forbidden_terms.txt (ignored), ένας όρος ανά γραμμή
       - GitHub Actions: secret SENSITIVE_TERMS (όροι χωρισμένοι με νέα γραμμή ή «;»)
  2. Γενικά μοτίβα: ιδιωτικές IPv4 (10/8, 172.16/12, 192.168/16), email, πραγματικούς
     κωδικούς Κτηματολογίου (ΚΤ-[0-8]nnnnn — τα δείγματα χρησιμοποιούν ΚΤ-9nnnnn).

Χρήση:
  python3 tools/check_sensitive.py                 # όλα τα αρχεία που παρακολουθεί το git (ή όλο το δέντρο)
  python3 tools/check_sensitive.py --staged        # μόνο staged (pre-commit hook)
  python3 tools/check_sensitive.py --add-term "Όρος"   # προσθέτει όρο στο private/forbidden_terms.txt
  python3 tools/check_sensitive.py --export-secret     # τυπώνει τους όρους για το secret SENSITIVE_TERMS
  python3 tools/check_sensitive.py FILE ...        # συγκεκριμένα αρχεία

Εξαίρεση γραμμής: προσθέστε στο τέλος της γραμμής το σχόλιο  sensitive-ok
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_TERMS = ROOT / "private" / "forbidden_terms.txt"
SKIP_DIRS = {".git", "private", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules"}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".docx", ".xlsx", ".db", ".woff", ".woff2"}
MAX_NGRAM = 4

PATTERNS = {
    "ιδιωτική IP": re.compile(r"\b(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "πραγματικός κωδικός ΚΤ": re.compile(r"\b[ΚK][ΤT]-[0-8]\d{5}\b"),
}
ALLOWED_EMAIL = re.compile(r"(noreply@anthropic\.com|@example\.(org|com)|git@github\.com|@192\.0\.2\.\d+)")


def normalize(word: str) -> str:
    w = unicodedata.normalize("NFD", word.casefold())
    w = "".join(c for c in w if unicodedata.category(c) != "Mn")
    return w.replace("ς", "σ")


def tokens(text: str) -> list[str]:
    return [normalize(t) for t in re.findall(r"[\wΆ-ώ]+", text)]


def raw_terms() -> list[str]:
    out: list[str] = []
    if LOCAL_TERMS.exists():
        out += [ln.strip() for ln in LOCAL_TERMS.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")]
    env = os.environ.get("SENSITIVE_TERMS", "")
    out += [t.strip() for t in re.split(r"[\n;]", env) if t.strip()]
    return out


def load_terms() -> set[str]:
    return {" ".join(tokens(t)) for t in raw_terms() if tokens(t)}


def add_term(term: str) -> None:
    if not tokens(term):
        sys.exit("Κενός όρος")
    LOCAL_TERMS.parent.mkdir(parents=True, exist_ok=True)
    if " ".join(tokens(term)) in load_terms():
        print("Υπάρχει ήδη.")
        return
    with LOCAL_TERMS.open("a", encoding="utf-8") as f:
        f.write(term.strip() + "\n")
    print("Προστέθηκε στο private/forbidden_terms.txt — ενημερώστε και το secret SENSITIVE_TERMS στο GitHub.")


def list_files(staged: bool) -> list[Path]:
    try:
        if staged:
            out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                                 cwd=ROOT, capture_output=True, text=True, check=True).stdout
        else:
            out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                                 cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / p for p in out.splitlines() if p]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return [p for p in ROOT.rglob("*") if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS)]


def scan_file(path: Path, terms: set[str]) -> list[str]:
    rel = path.relative_to(ROOT)
    if set(rel.parts) & SKIP_DIRS or path.suffix.lower() in BINARY_EXT:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        return []
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if "sensitive-ok" in line:
            continue
        for label, rx in PATTERNS.items():
            for m in rx.finditer(line):
                if label == "email" and ALLOWED_EMAIL.search(m.group(0)):
                    continue
                problems.append(f"{rel}:{n}: {label}: {m.group(0)}")
        toks = tokens(line)
        for size in range(1, MAX_NGRAM + 1):
            for i in range(len(toks) - size + 1):
                if " ".join(toks[i:i + size]) in terms:
                    problems.append(f"{rel}:{n}: απαγορευμένος όρος ({size} λέξ.) στη θέση λέξης {i + 1}")
    return problems


def main(argv: list[str]) -> int:
    if argv[:1] == ["--add-term"]:
        add_term(" ".join(argv[1:]))
        return 0
    if argv[:1] == ["--export-secret"]:
        print(";".join(raw_terms()))
        return 0
    staged = "--staged" in argv
    files = [Path(a).resolve() for a in argv if not a.startswith("--")] or list_files(staged)
    terms = load_terms()
    if not terms:
        print("⚠ Δεν φορτώθηκαν απαγορευμένοι όροι (private/forbidden_terms.txt ή SENSITIVE_TERMS) — ελέγχονται μόνο τα γενικά μοτίβα.")
    problems = [p for f in files if f.is_file() for p in scan_file(f, terms)]
    if problems:
        print("✖ Βρέθηκαν ευαίσθητα στοιχεία — το commit απορρίπτεται:\n")
        print("\n".join(problems))
        print("\nΜεταφέρετε τα στοιχεία στο private/ ή στο config (ignored). Εξαίρεση γραμμής: σχόλιο 'sensitive-ok'.")
        return 1
    print(f"✔ Κανένα ευαίσθητο στοιχείο σε {len(files)} αρχεία.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
