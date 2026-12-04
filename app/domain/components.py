"""Ανάλυση συστατικών (γραμμές «- …» της απογραφής): RAM, CPU, δίσκος, ΛΣ, κάρτες.

Το αποτέλεσμα αποθηκεύεται στο `component.kind` / `component.parsed_json` και τροφοδοτεί
αναφορές και κανόνες απαρχαίωσης (FR-TEC-07: ΛΣ, RAM < 4 GB κ.λπ.).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domain.enums import ComponentKind
from app.domain.text import normalize_text

_SIZE = re.compile(r"(<\s*)?(\d+(?:[.,]\d+)?)\s*(TB|GB|MB)\b")
_MHZ = re.compile(r"(\d+(?:[.,]\d+)?)\s*MHZ\b")
_GHZ = re.compile(r"(\d+(?:[.,]\d+)?)\s*GHZ\b")
_RAM_TYPE = re.compile(r"\b(DDR\d?L?|SDRAM)\b")
_FORM = re.compile(r"(\d(?:\.\d)?)\s*\"")

_OS = re.compile(r"WINDOWS|LINUX|UBUNTU|DEBIAN|MAC ?OS|CHROME ?OS|ANDROID|IOS\b")
_CPU = re.compile(r"\bGHZ\b|\bCORE\b|ATOM|PENTIUM|CELERON|XEON|RYZEN|ATHLON|SEMPRON|\bAMD\b")
_RAM = re.compile(r"\bRAM\b|SDRAM|DIMM|\bDDR\d?L?\b")
_DISK = re.compile(r"\bHDD\b|\bSSD\b|\bSATA\b|\bIDE\b|\bATA\b|M\.2|NVME|\bDISK\b")
_NIC = re.compile(r"ETHERNET|NETWORK ADAPTER|\bNIC\b|\bLAN\b|WI-?FI|WIRELESS|TG-\d")
_GPU = re.compile(r"GEFORCE|RADEON|\bGPU\b|\bGTX\b|\bRTX\b|QUADRO")

# Διορθώσεις συχνών ορθογραφικών λαθών του Κτηματολογίου στα ονόματα ΛΣ.
_OS_FIXES = [(re.compile(r"\bPROF+ES+IONAL\b"), "PROFESSIONAL")]
_WIN_VERSIONS = ["SERVER 2000", "2000", "XP", "VISTA", "7", "8.1", "8", "10", "11"]


@dataclass(frozen=True)
class ParsedComponent:
    kind: ComponentKind
    text: str
    data: dict[str, Any] = field(default_factory=dict)


def _num(value: str) -> float:
    return float(value.replace(",", "."))


def _size_gb(text: str) -> tuple[float | None, bool]:
    """Μέγεθος σε GB (1 TB = 1000 GB, 1024 MB = 1 GB) και αν είναι κατά προσέγγιση («< 40 GB»)."""
    m = _SIZE.search(text)
    if not m:
        return None, False
    value = _num(m.group(2))
    unit = m.group(3)
    gb = value * 1000 if unit == "TB" else value / 1024 if unit == "MB" else value
    return round(gb, 3), bool(m.group(1))


def _clean_number(value: float) -> int | float:
    return int(value) if value == int(value) else value


def _parse_ram(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    gb, _ = _size_gb(text)
    if gb is not None:
        data["ram_gb"] = _clean_number(gb)
    types = [t for t in _RAM_TYPE.findall(text) if t != "SDRAM"]
    data["ram_type"] = types[0] if types else ("SDRAM" if "SDRAM" in text else None)
    if m := _MHZ.search(text):
        data["mhz"] = _clean_number(_num(m.group(1)))
    if "SO DIMM" in text or "SODIMM" in text or "SO-DIMM" in text:
        data["form"] = "SO-DIMM"
    return {k: v for k, v in data.items() if v is not None}


def _parse_cpu(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    words = text.split()
    data["vendor"] = next((v for v in ("INTEL", "AMD") if v in words), None)
    family = re.search(
        r"CORE 2 DUO|CORE I[3579]|CORE ULTRA \d|PENTIUM DUAL CORE|PENTIUM (?:IV|4|III|M)\b|"
        r"PENTIUM|CELERON|ATOM|XEON|RYZEN \d|ATHLON|SEMPRON",
        text,
    )
    if family:
        data["family"] = (
            family.group(0).replace("CORE I", "CORE i").replace("PENTIUM 4", "PENTIUM IV")
        )
    if data["vendor"] and len(words) > 1:
        model = words[words.index(data["vendor"]) + 1]
        if re.fullmatch(r"[A-Z]?\d{3,5}[A-Z]{0,2}", model):
            data["model"] = model
    if m := _GHZ.search(text):
        data["ghz"] = _clean_number(_num(m.group(1)))
    return {k: v for k, v in data.items() if v is not None}


def _parse_disk(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    gb, approx = _size_gb(text)
    if gb is not None:
        data["disk_gb"] = _clean_number(gb)
        if approx:
            data["approx"] = True
    data["disk_type"] = "SSD" if re.search(r"\bSSD\b|M\.2|NVME", text) else "HDD"
    for iface in ("NVME", "M.2", "SATA", "IDE", "ATA"):
        if re.search(rf"(?<![A-Z]){re.escape(iface)}(?![A-Z])", text):
            data["interface"] = iface
            break
    if m := _FORM.search(text):
        data["form"] = m.group(1) + '"'
    return data


def _parse_os(text: str) -> dict[str, Any]:
    name = text
    for rx, repl in _OS_FIXES:
        name = rx.sub(repl, name)
    name = re.sub(r"^MICROSOFT\s+", "", name)
    data: dict[str, Any] = {"os_name": re.sub(r"\s*\b(32|64)\s*BIT\b", "", name).strip()}
    if m := re.search(r"\b(32|64)\s*BIT\b", text):
        data["bits"] = int(m.group(1))
    if "WINDOWS" in text:
        data["os_family"] = "windows"
        rest = name.split("WINDOWS", 1)[1]
        for version in _WIN_VERSIONS:
            if re.search(rf"(?<![\d.]){re.escape(version)}(?![\d.])", rest):
                data["os_version"] = version.replace("SERVER ", "Server ")
                break
    elif "ANDROID" in text:
        data["os_family"] = "android"
    elif re.search(r"MAC ?OS|\bIOS\b", text):
        data["os_family"] = "apple"
    else:
        data["os_family"] = "linux"
    return data


def classify_component(text: str | None) -> ComponentKind:
    """Είδος συστατικού από το κείμενό του."""
    t = normalize_text(text)
    if _OS.search(t):
        return ComponentKind.OS
    if _GPU.search(t):
        return ComponentKind.GPU
    if _CPU.search(t) and not _RAM.search(t):
        return ComponentKind.CPU
    if _RAM.search(t):
        return ComponentKind.RAM
    if _DISK.search(t):
        return ComponentKind.DISK
    if _NIC.search(t):
        return ComponentKind.NIC
    return ComponentKind.OTHER


_PARSERS = {
    ComponentKind.RAM: _parse_ram,
    ComponentKind.CPU: _parse_cpu,
    ComponentKind.DISK: _parse_disk,
    ComponentKind.OS: _parse_os,
}


def parse_component(text: str | None) -> ParsedComponent:
    """Είδος + δομημένα στοιχεία (π.χ. `{"ram_gb": 4, "ram_type": "DDR3", "mhz": 1600}`)."""
    normalized = normalize_text(text)
    kind = classify_component(normalized)
    parser = _PARSERS.get(kind)
    return ParsedComponent(kind, normalized, parser(normalized) if parser else {})


def parse_as(text: str | None, kind: ComponentKind | None = None) -> ParsedComponent:
    """Όπως το `parse_component`, αλλά με είδος που όρισε ο χρήστης (αν δόθηκε)."""
    if kind is None:
        return parse_component(text)
    normalized = normalize_text(text)
    parser = _PARSERS.get(kind)
    return ParsedComponent(kind, normalized, parser(normalized) if parser else {})


@dataclass(frozen=True)
class MachineSummary:
    """Σύνοψη μηχανήματος από τα συστατικά του (για λίστες, δελτίο, κανόνες R07)."""

    ram_gb: float | None = None
    disk_gb: float | None = None
    ssd: bool = False
    cpu: str | None = None
    os_name: str | None = None
    os_family: str | None = None
    os_version: str | None = None


def summarize(components: Iterable[str | ParsedComponent]) -> MachineSummary:
    """Σύνολο RAM/δίσκων, πρώτη CPU, πρώτο ΛΣ."""
    parsed = [c if isinstance(c, ParsedComponent) else parse_component(c) for c in components]
    ram = [p.data["ram_gb"] for p in parsed if p.kind is ComponentKind.RAM and "ram_gb" in p.data]
    disks = [p for p in parsed if p.kind is ComponentKind.DISK and "disk_gb" in p.data]
    cpu = next((p.text for p in parsed if p.kind is ComponentKind.CPU), None)
    os_ = next((p.data for p in parsed if p.kind is ComponentKind.OS), {})
    return MachineSummary(
        ram_gb=_clean_number(round(sum(ram), 3)) if ram else None,
        disk_gb=_clean_number(round(sum(d.data["disk_gb"] for d in disks), 3)) if disks else None,
        ssd=any(d.data.get("disk_type") == "SSD" for d in disks),
        cpu=cpu,
        os_name=os_.get("os_name"),
        os_family=os_.get("os_family"),
        os_version=os_.get("os_version"),
    )


OS_FAMILY_LABELS = {"windows": "Windows", "linux": "Linux", "android": "Android", "apple": "Apple"}
NO_OS_LABEL = "Χωρίς ΛΣ"


def os_label(summary: MachineSummary) -> str:
    """Ετικέτα ΛΣ για φίλτρα/ομαδοποίηση (FR-AST-02): «Windows XP», «Linux», «Χωρίς ΛΣ»."""
    if not summary.os_family:
        return NO_OS_LABEL
    family = OS_FAMILY_LABELS.get(summary.os_family, summary.os_family.capitalize())
    return f"{family} {summary.os_version}" if summary.os_version else family
