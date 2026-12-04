"""Μετακίνηση και αλλαγή κατάστασης ειδών — μεμονωμένα και μαζικά (FR-AST-06/07/09, FR-SYS-05).

Κάθε είδος που αλλάζει παίρνει δικό του `event` (`moved` / `status`) και δική του εγγραφή
`audit_log`. Τα υποστοιχεία ακολουθούν τον γονέα τους στη μετακίνηση (είναι μέσα στο ίδιο
μηχάνημα). Οι εκκρεμότητες Κτηματολογίου **δεν αποθηκεύονται** εδώ: υπολογίζονται αργότερα από
τη διαφορά τρέχοντος μητρώου και τελευταίας οριστικής απογραφής (ADR-0003, M4).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, AuditLog, Event, Location
from app.domain.enums import AssetStatus, EventOrigin, EventType
from app.domain.fields import FieldError, optional_text

MAX_BULK = 1000
NOTE_MAX = 300


class ActionError(ValueError):
    """Μη έγκυρη ενέργεια (το μήνυμα εμφανίζεται στον χρήστη)."""


@dataclass
class ActionResult:
    changed: list[Asset] = field(default_factory=list)
    unchanged: int = 0
    with_subitems: int = 0  # υποστοιχεία που μετακινήθηκαν μαζί με τον γονέα

    @property
    def count(self) -> int:
        return len(self.changed)


def parse_note(raw: str | None) -> str | None:
    try:
        return optional_text(raw, NOTE_MAX)
    except FieldError as exc:
        raise ActionError(f"Σημείωση: {exc}") from exc


def load_assets(session: Session, ids: Iterable[int]) -> list[Asset]:
    unique = sorted(set(ids))
    if not unique:
        raise ActionError("Δεν επιλέχθηκε κανένα είδος.")
    if len(unique) > MAX_BULK:
        raise ActionError(f"Έως {MAX_BULK} είδη ανά ενέργεια.")
    assets = list(
        session.scalars(
            select(Asset)
            .where(Asset.id.in_(unique))
            .options(selectinload(Asset.subitems), selectinload(Asset.location))
        )
    )
    if len(assets) != len(unique):
        raise ActionError("Κάποια από τα επιλεγμένα είδη δεν υπάρχουν πια.")
    return assets


def _record(
    session: Session,
    asset: Asset,
    event_type: EventType,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    note: str | None,
) -> None:
    data: dict[str, Any] = {"from": before, "to": after}
    if note:
        data["note"] = note
    asset.events.append(Event(type=event_type, origin=EventOrigin.UI, data_json=data))
    session.add(
        AuditLog(
            entity="asset",
            entity_id=str(asset.id),
            action=action,
            before_json={"code": asset.code, **before},
            after_json={"code": asset.code, **after, **({"note": note} if note else {})},
        )
    )


def move_assets(
    session: Session, assets: list[Asset], location_id: int, note: str | None = None
) -> ActionResult:
    """FR-AST-06: μετακίνηση σε χώρο (και των υποστοιχείων τους). Δεν κάνει commit."""
    target = session.get(Location, location_id)
    if target is None:
        raise ActionError("Άγνωστος χώρος.")
    result = ActionResult()
    selected = {a.id for a in assets}
    queue: list[tuple[Asset, bool]] = [(a, False) for a in assets]
    seen: set[int] = set()
    while queue:
        asset, via_parent = queue.pop(0)
        if asset.id in seen:
            continue
        seen.add(asset.id)
        queue.extend((sub, True) for sub in asset.subitems if sub.id not in selected)
        if asset.location_id == target.id:
            result.unchanged += 0 if via_parent else 1
            continue
        before = {
            "location_id": asset.location_id,
            "location": asset.location.official_name if asset.location else None,
        }
        after = {"location_id": target.id, "location": target.official_name}
        asset.location = target
        _record(session, asset, EventType.MOVED, "move", before, after, note)
        result.changed.append(asset)
        result.with_subitems += 1 if via_parent else 0
    session.flush()
    return result


def change_status(
    session: Session, assets: list[Asset], status: str, note: str | None = None
) -> ActionResult:
    """FR-AST-07: αλλαγή κατάστασης· «Αποσύρθηκε» ορίζει `retired_at` (αλλιώς καθαρίζεται)."""
    if status not in AssetStatus.values():
        raise ActionError("Άγνωστη κατάσταση.")
    new = AssetStatus(status)
    result = ActionResult()
    now = datetime.now(UTC)
    for asset in assets:
        if asset.status == new.value:
            result.unchanged += 1
            continue
        before = {"status": asset.status}
        after = {"status": new.value}
        asset.status = new.value
        if new is AssetStatus.DISPOSED:
            asset.retired_at = now
        elif asset.retired_at is not None:
            asset.retired_at = None
        _record(session, asset, EventType.STATUS, "status", before, after, note)
        result.changed.append(asset)
    session.flush()
    return result


def summary_message(result: ActionResult, verb: str) -> str:
    """Μήνυμα για τον χρήστη, π.χ. «Μετακινήθηκαν 5 είδη (+2 υποστοιχεία)· 1 ήταν ήδη εκεί.»"""
    main = result.count - result.with_subitems
    if result.count == 0:
        return "Καμία αλλαγή — τα είδη ήταν ήδη έτσι."
    text = f"{verb} {main} {'είδος' if main == 1 else 'είδη'}"
    if result.with_subitems:
        text += f" (+{result.with_subitems} υποστοιχεία)"
    if result.unchanged:
        text += f" · {result.unchanged} δεν χρειάστηκε αλλαγή"
    return text + "."
