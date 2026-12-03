"""Γενική περιγραφή πίνακα για εξαγωγή (FR-REP-03): στήλες, γραμμές, κριτήρια."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

Cell = str | int | float | date | datetime | None
ColumnKind = Literal["text", "int", "date"]


@dataclass(frozen=True)
class Column:
    header: str
    width: int = 15  # σε χαρακτήρες (XLSX)
    kind: ColumnKind = "text"


@dataclass(frozen=True)
class Sheet:
    """Ένα φύλλο/πίνακας. Οι γραμμές έχουν όσα κελιά και οι στήλες."""

    title: str
    columns: list[Column]
    rows: list[list[Cell]]

    def __post_init__(self) -> None:
        width = len(self.columns)
        for n, row in enumerate(self.rows, 1):
            if len(row) != width:
                raise ValueError(f"Γραμμή {n}: {len(row)} κελιά αντί για {width}")


@dataclass(frozen=True)
class Export:
    """Ό,τι εξάγεται: κύριο φύλλο, πρόσθετα φύλλα (μόνο XLSX) και κριτήρια/μεταδεδομένα."""

    main: Sheet
    extra: list[Sheet] = field(default_factory=list)
    criteria: list[tuple[str, str]] = field(default_factory=list)
    criteria_title: str = "Κριτήρια"


# Κελιά κειμένου που ένα λογιστικό φύλλο θα εκτελούσε ως τύπο (CSV/formula injection).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def is_formula_like(value: str) -> bool:
    return value.startswith(FORMULA_PREFIXES)
