"""Χώροι και θέσεις εργαστηρίου (M5-T01, FR-LOC-01/04).

Το `official_name` είναι το όνομα του Κτηματολογίου (με αυτό συγκρίνονται οι απογραφές)·
το `display_name` είναι φιλικό όνομα για την οθόνη. Χώρος με είδη ή ιστορικό δεν διαγράφεται —
απενεργοποιείται. Η ανάθεση είδους σε θέση γράφει event `edited` (πεδίο `seat`) + audit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, AuditLog, CampaignCheck, Event, Location, Seat, Ticket
from app.domain.enums import AssetStatus, EventOrigin, EventType
from app.domain.text import clean, sort_key


class LocationError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


MAX_SEATS = 200
LOCATION_FIELDS = ("official_name", "display_name", "building", "floor", "responsible", "notes")
LIMITS = {
    "official_name": 200,
    "display_name": 200,
    "building": 100,
    "floor": 50,
    "responsible": 200,
    "notes": 2000,
}
LABELS = {
    "official_name": "Όνομα (Κτηματολόγιο)",
    "display_name": "Φιλικό όνομα",
    "building": "Κτίριο",
    "floor": "Όροφος",
    "responsible": "Υπεύθυνος",
    "notes": "Σημειώσεις",
    "sort": "Σειρά",
    "active": "Ενεργός",
}


@dataclass(frozen=True)
class LocationRow:
    location: Location
    assets: int
    seats: int


def _audit(session: Session, entity: str, entity_id: int, action: str, **data: Any) -> None:
    session.add(AuditLog(entity=entity, entity_id=str(entity_id), action=action, **data))


def ordered(locations: list[Location]) -> list[Location]:
    return sorted(locations, key=lambda loc: (loc.sort, sort_key(loc.official_name)))


def list_locations(session: Session, include_inactive: bool = True) -> list[LocationRow]:
    """FR-LOC-01: κατάλογος με πλήθος (μη αποσυρμένων) ειδών και θέσεων."""
    assets = dict(
        session.execute(
            select(Asset.location_id, func.count())
            .where(Asset.status != AssetStatus.DISPOSED.value)
            .group_by(Asset.location_id)
        ).all()
    )
    seats = dict(
        session.execute(select(Seat.location_id, func.count()).group_by(Seat.location_id)).all()
    )
    stmt = select(Location)
    if not include_inactive:
        stmt = stmt.where(Location.active.is_(True))
    return [
        LocationRow(loc, assets.get(loc.id, 0), seats.get(loc.id, 0))
        for loc in ordered(list(session.scalars(stmt)))
    ]


def get_location(session: Session, location_id: int) -> Location | None:
    return session.scalars(
        select(Location).where(Location.id == location_id).options(selectinload(Location.seats))
    ).first()


def _values(form: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in LOCATION_FIELDS:
        raw = form.get(name, "")
        value = raw.strip() if name == "notes" else clean(raw)
        if len(value) > LIMITS[name]:
            raise LocationError(f"Έως {LIMITS[name]} χαρακτήρες.", name)
        out[name] = value or None
    if not out["official_name"]:
        raise LocationError("Το όνομα είναι υποχρεωτικό.", "official_name")
    sort = form.get("sort", "").strip()
    if sort:
        if not re.fullmatch(r"-?\d{1,6}", sort):
            raise LocationError("Ακέραιος αριθμός.", "sort")
        out["sort"] = int(sort)
    out["active"] = form.get("active", "1") == "1"
    return out


def _unique_name(session: Session, name: str, exclude_id: int | None = None) -> None:
    stmt = select(Location).where(func.upper(Location.official_name) == name.upper())
    found = session.scalar(stmt)
    if found is not None and found.id != exclude_id:
        raise LocationError("Υπάρχει ήδη χώρος με αυτό το όνομα.", "official_name")


def create_location(session: Session, form: dict[str, str]) -> Location:
    values = _values(form)
    _unique_name(session, values["official_name"])
    if "sort" not in values:
        values["sort"] = (session.scalar(select(func.max(Location.sort))) or 0) + 10
    location = Location(**values)
    session.add(location)
    session.flush()
    _audit(session, "location", location.id, "create", after_json={k: v for k, v in values.items()})
    return location


def update_location(
    session: Session, location: Location, form: dict[str, str]
) -> dict[str, list[Any]]:
    """Αλλαγή στοιχείων· επιστρέφει {πεδίο: [πριν, μετά]} (κενό = καμία αλλαγή)."""
    values = _values(form)
    _unique_name(session, values["official_name"], location.id)
    if "sort" not in values:
        values["sort"] = location.sort
    changes = {k: [getattr(location, k), v] for k, v in values.items() if getattr(location, k) != v}
    for k, (_, v) in changes.items():
        setattr(location, k, v)
    if changes:
        session.flush()
        _audit(
            session,
            "location",
            location.id,
            "update",
            before_json={k: b for k, (b, _) in changes.items()},
            after_json={k: a for k, (_, a) in changes.items()},
        )
    return changes


def is_in_use(session: Session, location: Location) -> bool:
    if session.scalar(
        select(func.count()).select_from(Asset).where(Asset.location_id == location.id)
    ):
        return True
    used = (
        select(func.count())
        .select_from(CampaignCheck)
        .where(
            (CampaignCheck.expected_location_id == location.id)
            | (CampaignCheck.found_location_id == location.id)
        )
    )
    if session.scalar(used):
        return True
    tickets = select(func.count()).select_from(Ticket).where(Ticket.location_id == location.id)
    return bool(session.scalar(tickets))


def delete_location(session: Session, location: Location) -> None:
    """Μόνο χώρος χωρίς είδη/ιστορικό· αλλιώς απενεργοποίηση."""
    if is_in_use(session, location):
        raise LocationError(
            "Ο χώρος έχει είδη ή ιστορικό καμπανιών· μπορεί μόνο να απενεργοποιηθεί."
        )
    _audit(
        session,
        "location",
        location.id,
        "delete",
        before_json={"official_name": location.official_name},
    )
    session.delete(location)
    session.flush()


# ── Θέσεις ──


def parse_labels(text: str) -> list[str]:
    """«Θ1-Θ12», «1-12», «Θ1, Θ2, Καθηγητής» → λίστα ετικετών (σειρά εισαγωγής, χωρίς διπλά)."""
    out: list[str] = []
    for part in re.split(r"[,;\n]+", text):
        part = clean(part)
        if not part:
            continue
        m = re.fullmatch(r"(\D*?)(\d{1,3})\s*[-–]\s*\1?(\d{1,3})", part)
        if m:
            prefix, a, b = m.group(1).strip() or "Θ", int(m.group(2)), int(m.group(3))
            if b < a or b - a >= MAX_SEATS:
                raise LocationError(f"Μη έγκυρο εύρος: {part}", "labels")
            out += [f"{prefix}{n}" for n in range(a, b + 1)]
        else:
            if part.isdigit():
                part = f"Θ{part}"
            if len(part) > 20:
                raise LocationError(f"Έως 20 χαρακτήρες: {part}", "labels")
            out.append(part)
    return list(dict.fromkeys(out))


def add_seats(session: Session, location: Location, text: str) -> list[Seat]:
    """FR-LOC-04: νέες θέσεις (οι υπάρχουσες ετικέτες αγνοούνται)."""
    labels = parse_labels(text)
    if not labels:
        raise LocationError("Δώστε ετικέτες θέσεων, π.χ. «Θ1-Θ12».", "labels")
    existing = {s.label.upper() for s in location.seats}
    new = [label for label in labels if label.upper() not in existing]
    if len(location.seats) + len(new) > MAX_SEATS:
        raise LocationError(f"Έως {MAX_SEATS} θέσεις ανά χώρο.", "labels")
    start = max((s.sort for s in location.seats), default=0)
    seats = [Seat(label=label, sort=start + 10 * (n + 1)) for n, label in enumerate(new)]
    location.seats.extend(seats)
    session.flush()
    if seats:
        _audit(
            session,
            "seat",
            location.id,
            "create",
            after_json={"location": location.official_name, "labels": new},
        )
    return seats


def get_seat(session: Session, location: Location, seat_id: int) -> Seat:
    seat = session.get(Seat, seat_id)
    if seat is None or seat.location_id != location.id:
        raise LocationError("Άγνωστη θέση.")
    return seat


def update_seat(session: Session, seat: Seat, label: str, notes: str | None) -> None:
    label = clean(label)
    if label.isdigit():
        label = f"Θ{label}"
    if not label or len(label) > 20:
        raise LocationError("Ετικέτα 1–20 χαρακτήρων.", "label")
    clash = session.scalar(
        select(Seat).where(
            Seat.location_id == seat.location_id, func.upper(Seat.label) == label.upper()
        )
    )
    if clash is not None and clash.id != seat.id:
        raise LocationError("Υπάρχει ήδη θέση με αυτή την ετικέτα.", "label")
    before = {"label": seat.label, "notes": seat.notes}
    seat.label = label
    seat.notes = clean(notes)[:300] or None
    session.flush()
    _audit(
        session,
        "seat",
        seat.id,
        "update",
        before_json=before,
        after_json={"label": seat.label, "notes": seat.notes},
    )


def delete_seat(session: Session, seat: Seat) -> int:
    """Διαγραφή θέσης· τα είδη της μένουν στον χώρο χωρίς θέση. Επιστρέφει πόσα αποδεσμεύτηκαν."""
    freed = 0
    for asset in list(seat.assets):
        _assign(asset, None, seat.label)
        freed += 1
    _audit(session, "seat", seat.id, "delete", before_json={"label": seat.label, "freed": freed})
    session.delete(seat)
    session.flush()
    return freed


def _assign(asset: Asset, seat: Seat | None, old_label: str | None) -> None:
    asset.seat = seat
    asset.events.append(
        Event(
            type=EventType.EDITED,
            origin=EventOrigin.UI,
            data_json={"fields": {"seat": [old_label, seat.label if seat else None]}},
        )
    )


def assign_seat(session: Session, asset: Asset, seat: Seat | None) -> bool:
    """Είδος → θέση του ίδιου χώρου (ή καμία). Υποστοιχεία ακολουθούν τον γονέα τους."""
    if seat is not None and seat.location_id != asset.location_id:
        raise LocationError("Η θέση ανήκει σε άλλο χώρο από το είδος.")
    if asset.seat_id == (seat.id if seat else None):
        return False
    old = asset.seat.label if asset.seat else None
    for item in [asset, *asset.subitems]:
        if item.location_id == asset.location_id:
            _assign(item, seat, old)
    session.flush()
    _audit(
        session,
        "asset",
        asset.id,
        "update",
        before_json={"seat": old, "code": asset.code},
        after_json={"seat": seat.label if seat else None, "code": asset.code},
    )
    return True


def location_assets(session: Session, location: Location) -> list[Asset]:
    """Κύρια είδη του χώρου (χωρίς αποσυρμένα), ταξινομημένα κατά θέση και κωδικό."""
    seat_order = {s.id: (s.sort, s.id) for s in location.seats}
    assets = list(
        session.scalars(
            select(Asset)
            .where(
                Asset.location_id == location.id,
                Asset.parent_asset_id.is_(None),
                Asset.status != AssetStatus.DISPOSED.value,
            )
            .options(selectinload(Asset.subitems))
        )
    )
    assets.sort(key=lambda a: (seat_order.get(a.seat_id or 0, (10**9, 0)), a.code))
    return assets
