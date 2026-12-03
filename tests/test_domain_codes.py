"""Τεστ κανονικοποίησης κωδικών (M1-T04 · ADR-0004, ADR-0009)."""

import pytest

from app.domain.codes import (
    InvalidCodeError,
    format_local_code,
    is_kt_code,
    next_local_code,
    normalize_kt_code,
    normalize_local_code,
)
from app.domain.enums import KT_CODE_GLOB


@pytest.mark.parametrize(
    "raw",
    ["ΚΤ-900001", "KT-900001", "kt-900001", "κτ-900001", " ΚΤ 900001 ", "KT900001", "ΚT–900001"],
)
def test_normalize_kt_code_variants(raw: str) -> None:
    """ADR-0009: λατινικά/πεζά/κενά/παύλες → `ΚΤ-900001` με ελληνικά Κ, Τ."""
    code = normalize_kt_code(raw)
    assert code == "ΚΤ-900001"
    assert code[:2] == "ΚΤ"  # ελληνικά Κ, Τ


@pytest.mark.parametrize(
    "raw", ["", None, "ΚΤ-90001", "ΚΤ-9000011", "ΚΤ-90000A", "ΤΟΠ-0001", "900001"]
)
def test_normalize_kt_code_rejects(raw: str | None) -> None:
    with pytest.raises(InvalidCodeError):
        normalize_kt_code(raw)
    assert not is_kt_code(raw)


def test_kt_code_matches_db_check_pattern() -> None:
    """Η έξοδος ικανοποιεί το CHECK της βάσης (ίδιο μοτίβο GLOB)."""
    import fnmatch

    assert fnmatch.fnmatchcase(normalize_kt_code("kt 123456"), KT_CODE_GLOB)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ΤΟΠ-0001", "ΤΟΠ-0001"),
        ("τοπ-7", "ΤΟΠ-0007"),
        ("TOP 42", "ΤΟΠ-0042"),
        ("ΤΟΠ9999", "ΤΟΠ-9999"),
    ],
)
def test_normalize_local_code(raw: str, expected: str) -> None:
    """FR-AST-08: τοπικός κωδικός `ΤΟΠ-nnnn`."""
    assert normalize_local_code(raw) == expected


@pytest.mark.parametrize("raw", ["ΤΟΠ-0000", "ΤΟΠ-10000", "ΚΤ-900001", "ΤΟΠ-"])
def test_normalize_local_code_rejects(raw: str) -> None:
    with pytest.raises(InvalidCodeError):
        normalize_local_code(raw)


def test_next_local_code() -> None:
    assert next_local_code([]) == "ΤΟΠ-0001"
    assert next_local_code({"ΤΟΠ-0003", "ΤΟΠ-0010", "ΚΤ-900001"}) == "ΤΟΠ-0011"
    with pytest.raises(InvalidCodeError):
        format_local_code(10000)
