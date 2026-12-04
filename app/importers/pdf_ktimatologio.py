"""Εκτύπωση απογραφής του Κτηματολογίου ΤΠΕ (PDF) → γραμμές απογραφής (FR-INV-02, M4-T02).

Ροή: PDF → `pdftotext -layout` (poppler-utils) → `parse_layout(text)` → `ParsedInventory`
με **αναφορά ποιότητας** (κωδικοί ΚΤ στο κείμενο έναντι αναγνωρισμένων, γραμμές που δεν
αναγνωρίστηκαν, πλήθος ανά χώρο). Μεταφορά του πρωτότυπου `tools/parse_inventory.py`, που
δοκιμάστηκε στην απογραφή 847 (237 = 237), με ανοχή σε στήλη κατάστασης/σχολίων.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

PDFTOTEXT_TIMEOUT = 60

_HEAD = re.compile(r"Απογραφή:\s*(\d+)\s+(\d{2}/\d{2}/\d{4})")
_LOC = re.compile(r"^\s*(.+?) στις (\d{2}/\d{2}/\d{4})\s*$")
# κωδικός · περιγραφή · ποσότητα · [κατάσταση/σχόλια σε στήλες]
_ITEM = re.compile(r"^\s*(ΚΤ-\d{6})\s+(.*?)\s{2,}(\d+)(?:\s{2,}(.*?))?\s*$")
_COMP = re.compile(r"^\s+-\s+(.*)$")
_SUB = re.compile(r"^#(ΚΤ-\d{6}),\s*(.*)$")
_ANY_CODE = re.compile(r"ΚΤ-\d{6}")
_SKIP = re.compile(
    r"^(Ψηφιακά|υπογεγραμμένο|από |Ημερομηνία|\d{4}\.\d{2}\.\d{2}|\d{1,2}:\d{2}|"
    r"Κτηματολόγιο υποδομών|στις$|Απογραφή$|::$|Κωδ\.|Κτημ\.|Εκτυπώθηκε|Σελίδα|"
    r"Περιγραφή|Ποσ\.|Κατάσταση|Έλεγχος|σχολείων|Επικοινωνίας|[A-ZΑ-Ω]+$)"
)
_SIGNATURE = re.compile(r"^[A-ZΑ-Ω]+$")
_NO_ITEMS = "Δεν υπάρχει απογεγραμμένος"
_SERIAL = re.compile(r"[0-9A-Z]{8,}")


class ParseError(ValueError):
    """Το αρχείο δεν είναι εκτύπωση απογραφής του Κτηματολογίου."""


@dataclass
class ParsedSubitem:
    code: str
    description: str


@dataclass
class ParsedItem:
    code: str
    description: str
    quantity: int
    location: str | None
    status_text: str = ""
    comment_text: str = ""
    components: list[str] = field(default_factory=list)
    subitems: list[ParsedSubitem] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # συνέχειες γραμμής περιγραφής

    @property
    def serial_candidate(self) -> str:
        return next((e for e in self.extra if _SERIAL.fullmatch(e) and re.search(r"\d", e)), "")

    @property
    def description_full(self) -> str:
        serial = self.serial_candidate
        return " ".join([self.description, *(e for e in self.extra if e != serial)])


@dataclass
class Quality:
    codes_in_text: int
    codes_parsed: int
    unparsed_lines: list[str]
    per_location: Counter[str]
    without_location: int

    @property
    def complete(self) -> bool:
        return self.codes_in_text == self.codes_parsed and self.without_location == 0

    def lines(self) -> list[str]:
        out = [
            f"Κωδικοί ΚΤ στο κείμενο: {self.codes_in_text} · αναγνωρίστηκαν: {self.codes_parsed}"
            + (" ✔" if self.codes_in_text == self.codes_parsed else " ✖"),
        ]
        if self.without_location:
            out.append(f"Είδη χωρίς χώρο: {self.without_location}")
        if self.unparsed_lines:
            out.append(f"Γραμμές που δεν αναγνωρίστηκαν: {len(self.unparsed_lines)}")
        return out


@dataclass
class ParsedInventory:
    inventory_no: str
    inventory_date: date
    school: str
    items: list[ParsedItem]
    quality: Quality

    @property
    def row_count(self) -> int:
        return len(self.items) + sum(len(i.subitems) for i in self.items)

    def to_seed(self) -> dict[str, Any]:
        """Ίδια δομή με το JSON του seed (`data/sample/…`, `private/seed/…`)."""
        return {
            "meta": {
                "inventory_no": self.inventory_no,
                "inventory_date": self.inventory_date.strftime("%d/%m/%Y"),
                "school": self.school,
            },
            "items": [
                {
                    "code": i.code,
                    "description": i.description,
                    "quantity": i.quantity,
                    "location": i.location,
                    "components": i.components,
                    "subitems": [
                        {"code": s.code, "description": s.description} for s in i.subitems
                    ],
                    "extra": i.extra,
                    "serial_candidate": i.serial_candidate,
                    "description_full": i.description_full,
                    "status_text": i.status_text,
                    "comment_text": i.comment_text,
                }
                for i in self.items
            ],
        }


def _date(text: str) -> date:
    d, m, y = (int(x) for x in text.split("/"))
    return date(y, m, d)


def parse_layout(text: str) -> ParsedInventory:
    """Ανάλυση της εξόδου `pdftotext -layout`."""
    number = school = ""
    inv_date: date | None = None
    items: list[ParsedItem] = []
    location: str | None = None
    last: ParsedItem | None = None
    last_kind = ""
    unparsed: list[str] = []

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if m := _HEAD.search(stripped):
            number, inv_date = m.group(1), _date(m.group(2))
            continue
        if _NO_ITEMS in stripped:
            continue
        if m := _ITEM.match(line):
            status_parts = re.split(r"\s{2,}", m.group(4).strip()) if m.group(4) else []
            last = ParsedItem(
                code=m.group(1),
                description=m.group(2).strip(),
                quantity=int(m.group(3)),
                location=location,
                status_text=status_parts[0] if status_parts else "",
                comment_text=" ".join(status_parts[1:]),
            )
            items.append(last)
            last_kind = "item"
            continue
        if (m := _COMP.match(line)) and last is not None:
            content = m.group(1).strip()
            if sm := _SUB.match(content):
                last.subitems.append(ParsedSubitem(sm.group(1), sm.group(2).strip()))
                last_kind = "sub"
            else:
                last.components.append(content)
                last_kind = "comp"
            continue
        if m := _LOC.match(line):
            name = m.group(1).strip()
            if not school and not items and location is None:
                school = name  # η πρώτη γραμμή «… στις ημ/νία» είναι η σχολική μονάδα
            else:
                location, last = name, None
            continue
        signature_line = _SIGNATURE.match(stripped) and line.startswith(" ")
        if _SKIP.match(stripped) and not signature_line:
            continue
        if last is None:
            unparsed.append(stripped)
            continue
        if last_kind == "comp":
            last.components[-1] += " " + stripped
        elif last_kind == "sub":
            last.subitems[-1].description += " " + stripped
        else:
            last.extra.append(stripped)

    if not number or inv_date is None:
        raise ParseError(
            "Δεν βρέθηκε «Απογραφή: <αριθμός> <ημερομηνία>» — είναι εκτύπωση του Κτηματολογίου;"
        )
    if not items:
        raise ParseError("Δεν βρέθηκε κανένα είδος με κωδικό ΚΤ.")
    parsed_codes = len(items) + sum(len(i.subitems) for i in items)
    quality = Quality(
        codes_in_text=len(set(_ANY_CODE.findall(text))),
        codes_parsed=parsed_codes,
        unparsed_lines=unparsed,
        per_location=Counter(i.location or "" for i in items),
        without_location=sum(1 for i in items if not i.location),
    )
    return ParsedInventory(number, inv_date, school, items, quality)


def pdf_to_layout(data: bytes) -> str:
    """PDF → κείμενο με διάταξη (`pdftotext -layout -enc UTF-8`)."""
    exe = shutil.which("pdftotext")
    if exe is None:
        raise ParseError("Λείπει το pdftotext (πακέτο poppler-utils).")
    if not data.startswith(b"%PDF"):
        raise ParseError("Το αρχείο δεν είναι PDF.")
    with tempfile.TemporaryDirectory(prefix="mitroo-pdf-") as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(data)
        try:
            done = subprocess.run(
                [exe, "-layout", "-enc", "UTF-8", str(src), "-"],
                capture_output=True,
                timeout=PDFTOTEXT_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ParseError("Το pdftotext άργησε υπερβολικά (κατεστραμμένο PDF;).") from exc
    if done.returncode != 0:
        raise ParseError("Το PDF δεν διαβάστηκε: " + done.stderr.decode("utf-8", "replace")[:200])
    return done.stdout.decode("utf-8", "replace")


def parse_pdf(data: bytes) -> ParsedInventory:
    return parse_layout(pdf_to_layout(data))
