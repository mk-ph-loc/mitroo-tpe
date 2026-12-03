"""Κανονικοποίηση κειμένων και ελληνική ταξινόμηση (CLAUDE.md, NFR-04).

Καθαρές συναρτήσεις, χωρίς εξαρτήσεις από DB/HTTP.
"""

from __future__ import annotations

import re
import unicodedata

_WS = re.compile(r"\s+")
_INCHES = re.compile(r"'{2,3}|″|”|“")  # ''' ή '' ή τυπογραφικά → "
_DIGITS = re.compile(r"(\d+)")

# Ελληνικά κεφαλαία που μοιάζουν με λατινικά (homoglyphs) — συχνό λάθος πληκτρολόγησης
# στο Κτηματολόγιο (π.χ. «GALAXY ΤΑΒ Α Τ510» με ελληνικά Τ, Α, Β).
GREEK_TO_LATIN = str.maketrans("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ", "ABEZHIKMNOPTYX")
LATIN_TO_GREEK = str.maketrans("ABEZHIKMNOPTYX", "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ")
_HOMOGLYPHS = set("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ")


def strip_accents(text: str) -> str:
    """Αφαιρεί τόνους/διαλυτικά (ά → α, ϊ → ι)."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize(
        "NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    )


def clean(text: str | None) -> str:
    """Trim, NFC και συμπίεση κενών (χωρίς αλλαγή πεζών/κεφαλαίων)."""
    if not text:
        return ""
    return _WS.sub(" ", unicodedata.normalize("NFC", text).replace(" ", " ")).strip()


def normalize_text(text: str | None) -> str:
    """Κανονική μορφή για σύγκριση (docs/03 §4): clean, κεφαλαία, ''' → "."""
    return _INCHES.sub('"', clean(text)).upper()


def fold_homoglyphs(text: str) -> str:
    """Μετατρέπει σε λατινικά τις «λέξεις» που γράφτηκαν με ελληνικά-όμοια-λατινικών.

    Εφαρμόζεται μόνο όταν το κείμενο είναι κυρίως λατινικό και μόνο σε λέξεις
    που αποτελούνται εξ ολοκλήρου από homoglyphs (ή αναμειγνύονται με λατινικά/ψηφία).
    Έτσι το «ΤΑΒ» → «TAB», αλλά το «ΣΤΑΘΕΡΟΣ» ή το «ΠΛΗΚΤΡΟΛΟΓΙΟ» μένουν ελληνικά.
    """
    latin = sum(1 for c in text if "A" <= c.upper() <= "Z")
    greek = sum(1 for c in text if "Ͱ" <= c <= "Ͽ")
    if latin <= greek:
        return text
    out = []
    for word in text.split(" "):
        greek_letters = {c for c in word if "Ͱ" <= c <= "Ͽ"}
        if greek_letters and greek_letters <= _HOMOGLYPHS:
            word = word.translate(GREEK_TO_LATIN)
        out.append(word)
    return " ".join(out)


def search_key(text: str | None) -> str:
    """Κλειδί αναζήτησης: χωρίς τόνους, casefold (ς → σ), συμπιεσμένα κενά."""
    return strip_accents(clean(text)).casefold()


def match_key(text: str | None) -> str:
    """Κλειδί σύγκρισης για αναζήτηση (FR-AST-01): όπως το `search_key`, και επιπλέον τα
    ελληνικά γράμματα που μοιάζουν με λατινικά γίνονται λατινικά.

    Έτσι «kt-900001», «ΚΤ-900001» (ελληνικά) και «KT-900001» (λατινικά) ταιριάζουν, όπως και
    «GALAXY ΤΑΒ» με «galaxy tab». Εφαρμόζεται και στο κείμενο και στην ερώτηση.
    """
    return strip_accents(clean(text)).upper().translate(GREEK_TO_LATIN).casefold()


def matches(haystack: str, query: str) -> bool:
    """Όλες οι λέξεις της ερώτησης υπάρχουν στο κείμενο (και τα δύο ως `match_key`)."""
    return all(word in haystack for word in match_key(query).split())


def sort_key(text: str | None) -> tuple[tuple[int, int | str], ...]:
    """Ελληνική ταξινόμηση: χωρίς τόνους, casefold, «φυσική» σειρά αριθμών.

    «Αίθουσα 2» < «ΑΙΘΟΥΣΑ 10» < «Γραφείο»· τα αριθμητικά τμήματα πριν από τα κείμενα.
    """
    parts = _DIGITS.split(search_key(text))
    key: list[tuple[int, int | str]] = []
    for i, part in enumerate(parts):
        if i % 2:
            key.append((0, int(part)))
        elif part:
            key.append((1, part))
    return tuple(key)
