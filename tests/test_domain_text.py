"""Τεστ κανονικοποίησης κειμένων και ελληνικής ταξινόμησης (M1-T04 · NFR-04)."""

import pytest

from app.domain.text import (
    clean,
    fold_homoglyphs,
    normalize_text,
    search_key,
    sort_key,
    strip_accents,
)


def test_clean_collapses_whitespace_and_nbsp() -> None:
    assert clean("  HP  COMPAQ \t DC7900 \n") == "HP COMPAQ DC7900"
    assert clean(None) == ""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("LENOVO B50-50 15.6''' NOTEBOOK", 'LENOVO B50-50 15.6" NOTEBOOK'),
        ("BENQ E700 LCD 17''", 'BENQ E700 LCD 17"'),
        ("dell  ultrasharp", "DELL ULTRASHARP"),
        ("Εργαστήριο  Πληρ/κής 1", "ΕΡΓΑΣΤΉΡΙΟ ΠΛΗΡ/ΚΉΣ 1"),
    ],
)
def test_normalize_text(raw: str, expected: str) -> None:
    """docs/03 §4: trim, συμπίεση κενών, κεφαλαία, ''' → "."""
    assert normalize_text(raw) == expected


def test_strip_accents_and_search_key() -> None:
    assert strip_accents("Αίθουσα Προβολών, ϊ ΐ") == "Αιθουσα Προβολων, ι ι"
    assert search_key("ΑΊΘΟΥΣΑ  Εκδηλώσεως") == search_key("αιθουσα εκδηλωσεωσ")


def test_fold_homoglyphs_only_in_latin_text() -> None:
    assert fold_homoglyphs("SAMSUNG GALAXY ΤΑΒ Α Τ510 2019") == "SAMSUNG GALAXY TAB A T510 2019"
    # λέξεις με γνήσια ελληνικά γράμματα μένουν όπως είναι
    assert fold_homoglyphs("SAMSUNG WM75B ΣΤΑΘΕΡΟΣ") == "SAMSUNG WM75B ΣΤΑΘΕΡΟΣ"
    # κυρίως ελληνικό κείμενο: καμία αλλαγή
    assert fold_homoglyphs("ΑΙΘΟΥΣΑ ΤΑΒ") == "ΑΙΘΟΥΣΑ ΤΑΒ"


def test_sort_key_greek_accents_and_case() -> None:
    """NFR-04: ταξινόμηση χωρίς τόνους/πεζά-κεφαλαία, με φυσική σειρά αριθμών."""
    names = ["Γραφείο", "ΑΙΘΟΥΣΑ 10", "αίθουσα 2", "ΑΠΟΘΗΚΗ", "Άλφα", "ΔΙΟΙΚΗΣΗ", "ΑΙΘΟΥΣΑ"]
    assert sorted(names, key=sort_key) == [
        "ΑΙΘΟΥΣΑ",
        "αίθουσα 2",
        "ΑΙΘΟΥΣΑ 10",
        "Άλφα",
        "ΑΠΟΘΗΚΗ",
        "Γραφείο",
        "ΔΙΟΙΚΗΣΗ",
    ]


def test_sort_key_final_sigma_and_none() -> None:
    assert sort_key("ΕΚΦΕΣ") == sort_key("εκφες") == sort_key("εκφεσ")
    assert sort_key(None) == ()
    assert sorted(["ΚΤ-900010", "ΚΤ-900002"], key=sort_key) == ["ΚΤ-900002", "ΚΤ-900010"]
