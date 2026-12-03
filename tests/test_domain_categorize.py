"""Τεστ αυτόματης κατηγοριοποίησης (M1-T04 · FR-AST-12)."""

import json
from collections import Counter
from pathlib import Path

import pytest

from app.domain.categorize import (
    DEFAULT_CATEGORIES,
    DEFAULT_RULES,
    FALLBACK_CATEGORY,
    Categorizer,
    CategoryRule,
    categorize,
)

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample" / "seed_inventory_sample.json"

# Διορθώσεις σε σχέση με το πρωτότυπο tools/parse_inventory.py (λάθη του παλιού κανόνα).
FIXED = {
    "CYBER POWER VALUE 800ELCD": "UPS",
    "REEKIN 4-PORT USB HUB JAVELIN": "Αξεσουάρ / Αποθήκευση",
    "LG 32LG3000-2A 32'' LCD": "Τηλεόραση",
}


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("DELL VOSTRO 3681", "Σταθμός εργασίας"),
        ("DELL VOSTRO 15-3581 15.6''' NOTEBOOK", "Φορητός Η/Υ"),
        ("SAMSUNG GALAXY ΤΑΒ Α Τ510 2019", "Tablet"),
        ("HUSHIDA OPS mini pc", "Mini PC / OPS"),
        ("IBM System x3400", "Server"),
        ("EPSON EB-X6", "Βιντεοπροβολέας"),
        ("LEXMARK MS312DN LASER", "Εκτυπωτής / Πολυμηχάνημα"),
        ("DELL MS116t1 USB", "Ποντίκι"),
        ("TL-SG1005D 5port GIGABIT DESKTOP", "Δικτυακός εξοπλισμός"),
        ("GEMBIRD EG-UPS-B850 BASIC 850", "UPS"),
        ("CYBER POWER VALUE 800ELCD", "UPS"),
        ("Nezha Inventor's kit for micro:bit", "Ρομποτική / STEM"),
        ("TP-LINK TG-3269", "Εξάρτημα Η/Υ"),
        ('GENERIC 2.5" SATA 120GB', "Εξάρτημα Η/Υ"),
        ("TP-LINK UE200 USB2.0 TO 100MBPS ETHERNET NETWORK ADAPTER", "Εξάρτημα Η/Υ"),
        ("CISCO SG110 24PORT GIGABIT ETHERNET SWITCH", "Δικτυακός εξοπλισμός"),
        ("ΑΓΝΩΣΤΟ ΑΝΤΙΚΕΙΜΕΝΟ", FALLBACK_CATEGORY),
    ],
)
def test_categorize_examples(description: str, expected: str) -> None:
    """FR-AST-12: κατηγορία από την περιγραφή."""
    assert categorize(description) == expected


def test_categorize_uses_continuation_lines() -> None:
    assert categorize("HP PHOTOSMART C6380", "MULTIFUNCTION") == "Εκτυπωτής / Πολυμηχάνημα"


def test_sample_inventory_categories() -> None:
    """FR-AST-12: όλα τα 233 είδη του δείγματος κατηγοριοποιούνται· καμία «Λοιπό»· ίδιο
    αποτέλεσμα με το πρωτότυπο εκτός από τις τεκμηριωμένες διορθώσεις."""
    items = json.loads(SAMPLE.read_text(encoding="utf-8"))["items"]
    assert len(items) == 233
    got = {i["code"]: categorize(i["description"], " ".join(i["extra"])) for i in items}
    assert FALLBACK_CATEGORY not in got.values()
    for item in items:
        expected = FIXED.get(item["description_full"], item["category"])
        assert got[item["code"]] == expected, item["description_full"]
    counts = Counter(got.values())
    assert counts["Σταθμός εργασίας"] == 31
    assert counts["Tablet"] == 30


def test_rules_priority_order_and_custom_rules() -> None:
    """Επεξεργάσιμοι κανόνες: μικρότερο priority κερδίζει."""
    rules = [
        CategoryRule("Β", r"DELL", priority=20),
        CategoryRule("Α", r"VOSTRO", priority=10),
    ]
    assert Categorizer(tuple(rules)).categorize("DELL VOSTRO 3681") == "Α"
    assert categorize("DELL OPTIPLEX", rules=[]) == FALLBACK_CATEGORY


def test_default_rules_are_valid() -> None:
    priorities = [r.priority for r in DEFAULT_RULES]
    assert priorities == sorted(set(priorities))
    assert set(DEFAULT_CATEGORIES) == {r.category for r in DEFAULT_RULES} | {FALLBACK_CATEGORY}
