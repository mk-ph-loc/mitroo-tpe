"""Έλεγχος και κανονικοποίηση τοπικών πεδίων είδους (FR-AST-05).

Καθαρές συναρτήσεις: δέχονται κείμενο φόρμας, επιστρέφουν κανονική τιμή ή σηκώνουν
`FieldError` με ελληνικό μήνυμα. Κενό κείμενο → `None` (το πεδίο αδειάζει).
"""

from __future__ import annotations

import ipaddress
import re
from datetime import date

from app.domain.text import clean, search_key


class FieldError(ValueError):
    """Μη έγκυρη τιμή πεδίου (το μήνυμα εμφανίζεται στον χρήστη)."""


_MAC_HEX = re.compile(r"[0-9A-Fa-f]")
_HOST_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
_DATE_DMY = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
_DATE_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TAG_SPLIT = re.compile(r"[,;]")
MIN_YEAR = 1980


def optional_text(raw: str | None, max_len: int) -> str | None:
    """Ελεύθερο κείμενο μίας γραμμής: clean, όριο μήκους."""
    value = clean(raw)
    if not value:
        return None
    if len(value) > max_len:
        raise FieldError(f"Έως {max_len} χαρακτήρες (δόθηκαν {len(value)}).")
    return value


def multiline_text(raw: str | None, max_len: int) -> str | None:
    """Κείμενο πολλών γραμμών (σημειώσεις): κρατά τις αλλαγές γραμμής, κόβει κενά στα άκρα."""
    if raw is None:
        return None
    lines = [clean(line) for line in raw.replace("\r\n", "\n").split("\n")]
    value = "\n".join(lines).strip()
    if not value:
        return None
    if len(value) > max_len:
        raise FieldError(f"Έως {max_len} χαρακτήρες (δόθηκαν {len(value)}).")
    return value


def normalize_serial(raw: str | None) -> str | None:
    """Σειριακός: χωρίς κενά στα άκρα, κεφαλαία λατινικά (οι σειριακοί δεν έχουν πεζά/ελληνικά)."""
    value = optional_text(raw, 100)
    return value.upper() if value else None


def normalize_mac(raw: str | None) -> str | None:
    """MAC σε μορφή `AA:BB:CC:DD:EE:FF` από `aa-bb-…`, `aabb.ccdd.eeff`, `AABBCCDDEEFF`."""
    value = clean(raw)
    if not value:
        return None
    hexdigits = "".join(_MAC_HEX.findall(value))
    leftovers = re.sub(r"[0-9A-Fa-f:\-. ]", "", value)
    if len(hexdigits) != 12 or leftovers:
        raise FieldError("Μη έγκυρη διεύθυνση MAC (π.χ. AA:BB:CC:DD:EE:FF).")
    hexdigits = hexdigits.upper()
    return ":".join(hexdigits[i : i + 2] for i in range(0, 12, 2))


def normalize_ip(raw: str | None) -> str | None:
    """IPv4 ή IPv6 (κανονική μορφή)."""
    value = clean(raw)
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError as exc:
        raise FieldError("Μη έγκυρη διεύθυνση IP (IPv4 ή IPv6).") from exc


def normalize_hostname(raw: str | None) -> str | None:
    """Hostname κατά RFC 1123 (λατινικά, ψηφία, παύλα· τμήματα με τελεία), πεζά."""
    value = clean(raw)
    if not value:
        return None
    value = value.rstrip(".").lower()
    if len(value) > 100 or not all(_HOST_LABEL.match(part) for part in value.split(".")):
        raise FieldError("Μη έγκυρο hostname: μόνο λατινικά, ψηφία και παύλα (π.χ. lab-pc-05).")
    return value


def parse_year(raw: str | None, today: date | None = None) -> int | None:
    value = clean(raw)
    if not value:
        return None
    current = (today or date.today()).year
    if not value.isdigit() or not MIN_YEAR <= int(value) <= current + 1:
        raise FieldError(f"Έτος από {MIN_YEAR} έως {current + 1}.")
    return int(value)


def parse_date(raw: str | None) -> date | None:
    """Ημερομηνία `dd/mm/yyyy` (και `dd.mm.yyyy`, `dd-mm-yyyy`) ή ISO `yyyy-mm-dd` (input date)."""
    value = clean(raw)
    if not value:
        return None
    try:
        if m := _DATE_DMY.match(value):
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if m := _DATE_ISO.match(value):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as exc:
        raise FieldError("Μη υπαρκτή ημερομηνία.") from exc
    raise FieldError("Ημερομηνία σε μορφή ηη/μμ/εεεε.")


def normalize_tags(raw: str | None, max_len: int = 500) -> str | None:
    """Ετικέτες χωρισμένες με κόμμα: χωρίς κενά/διπλές (ανεξάρτητα από πεζά-κεφαλαία και τόνους)."""
    if not raw:
        return None
    seen: set[str] = set()
    tags: list[str] = []
    for part in _TAG_SPLIT.split(raw):
        tag = clean(part)
        if tag and search_key(tag) not in seen:
            seen.add(search_key(tag))
            tags.append(tag)
    if not tags:
        return None
    value = ", ".join(tags)
    if len(value) > max_len:
        raise FieldError(f"Έως {max_len} χαρακτήρες συνολικά.")
    return value


def split_tags(value: str | None) -> list[str]:
    return [t.strip() for t in value.split(",") if t.strip()] if value else []
