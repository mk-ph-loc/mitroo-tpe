"""Βλάβες/αιτήματα τεχνικής υποστήριξης (M6-T01, FR-TEC-01).

Μια βλάβη αφορά **είδος** (κρατά και τον χώρο/θέση του τη στιγμή του ανοίγματος), **θέση**
εργαστηρίου, **χώρο**, ή κανένα (γενικό αίτημα). Κάθε αλλαγή γράφει `audit_log` (entity
`ticket`)· οι αλλαγές κατάστασης και οι σημειώσεις γράφονται και στο χρονολόγιο της βλάβης
(`ticket_note`). Όταν υπάρχει είδος, γράφεται και `event` τύπου `ticket` στο ιστορικό του.
Η κατάσταση του είδους (Με βλάβη / Σε επισκευή / Λειτουργικό) αλλάζει **μόνο αν το ζητήσει ο
χρήστης**, μέσω του `asset_actions.change_status` (δικό του event `status` + audit).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, AuditLog, Event, Location, Seat, Ticket, TicketNote
from app.domain.enums import (
    AssetStatus,
    EventOrigin,
    EventType,
    TicketHandler,
    TicketPriority,
    TicketStatus,
)
from app.domain.fields import FieldError, multiline_text, optional_text
from app.domain.text import search_key
from app.domain.tickets import ACTIVE, can_transition, format_cost, parse_cost
from app.services import asset_actions

TITLE_MAX = 200
TEXT_MAX = 5000
REF_MAX = 100
NOTE_MAX = 2000
LIST_LIMIT = 500

LABELS = {
    "title": "Τίτλος",
    "description": "Περιγραφή",
    "priority": "Προτεραιότητα",
    "handler": "Φορέας",
    "external_ref": "Αρ. αιτήματος",
    "cost": "Κόστος",
    "resolution": "Επίλυση",
    "note": "Σημείωση",
    "asset_status": "Κατάσταση είδους",
}
EDIT_FIELDS = ("title", "description", "priority", "handler", "external_ref", "cost")


class TicketError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Target:
    """Σε τι αφορά η βλάβη· `None` παντού = γενικό αίτημα."""

    asset: Asset | None = None
    seat: Seat | None = None
    location: Location | None = None

    @property
    def label(self) -> str:
        if self.asset is not None:
            return f"{self.asset.code} {self.asset.description}"
        if self.seat is not None:
            return f"Θέση {self.seat.label} · {self.seat.location.official_name}"
        if self.location is not None:
            return self.location.official_name
        return "Γενικό αίτημα"


def _audit(session: Session, ticket: Ticket, action: str, **data: Any) -> None:
    session.add(AuditLog(entity="ticket", entity_id=str(ticket.id), action=action, **data))


def _asset_event(ticket: Ticket, action: str, **data: Any) -> None:
    if ticket.asset is None:
        return
    ticket.asset.events.append(
        Event(
            type=EventType.TICKET,
            origin=EventOrigin.UI,
            data_json={"ticket": ticket.id, "action": action, "title": ticket.title, **data},
        )
    )


def _choice(value: str | None, allowed: tuple[str, ...], field_name: str) -> str:
    if value not in allowed:
        raise TicketError(f"{LABELS[field_name]}: μη έγκυρη τιμή.", field_name)
    return value


def _text(form: Mapping[str, str], name: str, max_len: int, multiline: bool = False) -> str | None:
    try:
        if multiline:
            return multiline_text(form.get(name), max_len)
        return optional_text(form.get(name), max_len)
    except FieldError as exc:
        raise TicketError(f"{LABELS[name]}: {exc}", name) from None


def _cost(form: Mapping[str, str]) -> int | None:
    try:
        return parse_cost(form.get("cost"))
    except ValueError as exc:
        raise TicketError(f"{LABELS['cost']}: {exc}", "cost") from None


def _asset_status(form: Mapping[str, str]) -> str | None:
    value = (form.get("asset_status") or "").strip()
    if not value:
        return None
    return _choice(value, AssetStatus.values(), "asset_status")


def parse_fields(form: Mapping[str, str]) -> dict[str, Any]:
    """Επικύρωση των επεξεργάσιμων πεδίων· σφάλμα → `TicketError` με το πεδίο."""
    title = _text(form, "title", TITLE_MAX)
    if not title:
        raise TicketError("Ο τίτλος είναι υποχρεωτικός.", "title")
    return {
        "title": title,
        "description": _text(form, "description", TEXT_MAX, multiline=True),
        "priority": _choice(
            form.get("priority") or TicketPriority.NORMAL.value,
            TicketPriority.values(),
            "priority",
        ),
        "handler": _choice(
            form.get("handler") or TicketHandler.SELF.value, TicketHandler.values(), "handler"
        ),
        "external_ref": _text(form, "external_ref", REF_MAX),
        "cost_cents": _cost(form),
    }


def resolve_target(
    session: Session,
    asset_code: str | None = None,
    seat_id: int | None = None,
    location_id: int | None = None,
) -> Target:
    """Από τις παραμέτρους της φόρμας (`asset`, `seat`, `location`) στο αντικείμενο."""
    from app.services.assets import normalize_code

    if asset_code:
        code = normalize_code(asset_code)
        asset = (
            session.scalar(
                select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code))
            )
            if code
            else None
        )
        if asset is None:
            raise TicketError("Άγνωστος κωδικός είδους.", "asset")
        return Target(asset, asset.seat, asset.location)
    if seat_id:
        seat = session.get(Seat, seat_id)
        if seat is None:
            raise TicketError("Άγνωστη θέση.", "seat")
        return Target(None, seat, seat.location)
    if location_id:
        location = session.get(Location, location_id)
        if location is None:
            raise TicketError("Άγνωστος χώρος.", "location")
        return Target(None, None, location)
    return Target()


def create_ticket(session: Session, target: Target, form: Mapping[str, str]) -> Ticket:
    """FR-TEC-01: νέα βλάβη· προαιρετικά αλλάζει και την κατάσταση του είδους."""
    values = parse_fields(form)
    asset_status = _asset_status(form) if target.asset is not None else None
    ticket = Ticket(
        asset=target.asset,
        seat=target.seat,
        location=target.location,
        status=TicketStatus.OPEN.value,
        **values,
    )
    session.add(ticket)
    session.flush()
    _audit(
        session,
        ticket,
        "create",
        after_json={
            **{k: v for k, v in values.items() if v is not None},
            "target": target.label,
        },
    )
    _asset_event(ticket, "opened")
    if asset_status and target.asset is not None:
        asset_actions.change_status(session, [target.asset], asset_status, f"Βλάβη #{ticket.id}")
    session.flush()
    return ticket


def get_ticket(session: Session, ticket_id: int) -> Ticket | None:
    return session.scalar(
        select(Ticket)
        .where(Ticket.id == ticket_id)
        .options(selectinload(Ticket.notes), selectinload(Ticket.asset))
    )


def update_ticket(session: Session, ticket: Ticket, form: Mapping[str, str]) -> list[str]:
    """Επεξεργασία στοιχείων· επιστρέφει τις ετικέτες των πεδίων που άλλαξαν."""
    values = parse_fields(form)
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for name, value in values.items():
        old = getattr(ticket, name)
        if old != value:
            before[name], after[name] = old, value
            setattr(ticket, name, value)
    if not after:
        return []
    _audit(session, ticket, "update", before_json=before, after_json=after)
    session.flush()
    return [LABELS["cost" if k == "cost_cents" else k] for k in after]


def change_status(session: Session, ticket: Ticket, new: str, form: Mapping[str, str]) -> None:
    """Μετάβαση κατάστασης (`domain.tickets.TRANSITIONS`) με σημείωση στο χρονολόγιο.

    Επίλυση: `resolution` (κείμενο) και `cost` (προαιρετικά). Προαιρετικά `asset_status`.
    """
    if new not in TicketStatus.values() or not can_transition(ticket.status, new):
        raise TicketError("Η αλλαγή κατάστασης δεν επιτρέπεται.")
    note = _text(form, "note", NOTE_MAX, multiline=True)
    asset_status = _asset_status(form) if ticket.asset is not None else None
    old = ticket.status
    before: dict[str, Any] = {"status": old}
    after: dict[str, Any] = {"status": new}
    if new == TicketStatus.RESOLVED.value:
        resolution = _text(form, "resolution", TEXT_MAX, multiline=True)
        cost = _cost(form)
        if resolution is not None:
            before["resolution"], after["resolution"] = ticket.resolution, resolution
            ticket.resolution = resolution
        if cost is not None:
            before["cost_cents"], after["cost_cents"] = ticket.cost_cents, cost
            ticket.cost_cents = cost
        ticket.resolved_at = datetime.now(UTC)
        note = note or resolution
    elif new == TicketStatus.CANCELLED.value:
        ticket.resolved_at = datetime.now(UTC)
    else:
        ticket.resolved_at = None
    ticket.status = new
    ticket.notes.append(TicketNote(text=note, status_from=old, status_to=new))
    session.flush()
    _audit(session, ticket, "status", before_json=before, after_json=after)
    _asset_event(ticket, "status", **{"from": old, "to": new})
    if asset_status and ticket.asset is not None:
        asset_actions.change_status(session, [ticket.asset], asset_status, f"Βλάβη #{ticket.id}")
    session.flush()


def add_note(session: Session, ticket: Ticket, text: str | None) -> TicketNote:
    value = _text({"note": text or ""}, "note", NOTE_MAX, multiline=True)
    if not value:
        raise TicketError("Γράψτε το κείμενο της σημείωσης.", "note")
    note = TicketNote(text=value)
    ticket.notes.append(note)
    session.flush()
    _audit(session, ticket, "note", after_json={"text": value})
    return note


# ── Λίστες και μετρήσεις ──


@dataclass
class TicketFilters:
    """Φίλτρα λίστας: `statuses` κενό = όλες· προεπιλογή οι ενεργές (Ανοιχτή, Σε εξέλιξη)."""

    statuses: list[str] = field(default_factory=lambda: sorted(ACTIVE))
    location_id: int | None = None
    handler: str | None = None
    q: str = ""

    @classmethod
    def from_query(cls, params: Mapping[str, Any]) -> TicketFilters:
        scope = params.get("scope", "active")
        if scope == "all":
            statuses: list[str] = []
        elif scope in TicketStatus.values():
            statuses = [scope]
        else:
            statuses = sorted(ACTIVE)
        loc = str(params.get("location_id") or "")
        handler = params.get("handler") or None
        return cls(
            statuses=statuses,
            location_id=int(loc) if loc.isdigit() else None,
            handler=handler if handler in TicketHandler.values() else None,
            q=str(params.get("q") or "").strip()[:100],
        )

    @property
    def scope(self) -> str:
        if not self.statuses:
            return "all"
        if len(self.statuses) == 1:
            return self.statuses[0]
        return "active"


def list_tickets(session: Session, filters: TicketFilters) -> list[Ticket]:
    stmt = select(Ticket).options(
        selectinload(Ticket.asset), selectinload(Ticket.seat), selectinload(Ticket.location)
    )
    if filters.statuses:
        stmt = stmt.where(Ticket.status.in_(filters.statuses))
    if filters.location_id:
        stmt = stmt.where(Ticket.location_id == filters.location_id)
    if filters.handler:
        stmt = stmt.where(Ticket.handler == filters.handler)
    if filters.q and filters.q.isdigit():
        stmt = stmt.where(or_(Ticket.id == int(filters.q), Ticket.external_ref == filters.q))
    tickets = list(session.scalars(stmt.order_by(Ticket.opened_at.desc()).limit(LIST_LIMIT * 4)))
    if filters.q and not filters.q.isdigit():
        key = search_key(filters.q)

        def matches(t: Ticket) -> bool:
            hay = " ".join(
                filter(
                    None,
                    [
                        t.title,
                        t.description,
                        t.external_ref,
                        t.asset.code if t.asset else None,
                        t.asset.description if t.asset else None,
                    ],
                )
            )
            return key in search_key(hay)

        tickets = [t for t in tickets if matches(t)]
    priority_order = {p: i for i, p in enumerate(reversed(TicketPriority.values()))}
    status_order = {s: i for i, s in enumerate(TicketStatus.values())}
    tickets.sort(
        key=lambda t: (
            status_order[t.status],
            priority_order[t.priority] if t.status in ACTIVE else 0,
        )
    )
    return tickets[:LIST_LIMIT]


def status_counts(session: Session) -> dict[str, int]:
    counts = dict(
        session.execute(select(Ticket.status, func.count()).group_by(Ticket.status)).all()
    )
    return {s: int(counts.get(s, 0)) for s in TicketStatus.values()}


def open_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).where(Ticket.status.in_(sorted(ACTIVE)))) or 0)


def asset_tickets(session: Session, asset: Asset) -> list[Ticket]:
    return list(
        session.scalars(
            select(Ticket).where(Ticket.asset_id == asset.id).order_by(Ticket.opened_at.desc())
        )
    )


def location_open_tickets(session: Session, location: Location) -> list[Ticket]:
    return list(
        session.scalars(
            select(Ticket)
            .where(Ticket.location_id == location.id, Ticket.status.in_(sorted(ACTIVE)))
            .options(selectinload(Ticket.asset), selectinload(Ticket.seat))
            .order_by(Ticket.opened_at.desc())
        )
    )


def total_cost(tickets: list[Ticket]) -> str:
    return format_cost(sum(t.cost_cents or 0 for t in tickets))
