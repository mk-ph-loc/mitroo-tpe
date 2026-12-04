"""Συστατικά είδους: προσθήκη/επεξεργασία τοπικών, αφαίρεση (FR-AST-04, M2-T04).

- Τα **επίσημα** (origin=official, από την απογραφή) δεν αλλάζουν κείμενο· μπορούν να
  **αφαιρεθούν** όταν αντικαταστάθηκαν (π.χ. αναβάθμιση RAM) — η επίσημη εικόνα μένει στην
  απογραφή (`snapshot_item.components_json`).
- Τα **τοπικά** (origin=local) προστίθενται, αλλάζουν και αφαιρούνται ελεύθερα.
Κάθε ενέργεια: event `edited` με `{"component": {...}}` + `audit_log` (entity `component`).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Component, Event
from app.domain.components import parse_as
from app.domain.enums import ComponentKind, ComponentOrigin, EventOrigin, EventType
from app.domain.fields import FieldError, optional_text

TEXT_MAX = 500


class ComponentError(ValueError):
    """Μη έγκυρη ενέργεια σε συστατικό (το μήνυμα εμφανίζεται στον χρήστη)."""


def _kind(raw: str | None) -> ComponentKind | None:
    if not raw:
        return None  # αυτόματα από το κείμενο
    try:
        return ComponentKind(raw)
    except ValueError as exc:
        raise ComponentError("Άγνωστο είδος συστατικού.") from exc


def _text(raw: str | None) -> str:
    try:
        text = optional_text(raw, TEXT_MAX)
    except FieldError as exc:
        raise ComponentError(str(exc)) from exc
    if not text:
        raise ComponentError("Γράψτε την περιγραφή του συστατικού (π.χ. DDR4 8GB 2666MHz).")
    return text


def _log(
    session: Session, asset: Asset, component: Component, action: str, before: dict[str, Any] | None
) -> None:
    after = None if action == "remove" else {"kind": component.kind, "text": component.text}
    data: dict[str, Any] = {
        "action": action,
        "kind": component.kind,
        "text": component.text,
        "origin": component.origin,
    }
    if before is not None and action == "update":
        data["before"] = before
    asset.events.append(
        Event(type=EventType.EDITED, origin=EventOrigin.UI, data_json={"component": data})
    )
    session.add(
        AuditLog(
            entity="component",
            entity_id=str(component.id),
            action={"add": "create", "update": "update", "remove": "delete"}[action],
            before_json={"asset": asset.code, **before} if before else None,
            after_json={"asset": asset.code, **after} if after else None,
        )
    )


def get_component(session: Session, asset: Asset, component_id: int) -> Component:
    component = session.get(Component, component_id)
    if component is None or component.asset_id != asset.id:
        raise ComponentError("Το συστατικό δεν βρέθηκε σε αυτό το είδος.")
    return component


def add_component(
    session: Session, asset: Asset, text: str | None, kind: str | None = None
) -> Component:
    """Νέο τοπικό συστατικό (στο τέλος της λίστας). Δεν κάνει commit."""
    parsed = parse_as(_text(text), _kind(kind))
    last = session.scalar(select(func.max(Component.ord)).where(Component.asset_id == asset.id))
    component = Component(
        kind=parsed.kind.value,
        text=parsed.text,
        parsed_json=parsed.data or None,
        origin=ComponentOrigin.LOCAL.value,
        ord=(last or 0) + 1 if last is not None else 0,
    )
    asset.components.append(component)
    session.flush()
    _log(session, asset, component, "add", None)
    session.flush()
    return component


def update_component(
    session: Session, asset: Asset, component_id: int, text: str | None, kind: str | None = None
) -> Component:
    """Αλλαγή τοπικού συστατικού (τα επίσημα δεν αλλάζουν). Δεν κάνει commit."""
    component = get_component(session, asset, component_id)
    if component.origin != ComponentOrigin.LOCAL.value:
        raise ComponentError("Τα επίσημα συστατικά δεν αλλάζουν — αφαιρέστε το και προσθέστε νέο.")
    parsed = parse_as(_text(text), _kind(kind))
    before = {"kind": component.kind, "text": component.text}
    if before == {"kind": parsed.kind.value, "text": parsed.text}:
        return component
    component.kind = parsed.kind.value
    component.text = parsed.text
    component.parsed_json = parsed.data or None
    _log(session, asset, component, "update", before)
    session.flush()
    return component


def remove_component(session: Session, asset: Asset, component_id: int) -> None:
    """Αφαίρεση συστατικού (και επίσημου — π.χ. αντικατεστάθη). Δεν κάνει commit."""
    component = get_component(session, asset, component_id)
    before = {"kind": component.kind, "text": component.text, "origin": component.origin}
    _log(session, asset, component, "remove", before)
    asset.components.remove(component)
    session.flush()
