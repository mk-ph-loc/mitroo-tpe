"""Πρόγραμμα συντήρησης (M6-T03, FR-TEC-03): συχνότητες, επόμενη ημερομηνία, προθεσμίες.

Καθαρό domain — χωρίς DB. Η επόμενη εκτέλεση υπολογίζεται **από την ημερομηνία
ολοκλήρωσης** (όχι από την προηγούμενη προθεσμία): μια εργασία «κάθε 30 ημέρες» που έγινε
με καθυστέρηση ξαναζητείται 30 ημέρες μετά την πραγματική εκτέλεση.
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import StrEnum

MAX_EVERY_DAYS = 3650
DUE_SOON_DAYS = 7  # «Προσεχώς» = μέσα στις επόμενες 7 ημέρες

# Συνήθεις συχνότητες (ημέρες → ετικέτα) για τη φόρμα και την εμφάνιση.
INTERVALS: dict[int, str] = {
    7: "Εβδομαδιαία",
    14: "Κάθε 2 εβδομάδες",
    30: "Μηνιαία",
    90: "Ανά τρίμηνο",
    182: "Ανά εξάμηνο",
    365: "Ετήσια",
}


class DueState(StrEnum):
    OVERDUE = "overdue"
    TODAY = "today"
    SOON = "soon"
    SCHEDULED = "scheduled"
    INACTIVE = "inactive"

    @property
    def label(self) -> str:
        return _STATE_LABELS[self]


_STATE_LABELS = {
    DueState.OVERDUE: "Εκπρόθεσμη",
    DueState.TODAY: "Σήμερα",
    DueState.SOON: "Προσεχώς",
    DueState.SCHEDULED: "Προγραμματισμένη",
    DueState.INACTIVE: "Ανενεργή",
}
# Σειρά ομάδων στη λίστα.
STATE_ORDER = tuple(DueState)


def interval_label(every_days: int | None) -> str:
    if every_days is None:
        return "Μία φορά"
    if every_days in INTERVALS:
        return INTERVALS[every_days]
    return "Κάθε ημέρα" if every_days == 1 else f"Κάθε {every_days} ημέρες"


def parse_every_days(raw: str | None) -> int | None:
    """Συχνότητα σε ημέρες· κενό ή «0» = μία φορά. Σφάλμα → `ValueError` με ελληνικό μήνυμα."""
    value = (raw or "").strip()
    if not value or value == "0":
        return None
    if not value.isdigit():
        raise ValueError("Δώστε αριθμό ημερών (π.χ. 30).")
    days = int(value)
    if days > MAX_EVERY_DAYS:
        raise ValueError(f"Το πολύ {MAX_EVERY_DAYS} ημέρες.")
    return days


def next_due_after(done_on: date, every_days: int | None) -> date | None:
    """Επόμενη προθεσμία μετά από εκτέλεση· `None` για εργασία μίας φοράς."""
    return done_on + timedelta(days=every_days) if every_days else None


def due_state(
    next_due: date | None, active: bool, today: date, soon_days: int = DUE_SOON_DAYS
) -> DueState:
    if not active or next_due is None:
        return DueState.INACTIVE
    if next_due < today:
        return DueState.OVERDUE
    if next_due == today:
        return DueState.TODAY
    if next_due <= today + timedelta(days=soon_days):
        return DueState.SOON
    return DueState.SCHEDULED


def due_text(next_due: date | None, today: date) -> str:
    """«σε 3 ημέρες», «πριν από 5 ημέρες», «σήμερα», «αύριο»."""
    if next_due is None:
        return ""
    delta = (next_due - today).days
    if delta == 0:
        return "σήμερα"
    if delta == 1:
        return "αύριο"
    if delta == -1:
        return "χθες"
    if delta > 0:
        return f"σε {delta} ημέρες"
    return f"πριν από {-delta} ημέρες"


# Προτεινόμενες εργασίες (Π12 «Λίστα ελέγχου συντήρησης» και ετήσιο ημερολόγιο υπευθύνου):
# (τίτλος, συχνότητα σε ημέρες, περιγραφή/βήματα).
SUGGESTED: tuple[tuple[str, int, str], ...] = (
    (
        "Ενημερώσεις λειτουργικού και λογισμικού σταθμών",
        30,
        "Ενημερώσεις Windows/Ubuntu, προγραμμάτων περιήγησης και εκπαιδευτικού λογισμικού.",
    ),
    (
        "Έλεγχος antivirus και ενημερώσεων ασφαλείας",
        30,
        "Ορισμοί antivirus ενημερωμένοι, τελευταία σάρωση, ειδοποιήσεις ασφαλείας.",
    ),
    (
        "Αντίγραφα ασφαλείας (εικόνες ΛΣ, LTSP, αρχεία τμημάτων)",
        90,
        "Νέο αντίγραφο και δοκιμή επαναφοράς σε έναν σταθμό.",
    ),
    (
        "Έλεγχος δικτύου και UPS",
        182,
        "Συνδεσιμότητα σταθμών, switches, θύρες, μπαταρίες UPS.",
    ),
    (
        "Ηλεκτρολογική ασφάλεια χώρου",
        90,
        "Πολύπριζα, καλώδια, ελεύθερες διαδρομές και έξοδοι.",
    ),
    (
        "Καθαρισμός σκόνης και ανεμιστήρων",
        182,
        "Εσωτερικός καθαρισμός σταθμών, φίλτρα, πληκτρολόγια και ποντίκια.",
    ),
    (
        "Ενημέρωση εικόνων συστήματος (images)",
        182,
        "Νέα εικόνα μετά τις ενημερώσεις· καταγραφή έκδοσης.",
    ),
    (
        "Έλεγχος ρομποτικών/STEM κιτ",
        365,
        "Πληρότητα πακέτων, μπαταρίες, firmware.",
    ),
    (
        "Αρχειοθέτηση/διαγραφή αρχείων μαθητών",
        365,
        "Στο τέλος του σχολικού έτους (Ιούνιος) — GDPR.",
    ),
    (
        "Έλεγχος πυροσβεστήρα και κλιματισμού",
        365,
        "Ημερομηνία αναγόμωσης πυροσβεστήρα CO2, λειτουργία κλιματισμού/αερισμού.",
    ),
)
