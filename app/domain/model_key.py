"""`model_key`: κανονικοποιημένη περιγραφή χωρίς σειριακούς, για ομαδοποίηση «5× …» (docs/03)."""

from __future__ import annotations

import re

from app.domain.text import fold_homoglyphs, normalize_text

# Σειριακοί που εμφανίζονται μέσα στην περιγραφή: «SN00000007», «S/N: ABC123», «SN: 12345».
_SERIAL_TOKEN = re.compile(r"\bS/?N\s*[:#]?\s*[A-Z0-9-]*\d[A-Z0-9-]*\b")
_WS = re.compile(r"\s+")


def model_key(description: str | None, serial: str | None = None) -> str:
    """Κλειδί μοντέλου: κεφαλαία, ενιαία εισαγωγικά, λατινικά homoglyphs, χωρίς σειριακούς.

    Αν δοθεί `serial` (π.χ. το `serial_candidate` της απογραφής), αφαιρείται κι αυτό.
    """
    text = fold_homoglyphs(normalize_text(description))
    if serial:
        text = re.sub(rf"\b{re.escape(normalize_text(serial))}\b", " ", text)
    text = _SERIAL_TOKEN.sub(" ", text)
    return _WS.sub(" ", text).strip(" -,;")
