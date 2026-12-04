"""Νέο είδος, σύνδεση τοπικού με κωδικό ΚΤ, υποστοιχεία (FR-AST-08, ADR-0004).

- Νέο είδος **με ΚΤ** (νέα παραλαβή που ήδη καταχωρίστηκε στο Κτηματολόγιο) ή **τοπικό**
  (παίρνει τον επόμενο `ΤΟΠ-nnnn`). Η κατηγορία, αν δεν δοθεί, βγαίνει από τους κανόνες της βάσης.
- Σύνδεση τοπικού με ΚΤ: το είδος κρατά και τον τοπικό κωδικό (ιστορικό, ετικέτες QR).
- Υποστοιχείο: ένα επίπεδο (όπως στην απογραφή)· παίρνει τον χώρο του γονέα.
Κάθε ενέργεια: event (`created` / `kt_linked` / `edited`) + `audit_log`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Category, CategoryRule, Event, Location
from app.domain.categorize import Categorizer
from app.domain.categorize import CategoryRule as RuleSpec
from app.domain.codes import InvalidCodeError, next_local_code, normalize_kt_code
from app.domain.enums import AssetStatus, EventOrigin, EventType
from app.domain.fields import FieldError, optional_text
from app.domain.model_key import extract_serial, model_key
from app.services.asset_actions import move_assets


class CreateError(ValueError):
    """Μη έγκυρα στοιχεία νέου είδους/σύνδεσης (το μήνυμα εμφανίζεται στον χρήστη)."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class NewAsset:
    description: str
    location_id: int | None
    kt_code: str | None = None  # κενό → τοπικό είδος
    category_id: int | None = None  # κενό → αυτόματα από τους κανόνες
    quantity: int = 1
    status: str = AssetStatus.OPERATIONAL.value
    parent_code: str | None = None
    note: str | None = None


def _kt(session: Session, raw: str, exclude_id: int | None = None) -> str:
    try:
        code = normalize_kt_code(raw)
    except InvalidCodeError as exc:
        raise CreateError("Μη έγκυρος κωδικός ΚΤ (μορφή ΚΤ-nnnnnn).", "kt_code") from exc
    other = session.scalar(select(Asset).where(Asset.kt_code == code))
    if other is not None and other.id != exclude_id:
        raise CreateError(f"Ο κωδικός {code} υπάρχει ήδη στο μητρώο.", "kt_code")
    return code


def db_categorizer(session: Session) -> Categorizer:
    """Categorizer με τους (επεξεργάσιμους) κανόνες της βάσης."""
    rows = session.execute(
        select(CategoryRule.pattern, CategoryRule.priority, Category.name).join(
            Category, CategoryRule.category_id == Category.id
        )
    ).all()
    return Categorizer(tuple(RuleSpec(name, pattern, priority) for pattern, priority, name in rows))


def _category_id(session: Session, wanted: int | None, description: str) -> int | None:
    if wanted is not None:
        if session.get(Category, wanted) is None:
            raise CreateError("Άγνωστη κατηγορία.", "category_id")
        return wanted
    name = db_categorizer(session).categorize(description)
    return session.scalar(select(Category.id).where(Category.name == name))


def find_by_code(session: Session, code: str) -> Asset | None:
    return session.scalar(select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code)))


def _parent(session: Session, raw: str | None, child: Asset | None = None) -> Asset | None:
    from app.services.assets import normalize_code

    if not raw or not raw.strip():
        return None
    code = normalize_code(raw)
    parent = find_by_code(session, code) if code else None
    if parent is None:
        raise CreateError(f"Δεν βρέθηκε γονικό είδος «{raw.strip()}».", "parent_code")
    if child is not None and parent.id == child.id:
        raise CreateError(
            "Ένα είδος δεν μπορεί να είναι υποστοιχείο του εαυτού του.", "parent_code"
        )
    if parent.parent_asset_id is not None:
        raise CreateError(
            f"Το {parent.code} είναι ήδη υποστοιχείο — επιτρέπεται ένα επίπεδο.", "parent_code"
        )
    if child is not None and child.subitems:
        raise CreateError("Είδος με δικά του υποστοιχεία δεν γίνεται υποστοιχείο.", "parent_code")
    return parent


def _audit(
    session: Session,
    asset: Asset,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> None:
    session.add(
        AuditLog(
            entity="asset",
            entity_id=str(asset.id),
            action=action,
            before_json=before,
            after_json={"code": asset.code, **after},
        )
    )


def create_asset(session: Session, data: NewAsset) -> Asset:
    """FR-AST-08: νέο είδος (με ΚΤ ή τοπικό). Δεν κάνει commit."""
    try:
        description = optional_text(data.description, 500)
        note = optional_text(data.note, 300)
    except FieldError as exc:
        raise CreateError(str(exc), "description") from exc
    if not description:
        raise CreateError("Η περιγραφή είναι υποχρεωτική.", "description")
    if not 1 <= data.quantity <= 10000:
        raise CreateError("Ποσότητα από 1 έως 10000.", "quantity")
    if data.status not in AssetStatus.values():
        raise CreateError("Άγνωστη κατάσταση.", "status")
    parent = _parent(session, data.parent_code)
    location_id = parent.location_id if parent else data.location_id
    if location_id is None or session.get(Location, location_id) is None:
        raise CreateError("Επιλέξτε χώρο.", "location_id")

    kt_code = _kt(session, data.kt_code) if data.kt_code and data.kt_code.strip() else None
    local_code = None
    if kt_code is None:
        existing = set(
            session.scalars(select(Asset.local_code).where(Asset.local_code.is_not(None)))
        )
        local_code = next_local_code({c for c in existing if c})
    serial = extract_serial(description)
    asset = Asset(
        kt_code=kt_code,
        local_code=local_code,
        description=description,
        model_key=model_key(description, serial),
        serial=serial,
        category_id=_category_id(session, data.category_id, description),
        location_id=location_id,
        parent=parent,
        quantity=data.quantity,
        status=data.status,
    )
    session.add(asset)
    session.flush()
    info = {
        "kt_code": kt_code,
        "local_code": local_code,
        "location_id": location_id,
        "parent": parent.code if parent else None,
    }
    if note:
        info["note"] = note
    asset.events.append(Event(type=EventType.CREATED, origin=EventOrigin.UI, data_json=info))
    _audit(session, asset, "create", None, {"description": description, **info})
    session.flush()
    return asset


def link_kt(session: Session, asset: Asset, raw_code: str) -> Asset:
    """Σύνδεση τοπικού είδους με κωδικό ΚΤ (ο τοπικός κωδικός παραμένει). Δεν κάνει commit."""
    if asset.kt_code:
        raise CreateError(f"Το είδος έχει ήδη κωδικό ΚΤ ({asset.kt_code}).", "kt_code")
    code = _kt(session, raw_code, exclude_id=asset.id)
    asset.kt_code = code
    session.flush()
    asset.events.append(
        Event(
            type=EventType.KT_LINKED,
            origin=EventOrigin.UI,
            data_json={"kt_code": code, "local_code": asset.local_code},
        )
    )
    _audit(
        session, asset, "kt_link", {"code": asset.local_code, "kt_code": None}, {"kt_code": code}
    )
    session.flush()
    return asset


def set_parent(session: Session, asset: Asset, raw_parent: str | None) -> Asset:
    """Ορισμός/αφαίρεση γονικού είδους· ο χώρος ακολουθεί τον γονέα. Δεν κάνει commit."""
    parent = _parent(session, raw_parent, asset)
    old = asset.parent.code if asset.parent else None
    new = parent.code if parent else None
    if old == new:
        return asset
    asset.parent = parent
    asset.events.append(
        Event(
            type=EventType.EDITED,
            origin=EventOrigin.UI,
            data_json={"fields": {"parent": [old, new]}},
        )
    )
    _audit(session, asset, "update", {"code": asset.code, "parent": old}, {"parent": new})
    session.flush()
    if (
        parent is not None
        and parent.location_id is not None
        and parent.location_id != asset.location_id
    ):
        move_assets(session, [asset], parent.location_id, f"μαζί με το {parent.code}")
    return asset
