"""Τεστ κανόνων απαρχαίωσης και αναφοράς R07 (M3-T03 · FR-REP-01)."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog
from app.domain.components import os_label, summarize
from app.domain.obsolescence import Assessment, Rules, applies_to, assess, parse_list
from app.services.reports import ReportParams, load_rules, report_obsolete, save_rules
from app.services.seed import SeedReport

DC7900 = [
    "INTEL E8400 CORE 2 DUO 3 GHz",
    "GENERIC HDD 160GB",
    "WINDOWS VISTA BUSINESS",
    "GENERIC DDR2 SDRAM 4GB 800MHz",
]
B50 = [
    "GENERIC DDR3 SDRAM 4GB 1600MHz",
    "WINDOWS 10 HOME 64bit",
    "INTEL 5005U CORE i3 2 GHz",
    'GENERIC 2.5" SATA 120GB',
]


def _assess(
    components: list[str], rules: Rules | None = None, year: int | None = None
) -> Assessment:
    s = summarize(components)
    return assess(rules or Rules(), s, os_label(s), year, 2026)


# ── Domain ──


def test_old_workstation_is_replaced() -> None:
    """HP DC7900 (Core 2 Duo, Vista): αντικατάσταση — παλιός επεξεργαστής + ΛΣ."""
    a = _assess(DC7900)
    assert a.obsolete and a.replace
    assert {f.code for f in a.findings} == {"os", "cpu"}
    assert a.recommendation.startswith("Αντικατάσταση")


def test_recent_laptop_is_fine() -> None:
    """Lenovo B50 (i3, Win10, 4 GB, 120 GB): στα όρια — όχι απαρχαιωμένο."""
    assert not _assess(B50).obsolete


def test_upgrade_only() -> None:
    """Μόνο RAM/δίσκος/ΛΣ → αναβάθμιση, όχι αντικατάσταση."""
    a = _assess(["CORE I5 6500", "WINDOWS 7 PRO", "DDR4 2GB", "HDD 80GB"])
    assert {f.code for f in a.findings} == {"os", "ram", "disk"} and not a.replace
    assert "Αναβάθμιση RAM σε ≥ 4 GB" in a.recommendation and "SSD" in a.recommendation


def test_age_rule() -> None:
    assert _assess(B50, year=2010).replace
    assert not _assess(B50, year=2020).obsolete
    assert not _assess(B50, Rules(max_age_years=0), year=1990).obsolete


def test_rules_json_roundtrip_and_defaults() -> None:
    rules = Rules(categories=("Server",), min_ram_gb=8, cpu_patterns=())
    assert Rules.from_json(rules.to_json()) == rules
    assert Rules.from_json(None) == Rules()
    broken = Rules.from_json({"min_ram_gb": "πολλά", "categories": [1, 2], "max_age_years": -3})
    assert broken == Rules()
    assert applies_to(Rules(), "Σταθμός εργασίας") and not applies_to(Rules(), "Οθόνη")
    assert applies_to(Rules(categories=()), "Οθόνη")  # κενή λίστα = όλες


def test_parse_list() -> None:
    assert parse_list(" Windows XP \n\nWindows 7, Windows XP;Linux ") == (
        "Windows XP",
        "Windows 7",
        "Linux",
    )
    assert parse_list(None) == ()


# ── Service ──


def test_r07_report(session: Session, seeded: SeedReport) -> None:
    report = report_obsolete(session, ReportParams(), 2026)
    titles = [s.title for s in report.sections]
    assert titles[0] == "Προς αντικατάσταση"
    replace = report.sections[0]
    assert "ΚΤ-900002" in {r.code for r in replace.rows}
    every = {r.code for s in report.sections for r in s.rows}
    assert "ΚΤ-900001" not in every  # B50 εντάξει
    assert all(r.category in Rules().categories for s in report.sections for r in s.rows)
    assert ("Ελάχιστη RAM", "4 GB") in report.criteria


def test_rules_saved_in_db_change_report(session: Session, seeded: SeedReport) -> None:
    """Οι κανόνες αλλάζουν από τη βάση (με audit): RAM ≥ 8 GB → το B50 γίνεται «αναβάθμιση»."""
    save_rules(session, Rules(min_ram_gb=8))
    session.commit()
    assert load_rules(session).min_ram_gb == 8
    report = report_obsolete(session, ReportParams(), 2026)
    upgrade = next(s for s in report.sections if s.title == "Προς αναβάθμιση")
    assert "ΚΤ-900001" in {r.code for r in upgrade.rows}
    audit = session.scalars(select(AuditLog).where(AuditLog.entity == "setting")).one()
    assert audit.after_json["min_ram_gb"] == 8


# ── Web ──


def test_r07_page_and_rules_form(web: TestClient) -> None:
    html = web.get("/reports/r07").text
    assert "R07 · Απαρχαιωμένα / πλάνο αναβάθμισης" in html and 'href="/reports/r07/rules"' in html
    assert "Προς αντικατάσταση" in html
    form = web.get("/reports/r07/rules").text
    assert "Windows XP" in form
    token = re.search(r'name="csrf_token" value="([^"]+)"', form)
    assert token
    data = {
        "csrf_token": token.group(1),
        "categories": "Σταθμός εργασίας\nΦορητός Η/Υ",
        "obsolete_os": "Windows XP",
        "cpu_patterns": "",
        "min_ram_gb": "8",
        "min_disk_gb": "120",
        "max_age_years": "0",
    }
    resp = web.post("/reports/r07/rules", data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/reports/r07"
    page = web.get("/reports/r07").text
    assert "Οι κανόνες αποθηκεύτηκαν." in page and "Ελάχιστη RAM:</strong> 8 GB" in page
    bad = web.post("/reports/r07/rules", data=data | {"min_ram_gb": "-1"})
    assert bad.status_code == 422 and "θετικός αριθμός" in bad.text
    reset = web.post("/reports/r07/rules", data=data | {"reset": "1"}, follow_redirects=False)
    assert reset.status_code == 303
    assert "Ελάχιστη RAM:</strong> 4 GB" in web.get("/reports/r07").text


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_r07_export(web: TestClient, fmt: str) -> None:
    resp = web.get(f"/reports/r07.{fmt}")
    assert resp.status_code == 200 and "mitroo-tpe_r07_" in resp.headers["content-disposition"]
