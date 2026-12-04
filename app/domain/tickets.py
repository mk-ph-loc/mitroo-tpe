"""Βλάβες/αιτήματα (M6-T01, FR-TEC-01): μεταβάσεις κατάστασης και κόστος — χωρίς DB.

Ροή: Ανοιχτή → Σε εξέλιξη → Επιλύθηκε· «Ακυρώθηκε» από οποιαδήποτε ενεργή κατάσταση·
επανάνοιγμα από Επιλύθηκε/Ακυρώθηκε → Ανοιχτή. Επίλυση και απευθείας από «Ανοιχτή»
(π.χ. μικρή βλάβη που διορθώθηκε επιτόπου).
Το κόστος αποθηκεύεται σε **λεπτά του ευρώ** (ακέραιος) — όχι float.
"""

from __future__ import annotations

import re

from app.domain.enums import TicketStatus

ACTIVE = frozenset({TicketStatus.OPEN.value, TicketStatus.IN_PROGRESS.value})
CLOSED = frozenset({TicketStatus.RESOLVED.value, TicketStatus.CANCELLED.value})

TRANSITIONS: dict[str, tuple[str, ...]] = {
    TicketStatus.OPEN.value: (
        TicketStatus.IN_PROGRESS.value,
        TicketStatus.RESOLVED.value,
        TicketStatus.CANCELLED.value,
    ),
    TicketStatus.IN_PROGRESS.value: (
        TicketStatus.OPEN.value,
        TicketStatus.RESOLVED.value,
        TicketStatus.CANCELLED.value,
    ),
    TicketStatus.RESOLVED.value: (TicketStatus.OPEN.value,),
    TicketStatus.CANCELLED.value: (TicketStatus.OPEN.value,),
}

# Ετικέτα κουμπιού για κάθε μετάβαση (από → σε).
ACTION_LABELS: dict[tuple[str, str], str] = {
    (TicketStatus.OPEN.value, TicketStatus.IN_PROGRESS.value): "Σε εξέλιξη",
    (TicketStatus.IN_PROGRESS.value, TicketStatus.OPEN.value): "Πίσω σε ανοιχτή",
    (TicketStatus.RESOLVED.value, TicketStatus.OPEN.value): "Επανάνοιγμα",
    (TicketStatus.CANCELLED.value, TicketStatus.OPEN.value): "Επανάνοιγμα",
}

MAX_COST_CENTS = 100_000_000  # 1.000.000,00 €
_COST = re.compile(r"^(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?$|^(\d+)(?:\.(\d{1,2}))?$")


def can_transition(current: str, new: str) -> bool:
    return new in TRANSITIONS.get(current, ())


def action_label(current: str, new: str) -> str:
    if (current, new) in ACTION_LABELS:
        return ACTION_LABELS[(current, new)]
    return {
        TicketStatus.RESOLVED.value: "Επίλυση",
        TicketStatus.CANCELLED.value: "Ακύρωση",
    }.get(new, TicketStatus(new).label)


def parse_cost(text: str | None) -> int | None:
    """Ποσό σε ευρώ → λεπτά. Δέχεται «12,50», «1.234,5», «12.50», «€ 30»· κενό → None."""
    value = (text or "").replace("€", "").replace(" ", "").replace(" ", "").strip()
    if not value:
        return None
    m = _COST.match(value)
    if not m:
        raise ValueError("Μη έγκυρο ποσό (π.χ. 45,50).")
    if m.group(1) is not None:
        euros, cents = m.group(1).replace(".", ""), m.group(2) or ""
    else:
        euros, cents = m.group(3), m.group(4) or ""
    total = int(euros) * 100 + int((cents + "00")[:2])
    if total > MAX_COST_CENTS:
        raise ValueError("Το ποσό είναι υπερβολικά μεγάλο.")
    return total


def format_cost(cents: int | None) -> str:
    """Λεπτά → «1.234,50 €» (κενό για None)."""
    if cents is None:
        return ""
    euros, rest = divmod(cents, 100)
    return f"{euros:,}".replace(",", ".") + f",{rest:02d} €"


def cost_input(cents: int | None) -> str:
    """Λεπτά → τιμή πεδίου φόρμας («45,50»)."""
    if cents is None:
        return ""
    euros, rest = divmod(cents, 100)
    return f"{euros},{rest:02d}"
