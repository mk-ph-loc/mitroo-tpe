"""Σύγκριση απογραφών (docs/03 §4, FR-INV-03/05/06, ADR-0003).

Είσοδος: δύο σύνολα γραμμών με κωδικό ΚΤ — απογραφή ↔ απογραφή ή απογραφή ↔ τρέχον μητρώο.
Έξοδος: μία `Change` ανά κωδικό που διαφέρει, με ένα ή περισσότερα `ChangeKind`.
Καθαρή λογική, χωρίς βάση: οι εκκρεμότητες Κτηματολογίου **υπολογίζονται** από εδώ.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.enums import AssetStatus
from app.domain.text import normalize_text, search_key


class ChangeKind(StrEnum):
    ADDED = "added"
    REMOVED = "removed"
    MOVED = "moved"
    STATUS = "status"
    DESCRIBED = "described"
    QUANTITY = "quantity"
    REPARENTED = "reparented"

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    ChangeKind.ADDED: "Νέα",
    ChangeKind.REMOVED: "Αφαιρέθηκαν",
    ChangeKind.MOVED: "Μετακινήσεις",
    ChangeKind.STATUS: "Αλλαγές κατάστασης",
    ChangeKind.DESCRIBED: "Αλλαγές περιγραφής/συστατικών",
    ChangeKind.QUANTITY: "Αλλαγές ποσότητας",
    ChangeKind.REPARENTED: "Υποστοιχεία σε άλλο μηχάνημα",
}
KIND_ORDER = tuple(ChangeKind)

# Καταστάσεις όπως γράφονται στο Κτηματολόγιο → τιμές του μητρώου (χωρίς τόνους/πεζά).
_KT_STATUS = {
    "λειτουργικο": AssetStatus.OPERATIONAL,
    "λειτουργει": AssetStatus.OPERATIONAL,
    "σε λειτουργια": AssetStatus.OPERATIONAL,
    "με βλαβη": AssetStatus.FAULTY,
    "βλαβη": AssetStatus.FAULTY,
    "χαλασμενο": AssetStatus.FAULTY,
    "σε επισκευη": AssetStatus.REPAIR,
    "εκτος λειτουργιας": AssetStatus.OUT_OF_SERVICE,
    "μη λειτουργικο": AssetStatus.OUT_OF_SERVICE,
    "προς αποσυρση": AssetStatus.TO_DISPOSE,
    "προς διαγραφη": AssetStatus.TO_DISPOSE,
    "αποσυρθηκε": AssetStatus.DISPOSED,
    "διαγραφηκε": AssetStatus.DISPOSED,
    "δεν βρεθηκε": AssetStatus.MISSING,
    "αγνωστη": AssetStatus.UNKNOWN,
}


def normalize_status(value: str | None) -> str:
    """Κατάσταση για σύγκριση: τιμή του μητρώου (π.χ. `faulty`) ή το κείμενο κανονικοποιημένο.

    Κενό ≡ «unknown» (οι παλιές απογραφές συχνά δεν έχουν στήλη κατάστασης).
    """
    if not value or not value.strip():
        return AssetStatus.UNKNOWN.value
    if value in AssetStatus.values():
        return value
    key = search_key(value)
    mapped = _KT_STATUS.get(key)
    return mapped.value if mapped else key  # άγνωστο κείμενο: χωρίς τόνους/πεζά-κεφαλαία


@dataclass(frozen=True)
class Row:
    """Γραμμή προς σύγκριση (κωδικός ΚΤ και επίσημα στοιχεία)."""

    code: str
    description: str
    location: str
    quantity: int = 1
    status: str = ""
    components: tuple[str, ...] = ()
    parent: str | None = None

    def normalized(self) -> Row:
        return Row(
            code=self.code,
            description=normalize_text(self.description),
            location=normalize_text(self.location),
            quantity=self.quantity,
            status=normalize_status(self.status),
            components=tuple(sorted(normalize_text(c) for c in self.components if c and c.strip())),
            parent=self.parent or None,
        )


@dataclass(frozen=True)
class Change:
    code: str
    kinds: frozenset[ChangeKind]
    before: Row | None  # A (κανονικοποιημένη)
    after: Row | None  # B (κανονικοποιημένη)

    @property
    def location(self) -> str:
        """Χώρος για ομαδοποίηση: ο νέος (B), αλλιώς ο παλιός (για τα αφαιρεμένα)."""
        row = self.after or self.before
        return row.location if row else ""

    @property
    def description(self) -> str:
        row = self.after or self.before
        return row.description if row else ""

    def components_added(self) -> tuple[str, ...]:
        if not (self.before and self.after):
            return ()
        return tuple(c for c in self.after.components if c not in self.before.components)

    def components_removed(self) -> tuple[str, ...]:
        if not (self.before and self.after):
            return ()
        return tuple(c for c in self.before.components if c not in self.after.components)


@dataclass
class DiffResult:
    changes: list[Change] = field(default_factory=list)
    unchanged: int = 0
    total_a: int = 0
    total_b: int = 0

    def of_kind(self, kind: ChangeKind) -> list[Change]:
        return [c for c in self.changes if kind in c.kinds]

    def counts(self) -> dict[ChangeKind, int]:
        return {k: len(self.of_kind(k)) for k in KIND_ORDER}

    def by_location(self, kind: ChangeKind) -> dict[str, list[Change]]:
        groups: dict[str, list[Change]] = defaultdict(list)
        for change in self.of_kind(kind):
            groups[change.location].append(change)
        return dict(sorted(groups.items()))

    @property
    def is_empty(self) -> bool:
        return not self.changes


def _index(rows: Iterable[Row], side: str) -> dict[str, Row]:
    out: dict[str, Row] = {}
    for row in rows:
        if row.code in out:
            raise ValueError(f"Διπλός κωδικός {row.code} στο σύνολο {side}")
        out[row.code] = row.normalized()
    return out


def diff(a: Iterable[Row], b: Iterable[Row], *, compare_status: bool = True) -> DiffResult:
    """Διαφορές από το A (παλιό) στο B (νέο).

    `compare_status=False` όταν το ένα σύνολο δεν έχει αξιόπιστη κατάσταση (π.χ. απογραφή χωρίς
    στήλη κατάστασης).
    """
    left, right = _index(a, "A"), _index(b, "B")
    result = DiffResult(total_a=len(left), total_b=len(right))
    for code in sorted(left.keys() | right.keys()):
        before, after = left.get(code), right.get(code)
        kinds: set[ChangeKind] = set()
        if before is None:
            kinds.add(ChangeKind.ADDED)
        elif after is None:
            kinds.add(ChangeKind.REMOVED)
        else:
            if before.location != after.location:
                kinds.add(ChangeKind.MOVED)
            if compare_status and before.status != after.status:
                kinds.add(ChangeKind.STATUS)
            if before.description != after.description or before.components != after.components:
                kinds.add(ChangeKind.DESCRIBED)
            if before.quantity != after.quantity:
                kinds.add(ChangeKind.QUANTITY)
            if before.parent != after.parent:
                kinds.add(ChangeKind.REPARENTED)
        if kinds:
            result.changes.append(Change(code, frozenset(kinds), before, after))
        else:
            result.unchanged += 1
    return result
