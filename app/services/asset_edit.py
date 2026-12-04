"""Επεξεργασία τοπικών πεδίων είδους (FR-AST-05, FR-SYS-05).

Κάθε αποθήκευση με αλλαγές γράφει **ένα** `event` (`edited`, με τα πεδία παλιά → νέα) και
**μία** εγγραφή `audit_log` (before/after μόνο των πεδίων που άλλαξαν). Χωρίς αλλαγές, τίποτα.
Τα επίσημα πεδία (κωδικός ΚΤ, περιγραφή, ποσότητα) δεν αλλάζουν εδώ· κατάσταση και χώρος
αλλάζουν με δικές τους ενέργειες (M2-T02) επειδή δημιουργούν εκκρεμότητες Κτηματολογίου.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Category, Event
from app.domain import fields as f
from app.domain.enums import EventOrigin, EventType
from app.domain.text import sort_key


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    parse: Callable[[str | None], Any]
    unique: bool = False  # μοναδικό ανάμεσα στα είδη (MAC, hostname)


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("serial", "Σειριακός", f.normalize_serial),
    FieldSpec("hostname", "Hostname", f.normalize_hostname, unique=True),
    FieldSpec("mac", "MAC", f.normalize_mac, unique=True),
    FieldSpec("ip", "IP", f.normalize_ip),
    FieldSpec("switch_port", "Θύρα switch", lambda r: f.optional_text(r, 50)),
    FieldSpec("acquired_year", "Έτος απόκτησης", f.parse_year),
    FieldSpec("funding", "Χρηματοδότηση/έργο", lambda r: f.optional_text(r, 200)),
    FieldSpec("warranty_until", "Εγγύηση έως", f.parse_date),
    FieldSpec("tags", "Ετικέτες", f.normalize_tags),
    FieldSpec("notes", "Σημειώσεις", lambda r: f.multiline_text(r, 5000)),
)
CATEGORY_FIELD = "category_id"
DESCRIPTION_FIELD = "description"  # επεξεργάσιμη μόνο σε τοπικά είδη (χωρίς ΚΤ)
FIELD_LABELS: dict[str, str] = {s.name: s.label for s in FIELDS} | {
    CATEGORY_FIELD: "Κατηγορία",
    DESCRIPTION_FIELD: "Περιγραφή",
    "parent": "Υποστοιχείο του",
    "seat": "Θέση",
    "plan": "Θέση στο σχέδιο",
    "quantity": "Ποσότητα",
    "kt_code": "Κωδικός ΚΤ",
}


class ConcurrentEditError(RuntimeError):
    """Το είδος άλλαξε από άλλη καρτέλα/συσκευή μετά το άνοιγμα της φόρμας."""


@dataclass(frozen=True)
class Change:
    field: str
    label: str
    before: Any
    after: Any


def version_token(asset: Asset) -> str:
    """Σήμα έκδοσης για τη φόρμα (optimistic locking)."""
    return asset.updated_at.isoformat() if asset.updated_at else ""


def form_values(asset: Asset) -> dict[str, str]:
    """Τρέχουσες τιμές για προσυμπλήρωση της φόρμας (ημερομηνία σε ISO για `<input type=date>`)."""
    values: dict[str, str] = {}
    for spec in FIELDS:
        value = getattr(asset, spec.name)
        values[spec.name] = (
            value.isoformat() if isinstance(value, date) else ("" if value is None else str(value))
        )
    values[CATEGORY_FIELD] = str(asset.category_id or "")
    if asset.kt_code is None:
        values[DESCRIPTION_FIELD] = asset.description
    return values


def validate(
    session: Session, asset: Asset, form: Mapping[str, str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Φόρμα → (κανονικές τιμές, σφάλματα ανά πεδίο). Ελέγχει και μοναδικότητα MAC/hostname."""
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for spec in FIELDS:
        try:
            values[spec.name] = spec.parse(form.get(spec.name))
        except f.FieldError as exc:
            errors[spec.name] = str(exc)
            continue
        if spec.unique and values[spec.name] is not None:
            column = getattr(Asset, spec.name)
            other = session.scalar(
                select(Asset).where(column == values[spec.name], Asset.id != asset.id).limit(1)
            )
            if other is not None:
                errors[spec.name] = f"Χρησιμοποιείται ήδη από το {other.code}."
    if asset.kt_code is None and DESCRIPTION_FIELD in form:
        try:
            description = f.optional_text(form.get(DESCRIPTION_FIELD), 500)
        except f.FieldError as exc:
            errors[DESCRIPTION_FIELD] = str(exc)
        else:
            if description:
                values[DESCRIPTION_FIELD] = description
            else:
                errors[DESCRIPTION_FIELD] = "Η περιγραφή είναι υποχρεωτική."
    raw_category = (form.get(CATEGORY_FIELD) or "").strip()
    if not raw_category:
        values[CATEGORY_FIELD] = None
    elif raw_category.isdigit() and session.get(Category, int(raw_category)) is not None:
        values[CATEGORY_FIELD] = int(raw_category)
    else:
        errors[CATEGORY_FIELD] = "Άγνωστη κατηγορία."
    return values, errors


def _jsonable(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date | datetime) else value


def apply_edit(
    session: Session, asset: Asset, values: Mapping[str, Any], expected_version: str | None
) -> list[Change]:
    """Εφαρμόζει τις (ήδη ελεγμένες) τιμές· επιστρέφει τις αλλαγές. Δεν κάνει commit."""
    if expected_version is not None and expected_version != version_token(asset):
        raise ConcurrentEditError(
            "Το είδος άλλαξε στο μεταξύ (από άλλη καρτέλα ή συσκευή). Ανοίξτε ξανά τη φόρμα."
        )
    changes: list[Change] = []
    for name in [s.name for s in FIELDS] + [CATEGORY_FIELD, DESCRIPTION_FIELD]:
        if name not in values:
            continue
        before, after = getattr(asset, name), values[name]
        if before != after:
            changes.append(Change(name, FIELD_LABELS[name], before, after))
            setattr(asset, name, after)
            if name == DESCRIPTION_FIELD:
                from app.domain.model_key import model_key

                asset.model_key = model_key(after, asset.serial)
    if not changes:
        return []
    before_json = {c.field: _jsonable(c.before) for c in changes}
    after_json = {c.field: _jsonable(c.after) for c in changes}
    asset.events.append(
        Event(
            type=EventType.EDITED,
            origin=EventOrigin.UI,
            data_json={
                "fields": {c.field: [before_json[c.field], after_json[c.field]] for c in changes}
            },
        )
    )
    session.add(
        AuditLog(
            entity="asset",
            entity_id=str(asset.id),
            action="update",
            before_json={"code": asset.code, **before_json},
            after_json={"code": asset.code, **after_json},
        )
    )
    session.flush()
    return changes


def category_options(session: Session) -> list[tuple[str, str]]:
    return [
        (str(c.id), c.name)
        for c in sorted(session.scalars(select(Category)).all(), key=lambda c: sort_key(c.name))
    ]


def describe_change(session: Session, field: str, value: Any) -> str:
    """Τιμή πεδίου για το ιστορικό (κατηγορία → όνομα, ημερομηνία → ηη/μμ/εεεε)."""
    if value in (None, ""):
        return "—"
    if field == CATEGORY_FIELD:
        cat = session.get(Category, int(value))
        return cat.name if cat else f"#{value}"
    if field == "warranty_until":
        try:
            return date.fromisoformat(str(value)).strftime("%d/%m/%Y")
        except ValueError:
            return str(value)
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "…"
