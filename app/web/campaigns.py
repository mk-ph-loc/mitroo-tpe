"""Καμπάνιες φυσικής απογραφής (M4-T06, FR-INV-07/08, NFR-05 κινητό).

Όλα λειτουργούν με απλές φόρμες (χωρίς JS): κάθε ενέργεια → 303 πίσω στη λίστα του χώρου,
στο ίδιο είδος (`#c<id>`).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.domain.enums import CheckResult
from app.services import campaigns as cs
from app.services.asset_create import CreateError
from app.services.assets import location_options, status_options
from app.web.deps import flash, get_db, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]


def _not_found(request: Request, campaign_id: int) -> Response:
    return render(request, "campaigns/not_found.html", {"campaign_id": campaign_id}, 404)


def _int(value: Any) -> int | None:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


@router.get("/campaigns")
def campaigns_index(request: Request, db: Db) -> Response:
    campaigns = cs.list_campaigns(db)
    return render(
        request,
        "campaigns/index.html",
        {
            "campaigns": [(c, cs.progress(db, c)) for c in campaigns],
            "open": cs.open_campaign(db),
            "locations": location_options(db),
        },
    )


@router.post("/campaigns")
async def campaigns_create(request: Request, db: Db) -> Response:
    form = await request.form()
    ids = [i for raw in form.getlist("loc") if (i := _int(raw))]
    try:
        campaign = cs.create_campaign(
            db, str(form.get("name") or ""), str(form.get("notes") or ""), ids or None
        )
        db.commit()
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse("/campaigns", status_code=303)
    flash(request, f"Η καμπάνια ξεκίνησε με {len(campaign.checks)} είδη.")
    return RedirectResponse(f"/campaigns/{campaign.id}", status_code=303)


@router.get("/campaigns/{campaign_id}")
def campaign_detail(campaign_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    return render(
        request,
        "campaigns/detail.html",
        {
            "campaign": campaign,
            "progress": cs.progress(db, campaign),
            "results": list(CheckResult),
            "snapshots": cs.final_snapshots(db),
        },
    )


def _loc_url(campaign_id: int, location_id: int, anchor: str = "") -> str:
    return f"/campaigns/{campaign_id}/loc/{location_id}" + (f"#{anchor}" if anchor else "")


@router.get("/campaigns/{campaign_id}/loc/{location_id}")
def campaign_location(campaign_id: int, location_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    checks = cs.location_checks(db, campaign, location_id)
    prog = next(
        (p for p in cs.progress(db, campaign).locations if p.location_id == location_id), None
    )
    if prog is None and location_id != cs.NO_LOCATION:
        options = {o.value: o.label for o in location_options(db)}
        if str(location_id) not in options:
            return _not_found(request, campaign_id)
    show = request.query_params.get("show", "")
    if show == "todo":
        checks = [c for c in checks if c.result == CheckResult.UNCHECKED.value]
    return render(
        request,
        "campaigns/location.html",
        {
            "campaign": campaign,
            "location_id": location_id,
            "progress": prog,
            "checks": checks,
            "show": show,
            "locations": location_options(db),
            "statuses": status_options(),
            "is_open": campaign.state == "open",
        },
    )


@router.post("/campaigns/{campaign_id}/checks/{check_id}")
async def campaign_check(campaign_id: int, check_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    form = await request.form()
    back_loc = _int(form.get("back")) or 0
    try:
        check = cs.get_check(db, campaign, check_id)
        cs.record_check(
            db,
            campaign,
            check,
            str(form.get("result") or ""),
            _int(form.get("found_location_id")),
            str(form.get("observed_status") or "") or None,
            str(form.get("comment") or ""),
        )
        db.commit()
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    show = str(form.get("show") or "")
    url = _loc_url(campaign_id, back_loc) + ("?show=todo" if show == "todo" else "")
    return RedirectResponse(url + f"#c{check_id}", status_code=303)


@router.post("/campaigns/{campaign_id}/loc/{location_id}/scan")
async def campaign_scan(campaign_id: int, location_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    form = await request.form()
    try:
        check = cs.scan_found(db, campaign, str(form.get("code") or ""), location_id)
        db.commit()
        result = CheckResult(check.result).label.lower()
        flash(request, f"{check.asset.code}: {result}.")
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(_loc_url(campaign_id, location_id, "scan"), status_code=303)


@router.post("/campaigns/{campaign_id}/loc/{location_id}/unlisted")
async def campaign_unlisted(
    campaign_id: int, location_id: int, request: Request, db: Db
) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    form = await request.form()
    try:
        check = cs.add_unlisted(
            db,
            campaign,
            location_id,
            str(form.get("description") or ""),
            str(form.get("kt_code") or "").strip() or None,
        )
        db.commit()
        flash(request, f"Καταχωρίστηκε νέο είδος {check.asset.code} ως «βρέθηκε».")
    except (cs.CampaignError, CreateError) as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(_loc_url(campaign_id, location_id, "unlisted"), status_code=303)


@router.post("/campaigns/{campaign_id}/close")
async def campaign_close(campaign_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    form = await request.form()
    try:
        report = cs.close_campaign(db, campaign, form.get("unchecked") == "missing")
        db.commit()
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)
    flash(
        request,
        f"Η καμπάνια έκλεισε: βρέθηκαν {report.found}, μετακινήσεις {report.moved}, "
        f"δεν βρέθηκαν {report.missing}, αλλαγές κατάστασης {report.status}, "
        f"χωρίς έλεγχο {report.unchecked}. Δείτε τις εκκρεμότητες Κτηματολογίου.",
    )
    return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)


@router.post("/campaigns/{campaign_id}/link")
async def campaign_link(campaign_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _not_found(request, campaign_id)
    form = await request.form()
    try:
        cs.link_snapshot(db, campaign, _int(form.get("snapshot_id")))
        db.commit()
        flash(request, "Η σύνδεση με την απογραφή αποθηκεύτηκε.")
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)
