"""Μητρώο ειδών — ανάγνωση: λίστα με φίλτρα/ομαδοποίηση/σελιδοποίηση και καρτέλα είδους.

FR-AST-01..04. Τα φίλτρα με απλές στήλες γίνονται σε SQL· η αναζήτηση κειμένου, το ΛΣ και η
ταξινόμηση γίνονται στην Python (ελληνικά χωρίς τόνους, ΚΤ/KT, `sort_key`), αφού το μητρώο
ενός σχολείου είναι λίγες εκατοντάδες είδη (NFR-03: 1.000 είδη < 500 ms).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db.models import Asset, Category, Event, Location, Snapshot, SnapshotItem
from app.domain.codes import InvalidCodeError, normalize_kt_code, normalize_local_code
from app.domain.components import MachineSummary, ParsedComponent, os_label, summarize
from app.domain.enums import AssetStatus, ComponentKind
from app.domain.text import match_key, matches, sort_key
from app.exporters.table import Column, Export, Sheet

PER_PAGE_CHOICES = (25, 50, 100, 200)
DEFAULT_PER_PAGE = 50
NO_LOCATION = "Χωρίς χώρο"
NO_CATEGORY = "Χωρίς κατηγορία"
NO_MODEL = "Χωρίς μοντέλο"

GROUPS: dict[str, str] = {
    "location": "Χώρο",
    "category": "Κατηγορία",
    "model": "Μοντέλο",
    "status": "Κατάσταση",
    "os": "Λειτουργικό σύστημα",
}
SORTS: dict[str, str] = {
    "code": "Κωδικός",
    "description": "Περιγραφή",
    "category": "Κατηγορία",
    "location": "Χώρος",
    "status": "Κατάσταση",
    "quantity": "Ποσότητα",
}


@dataclass(frozen=True)
class AssetQuery:
    """Κριτήρια λίστας (FR-AST-02/03). Κενή τιμή = χωρίς φίλτρο."""

    q: str = ""
    location_id: int | None = None
    category_id: int | None = None
    status: str = ""
    model: str = ""
    os: str = ""
    snapshot_id: int | None = None
    local_only: bool = False
    with_subitems: bool = False
    group: str = ""
    sort: str = "code"
    desc: bool = False
    page: int = 1
    per_page: int = DEFAULT_PER_PAGE

    def normalized(self) -> AssetQuery:
        """Άκυρες τιμές → προεπιλογές (ποτέ σφάλμα για χειροποίητο URL)."""
        return replace(
            self,
            q=self.q.strip(),
            status=self.status if self.status in AssetStatus.values() else "",
            group=self.group if self.group in GROUPS else "",
            sort=self.sort if self.sort in SORTS else "code",
            page=max(1, self.page),
            per_page=self.per_page if self.per_page in PER_PAGE_CHOICES else DEFAULT_PER_PAGE,
        )


@dataclass(frozen=True)
class AssetRow:
    """Γραμμή λίστας (ό,τι δείχνει η οθόνη και η εξαγωγή του M1-T09)."""

    id: int
    code: str
    kt_code: str | None
    local_code: str | None
    description: str
    category_id: int | None
    category: str
    location_id: int | None
    location: str
    location_sort: int
    status: str
    status_label: str
    model_key: str
    quantity: int
    serial: str
    hostname: str
    os: str
    summary: MachineSummary
    parent_code: str | None
    haystack: str = field(repr=False, default="")
    # Πρόσθετα τοπικά πεδία (δυναμική αναφορά, M3-T04)
    ip: str = ""
    mac: str = ""
    switch_port: str = ""
    acquired_year: int | None = None
    funding: str = ""
    warranty_until: date | None = None
    tags: str = ""
    notes: str = ""

    @property
    def is_local(self) -> bool:
        return self.kt_code is None


@dataclass(frozen=True)
class Group:
    """Ομάδα της ομαδοποίησης (π.χ. «5× DELL VOSTRO 3681»)· `param` = φίλτρο της ομάδας."""

    label: str
    count: int
    quantity: int
    param: tuple[str, str] | None


@dataclass(frozen=True)
class AssetPage:
    rows: list[AssetRow]
    total: int
    total_quantity: int
    page: int
    pages: int
    per_page: int
    groups: list[Group]

    @property
    def first_index(self) -> int:
        return (self.page - 1) * self.per_page + 1 if self.total else 0

    @property
    def last_index(self) -> int:
        return min(self.page * self.per_page, self.total)


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    count: int = 0


@dataclass(frozen=True)
class FilterOptions:
    locations: list[Option]
    categories: list[Option]
    statuses: list[Option]
    models: list[str]
    os: list[Option]
    snapshots: list[Option]


# ── Λίστα ──


def _parsed(asset: Asset) -> list[ParsedComponent]:
    return [
        ParsedComponent(ComponentKind(c.kind), c.text, c.parsed_json or {})
        for c in asset.components
    ]


def _row(asset: Asset) -> AssetRow:
    summary = summarize(_parsed(asset))
    status = AssetStatus(asset.status)
    haystack = match_key(
        " ".join(
            filter(
                None,
                [
                    asset.kt_code,
                    asset.local_code,
                    asset.description,
                    asset.serial,
                    asset.hostname,
                    asset.notes,
                    asset.tags,
                ],
            )
        )
    )
    return AssetRow(
        id=asset.id,
        code=asset.code,
        kt_code=asset.kt_code,
        local_code=asset.local_code,
        description=asset.description,
        category_id=asset.category_id,
        category=asset.category.name if asset.category else NO_CATEGORY,
        location_id=asset.location_id,
        location=asset.location.official_name if asset.location else NO_LOCATION,
        location_sort=asset.location.sort if asset.location else 1_000_000,
        status=status.value,
        status_label=status.label,
        model_key=asset.model_key or "",
        quantity=asset.quantity,
        serial=asset.serial or "",
        hostname=asset.hostname or "",
        os=os_label(summary),
        summary=summary,
        parent_code=asset.parent.code if asset.parent else None,
        haystack=haystack,
        ip=asset.ip or "",
        mac=asset.mac or "",
        switch_port=asset.switch_port or "",
        acquired_year=asset.acquired_year,
        funding=asset.funding or "",
        warranty_until=asset.warranty_until,
        tags=asset.tags or "",
        notes=asset.notes or "",
    )


def _load_rows(session: Session, query: AssetQuery) -> list[AssetRow]:
    stmt = select(Asset).options(
        joinedload(Asset.location),
        joinedload(Asset.category),
        joinedload(Asset.parent),
        selectinload(Asset.components),
    )
    if not query.with_subitems:
        stmt = stmt.where(Asset.parent_asset_id.is_(None))
    if query.location_id is not None:
        stmt = stmt.where(Asset.location_id == query.location_id)
    if query.category_id is not None:
        stmt = stmt.where(Asset.category_id == query.category_id)
    if query.status:
        stmt = stmt.where(Asset.status == query.status)
    if query.model:
        stmt = stmt.where(Asset.model_key == query.model)
    if query.snapshot_id is not None:
        stmt = stmt.where(Asset.first_snapshot_id == query.snapshot_id)
    if query.local_only:
        stmt = stmt.where(Asset.kt_code.is_(None))
    rows = [_row(a) for a in session.scalars(stmt).unique()]
    if query.os:
        rows = [r for r in rows if r.os == query.os]
    if query.q:
        rows = [r for r in rows if matches(r.haystack, query.q)]
    return rows


_SORT_KEYS: dict[str, Callable[[AssetRow], Any]] = {
    "code": lambda r: (r.kt_code is None, sort_key(r.code)),
    "description": lambda r: (sort_key(r.description), sort_key(r.code)),
    "category": lambda r: (sort_key(r.category), sort_key(r.code)),
    "location": lambda r: (r.location_sort, sort_key(r.location), sort_key(r.code)),
    "status": lambda r: (r.status_label, sort_key(r.code)),
    "quantity": lambda r: (r.quantity, sort_key(r.code)),
}


def _group(rows: list[AssetRow], by: str) -> list[Group]:
    if not by:
        return []
    buckets: dict[tuple[str, tuple[str, str] | None], list[AssetRow]] = defaultdict(list)
    for r in rows:
        if by == "location":
            key = (r.location, ("location_id", str(r.location_id)) if r.location_id else None)
        elif by == "category":
            key = (r.category, ("category_id", str(r.category_id)) if r.category_id else None)
        elif by == "model":
            key = (r.model_key or NO_MODEL, ("model", r.model_key) if r.model_key else None)
        elif by == "status":
            key = (r.status_label, ("status", r.status))
        else:
            key = (r.os, ("os", r.os))
        buckets[key].append(r)
    groups = [
        Group(label, len(items), sum(i.quantity for i in items), param)
        for (label, param), items in buckets.items()
    ]
    groups.sort(key=lambda g: (-g.count, sort_key(g.label)))
    return groups


def list_assets(session: Session, query: AssetQuery) -> AssetPage:
    """Λίστα ειδών του τρέχοντος μητρώου (FR-AST-01..03)."""
    query = query.normalized()
    rows = _load_rows(session, query)
    rows.sort(key=_SORT_KEYS[query.sort], reverse=query.desc)
    total = len(rows)
    pages = max(1, math.ceil(total / query.per_page))
    page = min(query.page, pages)
    start = (page - 1) * query.per_page
    return AssetPage(
        rows=rows[start : start + query.per_page],
        total=total,
        total_quantity=sum(r.quantity for r in rows),
        page=page,
        pages=pages,
        per_page=query.per_page,
        groups=_group(rows, query.group),
    )


def all_rows(session: Session, query: AssetQuery) -> list[AssetRow]:
    """Όλες οι γραμμές με τα ίδια φίλτρα/ταξινόμηση, χωρίς σελιδοποίηση (εξαγωγή, M1-T09)."""
    query = query.normalized()
    rows = _load_rows(session, query)
    rows.sort(key=_SORT_KEYS[query.sort], reverse=query.desc)
    return rows


def location_options(session: Session) -> list[Option]:
    """Χώροι για επιλογή (σειρά χώρων, ενεργοί)."""
    locations = session.scalars(select(Location).where(Location.active.is_(True))).all()
    return [
        Option(str(loc.id), loc.official_name)
        for loc in sorted(locations, key=lambda x: (x.sort, sort_key(x.official_name)))
    ]


def status_options() -> list[Option]:
    return [Option(s.value, s.label) for s in AssetStatus]


def filter_options(session: Session) -> FilterOptions:
    """Επιλογές των φίλτρων, με πλήθος κύριων ειδών όπου έχει νόημα."""
    rows = _load_rows(session, AssetQuery())
    per_location: dict[int | None, int] = defaultdict(int)
    per_category: dict[int | None, int] = defaultdict(int)
    per_status: dict[str, int] = defaultdict(int)
    per_os: dict[str, int] = defaultdict(int)
    for r in rows:
        per_location[r.location_id] += 1
        per_category[r.category_id] += 1
        per_status[r.status] += 1
        per_os[r.os] += 1

    locations = session.scalars(select(Location).order_by(Location.sort)).all()
    categories = sorted(session.scalars(select(Category)).all(), key=lambda c: sort_key(c.name))
    snapshots = session.scalars(select(Snapshot).order_by(Snapshot.inventory_date.desc())).all()
    models = sorted({r.model_key for r in rows if r.model_key}, key=sort_key)
    return FilterOptions(
        locations=[
            Option(str(loc.id), loc.official_name, per_location.get(loc.id, 0))
            for loc in sorted(locations, key=lambda x: (x.sort, sort_key(x.official_name)))
        ],
        categories=[Option(str(c.id), c.name, per_category.get(c.id, 0)) for c in categories],
        statuses=[Option(s.value, s.label, per_status.get(s.value, 0)) for s in AssetStatus],
        models=models,
        os=[
            Option(label, label, n)
            for label, n in sorted(per_os.items(), key=lambda x: sort_key(x[0]))
        ],
        snapshots=[
            Option(str(s.id), f"{s.inventory_no} / {s.inventory_date:%d/%m/%Y}") for s in snapshots
        ],
    )


# ── Εξαγωγή (FR-REP-03) ──

EXPORT_TITLE = "Εξοπλισμός"


def describe_query(session: Session, query: AssetQuery) -> list[tuple[str, str]]:
    """Τα ενεργά κριτήρια με ελληνικές ετικέτες (φύλλο «Κριτήρια» της εξαγωγής)."""
    query = query.normalized()
    out: list[tuple[str, str]] = []
    if query.q:
        out.append(("Αναζήτηση", query.q))
    if query.location_id is not None:
        loc = session.get(Location, query.location_id)
        out.append(("Χώρος", loc.official_name if loc else f"#{query.location_id}"))
    if query.category_id is not None:
        cat = session.get(Category, query.category_id)
        out.append(("Κατηγορία", cat.name if cat else f"#{query.category_id}"))
    if query.status:
        out.append(("Κατάσταση", AssetStatus(query.status).label))
    if query.os:
        out.append(("Λειτουργικό σύστημα", query.os))
    if query.model:
        out.append(("Μοντέλο", query.model))
    if query.snapshot_id is not None:
        snap = session.get(Snapshot, query.snapshot_id)
        label = f"{snap.inventory_no} / {snap.inventory_date:%d/%m/%Y}" if snap else "—"
        out.append(("Απογραφή εισαγωγής", label))
    if query.local_only:
        out.append(("Μόνο τοπικά", "Ναι"))
    if query.with_subitems:
        out.append(("Με υποστοιχεία", "Ναι"))
    if query.group:
        out.append(("Ομαδοποίηση ανά", GROUPS[query.group]))
    out.append(("Ταξινόμηση", SORTS[query.sort] + (" (φθίνουσα)" if query.desc else "")))
    return out


def export_assets(session: Session, query: AssetQuery, generated_at: str) -> Export:
    """Η λίστα της οθόνης (ίδια φίλτρα/ταξινόμηση/στήλες), όλες οι σελίδες.

    `generated_at`: ημερομηνία/ώρα εξαγωγής ήδη μορφοποιημένη στη ζώνη της εφαρμογής.
    """
    query = query.normalized()
    rows = all_rows(session, query)
    columns = [
        Column("Κωδικός", 12),
        Column("Περιγραφή", 50),
        Column("Κατηγορία", 22),
        Column("Χώρος", 26),
        Column("Κατάσταση", 16),
        Column("ΛΣ", 16),
        Column("Ποσότητα", 10, "int"),
    ]
    if query.with_subitems:
        columns.append(Column("Υποστοιχείο του", 14))
    data: list[list[Any]] = []
    for r in rows:
        line: list[Any] = [
            r.code,
            r.description,
            r.category,
            r.location,
            r.status_label,
            r.os if r.summary.os_family else "",
            r.quantity,
        ]
        if query.with_subitems:
            line.append(r.parent_code or "")
        data.append(line)

    extra: list[Sheet] = []
    if query.group:
        groups = _group(rows, query.group)
        extra.append(
            Sheet(
                f"Ανά {GROUPS[query.group].lower()}",
                [
                    Column(GROUPS[query.group], 40),
                    Column("Είδη", 10, "int"),
                    Column("Ποσότητα", 10, "int"),
                ],
                [[g.label, g.count, g.quantity] for g in groups],
            )
        )
    criteria = [
        ("Εξαγωγή", generated_at),
        ("Είδη", str(len(rows))),
        ("Συνολική ποσότητα", str(sum(r.quantity for r in rows))),
        *describe_query(session, query),
    ]
    return Export(main=Sheet(EXPORT_TITLE, columns, data), extra=extra, criteria=criteria)


# ── Καρτέλα είδους (FR-AST-04) ──


@dataclass(frozen=True)
class OfficialRecord:
    """Εμφάνιση του είδους σε απογραφή (επίσημα στοιχεία, μόνο ανάγνωση)."""

    snapshot_id: int
    inventory_no: str
    inventory_date: date
    final: bool
    item: SnapshotItem


@dataclass(frozen=True)
class AssetDetail:
    asset: Asset
    row: AssetRow
    official: list[OfficialRecord]  # νεότερη πρώτη
    events: list[Event]  # νεότερο πρώτο

    @property
    def latest_official(self) -> OfficialRecord | None:
        return self.official[0] if self.official else None


def describe_event(session: Session, event: Event) -> str:
    """Λεπτομέρειες γεγονότος για το ιστορικό της καρτέλας."""
    from app.services.asset_edit import FIELD_LABELS, describe_change

    data = event.data_json or {}
    if event.type == "imported" and data.get("inventory_no"):
        return f"Απογραφή {data['inventory_no']}"
    note = f" ({data['note']})" if data.get("note") else ""
    if event.type in ("found", "missing") and data.get("campaign"):
        return f"Καμπάνια «{data['campaign']}»{note}"
    if data.get("campaign"):
        note += f" · καμπάνια «{data['campaign']}»"
    if event.type == "created":
        parts = ["Νέο είδος" + (" (τοπικό)" if not data.get("kt_code") else "")]
        if data.get("parent"):
            parts.append(f"υποστοιχείο του {data['parent']}")
        return " · ".join(parts) + note
    if event.type == "ticket" and data.get("ticket"):
        from app.domain.enums import TicketStatus

        labels = {s.value: s.label for s in TicketStatus}
        text = f"Βλάβη #{data['ticket']} «{data.get('title', '')}»"
        if data.get("action") == "opened":
            return text + " — άνοιγμα"
        old_label = labels.get(data.get("from") or "", "—")
        return text + f" — {old_label} → {labels.get(data.get('to') or '', '—')}"
    if event.type == "kt_linked" and data.get("kt_code"):
        return f"Σύνδεση με {data['kt_code']} (τοπικός {data.get('local_code') or '—'})"
    if event.type == "moved" and isinstance(data.get("to"), dict):
        before = (data.get("from") or {}).get("location") or "—"
        return f"Χώρος: {before} → {data['to'].get('location') or '—'}{note}"
    if event.type == "status" and isinstance(data.get("to"), dict):
        old = (data.get("from") or {}).get("status")
        new = data["to"].get("status")
        labels = {s.value: s.label for s in AssetStatus}
        old_label = labels.get(old or "", old or "—")
        new_label = labels.get(new or "", new or "—")
        return f"Κατάσταση: {old_label} → {new_label}{note}"
    if event.type == "edited" and isinstance(data.get("attachment"), dict):
        att = data["attachment"]
        verb = "Προσθήκη" if att.get("action") == "add" else "Διαγραφή"
        what = "φωτογραφίας" if att.get("kind") == "photo" else "εγγράφου"
        return f"{verb} {what}: {att.get('name', '')}"
    if event.type == "edited" and isinstance(data.get("software"), dict):
        sw = data["software"]
        verb = "Εγκατάσταση" if sw.get("action") == "add" else "Απεγκατάσταση"
        name = " ".join(filter(None, [sw.get("name"), sw.get("version")]))
        return f"{verb} λογισμικού: {name}"
    if event.type == "edited" and isinstance(data.get("os_image"), dict):
        img = data["os_image"]
        verb = "Προσθήκη" if img.get("action") == "add" else "Αφαίρεση"
        return f"{verb} εικόνας ΛΣ: {img.get('name', '')}"
    if event.type == "edited" and isinstance(data.get("component"), dict):
        comp = data["component"]
        kind = (
            ComponentKind(comp["kind"]).label if comp.get("kind") in ComponentKind.values() else ""
        )
        verb = {"add": "Προσθήκη", "update": "Αλλαγή", "remove": "Αφαίρεση"}.get(
            comp.get("action"), ""
        )
        text = f"{verb} συστατικού: {kind} {comp.get('text', '')}".strip()
        if comp.get("action") == "update" and isinstance(comp.get("before"), dict):
            text += f" (πριν: {comp['before'].get('text', '')})"
        return text
    if event.type == "edited" and isinstance(data.get("fields"), dict):
        parts = []
        for name, (before, after) in data["fields"].items():
            label = FIELD_LABELS.get(name, name)
            old = describe_change(session, name, before)
            new = describe_change(session, name, after)
            parts.append(f"{label}: {old} → {new}")
        return " · ".join(parts)
    return ""


def normalize_code(raw: str) -> str | None:
    """Κωδικός από URL/αναζήτηση → κανονική μορφή (ΚΤ-nnnnnn ή ΤΟΠ-nnnn), αλλιώς None."""
    for normalize in (normalize_kt_code, normalize_local_code):
        try:
            return normalize(raw)
        except InvalidCodeError:
            continue
    return None


def get_asset_detail(session: Session, raw_code: str) -> AssetDetail | None:
    code = normalize_code(raw_code)
    if code is None:
        return None
    asset = session.scalars(
        select(Asset)
        .where((Asset.kt_code == code) | (Asset.local_code == code))
        .options(
            joinedload(Asset.location),
            joinedload(Asset.category),
            joinedload(Asset.parent),
            selectinload(Asset.components),
            selectinload(Asset.subitems),
            selectinload(Asset.events),
            selectinload(Asset.attachments),
        )
    ).first()
    if asset is None:
        return None
    official: list[OfficialRecord] = []
    if asset.kt_code:
        found = session.execute(
            select(SnapshotItem, Snapshot)
            .join(Snapshot, SnapshotItem.snapshot_id == Snapshot.id)
            .where(SnapshotItem.kt_code == asset.kt_code)
            .order_by(Snapshot.inventory_date.desc(), Snapshot.id.desc())
        ).all()
        official = [
            OfficialRecord(s.id, s.inventory_no, s.inventory_date, s.state == "final", item)
            for item, s in found
        ]
    events = sorted(asset.events, key=lambda e: (e.ts, e.id), reverse=True)
    return AssetDetail(asset=asset, row=_row(asset), official=official, events=events)
