"""M6-T05: δίκτυο, εισαγωγή σάρωσης LAN με αντιστοίχιση MAC, αναφορά R11 (FR-TEC-05).

Μόνο διευθύνσεις τεκμηρίωσης (192.0.2.0/24, RFC 5737) και ψεύτικες MAC.
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, LanScan
from app.importers.lan_scan import ScanParseError, parse_scan
from app.services import locations as ls
from app.services import network as nw
from app.services.assets import describe_event
from tests.web_helpers import LAB, csrf, location_id

NMAP = b"""<?xml version="1.0" encoding="UTF-8"?>
<nmaprun scanner="nmap" args="nmap -sn">
<host><status state="up" reason="arp-response"/>
<address addr="192.0.2.10" addrtype="ipv4"/>
<address addr="00:11:22:33:44:01" addrtype="mac" vendor="Dell"/>
<hostnames><hostname name="lab-pc-01.local" type="PTR"/></hostnames></host>
<host><status state="up"/><address addr="192.0.2.11" addrtype="ipv4"/>
<address addr="00:11:22:33:44:02" addrtype="mac" vendor="HP"/><hostnames/></host>
<host><status state="down"/><address addr="192.0.2.12" addrtype="ipv4"/></host>
<host><status state="up"/><address addr="192.0.2.255" addrtype="ipv4"/>
<address addr="00:11:22:33:44:99" addrtype="mac"/></host>
</nmaprun>
"""

ARP = (
    b"Interface: eth0, type: EN10MB\n"
    b"192.0.2.1\t00:11:22:aa:bb:01\tSome Router Vendor\n"
    b"192.0.2.20\t02:11:22:aa:bb:02\t(Unknown: locally administered)\n"
    b"\n3 packets received by filter\n"
)

LEASES = (
    b"1767225600 00:11:22:33:44:05 192.0.2.50 printer-1 01:00:11:22:33:44:05\n"
    b"1767225600 00:11:22:33:44:06 192.0.2.51 * *\n"
)

# Advanced IP Scanner (ελληνική έκδοση, ;) με HTML entity και «Dead».
AIPS = (
    "Κατάσταση;Όνομα;IP;Κατασκευαστής;Διεύθυνση MAC;Σχόλια\n"
    'On;"&#76;AB-PC-03";192.0.2.13;Lenovo;00-11-22-33-44-03;\n'
    "Dead;192.0.2.14;192.0.2.14;;;\n"
    "On;router;192.0.2.0;X;00-11-22-33-44-98;broadcast λάθος\n"
    "On;LAB-PC-03;192.0.2.13;Lenovo;00-11-22-33-44-03;διπλή\n"
).encode("utf-8-sig")

NETALERTX = (
    b"Name,MAC,Last IP,Vendor,Last Session\nPhone,AE:00:00:00:00:01,192.0.2.70,,2026-12-01\n"
)


# ── importer ──


def test_parse_formats() -> None:
    """FR-TEC-05: nmap XML, arp-scan, dnsmasq, CSV (Advanced IP Scanner, NetAlertX)."""
    nmap = parse_scan(NMAP)
    assert nmap.source == "nmap" and nmap.label == "nmap XML"
    assert [(r.ip, r.mac, r.hostname, r.alive) for r in nmap.rows] == [
        ("192.0.2.10", "00:11:22:33:44:01", "lab-pc-01.local", True),
        ("192.0.2.11", "00:11:22:33:44:02", None, True),
        ("192.0.2.12", None, None, False),
    ]
    assert nmap.rows[0].vendor == "Dell" and any("broadcast" in s for s in nmap.skipped)

    arp = parse_scan(ARP)
    assert arp.source == "arp-scan" and len(arp.rows) == 2
    assert arp.rows[0].vendor == "Some Router Vendor" and arp.rows[1].mac == "02:11:22:AA:BB:02"
    assert nw.is_random_mac(arp.rows[1].mac) and not nw.is_random_mac(arp.rows[0].mac)

    leases = parse_scan(LEASES)
    assert leases.source == "dnsmasq"
    assert [(r.ip, r.hostname) for r in leases.rows] == [
        ("192.0.2.50", "printer-1"),
        ("192.0.2.51", None),
    ]

    aips = parse_scan(AIPS)
    assert aips.source == "csv"
    assert [(r.ip, r.mac, r.hostname, r.alive) for r in aips.rows] == [
        ("192.0.2.13", "00:11:22:33:44:03", "lab-pc-03", True),
        ("192.0.2.14", None, None, False),  # όνομα = IP → χωρίς hostname
    ]
    assert len(aips.skipped) == 1  # .0 — η διπλή συγχωνεύεται

    nax = parse_scan(NETALERTX)
    assert nax.rows[0].ip == "192.0.2.70" and nax.rows[0].hostname == "phone"

    for bad in (b"", b"a,b\n1,2\n", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>'):
        with pytest.raises(ScanParseError):
            parse_scan(bad)
    with pytest.raises(ScanParseError):
        parse_scan(b"<nmaprun><host>")


# ── service ──


def _lab_assets(session: Session) -> list[Asset]:
    lab = ls.get_location(session, location_id(session, LAB))
    assert lab is not None
    return [a for a in ls.location_assets(session, lab) if a.parent_asset_id is None][:4]


def test_match_propose_apply(session: Session, seeded: object) -> None:
    """FR-TEC-05: αντιστοίχιση MAC → hostname → IP, επιλεκτική εφαρμογή, συγκρούσεις, ίχνη."""
    a, b, c, d = _lab_assets(session)
    a.mac, a.ip = "00:11:22:33:44:01", "192.0.2.99"  # IP θα αλλάξει
    b.hostname = "lab-pc-03"  # αντιστοίχιση με hostname
    c.ip = "192.0.2.11"  # αδύναμη αντιστοίχιση με IP
    d.mac = "00:11:22:33:44:02"  # η MAC της c στη σάρωση ανήκει ήδη στο d
    session.flush()
    data = NMAP.replace(b"</nmaprun>", b"") + (
        b'<host><status state="up"/><address addr="192.0.2.13" addrtype="ipv4"/>'
        b'<address addr="00:11:22:33:44:03" addrtype="mac"/>'
        b'<hostnames><hostname name="lab-pc-03"/></hostnames></host></nmaprun>'
    )
    # η 192.0.2.11 έχει MAC του d → ταιριάζει με MAC στο d (προτεραιότητα στη MAC)
    scan = nw.create_scan(session, parse_scan(data), "scan.xml", {"scanned_on": "01/12/2026"})
    session.commit()
    by_ip = {r.ip: r for r in scan.rows}
    assert by_ip["192.0.2.10"].asset is a and by_ip["192.0.2.10"].match == "mac"
    assert by_ip["192.0.2.11"].asset is d and by_ip["192.0.2.11"].match == "mac"
    assert by_ip["192.0.2.13"].asset is b and by_ip["192.0.2.13"].match == "hostname"
    assert by_ip["192.0.2.12"].asset is None

    props = {p.row.ip: p for p in nw.proposals(session, scan)}
    assert [(ch.field, ch.old, ch.new) for ch in props["192.0.2.10"].changes] == [
        ("ip", "192.0.2.99", "192.0.2.10"),
        ("hostname", None, "lab-pc-01.local"),
    ]
    assert {ch.field for ch in props["192.0.2.13"].changes} == {"ip", "mac"}
    summary = nw.summarize(list(props.values()))
    assert (summary.total, summary.matched, summary.unknown, summary.dead) == (4, 3, 1, 1)
    assert summary.by_match == {"mac": 2, "hostname": 1}

    r10, r13, r12 = by_ip["192.0.2.10"], by_ip["192.0.2.13"], by_ip["192.0.2.12"]
    report = nw.apply_scan(
        session,
        scan,
        [f"{r10.id}:ip", f"{r13.id}:mac", "x:ip", f"{r10.id}:serial"],
        {f"code_{r12.id}": c.code.lower()},
    )
    session.commit()
    assert (report.assets, report.changes, report.linked) == (3, 3, 1)
    assert a.ip == "192.0.2.10" and a.hostname is None  # μόνο ό,τι επιλέχθηκε
    assert b.mac == "00:11:22:33:44:03"
    assert c.ip == "192.0.2.12" and r12.match == "manual"
    assert scan.state == "applied" and scan.applied_at is not None and r10.applied
    event = session.scalars(
        select(Event).where(Event.asset_id == a.id).order_by(Event.id.desc())
    ).first()
    assert event is not None and describe_event(session, event) == "IP: 192.0.2.99 → 192.0.2.10"
    assert {
        x for x in session.scalars(select(AuditLog.action).where(AuditLog.entity == "lan_scan"))
    } == {
        "create",
        "apply",
    }

    # Σύγκρουση: δεύτερη σάρωση όπου άγνωστη συσκευή με MAC του a συνδέεται με το b.
    clash = nw.create_scan(
        session, parse_scan(b"Name,MAC,IP\nx,00:11:22:33:44:01,192.0.2.40\n"), "c.csv", {}
    )
    row = clash.rows[0]
    assert row.asset is a  # ταιριάζει με MAC
    row.asset, row.match = None, None
    rep = nw.apply_scan(session, clash, [], {f"code_{row.id}": b.code})
    assert rep.errors and "χρησιμοποιείται από" in rep.errors[0]
    assert b.mac == "00:11:22:33:44:03"  # η MAC δεν πέρασε· IP/hostname ναι
    row.asset, row.match = None, None
    rep = nw.apply_scan(session, clash, [], {f"code_{row.id}": "ΚΤ-999999"})
    assert rep.errors and "άγνωστος κωδικός" in rep.errors[0]
    with pytest.raises(nw.NetworkError):
        nw.create_scan(session, parse_scan(ARP), "a.txt", {"location": "99999"})
    session.rollback()


def test_r11_report_and_export(session: Session, seeded: object) -> None:
    """R11: είδη με στοιχεία δικτύου κατά θέση, τελευταία εμφάνιση, άγνωστες συσκευές."""
    lab = ls.get_location(session, location_id(session, LAB))
    assert lab is not None
    a, b, c, _ = _lab_assets(session)
    ls.add_seats(session, lab, "Θ1-Θ2")
    seats = {s.label: s for s in lab.seats}
    ls.assign_seat(session, b, seats["Θ1"])
    ls.assign_seat(session, a, seats["Θ2"])
    a.mac, a.ip, a.hostname = "00:11:22:33:44:01", "192.0.2.10", "lab-pc-01"
    b.ip, b.switch_port = "192.0.2.10", "Gi0/2"  # διπλή IP
    session.flush()
    nw.create_scan(session, parse_scan(NMAP), "scan.xml", {"scanned_on": "02/12/2026"})
    session.commit()

    report = nw.build_r11(session, lab.id)
    assert [r.asset.id for r in report.rows] == [b.id, a.id]
    assert c.id not in {r.asset.id for r in report.rows}
    by_id = {r.asset.id: r for r in report.rows}
    assert by_id[a.id].last_seen == date(2026, 12, 2) and by_id[a.id].last_ip is None
    assert by_id[b.id].last_seen is None
    assert report.duplicate_ips == {"192.0.2.10"}
    assert {u.ip for u in report.unknown} == {"192.0.2.11", "192.0.2.12"}

    from app.exporters.xlsx import to_xlsx

    wb = load_workbook(io.BytesIO(to_xlsx(nw.export_r11(report, "04/12/2026 12:00"))))
    assert wb["Δίκτυο"].max_row == 3 and wb["Άγνωστες συσκευές"].max_row == 3
    criteria = {r[0].value: r[1].value for r in wb["Κριτήρια"].iter_rows()}
    assert criteria["Τελευταία σάρωση"].startswith("02/12/2026")
    other = ls.create_location(session, {"official_name": "ΑΙΘΟΥΣΑ ΧΩΡΙΣ ΔΙΚΤΥΟ"})
    empty = nw.build_r11(session, other.id)
    assert empty.rows == [] and empty.unknown  # η σάρωση δεν έχει χώρο → φαίνεται παντού


def test_migration_0010(tmp_path: Path) -> None:
    from sqlalchemy import inspect

    from app.db.session import make_engine
    from app.services.schema import upgrade_schema

    db = tmp_path / "m.db"
    upgrade_schema(db, "0009")
    upgrade_schema(db)
    engine = make_engine(db)
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("lan_scan_row")}
    engine.dispose()
    assert {"scan_id", "ip", "mac", "hostname", "vendor", "matched_asset_id", "match"} <= cols


# ── web ──


def test_web_network_flow(web: TestClient, web_db: Session) -> None:
    """FR-TEC-05: ανέβασμα, προεπισκόπηση, εφαρμογή, R11, εξαγωγές, διαγραφή."""
    lab = location_id(web_db, LAB)
    asset = web_db.scalar(
        select(Asset)
        .where(Asset.location_id == lab, Asset.parent_asset_id.is_(None))
        .order_by(Asset.id)
    )
    assert asset is not None
    page = web.get("/lab/network")
    assert page.status_code == 200 and "Εισαγωγή σάρωσης δικτύου" in page.text
    token = csrf(web, "/lab/network")
    r = web.post(
        "/lab/network/upload",
        data={"csrf_token": token},
        files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert r.status_code == 422 and "δεν διαβάστηκε" in r.text
    r = web.post(
        "/lab/network/upload",
        data={"csrf_token": token, "location": str(lab), "scanned_on": "2026-12-03"},
        files={"file": ("aips.csv", AIPS, "text/csv")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    url = r.headers["location"]
    preview = web.get(url).text
    assert "CSV: 2 συσκευές. Αγνοήθηκαν 1 γραμμές." in preview
    assert "Άγνωστες συσκευές (2)" in preview and "Προεπισκόπηση" in preview
    assert ' style="' not in preview and "onclick" not in preview
    scan = web_db.scalar(select(LanScan).order_by(LanScan.id.desc()))
    assert scan is not None
    row = next(x for x in scan.rows if x.mac)
    r = web.post(
        url + "/apply",
        data={"csrf_token": token, f"code_{row.id}": asset.code},
        follow_redirects=False,
    )
    done = web.get(r.headers["location"]).text
    assert "Ενημερώθηκαν 1 είδη (3 αλλαγές, 1 χειροκίνητες συνδέσεις)." in done
    web_db.expire_all()
    fresh = web_db.get(Asset, asset.id)
    assert fresh is not None and fresh.mac == "00:11:22:33:44:03" and fresh.hostname == "lab-pc-03"

    net = web.get(f"/lab/network?loc={lab}").text
    assert asset.code in net and "00:11:22:33:44:03" in net and "03/12/2026" in net
    x = web.get(f"/lab/network.xlsx?loc={lab}")
    assert x.status_code == 200 and "diktyo" in x.headers["content-disposition"]
    assert web.get("/lab/network.csv").status_code == 200
    assert 'href="/lab/network"' in web.get("/reports").text
    card = web.get(f"/assets/{asset.code}").text
    assert "MAC: — → 00:11:22:33:44:03" in card

    r = web.post(url + "/delete", data={"csrf_token": token}, follow_redirects=False)
    assert r.headers["location"] == "/lab/network"
    assert web.get(url).status_code == 404
