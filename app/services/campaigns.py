"""Καμπάνιες φυσικής απογραφής (M4-T06, FR-INV-07/08, docs/04 Ροή Β).

Δημιουργία από το τρέχον μητρώο (ένα `campaign_check` ανά ενεργό είδος, αναμενόμενος χώρος =
τρέχων) → έλεγχος ανά χώρο (κινητό, σάρωση QR) → κλείσιμο: τα ευρήματα εφαρμόζονται στο μητρώο
με events `origin=campaign`, άρα εμφανίζονται ως εκκρεμότητες Κτηματολογίου (M4-T05). Όταν
εισαχθεί η επίσημη εκτύπωση, η καμπάνια συνδέεται με την απογραφή.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db.base import utcnow
from app.db.models import Asset, AuditLog, Campaign, CampaignCheck, Event, Location, Snapshot
from app.domain.enums import (
    AssetStatus,
    CampaignState,
    CheckResult,
    EventOrigin,
    EventType,
    SnapshotState,
)
from app.domain.text import clean, sort_key
from app.services.asset_create import NewAsset, create_asset
from app.services.assets import normalize_code


class CampaignError(ValueError):
    """Μη έγκυρη ενέργεια καμπάνιας (το μήνυμα εμφανίζεται στον χρήστη)."""


NO_LOCATION = 0  # «χωρίς χώρο» στις διαδρομές/ομάδες


@dataclass(frozen=True)
class LocationProgress:
    location_id: int  # NO_LOCATION για είδη χωρίς χώρο
    name: str
    total: int
    checked: int
    counts: dict[str, int]  # ανά αποτέλεσμα

    @property
    def percent(self) -> int:
        return round(100 * self.checked / self.total) if self.total else 100


@dataclass(frozen=True)
class Progress:
    locations: list[LocationProgress]

    @property
    def total(self) -> int:
        return sum(p.total for p in self.locations)

    @property
    def checked(self) -> int:
        return sum(p.checked for p in self.locations)

    @property
    def percent(self) -> int:
        return round(100 * self.checked / self.total) if self.total else 100

    def counts(self) -> dict[str, int]:
        out: Counter[str] = Counter()
        for p in self.locations:
            out.update(p.counts)
        return dict(out)


def _audit(session: Session, campaign: Campaign, action: str, data: dict[str, Any]) -> None:
    session.add(
        AuditLog(entity="campaign", entity_id=str(campaign.id), action=action, after_json=data)
    )


def open_campaign(session: Session) -> Campaign | None:
    return session.scalar(select(Campaign).where(Campaign.state == CampaignState.OPEN.value))


def list_campaigns(session: Session) -> list[Campaign]:
    return list(
        session.scalars(select(Campaign).order_by(Campaign.started_at.desc(), Campaign.id.desc()))
    )


def get_campaign(session: Session, campaign_id: int) -> Campaign | None:
    return session.get(Campaign, campaign_id)


def create_campaign(
    session: Session, name: str, notes: str | None = None, location_ids: list[int] | None = None
) -> Campaign:
    """FR-INV-07: νέα καμπάνια από το τρέχον μητρώο (όλοι οι χώροι ή οι επιλεγμένοι)."""
    name = clean(name)[:200]
    if not name:
        raise CampaignError("Δώστε όνομα καμπάνιας.")
    if open_campaign(session) is not None:
        raise CampaignError("Υπάρχει ήδη ανοιχτή καμπάνια· κλείστε την πρώτα.")
    stmt = select(Asset).where(Asset.status != AssetStatus.DISPOSED.value)
    if location_ids:
        stmt = stmt.where(Asset.location_id.in_(location_ids))
    assets = list(session.scalars(stmt.order_by(Asset.id)))
    if not assets:
        raise CampaignError("Δεν υπάρχουν είδη για έλεγχο.")
    campaign = Campaign(name=name, notes=clean(notes) or None)
    for asset in assets:
        campaign.checks.append(
            CampaignCheck(asset_id=asset.id, expected_location_id=asset.location_id)
        )
    session.add(campaign)
    session.flush()
    _audit(
        session,
        campaign,
        "create",
        {"name": name, "checks": len(assets), "locations": location_ids or "all"},
    )
    return campaign


def _location_names(session: Session) -> dict[int, str]:
    return {loc.id: loc.official_name for loc in session.scalars(select(Location))}


def progress(session: Session, campaign: Campaign) -> Progress:
    """Πρόοδος % ανά (αναμενόμενο) χώρο, στη σειρά των χώρων."""
    rows = session.execute(
        select(CampaignCheck.expected_location_id, CampaignCheck.result, func.count())
        .where(CampaignCheck.campaign_id == campaign.id)
        .group_by(CampaignCheck.expected_location_id, CampaignCheck.result)
    ).all()
    per: dict[int, Counter[str]] = {}
    for loc_id, result, n in rows:
        per.setdefault(loc_id or NO_LOCATION, Counter())[result] += n
    order = {
        loc.id: (loc.sort, sort_key(loc.official_name)) for loc in session.scalars(select(Location))
    }
    names = _location_names(session)
    items = [
        LocationProgress(
            loc_id,
            names.get(loc_id, "Χωρίς χώρο"),
            sum(c.values()),
            sum(n for r, n in c.items() if r != CheckResult.UNCHECKED.value),
            dict(c),
        )
        for loc_id, c in per.items()
    ]
    items.sort(key=lambda p: order.get(p.location_id, (10**9, ())))
    return Progress(items)


def location_checks(session: Session, campaign: Campaign, location_id: int) -> list[CampaignCheck]:
    """Η λίστα ελέγχου ενός χώρου (αναμενόμενος χώρος) — γονικά πρώτα, μετά κωδικός."""
    cond = (
        CampaignCheck.expected_location_id.is_(None)
        if location_id == NO_LOCATION
        else CampaignCheck.expected_location_id == location_id
    )
    checks = list(
        session.scalars(
            select(CampaignCheck)
            .where(CampaignCheck.campaign_id == campaign.id, cond)
            .options(
                joinedload(CampaignCheck.asset).joinedload(Asset.parent),
                joinedload(CampaignCheck.found_location),
            )
        ).unique()
    )
    checks.sort(
        key=lambda c: (
            c.asset.parent.code if c.asset.parent else c.asset.code,
            c.asset.parent is not None,
            c.asset.code,
        )
    )
    return checks


def _require_open(campaign: Campaign) -> None:
    if campaign.state != CampaignState.OPEN.value:
        raise CampaignError("Η καμπάνια είναι κλειστή.")


def get_check(session: Session, campaign: Campaign, check_id: int) -> CampaignCheck:
    check = session.get(CampaignCheck, check_id)
    if check is None or check.campaign_id != campaign.id:
        raise CampaignError("Άγνωστος έλεγχος.")
    return check


def record_check(
    session: Session,
    campaign: Campaign,
    check: CampaignCheck,
    result: str,
    found_location_id: int | None = None,
    observed_status: str | None = None,
    comment: str | None = None,
) -> None:
    """FR-INV-07: Βρέθηκε / Δεν βρέθηκε / Σε άλλο χώρο (+ κατάσταση, σχόλιο)."""
    _require_open(campaign)
    if result not in CheckResult.values():
        raise CampaignError("Άγνωστο αποτέλεσμα ελέγχου.")
    if observed_status and observed_status not in AssetStatus.values():
        raise CampaignError("Άγνωστη κατάσταση.")
    if result == CheckResult.ELSEWHERE.value:
        if found_location_id is None or session.get(Location, found_location_id) is None:
            raise CampaignError("Επιλέξτε τον χώρο όπου βρέθηκε.")
        if found_location_id == check.expected_location_id:
            result = CheckResult.FOUND.value
    if result != CheckResult.ELSEWHERE.value:
        found_location_id = (
            check.expected_location_id if result == CheckResult.FOUND.value else None
        )
    check.result = result
    check.found_location_id = found_location_id
    check.observed_status = observed_status or None
    check.comment = clean(comment)[:300] or None
    check.checked_at = None if result == CheckResult.UNCHECKED.value else utcnow()
    session.flush()


def scan_found(
    session: Session, campaign: Campaign, raw_code: str, location_id: int
) -> CampaignCheck:
    """Γρήγορη σάρωση QR/πληκτρολόγηση κωδικού: «βρέθηκε» στον χώρο όπου βρίσκεται ο ελεγκτής."""
    _require_open(campaign)
    code = normalize_code(unquote(raw_code.strip().rsplit("/qr/", 1)[-1]).strip("/ "))
    asset = None
    if code:
        asset = session.scalar(
            select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code))
        )
    if asset is None:
        raise CampaignError(f"Δεν βρέθηκε είδος με κωδικό «{clean(raw_code)[:40]}».")
    check = session.scalar(
        select(CampaignCheck).where(
            CampaignCheck.campaign_id == campaign.id, CampaignCheck.asset_id == asset.id
        )
    )
    if check is None:  # π.χ. αποσυρμένο ή εκτός των χώρων της καμπάνιας
        check = CampaignCheck(asset_id=asset.id, expected_location_id=asset.location_id)
        campaign.checks.append(check)
        session.flush()
    target = location_id if location_id != NO_LOCATION else None
    result = CheckResult.FOUND if target == check.expected_location_id else CheckResult.ELSEWHERE
    if target is None and result is CheckResult.ELSEWHERE:
        raise CampaignError("Η σάρωση γίνεται από τη λίστα ενός χώρου.")
    record_check(
        session, campaign, check, result.value, target, check.observed_status, check.comment
    )
    return check


def add_unlisted(
    session: Session,
    campaign: Campaign,
    location_id: int,
    description: str,
    kt_code: str | None = None,
) -> CampaignCheck:
    """«Βρέθηκε είδος που δεν υπάρχει στη λίστα» → νέο είδος (τοπικό ή με ΚΤ) + «βρέθηκε»."""
    _require_open(campaign)
    asset = create_asset(
        session,
        NewAsset(
            description=description,
            location_id=location_id,
            kt_code=kt_code or None,
            note=f"Βρέθηκε στην καμπάνια «{campaign.name}»",
        ),
    )
    check = CampaignCheck(asset_id=asset.id, expected_location_id=location_id)
    campaign.checks.append(check)
    session.flush()
    record_check(session, campaign, check, CheckResult.FOUND.value)
    return check


@dataclass
class CloseReport:
    found: int = 0
    moved: int = 0
    missing: int = 0
    status: int = 0
    unchecked: int = 0


def _event(asset: Asset, kind: EventType, campaign: Campaign, data: dict[str, Any]) -> None:
    asset.events.append(
        Event(
            type=kind,
            origin=EventOrigin.CAMPAIGN,
            data_json={"campaign_id": campaign.id, "campaign": campaign.name, **data},
        )
    )


def _set_status(asset: Asset, status: str, campaign: Campaign, note: str | None) -> bool:
    if asset.status == status:
        return False
    old = asset.status
    asset.status = status
    asset.retired_at = utcnow() if status == AssetStatus.DISPOSED.value else None
    _event(
        asset,
        EventType.STATUS,
        campaign,
        {"from": {"status": old}, "to": {"status": status}, "note": note},
    )
    return True


def close_campaign(
    session: Session, campaign: Campaign, unchecked_missing: bool = False
) -> CloseReport:
    """FR-INV-08: εφαρμογή ευρημάτων στο μητρώο (events origin=campaign) και κλείσιμο."""
    _require_open(campaign)
    report = CloseReport()
    checks = session.scalars(
        select(CampaignCheck)
        .where(CampaignCheck.campaign_id == campaign.id)
        .options(selectinload(CampaignCheck.asset), joinedload(CampaignCheck.found_location))
    ).all()
    names = _location_names(session)
    for check in checks:
        asset = check.asset
        result = check.result
        if result == CheckResult.UNCHECKED.value:
            report.unchecked += 1
            if not unchecked_missing:
                continue
            result = CheckResult.MISSING.value
        if result == CheckResult.MISSING.value:
            _event(asset, EventType.MISSING, campaign, {"note": check.comment})
            if _set_status(asset, AssetStatus.MISSING.value, campaign, check.comment):
                report.missing += 1
            continue
        if result == CheckResult.ELSEWHERE.value and check.found_location_id != asset.location_id:
            old = asset.location_id
            asset.location_id = check.found_location_id
            _event(
                asset,
                EventType.MOVED,
                campaign,
                {
                    "from": {"location_id": old, "location": names.get(old or 0)},
                    "to": {
                        "location_id": check.found_location_id,
                        "location": names.get(check.found_location_id or 0),
                    },
                    "note": check.comment,
                },
            )
            report.moved += 1
        else:
            _event(asset, EventType.FOUND, campaign, {"note": check.comment})
            report.found += 1
        target = check.observed_status
        if not target and asset.status == AssetStatus.MISSING.value:
            target = AssetStatus.UNKNOWN.value  # ξαναβρέθηκε
        if target and _set_status(asset, target, campaign, check.comment or "καμπάνια"):
            report.status += 1
    campaign.state = CampaignState.CLOSED.value
    campaign.closed_at = utcnow()
    _audit(session, campaign, "close", {**report.__dict__, "unchecked_missing": unchecked_missing})
    session.flush()
    return report


def link_snapshot(session: Session, campaign: Campaign, snapshot_id: int | None) -> None:
    """FR-INV-08: σύνδεση κλειστής καμπάνιας με την οριστική απογραφή που την καταχώρισε."""
    if campaign.state != CampaignState.CLOSED.value:
        raise CampaignError("Συνδέεται μόνο κλειστή καμπάνια.")
    if snapshot_id is not None:
        snap = session.get(Snapshot, snapshot_id)
        if snap is None or snap.state != SnapshotState.FINAL.value:
            raise CampaignError("Επιλέξτε οριστική απογραφή.")
    campaign.linked_snapshot_id = snapshot_id
    _audit(session, campaign, "link", {"snapshot_id": snapshot_id})
    session.flush()


def final_snapshots(session: Session) -> list[Snapshot]:
    return list(
        session.scalars(
            select(Snapshot)
            .where(Snapshot.state == SnapshotState.FINAL.value)
            .order_by(Snapshot.inventory_date.desc(), Snapshot.id.desc())
        )
    )
