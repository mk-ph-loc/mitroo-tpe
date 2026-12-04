"""M4-T06: καμπάνια φυσικής απογραφής (service) — FR-INV-07/08, docs/04 Ροή Β."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Asset, AuditLog, Event, Location
from app.domain.enums import (
    AssetStatus,
    CampaignState,
    CheckResult,
    EventOrigin,
    EventType,
    PendingKind,
)
from app.services import campaigns as cs
from app.services import inventory as inv
from app.services.pending import compute_pending
from tests.web_helpers import LAB


def _lab(session: Session) -> Location:
    loc = session.scalar(select(Location).where(Location.official_name == LAB))
    assert loc is not None
    return loc


def _other(session: Session) -> Location:
    loc = session.scalar(select(Location).where(Location.official_name != LAB))
    assert loc is not None
    return loc


def _new(session: Session, **kw: object) -> cs.Campaign:
    campaign = cs.create_campaign(session, "Φθινόπωρο 2026", **kw)  # type: ignore[arg-type]
    session.commit()
    return campaign


def test_create_from_registry(session: Session, seeded: object) -> None:
    """FR-INV-07: ένας έλεγχος ανά ενεργό είδος, αναμενόμενος χώρος = τρέχων."""
    campaign = _new(session)
    assert campaign.state == CampaignState.OPEN.value
    assert len(campaign.checks) == 237
    prog = cs.progress(session, campaign)
    assert prog.total == 237 and prog.checked == 0 and prog.percent == 0
    lab = next(p for p in prog.locations if p.name == LAB)
    assert lab.total == 58
    assert session.scalar(select(AuditLog).where(AuditLog.entity == "campaign")) is not None


def test_only_one_open_and_name_required(session: Session, seeded: object) -> None:
    with pytest.raises(cs.CampaignError, match="όνομα"):
        cs.create_campaign(session, "  ")
    _new(session)
    with pytest.raises(cs.CampaignError, match="ανοιχτή"):
        cs.create_campaign(session, "Δεύτερη")


def test_create_for_selected_locations(session: Session, seeded: object) -> None:
    campaign = _new(session, location_ids=[_lab(session).id])
    assert len(campaign.checks) == 58
    assert [p.name for p in cs.progress(session, campaign).locations] == [LAB]


def test_record_checks_and_progress(session: Session, seeded: object) -> None:
    campaign = _new(session, location_ids=[_lab(session).id])
    checks = cs.location_checks(session, campaign, _lab(session).id)
    assert len(checks) == 58
    cs.record_check(session, campaign, checks[0], "found")
    cs.record_check(session, campaign, checks[1], "missing", comment="  δεν φαίνεται ")
    cs.record_check(session, campaign, checks[2], "elsewhere", _other(session).id)
    cs.record_check(session, campaign, checks[3], "elsewhere", _lab(session).id)  # ίδιος χώρος
    cs.record_check(session, campaign, checks[4], "found", observed_status="faulty")
    session.commit()
    assert checks[1].comment == "δεν φαίνεται" and checks[1].found_location_id is None
    assert checks[3].result == CheckResult.FOUND.value
    prog = cs.progress(session, campaign)
    assert prog.checked == 5 and prog.percent == round(500 / 58)
    assert prog.counts()["found"] == 3
    cs.record_check(session, campaign, checks[0], "unchecked")
    assert checks[0].checked_at is None


def test_record_validation(session: Session, seeded: object) -> None:
    campaign = _new(session, location_ids=[_lab(session).id])
    check = campaign.checks[0]
    with pytest.raises(cs.CampaignError):
        cs.record_check(session, campaign, check, "bad")
    with pytest.raises(cs.CampaignError, match="χώρο"):
        cs.record_check(session, campaign, check, "elsewhere")
    with pytest.raises(cs.CampaignError, match="κατάσταση"):
        cs.record_check(session, campaign, check, "found", observed_status="xx")
    with pytest.raises(cs.CampaignError):
        cs.get_check(session, campaign, 10**6)


def test_scan_found(session: Session, seeded: object) -> None:
    """Γρήγορη σάρωση: κωδικός ή URL QR, στον χώρο του ελεγκτή."""
    lab = _lab(session)
    campaign = _new(session)
    asset = session.scalar(select(Asset).where(Asset.location_id == lab.id))
    assert asset is not None and asset.kt_code
    check = cs.scan_found(session, campaign, f"https://example.invalid/qr/{asset.kt_code}", lab.id)
    assert check.result == CheckResult.FOUND.value
    check = cs.scan_found(session, campaign, asset.kt_code.lower(), _other(session).id)
    assert check.result == CheckResult.ELSEWHERE.value
    with pytest.raises(cs.CampaignError, match="Δεν βρέθηκε"):
        cs.scan_found(session, campaign, "ΚΤ-999990", lab.id)


def test_add_unlisted(session: Session, seeded: object) -> None:
    lab = _lab(session)
    campaign = _new(session, location_ids=[lab.id])
    check = cs.add_unlisted(session, campaign, lab.id, "ΣΑΡΩΤΗΣ ΧΩΡΙΣ ΕΤΙΚΕΤΑ")
    assert check.result == CheckResult.FOUND.value and check.asset.kt_code is None
    assert check.asset.location_id == lab.id and len(campaign.checks) == 59


def test_close_applies_findings(session: Session, seeded: object) -> None:
    """FR-INV-08: εφαρμογή στο μητρώο με events origin=campaign → εκκρεμότητες."""
    lab, other = _lab(session), _other(session)
    campaign = _new(session, location_ids=[lab.id])
    checks = cs.location_checks(session, campaign, lab.id)
    found, missing, moved, faulty = checks[0], checks[1], checks[2], checks[3]
    cs.record_check(session, campaign, found, "found")
    cs.record_check(session, campaign, missing, "missing")
    cs.record_check(session, campaign, moved, "elsewhere", other.id, comment="στο γραφείο")
    cs.record_check(session, campaign, faulty, "found", observed_status="faulty")
    report = cs.close_campaign(session, campaign)
    session.commit()
    assert (report.found, report.moved, report.missing, report.status) == (2, 1, 1, 1)
    assert report.unchecked == 54
    assert campaign.state == CampaignState.CLOSED.value and campaign.closed_at
    assert missing.asset.status == AssetStatus.MISSING.value
    assert moved.asset.location_id == other.id
    assert faulty.asset.status == AssetStatus.FAULTY.value
    events = session.scalars(select(Event).where(Event.origin == EventOrigin.CAMPAIGN)).all()
    assert {e.type for e in events} == {
        EventType.FOUND.value,
        EventType.MISSING.value,
        EventType.MOVED.value,
        EventType.STATUS.value,
    }
    pending = compute_pending(session)
    kinds = {i.kind for i in pending.items}
    assert {PendingKind.MOVED, PendingKind.MISSING, PendingKind.STATUS} <= kinds
    with pytest.raises(cs.CampaignError, match="κλειστή"):
        cs.record_check(session, campaign, found, "missing")
    with pytest.raises(cs.CampaignError):
        cs.close_campaign(session, campaign)


def test_close_unchecked_as_missing(session: Session, seeded: object) -> None:
    lab = _lab(session)
    campaign = _new(session, location_ids=[lab.id])
    report = cs.close_campaign(session, campaign, unchecked_missing=True)
    session.commit()
    assert report.missing == 58
    assert all(c.asset.status == AssetStatus.MISSING.value for c in campaign.checks)


def test_missing_asset_found_again(session: Session, seeded: object) -> None:
    lab = _lab(session)
    asset = session.scalar(select(Asset).where(Asset.location_id == lab.id))
    assert asset is not None
    asset.status = AssetStatus.MISSING.value
    session.commit()
    campaign = _new(session, location_ids=[lab.id])
    check = next(c for c in campaign.checks if c.asset_id == asset.id)
    cs.record_check(session, campaign, check, "found")
    cs.close_campaign(session, campaign)
    session.commit()
    assert asset.status == AssetStatus.UNKNOWN.value


def test_link_snapshot(session: Session, seeded: object) -> None:
    campaign = _new(session, location_ids=[_lab(session).id])
    snap = inv.latest_final(session)
    assert snap is not None
    with pytest.raises(cs.CampaignError, match="κλειστή"):
        cs.link_snapshot(session, campaign, snap.id)
    cs.close_campaign(session, campaign)
    cs.link_snapshot(session, campaign, snap.id)
    session.commit()
    assert campaign.linked_snapshot_id == snap.id
    with pytest.raises(cs.CampaignError, match="οριστική"):
        cs.link_snapshot(session, campaign, 10**6)
    cs.link_snapshot(session, campaign, None)
    assert campaign.linked_snapshot_id is None
    assert cs.final_snapshots(session)[0].id == snap.id
