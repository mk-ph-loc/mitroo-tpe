"""Τεστ ανάλυσης συστατικών (M1-T04 · FR-TEC-07: ΛΣ, RAM)."""

import json
from pathlib import Path

import pytest

from app.domain.components import (
    NO_OS_LABEL,
    classify_component,
    os_label,
    parse_component,
    summarize,
)
from app.domain.enums import ComponentKind

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample" / "seed_inventory_sample.json"


@pytest.mark.parametrize(
    ("text", "kind", "data"),
    [
        ("GENERIC DDR3 SDRAM 4GB 1600MHz", "ram", {"ram_gb": 4, "ram_type": "DDR3", "mhz": 1600}),
        ("GENERIC SDRAM 256MB 133MHz", "ram", {"ram_gb": 0.25, "ram_type": "SDRAM", "mhz": 133}),
        (
            "GENERIC SO DIMM DDR4 4GB 1866MHz",
            "ram",
            {"ram_gb": 4, "ram_type": "DDR4", "mhz": 1866, "form": "SO-DIMM"},
        ),
        (
            "INTEL E8400 CORE 2 DUO 3 GHz",
            "cpu",
            {"vendor": "INTEL", "family": "CORE 2 DUO", "model": "E8400", "ghz": 3},
        ),
        (
            "INTEL 10210U CORE i5 1.6 GHz",
            "cpu",
            {"vendor": "INTEL", "family": "CORE i5", "model": "10210U", "ghz": 1.6},
        ),
        (
            "INTEL PENTIUM IV 2.4 GHz",
            "cpu",
            {"vendor": "INTEL", "family": "PENTIUM IV", "ghz": 2.4},
        ),
        (
            'GENERIC 2.5" SATA 1TB',
            "disk",
            {"disk_gb": 1000, "disk_type": "HDD", "interface": "SATA", "form": '2.5"'},
        ),
        (
            "SK HYNIX BC511 M.2 2280 SSD 256GB",
            "disk",
            {"disk_gb": 256, "disk_type": "SSD", "interface": "M.2"},
        ),
        (
            'MAXTOR HDD 3.5" IDE < 40 GB',
            "disk",
            {"disk_gb": 40, "approx": True, "disk_type": "HDD", "interface": "IDE", "form": '3.5"'},
        ),
        (
            "WINDOWS 7 PROFFESIONAL 64bit",
            "os",
            {
                "os_name": "WINDOWS 7 PROFESSIONAL",
                "bits": 64,
                "os_family": "windows",
                "os_version": "7",
            },
        ),
        (
            "MICROSOFT WINDOWS 11 PROFESIONAL 64bit",
            "os",
            {
                "os_name": "WINDOWS 11 PROFESSIONAL",
                "bits": 64,
                "os_family": "windows",
                "os_version": "11",
            },
        ),
        (
            "WINDOWS VISTA BUSINESS",
            "os",
            {"os_name": "WINDOWS VISTA BUSINESS", "os_family": "windows", "os_version": "VISTA"},
        ),
        (
            "WINDOWS XP HOME 32bit",
            "os",
            {"os_name": "WINDOWS XP HOME", "bits": 32, "os_family": "windows", "os_version": "XP"},
        ),
        ("UBUNTU LINUX", "os", {"os_name": "UBUNTU LINUX", "os_family": "linux"}),
        ("TP-LINK UE200 USB2.0 TO 100MBPS ETHERNET NETWORK ADAPTER", "nic", {}),
        ("NVIDIA GEFORCE GT 710", "gpu", {}),
        ("ΚΑΤΙ ΑΛΛΟ", "other", {}),
    ],
)
def test_parse_component(text: str, kind: str, data: dict[str, object]) -> None:
    """Είδος και δομημένα στοιχεία συστατικού."""
    parsed = parse_component(text)
    assert parsed.kind == kind
    assert parsed.data == data


def test_every_sample_component_is_classified() -> None:
    """Κάθε συστατικό του δείγματος αναγνωρίζεται (κανένα «other») και έχει μέγεθος/όνομα."""
    items = json.loads(SAMPLE.read_text(encoding="utf-8"))["items"]
    texts = {c for i in items for c in i["components"]}
    assert len(texts) > 50
    for text in texts:
        parsed = parse_component(text)
        assert parsed.kind is not ComponentKind.OTHER, text
        if parsed.kind is ComponentKind.RAM:
            assert "ram_gb" in parsed.data, text
        if parsed.kind is ComponentKind.DISK:
            assert "disk_gb" in parsed.data, text
        if parsed.kind is ComponentKind.OS and parsed.data["os_family"] == "windows":
            assert "os_version" in parsed.data, text


def test_summarize_machine() -> None:
    """FR-TEC-07: σύνοψη μηχανήματος (σύνολο RAM/δίσκων, CPU, ΛΣ) για κανόνες απαρχαίωσης."""
    s = summarize(
        [
            "GENERIC DDR2 SDRAM 1GB 266MHz",
            "GENERIC DDR2 SDRAM 1GB 266MHz",
            "INTEL PENTIUM IV 2.4 GHz",
            "GENERIC HDD 160GB",
            'GENERIC 2.5" SSD 480GB',
            "WINDOWS XP HOME 32bit",
        ]
    )
    assert s.ram_gb == 2
    assert s.disk_gb == 640
    assert s.ssd is True
    assert s.cpu == "INTEL PENTIUM IV 2.4 GHZ"
    assert (s.os_family, s.os_version) == ("windows", "XP")


def test_summarize_empty() -> None:
    s = summarize([])
    assert s.ram_gb is None and s.disk_gb is None and s.os_name is None
    assert classify_component(None) is ComponentKind.OTHER


@pytest.mark.parametrize(
    ("components", "expected"),
    [
        (["WINDOWS 10 PRO 64bit"], "Windows 10"),
        (["MICROSOFT WINDOWS XP PROFESSIONAL"], "Windows XP"),
        (["UBUNTU 22.04"], "Linux"),
        (["ANDROID 11"], "Android"),
        (["GENERIC HDD 160GB"], NO_OS_LABEL),
        ([], NO_OS_LABEL),
    ],
)
def test_os_label(components: list[str], expected: str) -> None:
    """FR-AST-02: ετικέτα ΛΣ για το φίλτρο/ομαδοποίηση."""
    assert os_label(summarize(components)) == expected
