"""Τεστ `model_key` (M1-T04 · docs/03: ομαδοποίηση «5× …»)."""

import pytest

from app.domain.model_key import extract_serial, model_key


@pytest.mark.parametrize(
    ("description", "serial", "expected"),
    [
        ("DELL VOSTRO 3681", None, "DELL VOSTRO 3681"),
        ("Dell  Vostro 3681 ", None, "DELL VOSTRO 3681"),
        ("LENOVO B50-50 15.6''' NOTEBOOK", None, 'LENOVO B50-50 15.6" NOTEBOOK'),
        ("HUSHIDA OPS mini pc SN00000007", None, "HUSHIDA OPS MINI PC"),
        ("HUSHIDA OPS mini pc S/N: AB12345", None, "HUSHIDA OPS MINI PC"),
        ("ALTEC WORKSTATION XYZ99887766", "XYZ99887766", "ALTEC WORKSTATION"),
        ("SAMSUNG GALAXY ΤΑΒ Α Τ510", None, "SAMSUNG GALAXY TAB A T510"),
        # κωδικοί μοντέλων που μοιάζουν με σειριακούς ΔΕΝ αφαιρούνται
        ("CISCO SRW2008P 8-PORT GIGABIT", None, "CISCO SRW2008P 8-PORT GIGABIT"),
        ("GENERIC ΠΛΗΚΤΡΟΛΟΓΙΟ", None, "GENERIC ΠΛΗΚΤΡΟΛΟΓΙΟ"),
        (None, None, ""),
    ],
)
def test_model_key(description: str | None, serial: str | None, expected: str) -> None:
    """Κλειδί μοντέλου: κανονικοποίηση + αφαίρεση σειριακών."""
    assert model_key(description, serial) == expected


def test_same_model_groups_together() -> None:
    a = model_key("HUSHIDA OPS mini pc")
    b = model_key("HUSHIDA OPS mini pc SN00000007")
    assert a == b


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("HUSHIDA OPS mini pc SN00000007", "SN00000007"),
        ("HUSHIDA OPS mini pc S/N: AB12345", "AB12345"),
        ("HUSHIDA OPS mini pc", None),
        ("CISCO SRW2008P 8-PORT", None),
    ],
)
def test_extract_serial(description: str, expected: str | None) -> None:
    """Σειριακός που γράφτηκε μέσα στην περιγραφή του Κτηματολογίου."""
    assert extract_serial(description) == expected
