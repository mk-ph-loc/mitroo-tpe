"""Εργαστήριο — μενού «Εργαστήριο»: λογισμικό, εικόνες ΛΣ, R10 (M6-T04, FR-TEC-04)· δίκτυο,
σαρώσεις LAN, R11 (M6-T05, FR-TEC-05).

Περιέχει και τις ενέργειες της ενότητας «Λογισμικό» της καρτέλας είδους
(`/assets/{code}/software`, `/assets/{code}/images…`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.config import Settings
from app.db.models import OsImage, Software
from app.domain.enums import ImageKind, Platform, SoftwareLicense
from app.domain.software import platform_labels, split_platforms
from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.importers.lan_scan import SOURCE_LABELS, ScanParseError, parse_scan
from app.services import network as nw
from app.services import software as sv
from app.services.asset_edit import category_options
from app.services.assets import get_asset_detail, location_options
from app.web.assets import asset_url
from app.web.deps import flash, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]


def _form(form: Any) -> dict[str, str]:
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _not_found(request: Request, what: str) -> Response:
    return render(request, "lab/not_found.html", {"what": what}, 404)


def _safe_return(target: str | None, default: str) -> str:
    target = target or ""
    ok = target.startswith(("/lab/", "/assets/")) and "//" not in target
    return target if ok else default


def _choices(db: Session) -> dict[str, Any]:
    return {
        "labels": sv.LABELS,
        "licenses": [(v.value, v.label) for v in SoftwareLicense],
        "platforms": [(v.value, v.label) for v in Platform],
        "kinds": [(v.value, v.label) for v in ImageKind],
        "locations": location_options(db),
        "categories": category_options(db),
        "platform_labels": platform_labels,
        "split_platforms": split_platforms,
        "software_label": sv.software_label,
        "asset_url": asset_url,
    }


@router.get("/lab")
def lab_home() -> Response:
    return RedirectResponse("/lab/software", status_code=303)


# ── κατάλογος λογισμικού ──


@router.get("/lab/software")
def software_index(request: Request, db: Db) -> Response:
    filters = sv.SoftwareFilters.from_query(request.query_params)
    return render(
        request,
        "lab/software.html",
        {"rows": sv.list_software(db, filters), "filters": filters, **_choices(db)},
    )


def _software_form(
    request: Request,
    db: Session,
    sw: Software | None,
    values: dict[str, Any],
    errors: dict[str, str],
    status: int = 200,
) -> Response:
    context: dict[str, Any] = {"sw": sw, "values": values, "errors": errors, **_choices(db)}
    if sw is not None:
        context["image_options"] = sv.image_options(db)
    return render(
        request,
        "lab/software_new.html" if sw is None else "lab/software_detail.html",
        context,
        status,
    )


def _software_values(sw: Software) -> dict[str, Any]:
    return {
        "name": sw.name,
        "version": sw.version or "",
        "license": sw.license,
        "platforms": split_platforms(sw.platforms),
        "course": sw.course or "",
        "url": sw.url or "",
        "install_hint": sw.install_hint or "",
        "notes": sw.notes or "",
    }


@router.get("/lab/software/new")
def software_new(request: Request, db: Db) -> Response:
    return _software_form(request, db, None, {"platforms": []}, {})


@router.post("/lab/software/new")
async def software_create(request: Request, db: Db) -> Response:
    form = await request.form()
    values: dict[str, Any] = _form(form)
    platforms = [str(p) for p in form.getlist("platforms")]
    values["platforms"] = platforms
    try:
        sw = sv.create_software(db, values, platforms)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        return _software_form(request, db, None, values, {exc.field or "name": str(exc)}, 422)
    flash(request, f"Το «{sv.software_label(sw)}» προστέθηκε στον κατάλογο.")
    return RedirectResponse(f"/lab/software/{sw.id}", status_code=303)


@router.get("/lab/software/{software_id}")
def software_detail(software_id: int, request: Request, db: Db) -> Response:
    sw = sv.get_software(db, software_id)
    if sw is None:
        return _not_found(request, "software")
    return _software_form(request, db, sw, _software_values(sw), {})


@router.post("/lab/software/{software_id}")
async def software_update(software_id: int, request: Request, db: Db) -> Response:
    sw = sv.get_software(db, software_id)
    if sw is None:
        return _not_found(request, "software")
    form = await request.form()
    values: dict[str, Any] = _form(form)
    platforms = [str(p) for p in form.getlist("platforms")]
    values["platforms"] = platforms
    try:
        changed = sv.update_software(db, sw, values, platforms)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        sw = sv.get_software(db, software_id)
        assert sw is not None
        return _software_form(request, db, sw, values, {exc.field or "name": str(exc)}, 422)
    flash(request, ("Αλλαγές: " + ", ".join(changed) + ".") if changed else "Καμία αλλαγή.")
    return RedirectResponse(f"/lab/software/{software_id}", status_code=303)


@router.post("/lab/software/{software_id}/delete")
def software_delete(software_id: int, request: Request, db: Db) -> Response:
    sw = sv.get_software(db, software_id)
    if sw is None:
        return _not_found(request, "software")
    label = sv.software_label(sw)
    try:
        sv.delete_software(db, sw)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/lab/software/{software_id}", status_code=303)
    flash(request, f"Το «{label}» διαγράφηκε από τον κατάλογο.")
    return RedirectResponse("/lab/software", status_code=303)


@router.post("/lab/software/{software_id}/install")
async def software_install(software_id: int, request: Request, db: Db) -> Response:
    """Εγκατάσταση σε εικόνα (`image`) ή σε είδη (`codes` / `location` [+ `category`])."""
    sw = sv.get_software(db, software_id)
    if sw is None:
        return _not_found(request, "software")
    values = _form(await request.form())
    back = _safe_return(values.get("return_to"), f"/lab/software/{software_id}#egkatastaseis")
    try:
        if values.get("target") == "image":
            raw = values.get("image") or ""
            img = sv.get_image(db, int(raw)) if raw.isdigit() else None
            if img is None:
                raise sv.SoftwareError("Επιλέξτε εικόνα.", "image")
            done = sv.install_on_image(db, sw, img, values)
            message = (
                f"Το «{sv.software_label(sw)}» προστέθηκε στην εικόνα «{img.name}»."
                if done
                else "Υπάρχει ήδη σε αυτή την εικόνα."
            )
        else:
            assets = sv.resolve_assets(db, values)
            added = sv.install_on_assets(db, sw, assets, values)
            message = f"Εγκαταστάσεις: {added} νέες ({len(assets) - added} υπήρχαν ήδη)."
        db.commit()
        flash(request, message)
    except sv.SoftwareError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(back, status_code=303)


@router.post("/lab/installs/{install_id}/delete")
async def install_delete(install_id: int, request: Request, db: Db) -> Response:
    values = _form(await request.form())
    inst = sv.get_install(db, install_id)
    if inst is None:
        return _not_found(request, "install")
    back = _safe_return(values.get("return_to"), f"/lab/software/{inst.software_id}")
    label = sv.software_label(inst.software)
    sv.remove_install(db, inst)
    db.commit()
    flash(request, f"Αφαιρέθηκε το «{label}».")
    return RedirectResponse(back, status_code=303)


# ── εικόνες ΛΣ ──


@router.get("/lab/images")
def images_index(request: Request, db: Db) -> Response:
    return render(
        request,
        "lab/images.html",
        {"rows": sv.list_images(db), "values": {}, "errors": {}, **_choices(db)},
    )


@router.post("/lab/images")
async def image_create(request: Request, db: Db) -> Response:
    values = _form(await request.form())
    try:
        img = sv.create_image(db, values)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        return render(
            request,
            "lab/images.html",
            {
                "rows": sv.list_images(db),
                "values": values,
                "errors": {exc.field or "name": str(exc)},
                **_choices(db),
            },
            422,
        )
    flash(request, f"Η εικόνα «{img.name}» δημιουργήθηκε.")
    return RedirectResponse(f"/lab/images/{img.id}", status_code=303)


def _image_page(
    request: Request,
    db: Session,
    img: OsImage,
    values: dict[str, str] | None,
    errors: dict[str, str],
    status: int = 200,
) -> Response:
    stations = sorted(img.stations, key=lambda st: st.asset.code)
    return render(
        request,
        "lab/image_detail.html",
        {
            "img": img,
            "stations": stations,
            "installs": sorted(img.installs, key=lambda i: sv.software_label(i.software)),
            "values": values
            or {
                "name": img.name,
                "kind": img.kind,
                "version": img.version or "",
                "built_at": img.built_at.isoformat() if img.built_at else "",
                "notes": img.notes or "",
            },
            "errors": errors,
            "software_options": sv.software_options(db),
            **_choices(db),
        },
        status,
    )


@router.get("/lab/images/{image_id}")
def image_detail(image_id: int, request: Request, db: Db) -> Response:
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    return _image_page(request, db, img, None, {})


@router.post("/lab/images/{image_id}")
async def image_update(image_id: int, request: Request, db: Db) -> Response:
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    values = _form(await request.form())
    try:
        changed = sv.update_image(db, img, values)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        img = sv.get_image(db, image_id)
        assert img is not None
        return _image_page(request, db, img, values, {exc.field or "name": str(exc)}, 422)
    flash(request, ("Αλλαγές: " + ", ".join(changed) + ".") if changed else "Καμία αλλαγή.")
    return RedirectResponse(f"/lab/images/{image_id}", status_code=303)


@router.post("/lab/images/{image_id}/delete")
def image_delete(image_id: int, request: Request, db: Db) -> Response:
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    name = img.name
    try:
        sv.delete_image(db, img)
        db.commit()
    except sv.SoftwareError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/lab/images/{image_id}", status_code=303)
    flash(request, f"Η εικόνα «{name}» διαγράφηκε.")
    return RedirectResponse("/lab/images", status_code=303)


@router.post("/lab/images/{image_id}/software")
async def image_add_software(image_id: int, request: Request, db: Db) -> Response:
    """Πολλαπλή προσθήκη λογισμικού από τον κατάλογο (`software` πολλαπλό)."""
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    form = await request.form()
    values = _form(form)
    added = 0
    for raw in form.getlist("software"):
        sw = sv.get_software(db, int(raw)) if str(raw).isdigit() else None
        if sw is not None and sv.install_on_image(db, sw, img, values):
            added += 1
    db.commit()
    flash(request, f"Προστέθηκαν {added} προγράμματα στην εικόνα." if added else "Καμία προσθήκη.")
    return RedirectResponse(f"/lab/images/{image_id}#logismiko", status_code=303)


@router.post("/lab/images/{image_id}/stations")
async def image_add_stations(image_id: int, request: Request, db: Db) -> Response:
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    values = _form(await request.form())
    try:
        assets = sv.resolve_assets(db, values)
        added = sv.assign_image(db, img, assets)
        db.commit()
        flash(request, f"Σταθμοί: {added} νέοι ({len(assets) - added} υπήρχαν ήδη).")
    except sv.SoftwareError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/lab/images/{image_id}#stathmoi", status_code=303)


@router.post("/lab/images/{image_id}/stations/{asset_id}/delete")
async def image_remove_station(image_id: int, asset_id: int, request: Request, db: Db) -> Response:
    img = sv.get_image(db, image_id)
    if img is None:
        return _not_found(request, "image")
    values = _form(await request.form())
    back = _safe_return(values.get("return_to"), f"/lab/images/{image_id}#stathmoi")
    link = next((st for st in img.stations if st.asset_id == asset_id), None)
    if link is None:
        flash(request, "Ο σταθμός δεν έχει αυτή την εικόνα.", "error")
    else:
        code = link.asset.code
        sv.unassign_image(db, img, link.asset)
        db.commit()
        flash(request, f"Η εικόνα «{img.name}» αφαιρέθηκε από το {code}.")
    return RedirectResponse(back, status_code=303)


# ── καρτέλα είδους: ενότητα «Λογισμικό» ──


@router.post("/assets/{code}/software")
async def asset_install(code: str, request: Request, db: Db) -> Response:
    detail = get_asset_detail(db, code)
    if detail is None:
        return _not_found(request, "asset")
    asset = detail.asset
    values = _form(await request.form())
    back = asset_url(asset.code) + "#logismiko"
    try:
        raw = values.get("software") or ""
        sw = sv.get_software(db, int(raw)) if raw.isdigit() else None
        if sw is None:
            raise sv.SoftwareError("Επιλέξτε λογισμικό.", "software")
        added = sv.install_on_assets(db, sw, [asset], values)
        db.commit()
        flash(
            request,
            f"Εγκαταστάθηκε το «{sv.software_label(sw)}»." if added else "Υπάρχει ήδη.",
        )
    except sv.SoftwareError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(back, status_code=303)


@router.post("/assets/{code}/images")
async def asset_assign_image(code: str, request: Request, db: Db) -> Response:
    detail = get_asset_detail(db, code)
    if detail is None:
        return _not_found(request, "asset")
    asset = detail.asset
    values = _form(await request.form())
    raw = values.get("image") or ""
    img = sv.get_image(db, int(raw)) if raw.isdigit() else None
    if img is None:
        flash(request, "Επιλέξτε εικόνα.", "error")
    else:
        added = sv.assign_image(db, img, [asset])
        db.commit()
        flash(request, f"Εικόνα «{img.name}» στο {asset.code}." if added else "Υπάρχει ήδη.")
    return RedirectResponse(asset_url(asset.code) + "#logismiko", status_code=303)


# ── R10 ──


def _r10(request: Request, db: Session) -> sv.R10:
    raw = request.query_params.get("loc", "")
    return sv.build_r10(db, int(raw) if raw.isdigit() else None)


@router.get("/lab/r10")
def r10_page(request: Request, db: Db, settings: Cfg) -> Response:
    report = _r10(request, db)
    now = datetime.now(ZoneInfo(settings.app.timezone))
    return render(
        request,
        "lab/r10.html",
        {
            "r": report,
            "school": settings.school,
            "printed": now.strftime("%d/%m/%Y %H:%M"),
            "loc": request.query_params.get("loc", ""),
            **_choices(db),
        },
    )


def _r10_export(
    request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    now = datetime.now(ZoneInfo(settings.app.timezone))
    export = sv.export_r10(_r10(request, db), now.strftime("%d/%m/%Y %H:%M"))
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    filename = f"mitroo-tpe_logismiko_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/lab/r10.xlsx")
def r10_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    return _r10_export(request, db, settings, "xlsx")


@router.get("/lab/r10.csv")
def r10_csv(request: Request, db: Db, settings: Cfg) -> Response:
    return _r10_export(request, db, settings, "csv")


# ── Δίκτυο, σαρώσεις LAN, R11 (M6-T05, FR-TEC-05) ──


def _export_response(
    export: Any, topic: str, fmt: Literal["xlsx", "csv"], now: datetime
) -> Response:
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    filename = f"mitroo-tpe_{topic}_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def _network_page(
    request: Request,
    db: Session,
    settings: Settings,
    error: str | None = None,
    values: dict[str, str] | None = None,
    status: int = 200,
) -> Response:
    raw = request.query_params.get("loc", "")
    report = nw.build_r11(db, int(raw) if raw.isdigit() else None)
    now = datetime.now(ZoneInfo(settings.app.timezone))
    return render(
        request,
        "lab/network.html",
        {
            "r": report,
            "scans": nw.list_scans(db),
            "loc": raw,
            "upload_error": error,
            "values": values or {"scanned_on": now.date().isoformat()},
            "school": settings.school,
            "printed": now.strftime("%d/%m/%Y %H:%M"),
            "source_labels": SOURCE_LABELS,
            "is_random_mac": nw.is_random_mac,
            "max_mb": settings.uploads.max_mb,
            **_choices(db),
        },
        status,
    )


@router.get("/lab/network")
def network_page(request: Request, db: Db, settings: Cfg) -> Response:
    return _network_page(request, db, settings)


@router.get("/lab/network.xlsx")
def network_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    return _network_export(request, db, settings, "xlsx")


@router.get("/lab/network.csv")
def network_csv(request: Request, db: Db, settings: Cfg) -> Response:
    return _network_export(request, db, settings, "csv")


def _network_export(
    request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    raw = request.query_params.get("loc", "")
    now = datetime.now(ZoneInfo(settings.app.timezone))
    report = nw.build_r11(db, int(raw) if raw.isdigit() else None)
    return _export_response(
        nw.export_r11(report, now.strftime("%d/%m/%Y %H:%M")), "diktyo", fmt, now
    )


@router.post("/lab/network/upload")
async def network_upload(request: Request, db: Db, settings: Cfg) -> Response:
    """FR-TEC-05: αρχείο σάρωσης → προεπισκόπηση αντιστοίχισης."""
    limit = settings.uploads.max_mb * 1024 * 1024
    length = request.headers.get("content-length", "")
    too_big = f"Πολύ μεγάλο αρχείο (έως {settings.uploads.max_mb} MB)."
    if length.isdigit() and int(length) > limit + 1024 * 1024:
        return _network_page(request, db, settings, too_big, status=413)
    form = await request.form(max_files=2)
    values = {k: str(form.get(k) or "") for k in ("location", "scanned_on", "note")}
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return _network_page(request, db, settings, "Επιλέξτε αρχείο σάρωσης.", values, 422)
    data = await upload.read(limit + 1)
    if len(data) > limit:
        return _network_page(request, db, settings, too_big, values, 413)
    try:
        parsed = parse_scan(data)
        scan = nw.create_scan(db, parsed, upload.filename.rsplit("/", 1)[-1], values)
        db.commit()
    except (ScanParseError, nw.NetworkError) as exc:
        db.rollback()
        return _network_page(request, db, settings, f"Η σάρωση δεν διαβάστηκε: {exc}", values, 422)
    skipped = f" Αγνοήθηκαν {len(parsed.skipped)} γραμμές." if parsed.skipped else ""
    flash(request, f"{parsed.label}: {len(parsed.rows)} συσκευές.{skipped}")
    return RedirectResponse(f"/lab/scans/{scan.id}", status_code=303)


@router.get("/lab/scans/{scan_id}")
def scan_detail(scan_id: int, request: Request, db: Db) -> Response:
    scan = nw.get_scan(db, scan_id)
    if scan is None:
        return _not_found(request, "scan")
    props = nw.proposals(db, scan)
    return render(
        request,
        "lab/scan.html",
        {
            "scan": scan,
            "props": props,
            "summary": nw.summarize(props),
            "match_labels": nw.MATCH_LABELS,
            "source_labels": SOURCE_LABELS,
            "is_random_mac": nw.is_random_mac,
            **_choices(db),
        },
    )


@router.post("/lab/scans/{scan_id}/apply")
async def scan_apply(scan_id: int, request: Request, db: Db) -> Response:
    scan = nw.get_scan(db, scan_id)
    if scan is None:
        return _not_found(request, "scan")
    form = await request.form()
    report = nw.apply_scan(db, scan, [str(v) for v in form.getlist("change")], _form(form))
    db.commit()
    message = (
        f"Ενημερώθηκαν {report.assets} είδη ({report.changes} αλλαγές"
        + (f", {report.linked} χειροκίνητες συνδέσεις" if report.linked else "")
        + ")."
    )
    if report.errors:
        more = f" (+{len(report.errors) - 5})" if len(report.errors) > 5 else ""
        flash(request, message + " Παραλείφθηκαν: " + " ".join(report.errors[:5]) + more, "error")
    else:
        flash(request, message)
    return RedirectResponse(f"/lab/scans/{scan_id}", status_code=303)


@router.post("/lab/scans/{scan_id}/delete")
def scan_delete(scan_id: int, request: Request, db: Db) -> Response:
    scan = nw.get_scan(db, scan_id)
    if scan is None:
        return _not_found(request, "scan")
    nw.delete_scan(db, scan)
    db.commit()
    flash(request, "Η σάρωση διαγράφηκε (οι αλλαγές που εφαρμόστηκαν στα είδη μένουν).")
    return RedirectResponse("/lab/network", status_code=303)
