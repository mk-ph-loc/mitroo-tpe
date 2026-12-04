"""Importer σάρωσης δικτύου (M6-T05, FR-TEC-05).

Μορφές (αναγνωρίζονται από το περιεχόμενο, όχι από την κατάληξη):
- **nmap XML** (`nmap -sn <δίκτυο>/24 -oX scan.xml`)
- **arp-scan** (`sudo arp-scan -l`: IP ⇥ MAC ⇥ κατασκευαστής)
- **dnsmasq leases** (`λήξη MAC IP hostname clientid`)
- **CSV** με κεφαλίδες: Advanced IP Scanner, Angry IP Scanner, NetAlertX, DHCP leases routers κ.ά.
  (αναγνώριση στηλών από ελληνικά/αγγλικά συνώνυμα, διαχωριστικό `;` `,` ή tab)

Κανόνες: κανονικοποίηση MAC/IP· διευθύνσεις `.0`/`.255` (δικτύου/broadcast σε /24)
απορρίπτονται· HTML entities αποκωδικοποιούνται· όνομα = IP → χωρίς hostname· «Dead» →
`alive=False`· διπλές συσκευές (ίδια MAC, αλλιώς ίδια IP) συγχωνεύονται.
Καθαρό — χωρίς DB.
"""

from __future__ import annotations

import csv
import html
import io
import ipaddress
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from app.domain.fields import FieldError, normalize_hostname, normalize_ip, normalize_mac
from app.domain.text import search_key

MAX_ROWS = 4096


class ScanParseError(ValueError):
    pass


@dataclass
class ScanRow:
    ip: str | None
    mac: str | None
    hostname: str | None = None
    vendor: str | None = None
    alive: bool | None = None  # None = άγνωστο
    comment: str | None = None

    @property
    def key(self) -> str:
        return self.mac or self.ip or self.hostname or ""


@dataclass
class ParsedScan:
    source: str  # nmap | arp-scan | dnsmasq | csv
    rows: list[ScanRow]
    skipped: list[str] = field(default_factory=list)  # γραμμές/λόγοι που αγνοήθηκαν

    @property
    def label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)


SOURCE_LABELS = {
    "nmap": "nmap XML",
    "arp-scan": "arp-scan",
    "dnsmasq": "DHCP leases (dnsmasq)",
    "csv": "CSV",
}

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}$")

# Συνώνυμα κεφαλίδων CSV (συγκρίνονται με search_key — πεζά, χωρίς τόνους· τελικό ς → σ).
COLUMNS: dict[str, tuple[str, ...]] = {
    "ip": (
        "ip",
        "ip address",
        "ipv4",
        "ipv4 address",
        "last ip",
        "address",
        "διευθυνση ip",
        "διευθυνση",
        "ip διευθυνση",
    ),
    "mac": (
        "mac",
        "mac address",
        "mac addr",
        "hardware address",
        "διευθυνση mac",
        "φυσικη διευθυνση",
    ),
    "hostname": (
        "hostname",
        "host name",
        "name",
        "device name",
        "client name",
        "computer name",
        "ονομα",
        "ονομα κεντρικου υπολογιστη",
        "ονομα συσκευησ",
    ),
    "vendor": ("vendor", "manufacturer", "mac vendor", "κατασκευαστησ", "προμηθευτησ"),
    "status": ("status", "state", "ping", "κατασταση"),
    "comment": ("comments", "comment", "σχολια", "σχολιο", "notes"),
}
_DEAD = {"dead", "down", "offline", "off", "νεκρο", "εκτοσ συνδεσησ", "ανενεργο"}
_ALIVE = {"alive", "up", "online", "on", "ενεργο", "συνδεδεμενο"}


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = html.unescape(value).strip().strip('"').strip()
    return text or None


def _mac(value: str | None) -> str | None:
    try:
        return normalize_mac(_clean(value))
    except FieldError:
        return None


def _ip(value: str | None) -> str | None:
    try:
        return normalize_ip(_clean(value))
    except FieldError:
        return None


def _hostname(value: str | None, ip: str | None) -> str | None:
    """Hostname κατά RFC 1123 (πεζά)· όνομα που είναι η ίδια η IP ή άκυρο → None."""
    text = _clean(value)
    if not text or text == ip:
        return None
    text = text.split()[0].rstrip(".")
    try:
        return normalize_hostname(text)
    except FieldError:
        return None


def _status(value: str | None) -> bool | None:
    key = search_key(_clean(value) or "")
    if key in _DEAD:
        return False
    if key in _ALIVE:
        return True
    return None


def _network_or_broadcast(ip: str | None) -> bool:
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.version == 4 and int(addr) & 0xFF in (0, 255)


# ── μορφές ──


def _parse_nmap(text: str) -> list[ScanRow]:
    if "<!ENTITY" in text or "<!entity" in text:
        raise ScanParseError("Το XML περιέχει δηλώσεις οντοτήτων — δεν γίνεται δεκτό.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ScanParseError(f"Μη έγκυρο XML: {exc}") from None
    rows: list[ScanRow] = []
    for host in root.iter("host"):
        state = host.find("status")
        ip = mac = vendor = None
        for addr in host.findall("address"):
            kind = addr.get("addrtype")
            if kind in ("ipv4", "ipv6") and ip is None:
                ip = _ip(addr.get("addr"))
            elif kind == "mac":
                mac = _mac(addr.get("addr"))
                vendor = _clean(addr.get("vendor"))
        names = host.find("hostnames")
        hostname = None
        if names is not None:
            first = names.find("hostname")
            hostname = _hostname(first.get("name") if first is not None else None, ip)
        alive = None if state is None else state.get("state") == "up"
        rows.append(ScanRow(ip, mac, hostname, vendor, alive))
    return rows


def _parse_lines(text: str) -> tuple[str, list[ScanRow]] | None:
    """arp-scan ή dnsmasq leases· None αν δεν μοιάζει με κανένα από τα δύο."""
    arp: list[ScanRow] = []
    leases: list[ScanRow] = []
    for line in text.splitlines():
        parts = line.split("\t") if "\t" in line else line.split()
        parts = [p for p in (x.strip() for x in parts) if p]
        if len(parts) >= 2 and _ip(parts[0]) and _MAC_RE.match(parts[1]):
            vendor = " ".join(parts[2:]) if len(parts) > 2 else None
            arp.append(ScanRow(_ip(parts[0]), _mac(parts[1]), None, _clean(vendor), True))
        elif len(parts) >= 4 and parts[0].isdigit() and _MAC_RE.match(parts[1]) and _ip(parts[2]):
            ip = _ip(parts[2])
            name = None if parts[3] == "*" else parts[3]
            leases.append(ScanRow(ip, _mac(parts[1]), _hostname(name, ip), None, None))
    if arp and len(arp) >= len(leases):
        return "arp-scan", arp
    if leases:
        return "dnsmasq", leases
    return None


def _find_column(headers: list[str], name: str) -> int | None:
    keys = [search_key(h) for h in headers]
    for synonym in COLUMNS[name]:
        if synonym in keys:
            return keys.index(synonym)
    return None


def _parse_csv(text: str) -> list[ScanRow]:
    header = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(";,\t", key=header.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    table = [row for row in reader if any(cell.strip() for cell in row)]
    if not table:
        raise ScanParseError("Το αρχείο είναι κενό.")
    headers = [h.strip() for h in table[0]]
    cols = {name: _find_column(headers, name) for name in COLUMNS}
    if cols["ip"] is None and cols["mac"] is None:
        raise ScanParseError(
            "Δεν βρέθηκε στήλη IP ή MAC. Υποστηρίζονται CSV από Advanced IP Scanner, Angry IP "
            "Scanner, NetAlertX, DHCP leases, καθώς και nmap XML και arp-scan."
        )

    def cell(row: list[str], name: str) -> str | None:
        idx = cols[name]
        return row[idx] if idx is not None and idx < len(row) else None

    rows: list[ScanRow] = []
    for row in table[1:]:
        ip = _ip(cell(row, "ip"))
        rows.append(
            ScanRow(
                ip=ip,
                mac=_mac(cell(row, "mac")),
                hostname=_hostname(cell(row, "hostname"), ip),
                vendor=_clean(cell(row, "vendor")),
                alive=_status(cell(row, "status")),
                comment=_clean(cell(row, "comment")),
            )
        )
    return rows


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    return data.decode("cp1253", errors="replace")


def _merge(rows: list[ScanRow]) -> tuple[list[ScanRow], list[str]]:
    """Αφαιρεί άκυρες/διπλές γραμμές· η «ζωντανή» εκδοχή υπερισχύει."""
    skipped: list[str] = []
    merged: dict[str, ScanRow] = {}
    for row in rows:
        if not row.ip and not row.mac:
            skipped.append("γραμμή χωρίς IP και MAC")
            continue
        if _network_or_broadcast(row.ip):
            skipped.append(f"{row.ip}: διεύθυνση δικτύου/broadcast")
            continue
        key = row.key
        old = merged.get(key)
        if old is None:
            merged[key] = row
            continue
        if row.alive and not old.alive:
            old.alive, old.ip = True, row.ip or old.ip
        old.hostname = old.hostname or row.hostname
        old.vendor = old.vendor or row.vendor
        old.comment = old.comment or row.comment
    result = list(merged.values())
    if len(result) > MAX_ROWS:
        raise ScanParseError(f"Πάρα πολλές συσκευές (πάνω από {MAX_ROWS}).")

    def sort_ip(r: ScanRow) -> tuple[int, int, str]:
        try:
            addr = ipaddress.ip_address(r.ip or "")
            return (0, int(addr), "")
        except ValueError:
            return (1, 0, r.mac or "")

    result.sort(key=sort_ip)
    return result, skipped


def parse_scan(data: bytes) -> ParsedScan:
    """Αναγνωρίζει τη μορφή από το περιεχόμενο και επιστρέφει τις συσκευές."""
    text = _decode(data).replace("\r\n", "\n")
    stripped = text.lstrip()
    if not stripped:
        raise ScanParseError("Το αρχείο είναι κενό.")
    if stripped.startswith("<?xml") or stripped.startswith("<nmaprun"):
        source, rows = "nmap", _parse_nmap(stripped)
    elif (lines := _parse_lines(text)) is not None:
        source, rows = lines
    else:
        source, rows = "csv", _parse_csv(text)
    merged, skipped = _merge(rows)
    if not merged:
        raise ScanParseError("Δεν βρέθηκε καμία συσκευή με IP ή MAC.")
    return ParsedScan(source, merged, skipped)
