"""Χώροι & θέσεις εργαστηρίου (M5-T01, FR-LOC-01/04) — μενού «Χώροι»."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db.models import Asset, Location
from app.services import locations as ls
from app.web.deps import flash, get_db, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]


def _form(form: Any) -> dict[str, str]:
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _not_found(request: Request) -> Response:
    return render(request, "locations/not_found.html", {}, 404)


@router.get("/locations")
def locations_index(request: Request, db: Db) -> Response:
    return render(
        request,
        "locations/index.html",
        {"rows": ls.list_locations(db), "values": {}, "errors": {}, "labels": ls.LABELS},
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
        },
        status,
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
def location_delete(location_id: int, request: Request, db: Db) -> Response:
    location = ls.get_location(db, location_id)
    if location is None:
        return _not_found(request)
    try:
        name = location.official_name
        ls.delete_location(db, location)
        db.commit()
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
