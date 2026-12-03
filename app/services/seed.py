"""Αρχικοποίηση βάσης από το seed της απογραφής (docs/03 §5 · FR-INV-01).

Είσοδος: το JSON του `tools/parse_inventory.py` (`{"meta": {...}, "items": [...]}`) — στην
παραγωγή από `private/seed/`, σε ανάπτυξη/τεστ από `data/sample/`.
Όλα γίνονται σε **μία συναλλαγή**: είτε γράφονται όλα είτε τίποτα.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.models import (
    Asset,
    AuditLog,
    Category,
    CategoryRule,
    Component,
    Event,
    Location,
    Snapshot,
    SnapshotItem,
)
from app.domain.categorize import DEFAULT_CATEGORIES, DEFAULT_RULES, Categorizer
from app.domain.codes import InvalidCodeError, normalize_kt_code
from app.domain.components import parse_component
from app.domain.enums import (
    AssetStatus,
    ComponentOrigin,
    EventOrigin,
    EventType,
    SnapshotSource,
    SnapshotState,
)
from app.domain.model_key import extract_serial, model_key
from app.domain.text import clean, normalize_text, strip_accents

# Χώροι που υπάρχουν στο σχολείο αλλά εμφανίζονται κενοί στην απογραφή (docs/03 §5).
DEFAULT_EXTRA_LOCATIONS = ("ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 2", "ΒΙΒΛΙΟΘΗΚΗ")


class SeedError(RuntimeError):
    """Το seed δεν μπορεί να εφαρμοστεί (μήνυμα για τον διαχειριστή)."""


@dataclass
class SeedReport:
    snapshot_id: int
    inventory_no: str
    inventory_date: date
    items: int = 0
    subitems: int = 0
    components: int = 0
    per_location: Counter[str] = field(default_factory=Counter)
    per_category: Counter[str] = field(default_factory=Counter)
    locations: int = 0

    @property
    def total_codes(self) -> int:
        return self.items + self.subitems

    def lines(self) -> list[str]:
        """Σύνοψη για εκτύπωση στο τερματικό."""
        out = [
            f"Απογραφή {self.inventory_no} / {self.inventory_date:%d/%m/%Y} "
            f"(snapshot #{self.snapshot_id})",
            f"Είδη: {self.items} + {self.subitems} υποστοιχεία = {self.total_codes} κωδικοί · "
            f"συστατικά: {self.components} · χώροι: {self.locations}",
            "Ανά χώρο:",
        ]
        out += [f"  {n:4d}  {name}" for name, n in self.per_location.most_common()]
        out.append("Ανά κατηγορία:")
        out += [f"  {n:4d}  {name}" for name, n in self.per_category.most_common()]
        return out


def load_seed_file(path: Path) -> tuple[dict[str, Any], bytes]:
    """Διαβάζει το JSON του seed· επιστρέφει δεδομένα και ακατέργαστα bytes (για sha256)."""
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8-sig"))
    except FileNotFoundError as exc:
        raise SeedError(f"Δεν βρέθηκε το αρχείο seed: {path}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SeedError(f"Μη έγκυρο JSON στο {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise SeedError(f"Το {path} δεν έχει τη μορφή {{'meta': …, 'items': […]}}")
    return data, raw


def _parse_date(value: Any) -> date:
    text = clean(str(value or ""))
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise SeedError(f"Μη έγκυρη ημερομηνία απογραφής: {value!r} (αναμένεται dd/mm/yyyy)")


def _code(value: Any, where: str) -> str:
    try:
        return normalize_kt_code(str(value or ""))
    except InvalidCodeError as exc:
        raise SeedError(f"{where}: {exc}") from exc


def _row_hash(*parts: Any) -> str:
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def seed_inventory(
    session: Session,
    source: Path,
    *,
    extra_locations: tuple[str, ...] = DEFAULT_EXTRA_LOCATIONS,
) -> SeedReport:
    """Γράφει χώρους, κατηγορίες, την οριστική απογραφή και το τρέχον μητρώο.

    Δεν κάνει commit — ο καλών αποφασίζει (π.χ. `with session.begin(): …`).
    Σηκώνει `SeedError` αν η βάση έχει ήδη απογραφή/είδη ή αν το αρχείο είναι λάθος.
    """
    if session.scalar(select(func.count()).select_from(Snapshot)) or session.scalar(
        select(func.count()).select_from(Asset)
    ):
        raise SeedError("Η βάση έχει ήδη απογραφή ή είδη — το seed εφαρμόζεται μόνο σε κενή βάση.")

    data, raw = load_seed_file(source)
    meta: dict[str, Any] = data.get("meta") or {}
    items: list[dict[str, Any]] = data["items"]
    if not items:
        raise SeedError("Το seed δεν περιέχει είδη.")

    # ── 1. Χώροι (με τη σειρά εμφάνισης) ──
    # Επίσημα ονόματα όπως στο Κτηματολόγιο: κεφαλαία χωρίς τόνους.
    def loc_key(name: Any) -> str:
        return strip_accents(normalize_text(name))

    names = [loc_key(i.get("location")) or "ΧΩΡΙΣ ΧΩΡΟ" for i in items]
    loc_names = list(dict.fromkeys(names + [loc_key(n) for n in extra_locations]))
    locations = {n: Location(official_name=n, sort=(k + 1) * 10) for k, n in enumerate(loc_names)}
    session.add_all(locations.values())

    # ── 2. Κατηγορίες και κανόνες ──
    categories = {n: Category(name=n, sort=(k + 1) * 10) for k, n in enumerate(DEFAULT_CATEGORIES)}
    for rule in DEFAULT_RULES:
        categories[rule.category].rules.append(
            CategoryRule(pattern=rule.pattern, priority=rule.priority)
        )
    session.add_all(categories.values())
    categorizer = Categorizer(DEFAULT_RULES)

    # ── 3. Απογραφή (preview → γραμμές → final) ──
    snapshot = Snapshot(
        inventory_no=clean(str(meta.get("inventory_no") or "")) or "—",
        inventory_date=_parse_date(meta.get("inventory_date")),
        state=SnapshotState.PREVIEW,
        source_type=SnapshotSource.SEED,
        source_filename=source.name,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        school_name=clean(meta.get("school")) or None,
    )
    session.add(snapshot)
    session.flush()

    report = SeedReport(snapshot.id, snapshot.inventory_no, snapshot.inventory_date)
    seen: set[str] = set()
    pending_assets: list[tuple[Asset, Asset | None]] = []

    def new_asset(code: str, description: str, location: Location, category: str) -> Asset:
        if code in seen:
            raise SeedError(f"Διπλός κωδικός στο seed: {code}")
        seen.add(code)
        report.per_category[category] += 1
        return Asset(
            kt_code=code,
            description=description,
            model_key=model_key(description),
            # ids (όχι relationships), ώστε τα είδη να μπουν στη session μετά την οριστικοποίηση
            category_id=categories[category].id,
            location_id=location.id,
            status=AssetStatus.UNKNOWN,
            first_snapshot_id=snapshot.id,
            last_seen_snapshot_id=snapshot.id,
        )

    for n, item in enumerate(items, 1):
        code = _code(item.get("code"), f"Είδος #{n}")
        loc_name = names[n - 1]
        location = locations[loc_name]
        extra = [clean(e) for e in item.get("extra") or []]
        description = clean(item.get("description_full") or item.get("description"))
        serial = clean(item.get("serial_candidate")) or extract_serial(description)
        quantity = int(item.get("quantity") or 1)
        components = [clean(c) for c in item.get("components") or []]
        subitems = [
            {
                "code": _code(s.get("code"), f"Υποστοιχείο του {code}"),
                "description": clean(s.get("description")),
            }
            for s in item.get("subitems") or []
        ]

        snapshot.items.append(
            SnapshotItem(
                kt_code=code,
                description=description,
                location_name=loc_name,
                quantity=quantity,
                components_json=components or None,
                subitems_json=subitems or None,
                serial_candidate=serial,
                row_hash=_row_hash(code, description, loc_name, quantity, sorted(components)),
            )
        )

        category = categorizer.categorize(clean(item.get("description")), " ".join(extra))
        asset = new_asset(code, description, location, category)
        asset.quantity = quantity
        asset.serial = serial
        asset.model_key = model_key(description, serial)
        for order, text in enumerate(components):
            parsed = parse_component(text)
            asset.components.append(
                Component(
                    kind=parsed.kind,
                    text=text,
                    parsed_json=parsed.data or None,
                    origin=ComponentOrigin.OFFICIAL,
                    ord=order,
                )
            )
            report.components += 1
        pending_assets.append((asset, None))
        report.items += 1
        report.per_location[loc_name] += 1

        for sub in subitems:
            snapshot.items.append(
                SnapshotItem(
                    kt_code=sub["code"],
                    description=sub["description"],
                    location_name=loc_name,
                    quantity=1,
                    parent_kt_code=code,
                    row_hash=_row_hash(sub["code"], sub["description"], loc_name, 1, code),
                )
            )
            child = new_asset(
                sub["code"],
                sub["description"],
                location,
                categorizer.categorize(sub["description"]),
            )
            pending_assets.append((child, asset))
            report.subitems += 1

    session.flush()  # γραμμές απογραφής όσο είναι ακόμη preview
    snapshot.state = SnapshotState.FINAL
    snapshot.finalized_at = utcnow()
    session.flush()  # από εδώ και πέρα η απογραφή είναι αμετάβλητη (triggers)

    # ── 4. Τρέχον μητρώο + γεγονότα ──
    event_data = {"snapshot_id": snapshot.id, "inventory_no": snapshot.inventory_no}
    for asset, parent in pending_assets:
        asset.parent = parent
        asset.events.append(
            Event(type=EventType.IMPORTED, origin=EventOrigin.IMPORT, data_json=event_data)
        )
        session.add(asset)
    session.flush()

    report.locations = len(locations)
    session.add(
        AuditLog(
            entity="snapshot",
            entity_id=str(snapshot.id),
            action="seed",
            after_json={
                "source": source.name,
                "sha256": snapshot.source_sha256,
                "items": report.items,
                "subitems": report.subitems,
                "components": report.components,
                "locations": report.locations,
            },
        )
    )
    session.flush()
    return report
