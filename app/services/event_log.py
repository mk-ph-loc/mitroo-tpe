"""Βιβλίο Συμβάντων (M6-T02, FR-TEC-02, αναφορά R09).

Ενιαία χρονολογική προβολή:
- των **γεγονότων ειδών** (`event`: μετακινήσεις, καταστάσεις, νέα είδη, επεξεργασίες,
  καμπάνιες, εισαγωγές απογραφής) και
- των **βλαβών** (`ticket`: άνοιγμα + κάθε σημείωση/αλλαγή κατάστασης του `ticket_note`) και
- των **ολοκληρώσεων συντήρησης** (`maintenance_log`, M6-T03).

Τα events τύπου `ticket` (αντίγραφο της βλάβης στο ιστορικό του είδους) **παραλείπονται** —
η βλάβη εμφανίζεται μία φορά, από τους δικούς της πίνακες, με όλες τις σημειώσεις.

Χώρος γραμμής: για μετακίνηση ο νέος χώρος (το φίλτρο χώρου πιάνει και τον παλιό)· για τα
άλλα γεγονότα ο χώρος του είδους **εκείνη τη στιγμή**, που βρίσκεται από τις μετακινήσεις
(ο «από» χώρος της πρώτης μετακίνησης μετά το γεγονός, αλλιώς ο τρέχων)· για βλάβη ο χώρος
που καταγράφηκε στο άνοιγμα.
Τίποτα δεν αποθηκεύεται — η αναφορά υπολογίζεται από το ιστορικό.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, Event, Location, Ticket
from app.domain.enums import EventOrigin, EventType, TicketHandler, TicketStatus
from app.domain.fields import FieldError, parse_date
from app.domain.text import search_key
from app.domain.tickets import format_cost
from app.exporters.table import Cell, Column, Export, Sheet

DISPLAY_LIMIT = 2000
Q_MAX = 100

# Ομάδες τύπων (φίλτρο «Τύπος»), με τη σειρά εμφάνισης.
KINDS: dict[str, str] = {
    "ticket": "Βλάβες",
    "maintenance": "Συντήρηση",
    "moved": "Μετακινήσεις",
    "status": "Αλλαγές κατάστασης",
    "created": "Νέα είδη",
    "edited": "Επεξεργασία στοιχείων",
    "campaign": "Καμπάνιες απογραφής",
    "import": "Εισαγωγές απογραφής",
    "other": "Άλλα",
}
# Οι εισαγωγές απογραφής είναι εκατοντάδες γραμμές ανά οριστικοποίηση — εκτός από προεπιλογή.
DEFAULT_KINDS = tuple(k for k in KINDS if k != "import")

_TYPE_KIND = {
    EventType.MOVED.value: "moved",
    EventType.STATUS.value: "status",
    EventType.CREATED.value: "created",
    EventType.EDITED.value: "edited",
    EventType.KT_LINKED.value: "edited",
    EventType.NOTE.value: "edited",
    EventType.FOUND.value: "campaign",
    EventType.MISSING.value: "campaign",
    EventType.IMPORTED.value: "import",
}


def event_kind(event: Event) -> str | None:
    """Ομάδα ενός event· `None` = δεν μπαίνει στο βιβλίο (τα `ticket` έρχονται από τη βλάβη)."""
    if event.type == EventType.TICKET.value:
        return None
    if event.origin == EventOrigin.IMPORT.value:
        return "import"
    return _TYPE_KIND.get(event.type, "other")


def school_year_start(today: date) -> date:
    """1η Σεπτεμβρίου του τρέχοντος σχολικού έτους."""
    return date(today.year if today.month >= 9 else today.year - 1, 9, 1)


@dataclass
class LogFilters:
    """Φίλτρα: περίοδος (τοπικές ημερομηνίες, συμπεριλαμβανόμενες), χώρος, τύποι, κείμενο."""

    date_from: date | None = None
    date_to: date | None = None
    location_id: int | None = None
    kinds: list[str] = field(default_factory=lambda: list(DEFAULT_KINDS))
    q: str = ""
    newest_first: bool = False
    errors: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_query(cls, params: Any, today: date) -> LogFilters:
        """Από το query string. Χωρίς `from` → αρχή σχολικού έτους· `from=` κενό → χωρίς όριο."""
        errors: dict[str, str] = {}

        def _date(name: str, default: date | None) -> date | None:
            if name not in params:
                return default
            raw = str(params.get(name) or "").strip()
            if not raw:
                return None
            try:
                return parse_date(raw)
            except FieldError as exc:
                errors[name] = str(exc)
                return default

        date_from = _date("from", school_year_start(today))
        date_to = _date("to", None)
        if date_from and date_to and date_from > date_to:
            errors["to"] = "Η λήξη είναι πριν από την έναρξη."
            date_to = None
        getlist = getattr(params, "getlist", None)
        raw_kinds = getlist("kind") if getlist else params.get("kind", [])
        if isinstance(raw_kinds, str):
            raw_kinds = [raw_kinds]
        kinds = [k for k in KINDS if k in raw_kinds] if raw_kinds else list(DEFAULT_KINDS)
        loc = str(params.get("loc") or "")
        return cls(
            date_from=date_from,
            date_to=date_to,
            location_id=int(loc) if loc.isdigit() else None,
            kinds=kinds,
            q=str(params.get("q") or "").strip()[:Q_MAX],
            newest_first=params.get("order") == "desc",
            errors=errors,
        )

    def bounds(self, tz: str) -> tuple[datetime | None, datetime | None]:
        """Περίοδος σε UTC: [αρχή ημέρας `from`, αρχή της επόμενης από το `to`)."""
        zone = ZoneInfo(tz)
        start = (
            datetime.combine(self.date_from, time.min, zone).astimezone(UTC)
            if self.date_from
            else None
        )
        end = (
            datetime.combine(self.date_to + timedelta(days=1), time.min, zone).astimezone(UTC)
            if self.date_to
            else None
        )
        return start, end

    def query_string(self) -> str:
        """Για τους συνδέσμους XLSX/CSV — αναπαράγει ακριβώς τα ίδια φίλτρα."""
        items: list[tuple[str, str]] = [
            ("from", self.date_from.isoformat() if self.date_from else ""),
            ("to", self.date_to.isoformat() if self.date_to else ""),
        ]
        if self.location_id:
            items.append(("loc", str(self.location_id)))
        items += [("kind", k) for k in self.kinds]
        if self.q:
            items.append(("q", self.q))
        if self.newest_first:
            items.append(("order", "desc"))
        return urlencode(items)

    def period_label(self) -> str:
        start = f"{self.date_from:%d/%m/%Y}" if self.date_from else "αρχή"
        end = f"{self.date_to:%d/%m/%Y}" if self.date_to else "σήμερα"
        return f"{start} – {end}"


@dataclass(frozen=True)
class LogEntry:
    ts: datetime  # aware UTC
    kind: str
    title: str
    detail: str
    asset: Asset | None = None
    ticket: Ticket | None = None
    location: Location | None = None
    seat: str = ""
    origin: str = ""
    location_ids: frozenset[int] = frozenset()  # για το φίλτρο χώρου (μετακίνηση: από + προς)
    subject: str = ""  # αντικείμενο όταν δεν είναι είδος ή βλάβη (π.χ. «Όλα: Η/Υ»)

    @property
    def code(self) -> str:
        return self.asset.code if self.asset is not None else ""

    @property
    def what(self) -> str:
        """Αντικείμενο της γραμμής σε απλό κείμενο (εξαγωγή)."""
        if self.asset is not None:
            return f"{self.asset.code} {self.asset.description}"
        if self.subject:
            return self.subject
        if self.ticket is not None:
            if self.ticket.seat is not None:
                return f"Θέση {self.ticket.seat.label}"
            return "Ολόκληρος ο χώρος" if self.ticket.location else "Γενικό αίτημα"
        return ""

    @property
    def location_name(self) -> str:
        if self.location is None:
            return ""
        name = self.location.display_name or self.location.official_name
        return f"{name} · {self.seat}" if self.seat else name

    @property
    def kind_label(self) -> str:
        return KINDS[self.kind]


@dataclass
class EventLog:
    filters: LogFilters
    entries: list[LogEntry]
    counts: dict[str, int]
    location: Location | None = None

    @property
    def shown(self) -> list[LogEntry]:
        return self.entries[:DISPLAY_LIMIT]

    @property
    def truncated(self) -> bool:
        return len(self.entries) > DISPLAY_LIMIT

    def criteria(self) -> list[tuple[str, str]]:
        kinds = (
            "όλοι"
            if len(self.filters.kinds) == len(KINDS)
            else ", ".join(KINDS[k] for k in self.filters.kinds)
        )
        rows = [
            ("Περίοδος", self.filters.period_label()),
            ("Χώρος", self.location.official_name if self.location else "όλοι"),
            ("Τύποι", kinds),
        ]
        if self.filters.q:
            rows.append(("Αναζήτηση", self.filters.q))
        rows.append(("Συμβάντα", str(len(self.entries))))
        return rows


# ── Συλλογή ──


def _status_label(value: str | None) -> str:
    if value in TicketStatus.values():
        return TicketStatus(value).label
    return value or "—"


def _moves(session: Session, asset_ids: set[int]) -> dict[int, list[tuple[datetime, Any, Any]]]:
    """Όλες οι μετακινήσεις των ειδών (όχι μόνο της περιόδου): (ts, από, προς) ανά είδος."""
    moves: dict[int, list[tuple[datetime, Any, Any]]] = {}
    if not asset_ids:
        return moves
    stmt = (
        select(Event)
        .where(Event.type == EventType.MOVED.value, Event.asset_id.in_(asset_ids))
        .order_by(Event.ts, Event.id)
    )
    for ev in session.scalars(stmt):
        data = ev.data_json or {}
        if isinstance(data.get("to"), dict):
            before = (data.get("from") or {}).get("location_id")
            moves.setdefault(ev.asset_id, []).append((ev.ts, before, data["to"].get("location_id")))
    return moves


def _location_at(asset: Asset, ts: datetime, moves: list[tuple[datetime, Any, Any]]) -> Any:
    """Χώρος (id) του είδους τη στιγμή `ts`."""
    for move_ts, before, _after in moves:
        if move_ts > ts:
            return before
    return asset.location_id


def _event_entries(
    session: Session, start: datetime | None, end: datetime | None, kinds: set[str]
) -> list[LogEntry]:
    from app.services.assets import describe_event

    stmt = select(Event).where(Event.type != EventType.TICKET.value)
    if "import" not in kinds:
        stmt = stmt.where(
            Event.origin != EventOrigin.IMPORT.value, Event.type != EventType.IMPORTED.value
        )
    if start is not None:
        stmt = stmt.where(Event.ts >= start)
    if end is not None:
        stmt = stmt.where(Event.ts < end)
    stmt = stmt.order_by(Event.ts, Event.id).options(
        selectinload(Event.asset).selectinload(Asset.location),
        selectinload(Event.asset).selectinload(Asset.seat),
    )
    events = [ev for ev in session.scalars(stmt) if event_kind(ev) in kinds]
    moves = _moves(session, {ev.asset_id for ev in events})
    cache: dict[int, Location | None] = {}

    def location(loc_id: Any) -> Location | None:
        if not isinstance(loc_id, int):
            return None
        if loc_id not in cache:
            cache[loc_id] = session.get(Location, loc_id)
        return cache[loc_id]

    entries: list[LogEntry] = []
    for ev in events:
        kind = event_kind(ev)
        assert kind is not None
        asset = ev.asset
        data = ev.data_json or {}
        if ev.type == EventType.MOVED.value and isinstance(data.get("to"), dict):
            loc_id = data["to"].get("location_id")
            ids = {(data.get("from") or {}).get("location_id"), loc_id}
        else:
            loc_id = _location_at(asset, ev.ts, moves.get(asset.id, []))
            ids = {loc_id}
        # Η θέση είναι μόνο η τρέχουσα — δείχνεται όταν ο χώρος είναι ο σημερινός.
        seat = asset.seat.label if asset.seat is not None and loc_id == asset.location_id else ""
        entries.append(
            LogEntry(
                ts=ev.ts,
                kind=kind,
                title=EventType(ev.type).label if ev.type in EventType.values() else ev.type,
                detail=describe_event(session, ev),
                asset=asset,
                location=location(loc_id),
                seat=seat,
                origin=EventOrigin(ev.origin).label if ev.origin in EventOrigin.values() else "",
                location_ids=frozenset(i for i in ids if isinstance(i, int)),
            )
        )
    return entries


def _ticket_entries(
    session: Session, start: datetime | None, end: datetime | None
) -> list[LogEntry]:
    def in_range(ts: datetime) -> bool:
        return (start is None or ts >= start) and (end is None or ts < end)

    stmt = select(Ticket).options(
        selectinload(Ticket.notes),
        selectinload(Ticket.asset),
        selectinload(Ticket.seat),
        selectinload(Ticket.location),
    )
    if end is not None:
        stmt = stmt.where(Ticket.opened_at < end)
    entries: list[LogEntry] = []
    for t in session.scalars(stmt):
        common: dict[str, Any] = {
            "kind": "ticket",
            "asset": t.asset,
            "ticket": t,
            "location": t.location,
            "seat": t.seat.label if t.seat is not None else "",
            "origin": TicketHandler(t.handler).label,
            "location_ids": frozenset({t.location_id} if t.location_id else ()),
        }
        if in_range(t.opened_at):
            detail = f"«{t.title}»"
            if t.description:
                detail += f" — {t.description}"
            if t.external_ref:
                detail += f" · αρ. αιτήματος {t.external_ref}"
            entries.append(
                LogEntry(ts=t.opened_at, title=f"Βλάβη #{t.id} — άνοιγμα", detail=detail, **common)
            )
        for note in t.notes:
            if not in_range(note.ts):
                continue
            if note.status_to:
                title = (
                    f"Βλάβη #{t.id} — {_status_label(note.status_from)} → "
                    f"{_status_label(note.status_to)}"
                )
            else:
                title = f"Βλάβη #{t.id} — σημείωση"
            parts = [f"«{t.title}»"]
            if note.text:
                parts.append(note.text)
            if note.status_to == TicketStatus.RESOLVED.value and t.cost_cents:
                parts.append(f"κόστος {format_cost(t.cost_cents)}")
            entries.append(LogEntry(ts=note.ts, title=title, detail=" · ".join(parts), **common))
    return entries


def _maintenance_entries(
    session: Session, start: datetime | None, end: datetime | None
) -> list[LogEntry]:
    from app.services.maintenance import logs_between, target_label

    entries: list[LogEntry] = []
    for log in logs_between(session, start, end):
        task = log.task
        location = task.location or (task.asset.location if task.asset else None)
        entries.append(
            LogEntry(
                ts=log.done_at,
                kind="maintenance",
                title=f"Συντήρηση: {task.title}",
                detail=log.note or "",
                asset=task.asset,
                location=location,
                origin="Πρόγραμμα συντήρησης",
                location_ids=frozenset({location.id} if location else ()),
                subject="" if task.asset else target_label(task),
            )
        )
    return entries


def _matches(entry: LogEntry, key: str) -> bool:
    hay = " ".join(
        filter(
            None,
            [
                entry.code,
                entry.asset.description if entry.asset else None,
                entry.ticket.external_ref if entry.ticket else None,
                entry.title,
                entry.detail,
                entry.location_name,
                entry.subject,
            ],
        )
    )
    return key in search_key(hay)


def build_log(session: Session, filters: LogFilters, tz: str) -> EventLog:
    """FR-TEC-02: όλα τα συμβάντα της περιόδου με χρονολογική σειρά."""
    start, end = filters.bounds(tz)
    kinds = set(filters.kinds)
    entries: list[LogEntry] = []
    if kinds - {"ticket", "maintenance"}:
        entries += _event_entries(session, start, end, kinds)
    if "ticket" in kinds:
        entries += _ticket_entries(session, start, end)
    if "maintenance" in kinds:
        entries += _maintenance_entries(session, start, end)
    if filters.location_id:
        entries = [e for e in entries if filters.location_id in e.location_ids]
    if filters.q:
        key = search_key(filters.q)
        entries = [e for e in entries if _matches(e, key)]
    entries.sort(key=lambda e: e.ts, reverse=filters.newest_first)
    counts = Counter(e.kind for e in entries)
    location = session.get(Location, filters.location_id) if filters.location_id else None
    return EventLog(
        filters=filters,
        entries=entries,
        counts={k: counts[k] for k in KINDS if counts[k]},
        location=location,
    )


def local_day(entry: LogEntry, tz: str) -> date:
    return entry.ts.astimezone(ZoneInfo(tz)).date()


def export_log(log: EventLog, generated_at: str, tz: str) -> Export:
    """R09 σε XLSX/CSV: όλες οι γραμμές (χωρίς το όριο εμφάνισης)."""
    zone = ZoneInfo(tz)
    rows: list[list[Cell]] = [
        [
            e.ts.astimezone(zone).replace(tzinfo=None),
            e.kind_label,
            e.title,
            e.code,
            e.what,
            e.location_name,
            e.detail,
            e.origin,
        ]
        for e in log.entries
    ]
    main = Sheet(
        "Βιβλίο Συμβάντων",
        [
            Column("Ημερομηνία", 17, "date"),
            Column("Τύπος", 20),
            Column("Συμβάν", 32),
            Column("Κωδικός", 12),
            Column("Αφορά", 40),
            Column("Χώρος", 28),
            Column("Λεπτομέρειες", 60),
            Column("Προέλευση / φορέας", 18),
        ],
        rows,
    )
    summary = Sheet(
        "Ανά τύπο",
        [Column("Τύπος", 28), Column("Συμβάντα", 10, "int")],
        [[KINDS[k], n] for k, n in log.counts.items()],
    )
    return Export(main, [summary], [("Εξαγωγή", generated_at), *log.criteria()])
