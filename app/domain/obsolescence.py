"""Κανόνες απαρχαίωσης και προτάσεις αναβάθμισης (R07, FR-REP-01, M3-T03).

Οι κανόνες είναι **ρυθμιζόμενοι** (αποθηκεύονται στη βάση, `setting`)· εδώ οι προεπιλογές και
η αξιολόγηση — καθαρές συναρτήσεις πάνω στη σύνοψη μηχανήματος (`components.summarize`).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.domain.components import MachineSummary
from app.domain.text import search_key


@dataclass(frozen=True)
class Rules:
    """Ένα μηχάνημα είναι απαρχαιωμένο αν ισχύει **οποιοσδήποτε** κανόνας."""

    categories: tuple[str, ...] = ("Σταθμός εργασίας", "Φορητός Η/Υ", "Mini PC / OPS", "Server")
    obsolete_os: tuple[str, ...] = (
        "Windows 2000",
        "Windows XP",
        "Windows VISTA",
        "Windows 7",
        "Windows 8",
        "Windows 8.1",
        "Windows Server 2000",
    )
    min_ram_gb: float = 4
    min_disk_gb: float = 120
    cpu_patterns: tuple[str, ...] = ("CORE 2", "PENTIUM", "CELERON", "ATOM", "ATHLON")
    max_age_years: int = 10

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        return {k: list(v) if isinstance(v, tuple) else v for k, v in data.items()}

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> Rules:
        """Από JSON της βάσης· λείπει/άκυρο κλειδί → προεπιλογή (ποτέ σφάλμα)."""
        defaults = cls()
        if not isinstance(data, dict):
            return defaults
        values: dict[str, Any] = {}
        for name in ("categories", "obsolete_os", "cpu_patterns"):
            raw = data.get(name)
            if isinstance(raw, list) and all(isinstance(x, str) for x in raw):
                values[name] = tuple(x.strip() for x in raw if x.strip())
        for name, typ in (("min_ram_gb", float), ("min_disk_gb", float), ("max_age_years", int)):
            raw = data.get(name)
            if isinstance(raw, int | float) and raw >= 0:
                values[name] = typ(raw)
        return Rules(**{**asdict(defaults), **values})


@dataclass(frozen=True)
class Finding:
    code: str  # os | ram | disk | cpu | age
    text: str
    action: str


@dataclass(frozen=True)
class Assessment:
    findings: list[Finding] = field(default_factory=list)

    @property
    def obsolete(self) -> bool:
        return bool(self.findings)

    @property
    def replace(self) -> bool:
        """Πρόταση αντικατάστασης (όχι απλής αναβάθμισης): παλιός επεξεργαστής ή ηλικία."""
        return any(f.code in ("cpu", "age") for f in self.findings)

    @property
    def recommendation(self) -> str:
        if not self.findings:
            return ""
        if self.replace:
            return "Αντικατάσταση (ή χρήση ως λεπτός πελάτης LTSP)"
        return " · ".join(dict.fromkeys(f.action for f in self.findings))


def _norm(text: str) -> str:
    return search_key(text).replace(" ", "")


def applies_to(rules: Rules, category: str | None) -> bool:
    return not rules.categories or (category or "") in rules.categories


def assess(
    rules: Rules,
    summary: MachineSummary,
    os_label: str,
    acquired_year: int | None = None,
    current_year: int | None = None,
) -> Assessment:
    """Λόγοι απαρχαίωσης για ένα μηχάνημα (κενή λίστα = εντάξει ή χωρίς στοιχεία)."""
    findings: list[Finding] = []
    obsolete_os = {_norm(o) for o in rules.obsolete_os}
    if summary.os_family and _norm(os_label) in obsolete_os:
        findings.append(
            Finding(
                "os",
                f"ΛΣ χωρίς υποστήριξη ({os_label})",
                "Αλλαγή ΛΣ (Linux/LTSP ή νεότερα Windows)",
            )
        )
    if summary.ram_gb is not None and summary.ram_gb < rules.min_ram_gb:
        findings.append(
            Finding(
                "ram",
                f"RAM {summary.ram_gb:g} GB < {rules.min_ram_gb:g} GB",
                f"Αναβάθμιση RAM σε ≥ {rules.min_ram_gb:g} GB",
            )
        )
    if summary.disk_gb is not None and summary.disk_gb < rules.min_disk_gb:
        findings.append(
            Finding(
                "disk", f"Δίσκος {summary.disk_gb:g} GB < {rules.min_disk_gb:g} GB", "SSD ≥ 240 GB"
            )
        )
    if summary.cpu:
        cpu = search_key(summary.cpu)
        for pattern in rules.cpu_patterns:
            if re.search(re.escape(search_key(pattern)), cpu):
                findings.append(
                    Finding("cpu", f"Παλιός επεξεργαστής ({summary.cpu})", "Αντικατάσταση")
                )
                break
    if (
        acquired_year
        and current_year
        and rules.max_age_years
        and current_year - acquired_year > rules.max_age_years
    ):
        findings.append(
            Finding(
                "age",
                f"Ηλικία {current_year - acquired_year} έτη > {rules.max_age_years}",
                "Αντικατάσταση",
            )
        )
    return Assessment(findings)


def parse_list(raw: str | None) -> tuple[str, ...]:
    """Λίστα από textarea (μία τιμή ανά γραμμή ή χωρισμένες με κόμμα)."""
    if not raw:
        return ()
    parts = re.split(r"[\n,;]", raw)
    return tuple(dict.fromkeys(p.strip() for p in parts if p.strip()))
