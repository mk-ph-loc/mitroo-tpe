"""Θέσεις και είδη πάνω στο σχεδιάγραμμα χώρου (M5-T03, FR-LOC-03).

Σημάδια («markers») έχουν οι **θέσεις** του χώρου και τα **κύρια είδη χωρίς θέση** (τα είδη
μιας θέσης φαίνονται μαζί της). Οι συντεταγμένες είναι σχετικές (0–1, αρχή πάνω αριστερά),
ώστε να μη χαλάνε όταν το σχέδιο εμφανίζεται σε άλλο μέγεθος. Η φόρμα στέλνει
`x_<key>`/`y_<key>` με `key` = `seat-<id>` ή `asset-<id>`· ο επεξεργαστής JS απλώς τα συμπληρώνει.

Αλλαγή θέσης είδους → event `edited` (πεδίο `plan`) + audit· αλλαγή θέσης εργαστηρίου → audit.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, FloorPlan, Location, Seat
from app.domain.enums import EventOrigin, EventType
from app.domain.plans import format_coord, parse_coord
from app.services.locations import LocationError, location_assets
from app.services.plans import get_plan

SEAT = "seat"
ASSET = "asset"


@dataclass(frozen=True)
class Marker:
    key: str
    kind: str
    id: int
    label: str
    detail: str
    x: float | None
    y: float | None

    @property
    def placed(self) -> bool:
        return self.x is not None and self.y is not None

    @property
    def title(self) -> str:
        if self.kind == SEAT:
            return f"Θέση {self.label}" + (f": {self.detail}" if self.detail else "")
        return f"{self.label} {self.detail}"

    @property
    def x_text(self) -> str:
        return format_coord(self.x)

    @property
    def y_text(self) -> str:
        return format_coord(self.y)


def markers(session: Session, location: Location) -> list[Marker]:
    """Θέσεις (με τη σειρά τους) και μετά τα κύρια είδη χωρίς θέση."""
    assets = location_assets(session, location)
    result = [
        Marker(
            f"{SEAT}-{s.id}",
            SEAT,
            s.id,
            s.label,
            ", ".join(a.code for a in assets if a.seat_id == s.id),
            s.plan_x,
            s.plan_y,
        )
        for s in location.seats
    ]
    result += [
        Marker(f"{ASSET}-{a.id}", ASSET, a.id, a.code, a.description, a.plan_x, a.plan_y)
        for a in assets
        if a.seat_id is None
    ]
    return result


def _pair(form: Mapping[str, str], key: str, label: str) -> tuple[float | None, float | None]:
    try:
        x, y = parse_coord(form.get(f"x_{key}")), parse_coord(form.get(f"y_{key}"))
    except ValueError as exc:
        raise LocationError(f"{label}: {exc}") from None
    if (x is None) != (y is None):
        raise LocationError(f"{label}: συμπληρώστε και τις δύο συντεταγμένες ή καμία.")
    return x, y


def _set_seat(session: Session, seat: Seat, x: float | None, y: float | None) -> bool:
    if (seat.plan_x, seat.plan_y) == (x, y):
        return False
    session.add(
        AuditLog(
            entity="seat",
            entity_id=str(seat.id),
            action="update",
            before_json={"label": seat.label, "plan": [seat.plan_x, seat.plan_y]},
            after_json={"label": seat.label, "plan": [x, y]},
        )
    )
    seat.plan_x, seat.plan_y = x, y
    return True


def _coords_text(x: float | None, y: float | None) -> str | None:
    return None if x is None or y is None else f"{format_coord(x)}, {format_coord(y)}"


def _set_asset(session: Session, asset: Asset, x: float | None, y: float | None) -> bool:
    if (asset.plan_x, asset.plan_y) == (x, y):
        return False
    before = _coords_text(asset.plan_x, asset.plan_y)
    after = _coords_text(x, y)
    asset.events.append(
        Event(
            type=EventType.EDITED,
            origin=EventOrigin.UI,
            data_json={"fields": {"plan": [before, after]}},
        )
    )
    session.add(
        AuditLog(
            entity="asset",
            entity_id=str(asset.id),
            action="update",
            before_json={"plan": before, "code": asset.code},
            after_json={"plan": after, "code": asset.code},
        )
    )
    asset.plan_x, asset.plan_y = x, y
    return True


def save_positions(session: Session, location: Location, form: Mapping[str, str]) -> int:
    """FR-LOC-03: αποθηκεύει όσα σημάδια υπάρχουν στη φόρμα· επιστρέφει πλήθος αλλαγών.

    Σημάδια που λείπουν από τη φόρμα μένουν ως έχουν· κενές τιμές = αφαίρεση από το σχέδιο.
    Πρώτα ελέγχονται όλες οι τιμές — με ένα λάθος δεν αλλάζει τίποτα.
    """
    seats = {s.id: s for s in location.seats}
    assets = {a.id: a for a in location_assets(session, location) if a.seat_id is None}
    pending: list[tuple[Seat | Asset, float | None, float | None]] = []
    for marker in markers(session, location):
        if f"x_{marker.key}" not in form and f"y_{marker.key}" not in form:
            continue
        x, y = _pair(form, marker.key, marker.label)
        target: Seat | Asset = seats[marker.id] if marker.kind == SEAT else assets[marker.id]
        pending.append((target, x, y))
    changed = 0
    for target, x, y in pending:
        if isinstance(target, Seat):
            changed += _set_seat(session, target, x, y)
        else:
            changed += _set_asset(session, target, x, y)
    session.flush()
    return changed


def clear_positions(session: Session, location: Location) -> int:
    """Αφαιρεί όλα τα σημάδια του χώρου από το σχέδιο (π.χ. μετά από νέο, διαφορετικό σχέδιο)."""
    changed = 0
    for marker in markers(session, location):
        if not marker.placed:
            continue
        if marker.kind == SEAT:
            changed += _set_seat(session, session.get_one(Seat, marker.id), None, None)
        else:
            changed += _set_asset(session, session.get_one(Asset, marker.id), None, None)
    session.flush()
    return changed


def placed_count(session: Session, location: Location) -> int:
    return sum(m.placed for m in markers(session, location))


# ── Χάρτης θέσεων για εκτύπωση (M5-T04, FR-LOC-05) ──

MAX_PIN_CODES = 3


@dataclass(frozen=True)
class MapPin:
    """Σημάδι σε απόλυτες μονάδες του σχεδίου (viewBox), με τους κωδικούς που γράφονται κάτω."""

    marker: Marker
    cx: float
    cy: float
    codes: list[str]
    more: int


@dataclass(frozen=True)
class MapRow:
    """Γραμμή του πίνακα θέσεων: θέση (ή είδος χωρίς θέση) → κύρια είδη."""

    marker: Marker
    assets: list[Asset]


@dataclass(frozen=True)
class FloorMap:
    location: Location
    plan: FloorPlan | None
    width: float
    height: float
    pins: list[MapPin]
    seats: list[MapRow]
    unseated: list[MapRow]

    @property
    def radius(self) -> float:
        """Ακτίνα σημαδιού ανάλογη του σχεδίου, ώστε να διαβάζεται σε κάθε κλίμακα."""
        return round(max(self.width, self.height) * 0.016, 2)

    @property
    def font(self) -> float:
        return round(self.radius * 0.95, 2)

    @property
    def code_font(self) -> float:
        return round(self.radius * 0.62, 2)

    @property
    def unplaced(self) -> int:
        return sum(not r.marker.placed for r in [*self.seats, *self.unseated])


def floor_map(session: Session, location: Location) -> FloorMap:
    """FR-LOC-05: σχέδιο με αριθμούς θέσεων και κωδικούς ΚΤ, και πίνακας θέσεων → ειδών."""
    plan = get_plan(session, location)
    width, height = (plan.width, plan.height) if plan is not None else (1.0, 1.0)
    assets = location_assets(session, location)
    per_seat: dict[int, list[Asset]] = {}
    for a in assets:
        if a.seat_id is not None:
            per_seat.setdefault(a.seat_id, []).append(a)
    seats: list[MapRow] = []
    unseated: list[MapRow] = []
    pins: list[MapPin] = []
    by_id = {a.id: a for a in assets}
    for m in markers(session, location):
        items = per_seat.get(m.id, []) if m.kind == SEAT else [by_id[m.id]]
        (seats if m.kind == SEAT else unseated).append(MapRow(m, items))
        if m.placed and plan is not None:
            assert m.x is not None and m.y is not None
            codes = [a.code for a in items] if m.kind == SEAT else []
            pins.append(
                MapPin(
                    m,
                    round(m.x * width, 2),
                    round(m.y * height, 2),
                    codes[:MAX_PIN_CODES],
                    max(0, len(codes) - MAX_PIN_CODES),
                )
            )
    return FloorMap(location, plan, width, height, pins, seats, unseated)
