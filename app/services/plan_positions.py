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

from app.db.models import Asset, AuditLog, Event, Location, Seat
from app.domain.enums import EventOrigin, EventType
from app.domain.plans import format_coord, parse_coord
from app.services.locations import LocationError, location_assets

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
