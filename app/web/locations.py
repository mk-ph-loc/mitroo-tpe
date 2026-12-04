"""Χώροι, θέσεις εργαστηρίου, σχεδιαγράμματα (M5-T01..T03, FR-LOC-01..04) — μενού «Χώροι»."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.config import Settings
from app.db.models import Asset, Location
from app.domain.plans import aspect_changed
from app.domain.uploads import UploadError
from app.services import locations as ls
from app.services import plan_positions as pp
from app.services import plans
from app.services.attachments import discard_file
from app.services.tickets import location_open_tickets
from app.web.deps import flash, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]
# Το SVG ανοίγει και απευθείας (όχι μόνο μέσα σε <img>): καμία εκτέλεση, κανένας πόρος.
PLAN_SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


def _form(form: Any) -> dict[str, str]:
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _not_found(request: Request) -> Response:
    return render(request, "locations/not_found.html", {}, 404)


@router.get("/locations")
def locations_index(request: Request, db: Db) -> Response:
    return render(
        request,
        "locations/index.html",
        {
            "rows": ls.list_locations(db),
            "values": {},
            "errors": {},
            "labels": ls.LABELS,
            "building_plan": plans.get_plan(db, None),
        },
    )


@router.post("/locations")
async def locations_create(request: Request, db: Db) -> Response:
    values = _form(await request.form())
    try:
        location = ls.create_location(db, values)
        db.commit()
    except ls.LocationError as exc:
        db.rollback()
        return render(
            request,
            "locations/index.html",
            {
                "rows": ls.list_locations(db),
                "values": values,
                "errors": {exc.field or "official_name": str(exc)},
                "labels": ls.LABELS,
                "building_plan": plans.get_plan(db, None),
            },
            422,
        )
    flash(request, f"Ο χώρος «{location.official_name}» δημιουργήθηκε.")
    return RedirectResponse(f"/locations/{location.id}", status_code=303)


def _detail(
    request: Request,
    db: Session,
    location: Location,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    status: int = 200,
) -> Response:
    assets = ls.location_assets(db, location)
    return render(
        request,
        "locations/detail.html",
        {
            "loc": location,
            "assets": assets,
            "by_seat": {s.id: [a for a in assets if a.seat_id == s.id] for s in location.seats},
            "unseated": [a for a in assets if a.seat_id is None],
            "values": values,
            "errors": errors or {},
            "labels": ls.LABELS,
            "in_use": ls.is_in_use(db, location),
            "plan": location.plan,
            "markers": pp.markers(db, location),
            "open_tickets": location_open_tickets(db, location),
        },
        status,
    )


# ── Σχεδιαγράμματα (M5-T02, FR-LOC-02) ──


async def _upload_plan(
    request: Request, db: Session, settings: Settings, location: Location | None
) -> str | None:
    """Αποθηκεύει το `file` της φόρμας· επιστρέφει μήνυμα σφάλματος ή None."""
    limit = plans.max_bytes(settings)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > limit + 1024 * 1024:
        return f"Το αρχείο ξεπερνά τα {settings.uploads.max_mb} MB."
    form = await request.form(max_files=1)
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return "Επιλέξτε αρχείο σχεδιαγράμματος."
    data = await upload.read(limit + 1)
    old = plans.get_plan(db, location)
    old_size = (old.width, old.height) if old is not None else None
    try:
        plan, old_path = plans.save_plan(db, settings, location, upload.filename, data)
    except UploadError as exc:
        db.rollback()
        return str(exc)
    try:
        db.commit()
    except Exception:
        db.rollback()
        discard_file(plans.file_path(settings, plan))
        raise
    if old_path is not None:
        discard_file(old_path)
    message = f"Το σχεδιάγραμμα «{plan.original_name}» αποθηκεύτηκε."
    if (
        location is not None
        and old_size is not None
        and aspect_changed(old_size, (plan.width, plan.height))
        and pp.placed_count(db, location)
    ):
        flash(
            request,
            message + " Προσοχή: άλλαξε η αναλογία πλευρών — ελέγξτε την τοποθέτηση "
            "των θέσεων στο σχέδιο ή καθαρίστε την.",
            "error",
        )
    else:
        flash(request, message)
    return None


def _remove_plan(
    request: Request, db: Session, settings: Settings, location: Location | None
) -> None:
    try:
        path = plans.delete_plan(db, settings, location)
    except UploadError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return
    db.commit()
    discard_file(path)
    flash(request, "Το σχεδιάγραμμα διαγράφηκε.")


@router.post("/locations/building-plan")
async def building_plan_upload(request: Request, db: Db, settings: Cfg) -> Response:
    """Γενικό σχεδιάγραμμα κτιρίου (ένα)."""
    error = await _upload_plan(request, db, settings, None)
    if error:
        flash(request, error, "error")
    return RedirectResponse("/locations#sxediagramma", status_code=303)


@router.post("/locations/building-plan/delete")
def building_plan_delete(request: Request, db: Db, settings: Cfg) -> Response:
    _remove_plan(request, db, settings, None)
    return RedirectResponse("/locations#sxediagramma", status_code=303)


@router.get("/plans/{plan_id}")
def plan_file(plan_id: int, db: Db, settings: Cfg, download: int = 0) -> Response:
    """Το αρχείο του σχεδιαγράμματος (μόνο με σύνδεση· ακέραιο id, όχι διαδρομή)."""
    plan = plans.get_plan_by_id(db, plan_id)
    path = plans.file_path(settings, plan) if plan else None
    if plan is None or path is None or not path.is_file():
        return Response("Δεν βρέθηκε", status_code=404, media_type="text/plain; charset=utf-8")
    headers = {"Cache-Control": "private, max-age=3600"}
    if plan.content_type == "image/svg+xml":
        headers["Content-Security-Policy"] = PLAN_SVG_CSP
    return FileResponse(
        path,
        media_type=plan.content_type,
        filename=plan.original_name,
        content_disposition_type="attachment" if download else "inline",
        headers=headers,
    )


@router.get("/locations/{location_id}")
def location_detail(location_id: int, request: Request, db: Db) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    return _detail(request, db, location)


@router.post("/locations/{location_id}")
async def location_update(location_id: int, request: Request, db: Db) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    values = _form(await request.form())
    try:
        changes = ls.update_location(db, location, values)
        db.commit()
    except ls.LocationError as exc:
        db.rollback()
        location = ls.get_location(db, location_id)
        assert location is not None
        return _detail(request, db, location, values, {exc.field or "official_name": str(exc)}, 422)
    flash(request, "Αποθηκεύτηκε." if changes else "Καμία αλλαγή.")
    return RedirectResponse(f"/locations/{location_id}", status_code=303)


@router.post("/locations/{location_id}/delete")
def location_delete(location_id: int, request: Request, db: Db, settings: Cfg) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    try:
        name = location.official_name
        plan_path = plans.file_path(settings, location.plan) if location.plan else None
        ls.delete_location(db, location)
        db.commit()
        if plan_path is not None:
            discard_file(plan_path)
    except ls.LocationError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/locations/{location_id}", status_code=303)
    flash(request, f"Ο χώρος «{name}» διαγράφηκε.")
    return RedirectResponse("/locations", status_code=303)


def _back(location_id: int, anchor: str = "theseis") -> RedirectResponse:
    return RedirectResponse(f"/locations/{location_id}#{anchor}", status_code=303)


@router.post("/locations/{location_id}/seats")
async def seats_add(location_id: int, request: Request, db: Db) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    form = await request.form()
    try:
        seats = ls.add_seats(db, location, str(form.get("labels") or ""))
        db.commit()
        flash(request, f"Προστέθηκαν {len(seats)} θέσεις." if seats else "Οι θέσεις υπάρχουν ήδη.")
    except ls.LocationError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return _back(location_id)


@router.post("/locations/{location_id}/seats/{seat_id}")
async def seat_update(location_id: int, seat_id: int, request: Request, db: Db) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    form = await request.form()
    try:
        seat = ls.get_seat(db, location, seat_id)
        if form.get("action") == "delete":
            freed = ls.delete_seat(db, seat)
            flash(request, f"Η θέση διαγράφηκε ({freed} είδη χωρίς θέση).")
        else:
            ls.update_seat(db, seat, str(form.get("label") or ""), str(form.get("notes") or ""))
            flash(request, "Η θέση αποθηκεύτηκε.")
        db.commit()
    except ls.LocationError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return _back(location_id)


@router.post("/locations/{location_id}/assign")
async def seat_assign(location_id: int, request: Request, db: Db) -> Response:
    """Ανάθεση ειδών σε θέσεις: πεδία `seat_<asset id>` = id θέσης ή κενό."""
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    form = await request.form()
    seats = {s.id: s for s in location.seats}
    changed = 0
    try:
        for key, raw in form.items():
            if not key.startswith("seat_") or not isinstance(raw, str):
                continue
            asset_id = key[5:]
            if not asset_id.isdigit():
                continue
            asset = db.get(Asset, int(asset_id))
            if asset is None or asset.location_id != location.id:
                continue
            seat = seats.get(int(raw)) if raw.isdigit() else None
            if raw and seat is None:
                raise ls.LocationError("Άγνωστη θέση.")
            changed += ls.assign_seat(db, asset, seat)
        db.commit()
        flash(request, f"Αναθέσεις θέσεων: {changed} αλλαγές.")
    except ls.LocationError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return _back(location_id, "anathesi")


@router.post("/locations/{location_id}/plan")
async def location_plan_upload(
    location_id: int, request: Request, db: Db, settings: Cfg
) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    error = await _upload_plan(request, db, settings, location)
    if error:
        flash(request, error, "error")
    return _back(location_id, "sxediagramma")


@router.post("/locations/{location_id}/plan/delete")
def location_plan_delete(location_id: int, request: Request, db: Db, settings: Cfg) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    _remove_plan(request, db, settings, location)
    return _back(location_id, "sxediagramma")


# ── Τοποθέτηση στο σχεδιάγραμμα (M5-T03, FR-LOC-03) ──


@router.post("/locations/{location_id}/positions")
async def plan_positions(location_id: int, request: Request, db: Db) -> Response:
    """`action=save` (πεδία `x_<key>`/`y_<key>`) ή `action=clear` (όλα εκτός σχεδίου)."""
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    form = _form(await request.form())
    try:
        if form.get("action") == "clear":
            changed = pp.clear_positions(db, location)
            message = f"Αφαιρέθηκαν {changed} σημάδια από το σχέδιο."
        else:
            changed = pp.save_positions(db, location, form)
            message = f"Τοποθέτηση στο σχέδιο: {changed} αλλαγές."
        db.commit()
        flash(request, message)
    except ls.LocationError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return _back(location_id, "topothetisi")


# ── Χάρτης θέσεων για εκτύπωση (M5-T04, FR-LOC-05) ──


@router.get("/locations/{location_id}/map")
def floor_map(
    location_id: int, request: Request, db: Db, settings: Cfg, codes: int = 1
) -> Response:
    """Σχέδιο με αριθμούς θέσεων (και κωδικούς ΚΤ, `codes=0` χωρίς) + πίνακας θέσεων → ειδών."""
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    return render(
        request,
        "print/floor_map.html",
        {
            "map": pp.floor_map(db, location),
            "show_codes": bool(codes),
            "school": settings.school,
            "printed": datetime.now(ZoneInfo(settings.app.timezone)).strftime("%d/%m/%Y"),
        },
    )
