"""Αυτόματη κατηγοριοποίηση από την περιγραφή (FR-AST-12).

Οι κανόνες εδώ είναι οι **προεπιλεγμένοι**: γράφονται στον πίνακα `category_rule` στην
αρχικοποίηση (M1-T05) και από εκεί είναι επεξεργάσιμοι. Μικρότερο `priority` = ελέγχεται πρώτο.
Βελτίωση σε σχέση με το `tools/parse_inventory.py`: πιο ειδικοί κανόνες πρώτα (π.χ. το UPS
«…800ELCD» δεν είναι οθόνη, το «USB HUB» δεν είναι δικτυακός εξοπλισμός).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

from app.domain.text import fold_homoglyphs, normalize_text

FALLBACK_CATEGORY = "Λοιπό"


@dataclass(frozen=True)
class CategoryRule:
    category: str
    pattern: str
    priority: int = 100
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_compiled", re.compile(self.pattern, re.IGNORECASE))

    def matches(self, text: str) -> bool:
        return self._compiled.search(text) is not None


# (κατηγορία, regex) — η σειρά ορίζει την προτεραιότητα (10, 20, 30, …).
_DEFAULTS: list[tuple[str, str]] = [
    ("UPS", r"\bUPS\b|-UPS-|CYBER ?POWER|\bAPC\b"),
    ("Τηλεόραση", r"32LG3000|\bTV\b|ΤΗΛΕΟΡΑΣ"),
    ("Διαδραστικό σύστημα", r"WM75B|INTERACTIVE|ΔΙΑΔΡΑΣΤΙΚ"),
    ("Mini PC / OPS", r"\bOPS\b|MINI ?PC"),
    ("Server", r"SYSTEM X|SERVER|POWEREDGE|PROLIANT"),
    ("Tablet", r"ANDROID|GALAXY TAB|\bTABLET\b|\bIPAD\b"),
    ("Φορητός Η/Υ", r"NOTEBOOK|NETBOOK|PROBOOK|THINKPAD|ELITEBOOK|LAPTOP|IDEAPAD"),
    ("Αξεσουάρ / Αποθήκευση", r"FLASH|USB HUB|HDMI|EXTERNAL HDD|CARD READER"),
    ("Βιντεοπροβολέας", r"EPSON EB|HITACHI CP|VIEWSONIC PA|EB-X\d|PROJECTOR|ΠΡΟΒΟΛΕ"),
    ("Εκτυπωτής / Πολυμηχάνημα", r"LASER|INKJET|PHOTOSMART|BIZHUB|WORKFORCE|PRINTER|MULTIFUNCTION"),
    ("Σαρωτής", r"SCANJET|SCANNER|ΣΑΡΩΤ"),
    (
        "Δικτυακός εξοπλισμός",
        r"SWITCH|TL-S[FG]|\d+ ?-?PORT|\bHUB\b|\bWAP\b|ADSL|SPEEDPORT|SRW\d|EZXS|"
        r"ROUTER|ACCESS POINT",
    ),
    ("Ρομποτική / STEM", r"LEGO|MICRO:BIT|POLYTECH|RASPBERRY|ARDUINO"),
    ("Πληκτρολόγιο", r"\bKBD|KB\d{3}|ΠΛΗΚΤΡΟΛΟΓΙΟ|KEYBOARD"),
    ("Ποντίκι", r"MS\d{3}|OPTICAL USB|\bMOUSE\b|ΠΟΝΤΙΚΙ"),
    (
        "Ηχεία / Ήχος",
        r"LOGITECH S120|LOGITECH Z|EDIFIER|ESPERANZA|SKYTEC|AKAI|CONCEPTUM|SPEAKER|ΗΧΕΙ",
    ),
    (
        "Οθόνη",
        r"\bLCD\b|\bLED\b|\bCRT\b|\bTFT\b|E2421HN|FHD 24|SYNCMASTER|BENQ E700|ULTRASHARP|"
        r"MONITOR|ΟΘΟΝΗ",
    ),
    (
        "Σταθμός εργασίας",
        r"VOSTRO \d{4}\b|DC7900|THINKCENTRE|ALTEC|PLATO|QUEST|OPTIPLEX|WORKSTATION|DESKTOP PC",
    ),
    # Τελευταίο: εξαρτήματα με δικό τους ΚΤ (υποστοιχεία, ADR-0004) — κάρτες, δίσκοι, μνήμες.
    (
        "Εξάρτημα Η/Υ",
        r"NETWORK ADAPTER|ETHERNET|\bNIC\b|TG-\d|\bSATA\b|\bSSD\b|\bHDD\b|\bIDE\b|M\.2|"
        r"\bDDR\d|SDRAM|DIMM|GEFORCE|RADEON",
    ),
]

DEFAULT_RULES: tuple[CategoryRule, ...] = tuple(
    CategoryRule(category, pattern, priority=(i + 1) * 10)
    for i, (category, pattern) in enumerate(_DEFAULTS)
)

DEFAULT_CATEGORIES: tuple[str, ...] = tuple(
    dict.fromkeys([c for c, _ in _DEFAULTS] + [FALLBACK_CATEGORY])
)


@dataclass(frozen=True)
class Categorizer:
    """Κατηγοριοποιεί περιγραφές με λίστα κανόνων (ταξινομημένων κατά priority)."""

    rules: tuple[CategoryRule, ...] = DEFAULT_RULES
    fallback: str = FALLBACK_CATEGORY

    @cached_property
    def _ordered(self) -> tuple[CategoryRule, ...]:
        return tuple(sorted(self.rules, key=lambda r: r.priority))

    def categorize(self, *texts: str | None) -> str:
        """Κατηγορία για το κείμενο (περιγραφή + τυχόν συνέχειες γραμμής)."""
        text = normalize_text(" ".join(t for t in texts if t))
        folded = fold_homoglyphs(text)
        for rule in self._ordered:
            if rule.matches(text) or rule.matches(folded):
                return rule.category
        return self.fallback


def categorize(*texts: str | None, rules: Iterable[CategoryRule] | None = None) -> str:
    """Συντόμευση: κατηγοριοποίηση με τους προεπιλεγμένους (ή τους δοσμένους) κανόνες."""
    return Categorizer(tuple(rules) if rules is not None else DEFAULT_RULES).categorize(*texts)
