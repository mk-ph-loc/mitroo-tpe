"""Κωδικοί Κτηματολογίου (ΚΤ-nnnnnn) και τοπικοί (ΤΟΠ-nnnn) — ADR-0004, ADR-0009."""

from __future__ import annotations

import re

from app.domain.text import LATIN_TO_GREEK, clean

KT_PREFIX = "ΚΤ-"
LOCAL_PREFIX = "ΤΟΠ-"
KT_DIGITS = 6
LOCAL_DIGITS = 4

_KT = re.compile(r"^[ΚK]\s*[ΤT]\s*[-‐–—_.\s]?\s*(\d{6})$", re.IGNORECASE)
_LOCAL = re.compile(r"^[ΤT]\s*[ΟO]\s*[ΠP]\s*[-‐–—_.\s]?\s*(\d{1,4})$", re.IGNORECASE)


class InvalidCodeError(ValueError):
    """Κωδικός που δεν μπορεί να κανονικοποιηθεί."""


def normalize_kt_code(raw: str | None) -> str:
    """Κανονική μορφή κωδικού ΚΤ: `ΚΤ-` (ελληνικά) + 6 ψηφία.

    Δέχεται λατινικά/πεζά γράμματα, κενά και διάφορες παύλες: «kt 900001», «KT-900001»,
    «ΚΤ900001» → «ΚΤ-900001». Σηκώνει `InvalidCodeError` αλλιώς.
    """
    text = clean(raw).upper().translate(LATIN_TO_GREEK)
    m = _KT.match(text)
    if not m:
        raise InvalidCodeError(f"Μη έγκυρος κωδικός ΚΤ: {raw!r}")
    return KT_PREFIX + m.group(1)


def is_kt_code(raw: str | None) -> bool:
    try:
        normalize_kt_code(raw)
    except InvalidCodeError:
        return False
    return True


def normalize_local_code(raw: str | None) -> str:
    """Κανονική μορφή τοπικού κωδικού: `ΤΟΠ-nnnn` (συμπληρώνει μηδενικά: ΤΟΠ-7 → ΤΟΠ-0007)."""
    text = clean(raw).upper()
    m = _LOCAL.match(text)
    if not m or int(m.group(1)) == 0:
        raise InvalidCodeError(f"Μη έγκυρος τοπικός κωδικός: {raw!r}")
    return format_local_code(int(m.group(1)))


def format_local_code(number: int) -> str:
    """Αριθμός → `ΤΟΠ-nnnn` (1 … 9999)."""
    if not 1 <= number <= 10**LOCAL_DIGITS - 1:
        raise InvalidCodeError(f"Ο τοπικός κωδικός πρέπει να είναι 1…9999, όχι {number}")
    return f"{LOCAL_PREFIX}{number:0{LOCAL_DIGITS}d}"


def next_local_code(existing: list[str] | set[str]) -> str:
    """Επόμενος ελεύθερος τοπικός κωδικός (μέγιστος υπάρχων + 1)."""
    numbers = [int(c[len(LOCAL_PREFIX) :]) for c in existing if c.startswith(LOCAL_PREFIX)]
    return format_local_code(max(numbers, default=0) + 1)
