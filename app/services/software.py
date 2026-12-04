"""Λογισμικό & εικόνες ΛΣ (M6-T04, FR-TEC-04, αναφορά R10).

- **Κατάλογος λογισμικού** (`software`): όνομα, έκδοση, άδεια, πλατφόρμες, μάθημα, σύνδεσμος,
  οδηγία/εντολή εγκατάστασης.
- **Εικόνες ΛΣ** (`os_image`): LTSP image, εικόνα Windows κ.λπ.· οι σταθμοί δηλώνουν ποιες
  εικόνες τρέχουν (`asset_image` — π.χ. dual boot).
- **Εγκαταστάσεις** (`software_install`): σε εικόνα (ισχύει για όλους τους σταθμούς της) ή
  απευθείας σε είδος.

Το «λογισμικό ενός σταθμού» = απευθείας εγκαταστάσεις + εγκαταστάσεις των εικόνων του.
Κάθε αλλαγή που αφορά είδος γράφει `event` `edited` (`{"software": …}` ή `{"os_image": …}`)
και `audit_log`· οι αλλαγές καταλόγου/εικόνων γράφουν `audit_log` (`software`, `os_image`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    Asset,
    AssetImage,
    AuditLog,
    Event,
    Location,
    OsImage,
    Software,
    SoftwareInstall,
)
from app.domain.enums import AssetStatus, EventOrigin, EventType, ImageKind, SoftwareLicense
from app.domain.fields import FieldError, multiline_text, optional_text, parse_date
from app.domain.software import join_platforms, normalize_url, split_codes, split_platforms
from app.domain.text import search_key, sort_key
from app.exporters.table import Cell, Column, Export, Sheet

NAME_MAX = 200
VERSION_MAX = 50
COURSE_MAX = 200
IMAGE_NAME_MAX = 100
TEXT_MAX = 5000
NOTE_MAX = 300
MAX_TARGETS = 500

LABELS = {
    "name": "Όνομα",
    "version": "Έκδοση",
    "license": "Άδεια",
    "platforms": "Πλατφόρμες",
    "course": "Μάθημα / χρήση",
    "url": "Σύνδεσμος",
    "install_hint": "Εγκατάσταση (εντολή/οδηγίες)",
    "notes": "Σημειώσεις",
    "kind": "Είδος εικόνας",
    "built_at": "Ημερομηνία δημιουργίας",
    "installed_at": "Ημερομηνία εγκατάστασης",
    "codes": "Κωδικοί ειδών",
    "location": "Χώρος",
    "image": "Εικόνα",
    "software": "Λογισμικό",
}


class SoftwareError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def software_label(sw: Software) -> str:
    return f"{sw.name} {sw.version}" if sw.version else sw.name


# ── κοινά ──


def _text(form: Mapping[str, str], name: str, max_len: int, multiline: bool = False) -> str | None:
    try:
        if multiline:
            return multiline_text(form.get(name), max_len)
        return optional_text(form.get(name), max_len)
    except FieldError as exc:
        raise SoftwareError(f"{LABELS[name]}: {exc}", name) from None


def _date(form: Mapping[str, str], name: str) -> date | None:
    try:
        return parse_date(form.get(name))
    except FieldError as exc:
        raise SoftwareError(f"{LABELS[name]}: {exc}", name) from None


def _choice(value: str | None, allowed: tuple[str, ...], name: str, default: str) -> str:
    value = value or default
    if value not in allowed:
        raise SoftwareError(f"{LABELS[name]}: μη έγκυρη τιμή.", name)
    return value


def _audit(session: Session, entity: str, entity_id: Any, action: str, **data: Any) -> None:
    session.add(AuditLog(entity=entity, entity_id=str(entity_id), action=action, **data))


def _asset_event(asset: Asset, key: str, data: dict[str, Any]) -> None:
    asset.events.append(Event(type=EventType.EDITED, origin=EventOrigin.UI, data_json={key: data}))


def _changes(obj: Any, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for name, value in values.items():
        old = getattr(obj, name)
        if old != value:
            before[name] = old.isoformat() if isinstance(old, date) else old
            after[name] = value.isoformat() if isinstance(value, date) else value
            setattr(obj, name, value)
    return before, after


# ── κατάλογος λογισμικού ──


def parse_software(form: Mapping[str, str], platforms: Sequence[str]) -> dict[str, Any]:
    name = _text(form, "name", NAME_MAX)
    if not name:
        raise SoftwareError("Γράψτε το όνομα του λογισμικού.", "name")
    try:
        url = normalize_url(form.get("url"))
    except ValueError as exc:
        raise SoftwareError(f"{LABELS['url']}: {exc}", "url") from None
    return {
        "name": name,
        "version": _text(form, "version", VERSION_MAX),
        "license": _choice(
            form.get("license"),
            SoftwareLicense.values(),
            "license",
            SoftwareLicense.OPEN_SOURCE.value,
        ),
        "platforms": join_platforms(platforms),
        "course": _text(form, "course", COURSE_MAX),
        "url": url,
        "install_hint": _text(form, "install_hint", TEXT_MAX, multiline=True),
        "notes": _text(form, "notes", TEXT_MAX, multiline=True),
    }


def _check_unique(session: Session, values: dict[str, Any], own_id: int | None) -> None:
    key = (search_key(values["name"]), search_key(values["version"] or ""))
    for sw in session.scalars(select(Software)):
        if sw.id != own_id and (search_key(sw.name), search_key(sw.version or "")) == key:
            raise SoftwareError("Υπάρχει ήδη λογισμικό με αυτό το όνομα και την έκδοση.", "name")


def create_software(
    session: Session, form: Mapping[str, str], platforms: Sequence[str]
) -> Software:
    """FR-TEC-04: νέο λογισμικό στον κατάλογο."""
    values = parse_software(form, platforms)
    _check_unique(session, values, None)
    sw = Software(**values)
    session.add(sw)
    session.flush()
    _audit(
        session,
        "software",
        sw.id,
        "create",
        after_json={k: v for k, v in values.items() if v is not None},
    )
    return sw


def update_software(
    session: Session, sw: Software, form: Mapping[str, str], platforms: Sequence[str]
) -> list[str]:
    values = parse_software(form, platforms)
    _check_unique(session, values, sw.id)
    before, after = _changes(sw, values)
    if not after:
        return []
    session.flush()
    _audit(session, "software", sw.id, "update", before_json=before, after_json=after)
    return [LABELS[k] for k in after]


def delete_software(session: Session, sw: Software) -> None:
    if sw.installs:
        raise SoftwareError(
            "Το λογισμικό έχει εγκαταστάσεις — αφαιρέστε τις πρώτα από τις εικόνες/τα είδη."
        )
    _audit(session, "software", sw.id, "delete", before_json={"name": software_label(sw)})
    session.delete(sw)
    session.flush()


def get_software(session: Session, software_id: int) -> Software | None:
    return session.scalar(
        select(Software)
        .where(Software.id == software_id)
        .options(
            selectinload(Software.installs).selectinload(SoftwareInstall.asset),
            selectinload(Software.installs)
            .selectinload(SoftwareInstall.os_image)
            .selectinload(OsImage.stations),
        )
    )


@dataclass
class SoftwareFilters:
    q: str = ""
    platform: str | None = None
    license: str | None = None

    @classmethod
    def from_query(cls, params: Mapping[str, Any]) -> SoftwareFilters:
        from app.domain.enums import Platform

        platform = params.get("platform") or None
        lic = params.get("license") or None
        return cls(
            q=str(params.get("q") or "").strip()[:100],
            platform=platform if platform in Platform.values() else None,
            license=lic if lic in SoftwareLicense.values() else None,
        )


@dataclass(frozen=True)
class SoftwareRow:
    software: Software
    images: list[OsImage]
    assets: list[Asset]  # απευθείας εγκαταστάσεις
    stations: int  # σταθμοί που το έχουν (απευθείας ή μέσω εικόνας)


def list_software(session: Session, filters: SoftwareFilters) -> list[SoftwareRow]:
    stmt = select(Software).options(
        selectinload(Software.installs).selectinload(SoftwareInstall.asset),
        selectinload(Software.installs)
        .selectinload(SoftwareInstall.os_image)
        .selectinload(OsImage.stations),
    )
    rows: list[SoftwareRow] = []
    key = search_key(filters.q) if filters.q else ""
    for sw in session.scalars(stmt):
        if filters.platform and filters.platform not in split_platforms(sw.platforms):
            continue
        if filters.license and sw.license != filters.license:
            continue
        if key:
            hay = search_key(" ".join(filter(None, [sw.name, sw.version, sw.course, sw.notes])))
            if key not in hay:
                continue
        images = [i.os_image for i in sw.installs if i.os_image is not None]
        assets = [i.asset for i in sw.installs if i.asset is not None]
        station_ids = {a.id for a in assets} | {
            st.asset_id for img in images for st in img.stations
        }
        rows.append(
            SoftwareRow(
                sw,
                sorted(images, key=lambda i: sort_key(i.name)),
                sorted(assets, key=lambda a: a.code),
                len(station_ids),
            )
        )
    rows.sort(key=lambda r: (sort_key(r.software.name), r.software.version or ""))
    return rows


def software_options(session: Session) -> list[tuple[str, str]]:
    items = session.scalars(select(Software)).all()
    return [
        (str(sw.id), software_label(sw))
        for sw in sorted(items, key=lambda s: (sort_key(s.name), s.version or ""))
    ]


# ── εικόνες ΛΣ ──


def parse_image(form: Mapping[str, str]) -> dict[str, Any]:
    name = _text(form, "name", IMAGE_NAME_MAX)
    if not name:
        raise SoftwareError("Γράψτε το όνομα της εικόνας.", "name")
    return {
        "name": name,
        "kind": _choice(form.get("kind"), ImageKind.values(), "kind", ImageKind.LTSP.value),
        "version": _text(form, "version", VERSION_MAX),
        "built_at": _date(form, "built_at"),
        "notes": _text(form, "notes", TEXT_MAX, multiline=True),
    }


def _check_image_name(session: Session, name: str, own_id: int | None) -> None:
    for img in session.scalars(select(OsImage)):
        if img.id != own_id and search_key(img.name) == search_key(name):
            raise SoftwareError("Υπάρχει ήδη εικόνα με αυτό το όνομα.", "name")


def create_image(session: Session, form: Mapping[str, str]) -> OsImage:
    values = parse_image(form)
    _check_image_name(session, values["name"], None)
    img = OsImage(**values)
    session.add(img)
    session.flush()
    _audit(
        session,
        "os_image",
        img.id,
        "create",
        after_json={
            k: (v.isoformat() if isinstance(v, date) else v)
            for k, v in values.items()
            if v is not None
        },
    )
    return img


def update_image(session: Session, img: OsImage, form: Mapping[str, str]) -> list[str]:
    values = parse_image(form)
    _check_image_name(session, values["name"], img.id)
    before, after = _changes(img, values)
    if not after:
        return []
    session.flush()
    _audit(session, "os_image", img.id, "update", before_json=before, after_json=after)
    return [LABELS[k] for k in after]


def delete_image(session: Session, img: OsImage) -> None:
    """Μόνο χωρίς σταθμούς — το λογισμικό της εικόνας διαγράφεται μαζί της."""
    if img.stations:
        raise SoftwareError("Η εικόνα χρησιμοποιείται από σταθμούς — αφαιρέστε τους πρώτα.")
    _audit(
        session,
        "os_image",
        img.id,
        "delete",
        before_json={
            "name": img.name,
            "software": [software_label(i.software) for i in img.installs],
        },
    )
    session.delete(img)
    session.flush()


def get_image(session: Session, image_id: int) -> OsImage | None:
    return session.scalar(
        select(OsImage)
        .where(OsImage.id == image_id)
        .options(
            selectinload(OsImage.installs).selectinload(SoftwareInstall.software),
            selectinload(OsImage.stations)
            .selectinload(AssetImage.asset)
            .selectinload(Asset.location),
        )
    )


@dataclass(frozen=True)
class ImageRow:
    image: OsImage
    software: int
    stations: int


def list_images(session: Session) -> list[ImageRow]:
    images = session.scalars(
        select(OsImage).options(selectinload(OsImage.installs), selectinload(OsImage.stations))
    ).all()
    return [
        ImageRow(img, len(img.installs), len(img.stations))
        for img in sorted(images, key=lambda i: sort_key(i.name))
    ]


def image_options(session: Session) -> list[tuple[str, str]]:
    return [(str(r.image.id), r.image.name) for r in list_images(session)]


# ── επιλογή ειδών (κωδικοί ή χώρος) ──


def resolve_assets(session: Session, form: Mapping[str, str]) -> list[Asset]:
    """Είδη από `codes` (ελεύθερο κείμενο) και/ή `location` (όλα τα κύρια, μη αποσυρμένα είδη
    του χώρου, προαιρετικά μόνο της κατηγορίας `category`)."""
    from app.services.assets import normalize_code

    assets: dict[int, Asset] = {}
    unknown: list[str] = []
    for raw in split_codes(form.get("codes")):
        code = normalize_code(raw)
        asset = (
            session.scalar(
                select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code))
            )
            if code
            else None
        )
        if asset is None:
            unknown.append(raw)
        else:
            assets[asset.id] = asset
    if unknown:
        raise SoftwareError("Άγνωστοι κωδικοί: " + ", ".join(unknown[:10]) + ".", "codes")
    loc = (form.get("location") or "").strip()
    if loc:
        location = session.get(Location, int(loc)) if loc.isdigit() else None
        if location is None:
            raise SoftwareError("Άγνωστος χώρος.", "location")
        stmt = select(Asset).where(
            Asset.location_id == location.id,
            Asset.parent_asset_id.is_(None),
            Asset.status.not_in([AssetStatus.DISPOSED.value, AssetStatus.MISSING.value]),
        )
        cat = (form.get("category") or "").strip()
        if cat.isdigit():
            stmt = stmt.where(Asset.category_id == int(cat))
        for asset in session.scalars(stmt):
            assets[asset.id] = asset
    if not assets:
        raise SoftwareError("Δώστε κωδικούς ή επιλέξτε χώρο.", "codes")
    if len(assets) > MAX_TARGETS:
        raise SoftwareError(f"Το πολύ {MAX_TARGETS} είδη τη φορά.", "codes")
    return sorted(assets.values(), key=lambda a: a.code)


# ── σταθμοί ↔ εικόνες ──


def assign_image(session: Session, img: OsImage, assets: list[Asset]) -> int:
    """Δηλώνει ότι τα είδη τρέχουν την εικόνα· επιστρέφει πόσα προστέθηκαν (τα υπάρχοντα μένουν)."""
    existing = {st.asset_id for st in img.stations}
    added = 0
    for asset in assets:
        if asset.id in existing:
            continue
        img.stations.append(AssetImage(asset=asset))
        _asset_event(asset, "os_image", {"action": "add", "name": img.name})
        _audit(
            session,
            "asset_image",
            asset.code,
            "create",
            after_json={"asset": asset.code, "image": img.name},
        )
        existing.add(asset.id)
        added += 1
    session.flush()
    return added


def unassign_image(session: Session, img: OsImage, asset: Asset) -> None:
    link = next((st for st in img.stations if st.asset_id == asset.id), None)
    if link is None:
        raise SoftwareError("Ο σταθμός δεν έχει αυτή την εικόνα.")
    img.stations.remove(link)
    session.delete(link)
    _asset_event(asset, "os_image", {"action": "remove", "name": img.name})
    _audit(
        session,
        "asset_image",
        asset.code,
        "delete",
        before_json={"asset": asset.code, "image": img.name},
    )
    session.flush()


# ── εγκαταστάσεις ──


def _install_extra(form: Mapping[str, str]) -> dict[str, Any]:
    return {
        "installed_at": _date(form, "installed_at"),
        "notes": _text(form, "notes", NOTE_MAX),
    }


def install_on_image(
    session: Session, sw: Software, img: OsImage, form: Mapping[str, str]
) -> SoftwareInstall | None:
    """Λογισμικό σε εικόνα· `None` αν υπάρχει ήδη."""
    if any(i.os_image_id == img.id for i in sw.installs):
        return None
    inst = SoftwareInstall(software=sw, os_image=img, **_install_extra(form))
    session.add(inst)
    session.flush()
    _audit(
        session,
        "software_install",
        inst.id,
        "create",
        after_json={"software": software_label(sw), "image": img.name},
    )
    return inst


def install_on_assets(
    session: Session, sw: Software, assets: list[Asset], form: Mapping[str, str]
) -> int:
    """Απευθείας εγκατάσταση σε είδη· επιστρέφει πόσες νέες (οι υπάρχουσες αγνοούνται)."""
    extra = _install_extra(form)
    existing = {i.asset_id for i in sw.installs if i.asset_id is not None}
    added = 0
    for asset in assets:
        if asset.id in existing:
            continue
        inst = SoftwareInstall(software=sw, asset=asset, **extra)
        session.add(inst)
        session.flush()
        _asset_event(
            asset,
            "software",
            {"action": "add", "name": sw.name, "version": sw.version},
        )
        _audit(
            session,
            "software_install",
            inst.id,
            "create",
            after_json={"software": software_label(sw), "asset": asset.code},
        )
        existing.add(asset.id)
        added += 1
    session.flush()
    return added


def remove_install(session: Session, inst: SoftwareInstall) -> None:
    sw = inst.software
    if inst.asset is not None:
        _asset_event(
            inst.asset, "software", {"action": "remove", "name": sw.name, "version": sw.version}
        )
    _audit(
        session,
        "software_install",
        inst.id,
        "delete",
        before_json={
            "software": software_label(sw),
            "asset": inst.asset.code if inst.asset else None,
            "image": inst.os_image.name if inst.os_image else None,
        },
    )
    session.delete(inst)
    session.flush()


def get_install(session: Session, install_id: int) -> SoftwareInstall | None:
    return session.get(SoftwareInstall, install_id)


# ── λογισμικό σταθμού (καρτέλα/δελτίο) ──


@dataclass(frozen=True)
class StationItem:
    software: Software
    source: str  # «απευθείας» ή όνομα εικόνας
    install: SoftwareInstall


@dataclass
class AssetSoftware:
    images: list[OsImage] = field(default_factory=list)
    direct: list[SoftwareInstall] = field(default_factory=list)
    via_images: list[StationItem] = field(default_factory=list)

    @property
    def items(self) -> list[StationItem]:
        """Όλο το λογισμικό του σταθμού, ταξινομημένο (ένα ανά λογισμικό — πρώτα το απευθείας)."""
        seen: dict[int, StationItem] = {}
        for inst in self.direct:
            seen[inst.software_id] = StationItem(inst.software, "απευθείας", inst)
        for item in self.via_images:
            seen.setdefault(item.software.id, item)
        return sorted(
            seen.values(), key=lambda i: (sort_key(i.software.name), i.software.version or "")
        )

    @property
    def empty(self) -> bool:
        return not (self.images or self.direct)


def asset_software(session: Session, asset: Asset) -> AssetSoftware:
    links = session.scalars(
        select(AssetImage)
        .where(AssetImage.asset_id == asset.id)
        .options(
            selectinload(AssetImage.os_image)
            .selectinload(OsImage.installs)
            .selectinload(SoftwareInstall.software)
        )
    ).all()
    images = sorted((link.os_image for link in links), key=lambda i: sort_key(i.name))
    direct = list(
        session.scalars(
            select(SoftwareInstall)
            .where(SoftwareInstall.asset_id == asset.id)
            .options(selectinload(SoftwareInstall.software))
        )
    )
    direct.sort(key=lambda i: sort_key(i.software.name))
    via = [StationItem(inst.software, img.name, inst) for img in images for inst in img.installs]
    return AssetSoftware(images, direct, via)


# ── R10: λογισμικό ανά σταθμό / εικόνα ──


@dataclass(frozen=True)
class Station:
    asset: Asset
    images: list[OsImage]
    sources: dict[int, str]  # software_id → «απευθείας» / όνομα εικόνας (ή «α + εικόνα»)

    @property
    def seat(self) -> str:
        return self.asset.seat.label if self.asset.seat is not None else ""


@dataclass
class R10:
    location: Location | None
    stations: list[Station]
    software: list[Software]
    images: list[OsImage]

    def mark(self, station: Station, sw: Software) -> str:
        """Σύμβολο πίνακα: «●» απευθείας, «Ε» μέσω εικόνας, «●Ε» και τα δύο, «» τίποτα."""
        source = station.sources.get(sw.id)
        if source is None:
            return ""
        direct = "απευθείας" in source
        via = source != "απευθείας"
        return ("●" if direct else "") + ("Ε" if via else "")

    def coverage(self, sw: Software) -> int:
        return sum(1 for st in self.stations if sw.id in st.sources)


def build_r10(session: Session, location_id: int | None) -> R10:
    """Σταθμοί (είδη με εικόνα ή απευθείας εγκατάσταση) του χώρου και το λογισμικό τους."""
    location = session.get(Location, location_id) if location_id else None
    links = session.scalars(
        select(AssetImage).options(
            selectinload(AssetImage.asset).selectinload(Asset.seat),
            selectinload(AssetImage.asset).selectinload(Asset.location),
            selectinload(AssetImage.os_image)
            .selectinload(OsImage.installs)
            .selectinload(SoftwareInstall.software),
        )
    ).all()
    direct = session.scalars(
        select(SoftwareInstall)
        .where(SoftwareInstall.asset_id.is_not(None))
        .options(
            selectinload(SoftwareInstall.software),
            selectinload(SoftwareInstall.asset).selectinload(Asset.seat),
            selectinload(SoftwareInstall.asset).selectinload(Asset.location),
        )
    ).all()
    assets: dict[int, Asset] = {}
    images_of: dict[int, list[OsImage]] = {}
    sources: dict[int, dict[int, str]] = {}
    software: dict[int, Software] = {}

    def wanted(asset: Asset) -> bool:
        return location is None or asset.location_id == location.id

    for link in links:
        if not wanted(link.asset):
            continue
        assets[link.asset_id] = link.asset
        images_of.setdefault(link.asset_id, []).append(link.os_image)
        for inst in link.os_image.installs:
            software[inst.software_id] = inst.software
            src = sources.setdefault(link.asset_id, {})
            src[inst.software_id] = (
                f"{src[inst.software_id]} + {link.os_image.name}"
                if inst.software_id in src
                else link.os_image.name
            )
    for inst in direct:
        asset = inst.asset
        assert asset is not None
        if not wanted(asset):
            continue
        assets[asset.id] = asset
        software[inst.software_id] = inst.software
        src = sources.setdefault(asset.id, {})
        src[inst.software_id] = (
            f"απευθείας + {src[inst.software_id]}" if inst.software_id in src else "απευθείας"
        )

    def station_key(a: Asset) -> tuple[Any, ...]:
        loc_sort = a.location.sort if a.location else 0
        seat_sort = a.seat.sort if a.seat else 10**6
        return (
            loc_sort,
            sort_key(a.location.official_name if a.location else ""),
            seat_sort,
            a.code,
        )

    stations = [
        Station(
            a,
            sorted(images_of.get(a.id, []), key=lambda i: sort_key(i.name)),
            sources.get(a.id, {}),
        )
        for a in sorted(assets.values(), key=station_key)
    ]
    used_images = {img.id: img for st in stations for img in st.images}
    return R10(
        location=location,
        stations=stations,
        software=sorted(software.values(), key=lambda s: (sort_key(s.name), s.version or "")),
        images=sorted(used_images.values(), key=lambda i: sort_key(i.name)),
    )


def export_r10(report: R10, generated_at: str) -> Export:
    from app.domain.software import platform_labels

    per_station: list[list[Cell]] = []
    for st in report.stations:
        for sw in report.software:
            if sw.id in st.sources:
                per_station.append(
                    [
                        st.asset.code,
                        st.asset.description,
                        st.asset.location.official_name if st.asset.location else "",
                        st.seat,
                        ", ".join(i.name for i in st.images),
                        sw.name,
                        sw.version or "",
                        st.sources[sw.id],
                    ]
                )
    main = Sheet(
        "Ανά σταθμό",
        [
            Column("Κωδικός", 12),
            Column("Περιγραφή", 34),
            Column("Χώρος", 26),
            Column("Θέση", 8),
            Column("Εικόνες", 22),
            Column("Λογισμικό", 30),
            Column("Έκδοση", 12),
            Column("Πηγή", 22),
        ],
        per_station,
    )
    matrix = Sheet(
        "Πίνακας",
        [Column("Λογισμικό", 30), Column("Έκδοση", 10)]
        + [Column(f"{st.seat} {st.asset.code}".strip(), 14) for st in report.stations]
        + [Column("Σταθμοί", 9, "int")],
        [
            [sw.name, sw.version or ""]
            + [report.mark(st, sw) for st in report.stations]
            + [report.coverage(sw)]
            for sw in report.software
        ],
    )
    images = Sheet(
        "Εικόνες",
        [
            Column("Εικόνα", 24),
            Column("Είδος", 10),
            Column("Έκδοση", 12),
            Column("Λογισμικό", 30),
            Column("Έκδοση λογισμικού", 14),
            Column("Πλατφόρμες", 18),
        ],
        [
            [
                img.name,
                ImageKind(img.kind).label,
                img.version or "",
                inst.software.name,
                inst.software.version or "",
                platform_labels(inst.software.platforms),
            ]
            for img in report.images
            for inst in sorted(img.installs, key=lambda i: sort_key(i.software.name))
        ],
    )
    criteria = [
        ("Εξαγωγή", generated_at),
        ("Χώρος", report.location.official_name if report.location else "όλοι"),
        ("Σταθμοί", str(len(report.stations))),
        ("Λογισμικό", str(len(report.software))),
        ("Υπόμνημα", "● απευθείας εγκατάσταση · Ε μέσω εικόνας ΛΣ"),
    ]
    return Export(main, [matrix, images], criteria)
