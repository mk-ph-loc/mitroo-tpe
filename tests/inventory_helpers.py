"""Βοηθητικά για τεστ απογραφών: ParsedInventory από το δείγμα, με αλλαγές."""

from __future__ import annotations

import copy
import json
from collections import Counter
from datetime import date
from typing import Any

from app.importers.pdf_ktimatologio import ParsedInventory, ParsedItem, ParsedSubitem, Quality
from tests.web_helpers import SAMPLE


def sample_items() -> list[dict[str, Any]]:
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return copy.deepcopy(data["items"])


def parsed_from(
    items: list[dict[str, Any]], no: str = "1000", when: date = date(2025, 12, 1)
) -> ParsedInventory:
    parsed_items = [
        ParsedItem(
            code=i["code"],
            description=i["description"],
            quantity=int(i.get("quantity") or 1),
            location=i.get("location"),
            status_text=i.get("status_text") or "",
            components=list(i.get("components") or []),
            subitems=[ParsedSubitem(s["code"], s["description"]) for s in i.get("subitems") or []],
            extra=list(i.get("extra") or []),
        )
        for i in items
    ]
    quality = Quality(
        codes_in_text=len(parsed_items),
        codes_parsed=len(parsed_items),
        unparsed_lines=[],
        per_location=Counter(i.location or "" for i in parsed_items),
        without_location=0,
    )
    return ParsedInventory(no, when, "ΣΧΟΛΕΙΟ ΔΟΚΙΜΩΝ", parsed_items, quality)


def changed_sample() -> tuple[ParsedInventory, dict[str, str]]:
    """Το δείγμα με: 1 νέο, 1 αφαιρεμένο, 1 μετακίνηση, 1 αλλαγή περιγραφής, 1 ποσότητα."""
    items = sample_items()
    plain = [i for i in items if not i.get("subitems")]
    removed = plain[0]
    moved, described, qty = plain[1], plain[2], plain[3]
    items.remove(removed)
    moved["location"] = "ΓΡΑΦΕΙΟ ΔΟΚΙΜΗΣ"
    described["description"] = described["description"] + " REV2"
    qty["quantity"] = int(qty.get("quantity") or 1) + 2
    items.append(
        {
            "code": "ΚΤ-999901",
            "description": "DELL OPTIPLEX 7090",
            "quantity": 1,
            "location": moved["location"],
            "components": ["WINDOWS 11 PRO"],
            "subitems": [],
        }
    )
    codes = {
        "removed": removed["code"],
        "moved": moved["code"],
        "described": described["code"],
        "quantity": qty["code"],
        "added": "ΚΤ-999901",
    }
    return parsed_from(items), codes
