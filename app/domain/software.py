"""Λογισμικό & εικόνες ΛΣ (M6-T04, FR-TEC-04): καθαρές βοηθητικές συναρτήσεις."""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.domain.enums import Platform

URL_MAX = 500
_URL = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.IGNORECASE)
_CODE_SPLIT = re.compile(r"[\s,;]+")


def join_platforms(values: Iterable[str]) -> str | None:
    """Επιλεγμένες πλατφόρμες → «windows,linux» με τη σειρά του enum (άγνωστες αγνοούνται)."""
    chosen = set(values)
    joined = ",".join(p for p in Platform.values() if p in chosen)
    return joined or None


def split_platforms(value: str | None) -> list[str]:
    if not value:
        return []
    return [p for p in value.split(",") if p in Platform.values()]


def platform_labels(value: str | None) -> str:
    return ", ".join(Platform(p).label for p in split_platforms(value))


def normalize_url(raw: str | None) -> str | None:
    """Σύνδεσμος http(s) ή κενό· άλλο σχήμα (javascript:, file:) → `ValueError`."""
    value = (raw or "").strip()
    if not value:
        return None
    if len(value) > URL_MAX:
        raise ValueError(f"Το πολύ {URL_MAX} χαρακτήρες.")
    if not _URL.match(value):
        raise ValueError("Σύνδεσμος που αρχίζει με http:// ή https://.")
    return value


def split_codes(raw: str | None) -> list[str]:
    """Κωδικοί ειδών από ελεύθερο κείμενο (κενά, κόμματα, νέες γραμμές), χωρίς διπλούς."""
    seen: list[str] = []
    for part in _CODE_SPLIT.split(raw or ""):
        if part and part not in seen:
            seen.append(part)
    return seen
