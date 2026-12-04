"""Εξοπλισμός: λίστα ειδών και καρτέλα είδους (FR-AST-01..04, ανάγνωση)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import parse_qsl, quote, urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.enums import ComponentKind
from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.services.asset_actions import (
    ActionError,
    change_status,
    load_assets,
    move_assets,
    parse_note,
    summary_message,
)
from app.services.asset_create import (
    CreateError,
    NewAsset,
    create_asset,
    link_kt,
    set_parent,
)
from app.services.asset_edit import (
    FIELDS,
    ConcurrentEditError,
    apply_edit,
    category_options,
    form_values,
    validate,
    version_token,
)
from app.services.assets import (
    GROUPS,
    PER_PAGE_CHOICES,
    SORTS,
    AssetQuery,
    all_rows,
    describe_event,
    export_assets,
    filter_options,
    get_asset_detail,
    list_assets,
    location_options,
    normalize_code,
    status_options,
)
from app.services.components import (
    ComponentError,
    add_component,
    remove_component,
    update_component,
)
from app.services.labels import (
    LAYOUTS,
    assets_by_ids,
    build_sheet,
    get_layout,
    public_info,
)
from app.services.maintenance import asset_tasks
from app.services.qr import qr_svg, qr_url
from app.services.software import asset_software, image_options, software_options
from app.services.tickets import asset_tickets
from app.web.deps import flash, get_db, get_settings_dep, render
from app.web.security import is_authenticated, safe_next

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]
ExportFormat = Literal["xlsx", "csv"]
EXPORT_MEDIA = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
}
EXPORT_BASENAME = "mitroo-tpe_eksoplismos"  # ASCII: ασφαλές σε κάθε browser/ΛΣ

RESULTS_ID = "results"
# Παράμετροι URL της λίστας (σειρά = σειρά στο query string).
LIST_PARAMS = (
    "q",
    "location_id",
    "category_id",
    "status",
    "model",
    "os",
    "snapshot_id",
    "local",
    "sub",
    "group",
    "sort",
    "desc",
    "per",
    "page",
)
FILTER_PARAMS = ("location_id", "category_id", "status", "model", "os", "snapshot_id", "local")


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def _flag(value: str | None) -> bool:
    return value in {"1", "on", "true"}


def parse_query(params: Mapping[str, str]) -> AssetQuery:
    """Query string → `AssetQuery` (άκυρες τιμές αγνοούνται)."""
    return AssetQuery(
        q=params.get("q", ""),
        location_id=_int(params.get("location_id")),
        category_id=_int(params.get("category_id")),
        status=params.get("status", ""),
        model=params.get("model", ""),
        os=params.get("os", ""),
        snapshot_id=_int(params.get("snapshot_id")),
        local_only=_flag(params.get("local")),
        with_subitems=_flag(params.get("sub")),
        group=params.get("group", ""),
        sort=params.get("sort", "code"),
        desc=_flag(params.get("desc")),
        page=_int(params.get("page")) or 1,
        per_page=_int(params.get("per")) or 0,
    ).normalized()


def query_params(query: AssetQuery) -> dict[str, str]:
    """`AssetQuery` → παράμετροι URL χωρίς τις προεπιλογές (καθαρά, μοιραζόμενα URL)."""
    defaults = AssetQuery()
    values: dict[str, object] = {
        "q": query.q,
        "location_id": query.location_id,
        "category_id": query.category_id,
        "status": query.status,
        "model": query.model,
        "os": query.os,
        "snapshot_id": query.snapshot_id,
        "local": "1" if query.local_only else "",
        "sub": "1" if query.with_subitems else "",
        "group": query.group,
        "sort": query.sort if query.sort != defaults.sort else "",
        "desc": "1" if query.desc else "",
        "per": query.per_page if query.per_page != defaults.per_page else "",
        "page": query.page if query.page != 1 else "",
    }
    return {k: str(v) for k, v in values.items() if v not in (None, "")}


def list_url(params: Mapping[str, str], **changes: object) -> str:
    """URL της λίστας με αλλαγές· αλλαγή φίλτρου/ταξινόμησης → πρώτη σελίδα."""
    merged = dict(params)
    if "page" not in changes:
        merged.pop("page", None)
    for key, value in changes.items():
        if value in (None, "", False):
            merged.pop(key, None)
        else:
            merged[key] = "1" if value is True else str(value)
    ordered = [(k, merged[k]) for k in LIST_PARAMS if k in merged]
    return "/assets" + ("?" + urlencode(ordered) if ordered else "")


def export_url(params: Mapping[str, str], fmt: ExportFormat) -> str:
    """URL εξαγωγής με τα ίδια κριτήρια (χωρίς σελίδα/μέγεθος σελίδας: εξάγονται όλα)."""
    kept = [(k, params[k]) for k in LIST_PARAMS if k in params and k not in ("page", "per")]
    return f"/assets.{fmt}" + ("?" + urlencode(kept) if kept else "")


def asset_url(code: str) -> str:
    return "/assets/" + quote(code, safe="")


def _is_results_request(request: Request) -> bool:
    """Αίτημα HTMX μόνο για τα αποτελέσματα (όχι επαναφορά ιστορικού → πλήρης σελίδα)."""
    h = request.headers
    return (
        h.get("hx-request") == "true"
        and h.get("hx-target") == RESULTS_ID
        and h.get("hx-history-restore-request") != "true"
    )


@router.get("/assets", response_class=HTMLResponse)
def asset_list(request: Request, db: Db) -> Response:
    """FR-AST-01..03: λίστα ειδών με φίλτρα, ομαδοποίηση, σελιδοποίηση."""
    query = parse_query(request.query_params)
    params = query_params(query)

    # Αναζήτηση με σκέτο κωδικό (κεφαλίδα, σάρωση) → κατευθείαν στην καρτέλα.
    only_q = query.q and not any(params.get(k) for k in FILTER_PARAMS)
    code = normalize_code(query.q) if only_q and not _is_results_request(request) else None
    if code and get_asset_detail(db, code) is not None:
        return RedirectResponse(asset_url(code), status_code=303)

    page = list_assets(db, query)
    context = {
        "query": query,
        "params": params,
        "page": page,
        "list_url": lambda **changes: list_url(params, **changes),
        "export_url": lambda fmt: export_url(params, fmt),
        "asset_url": asset_url,
        "groups": GROUPS,
        "sorts": SORTS,
        "per_page_choices": PER_PAGE_CHOICES,
        "active_filters": any(params.get(k) for k in (*FILTER_PARAMS, "q")),
        "bulk_locations": location_options(db),
        "bulk_statuses": status_options(),
        "list_query": urlencode(list(params.items())),
        "return_to": list_url(params, page=params.get("page")),
    }
    if _is_results_request(request):
        response = render(request, "partials/asset_results.html", context)
        # Καθαρό URL στη γραμμή διευθύνσεων (χωρίς κενές παραμέτρους της φόρμας).
        response.headers["HX-Push-Url"] = list_url(params, page=params.get("page"))
        return response
    context["options"] = filter_options(db)
    return render(request, "assets/list.html", context)


def _export(request: Request, db: Session, settings: Settings, fmt: ExportFormat) -> Response:
    now = datetime.now(ZoneInfo(settings.app.timezone))
    export = export_assets(db, parse_query(request.query_params), now.strftime("%d/%m/%Y %H:%M"))
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    filename = f"{EXPORT_BASENAME}_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=EXPORT_MEDIA[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/assets.xlsx")
def asset_list_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    """FR-REP-03: η λίστα της οθόνης σε XLSX (+ φύλλα ομάδων και κριτηρίων)."""
    return _export(request, db, settings, "xlsx")


@router.get("/assets.csv")
def asset_list_csv(request: Request, db: Db, settings: Cfg) -> Response:
    """FR-REP-03: η λίστα της οθόνης σε CSV (UTF-8 με BOM, «;»)."""
    return _export(request, db, settings, "csv")


# ── Δελτίο μηχανήματος (FR-REP-04) και QR ──

CARD_EVENTS = 15


@router.get("/assets/{code}/card", response_class=HTMLResponse)
def asset_card(code: str, request: Request, db: Db, settings: Cfg) -> Response:
    """FR-REP-04: εκτυπώσιμο δελτίο A4 με QR (print.css)."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    if code != detail.asset.code:
        return RedirectResponse(asset_url(detail.asset.code) + "/card", status_code=301)
    target = qr_url(settings, detail.asset.code)
    today = datetime.now(ZoneInfo(settings.app.timezone)).strftime("%d/%m/%Y")
    return render(
        request,
        "print/asset_card.html",
        {
            "d": detail,
            "asset_url": asset_url,
            "qr": qr_svg(target, 32, label=detail.asset.code),
            "qr_target": target,
            "school": settings.school,
            "today": today,
            "events": detail.events[:CARD_EVENTS],
            "describe_event": lambda e: describe_event(db, e),
            "tickets": asset_tickets(db, detail.asset),
            "software": asset_software(db, detail.asset),
        },
    )


@router.get("/qr/{code}", response_class=HTMLResponse)
def qr_landing(code: str, request: Request, db: Db, settings: Cfg) -> Response:
    """Προορισμός του QR (σταθερό URL τυπωμένο στις ετικέτες).

    Με σύνδεση → καρτέλα. Χωρίς σύνδεση (μόνο αν `app.public_qr`, αλλιώς το middleware ζητά
    σύνδεση) → δημόσια σελίδα με κωδικό/περιγραφή/χώρο/κατάσταση, χωρίς ευαίσθητα στοιχεία.
    """
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "qr/not_found.html", {"code": code}, status_code=404)
    if is_authenticated(request):
        return RedirectResponse(asset_url(detail.asset.code), status_code=303)
    return render(
        request,
        "qr/public.html",
        {
            "info": public_info(detail.asset),
            "school": settings.school,
            "login_url": "/login?next=" + quote(asset_url(detail.asset.code), safe=""),
        },
    )


# ── Ετικέτες QR (FR-AST-11) — πριν από το /assets/{code} ──


@router.get("/assets/labels", response_class=HTMLResponse)
def asset_labels(request: Request, db: Db, settings: Cfg) -> Response:
    """Φύλλο ετικετών A4: `?ids=1,2,3` ή `?all=1&<φίλτρα λίστας>`· `layout`, `skip`."""
    params = request.query_params
    if params.get("all") == "1":
        assets = assets_by_ids(db, [r.id for r in all_rows(db, parse_query(params))])
    else:
        raw = ",".join(params.getlist("ids"))
        assets = assets_by_ids(db, [int(x) for x in raw.split(",") if x.strip().isdigit()])
    layout = get_layout(params.get("layout"))
    skip = _int(params.get("skip")) or 0
    sheet = build_sheet(settings, assets, layout, skip)
    keep = [(k, v) for k, v in params.multi_items() if k not in ("layout", "skip")]
    return render(
        request,
        "print/labels.html",
        {
            "sheet": sheet,
            "layouts": LAYOUTS.values(),
            "keep": keep,
            "school": settings.school,
        },
    )


# ── Νέο είδος (FR-AST-08) — πριν από το /assets/{code} ──

NEW_FIELDS = (
    "kt_code",
    "description",
    "location_id",
    "category_id",
    "quantity",
    "status",
    "parent_code",
    "note",
)


def _new_page(
    request: Request, db: Session, values: dict[str, str], error: CreateError | None = None
) -> Response:
    return render(
        request,
        "assets/new.html",
        {
            "values": values,
            "error": str(error) if error else None,
            "error_field": error.field if error else None,
            "locations": location_options(db),
            "categories": category_options(db),
            "statuses": status_options(),
        },
        status_code=422 if error else 200,
    )


@router.get("/assets/new", response_class=HTMLResponse)
def asset_new_form(request: Request, db: Db, parent: str = "", location_id: str = "") -> Response:
    """FR-AST-08: φόρμα νέου είδους (με ΚΤ ή τοπικό· `?parent=ΚΤ-…` για υποστοιχείο)."""
    values = {
        "status": "operational",
        "quantity": "1",
        "parent_code": parent,
        "location_id": location_id,
    }
    return _new_page(request, db, values)


@router.post("/assets/new", response_class=HTMLResponse)
async def asset_new_submit(request: Request, db: Db) -> Response:
    form = await _form(request)
    values = {k: form.get(k, "") for k in NEW_FIELDS}
    try:
        quantity = int(values["quantity"] or "1")
    except ValueError:
        return _new_page(request, db, values, CreateError("Η ποσότητα είναι ακέραιος.", "quantity"))
    data = NewAsset(
        description=values["description"],
        location_id=int(values["location_id"]) if values["location_id"].isdigit() else None,
        kt_code=values["kt_code"] or None,
        category_id=int(values["category_id"]) if values["category_id"].isdigit() else None,
        quantity=quantity,
        status=values["status"] or "operational",
        parent_code=values["parent_code"] or None,
        note=values["note"] or None,
    )
    try:
        asset = create_asset(db, data)
    except CreateError as exc:
        db.rollback()
        return _new_page(request, db, values, exc)
    db.commit()
    kind = "τοπικό είδος" if asset.kt_code is None else "είδος"
    flash(request, f"Καταχωρίστηκε νέο {kind} {asset.code}.")
    return RedirectResponse(asset_url(asset.code), status_code=303)


@router.get("/assets/{code}", response_class=HTMLResponse)
def asset_detail(code: str, request: Request, db: Db) -> Response:
    """FR-AST-04: καρτέλα είδους (ανάγνωση)."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    canonical = detail.asset.code
    if code != canonical:  # π.χ. /assets/kt900001 → /assets/ΚΤ-900001
        return RedirectResponse(asset_url(canonical), status_code=301)
    saved = request.query_params.get("saved")
    notice = {"1": "Οι αλλαγές αποθηκεύτηκαν.", "0": "Δεν υπήρχαν αλλαγές."}.get(saved or "")
    return render(
        request,
        "assets/detail.html",
        {
            "d": detail,
            "asset_url": asset_url,
            "notice": notice,
            "describe_event": lambda e: describe_event(db, e),
            "locations": location_options(db),
            "statuses": status_options(),
            "component_kinds": [(k.value, k.label) for k in ComponentKind],
            "max_upload_mb": request.app.state.settings.uploads.max_mb,
            "tickets": asset_tickets(db, detail.asset),
            "maintenance": asset_tasks(db, detail.asset),
            "software": asset_software(db, detail.asset),
            "software_options": software_options(db),
            "image_options": image_options(db),
        },
    )


def _edit_page(
    request: Request,
    db: Session,
    code: str,
    values: dict[str, str],
    version: str,
    errors: dict[str, str] | None = None,
    alert: str | None = None,
    status_code: int = 200,
) -> Response:
    detail = get_asset_detail(db, code)
    assert detail is not None
    return render(
        request,
        "assets/edit.html",
        {
            "d": detail,
            "values": values,
            "version": version,
            "errors": errors or {},
            "alert": alert,
            "fields": {s.name: s for s in FIELDS},
            "categories": category_options(db),
            "asset_url": asset_url,
        },
        status_code=status_code,
    )


@router.get("/assets/{code}/edit", response_class=HTMLResponse)
def asset_edit_form(code: str, request: Request, db: Db) -> Response:
    """FR-AST-05: φόρμα τοπικών πεδίων."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    if code != detail.asset.code:
        return RedirectResponse(asset_url(detail.asset.code) + "/edit", status_code=301)
    asset = detail.asset
    return _edit_page(request, db, asset.code, form_values(asset), version_token(asset))


@router.post("/assets/{code}/edit", response_class=HTMLResponse)
async def asset_edit_submit(code: str, request: Request, db: Db) -> Response:
    """FR-AST-05, FR-SYS-05: αποθήκευση με event `edited` και audit_log."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    asset = detail.asset
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    submitted_version = form.get("version", "")
    values, errors = validate(db, asset, form)
    if errors:
        return _edit_page(
            request,
            db,
            asset.code,
            form,
            submitted_version,
            errors,
            "Διορθώστε τα πεδία με σφάλμα.",
            422,
        )
    try:
        changes = apply_edit(db, asset, values, submitted_version)
    except ConcurrentEditError as exc:
        db.rollback()
        fresh = get_asset_detail(db, asset.code)
        assert fresh is not None
        return _edit_page(
            request, db, asset.code, form, version_token(fresh.asset), None, str(exc), 409
        )
    db.commit()
    return RedirectResponse(
        asset_url(asset.code) + ("?saved=1" if changes else "?saved=0") + "#stoixeia",
        status_code=303,
    )


# ── Ενέργειες: μετακίνηση / κατάσταση (FR-AST-06/07/09) ──


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


def _apply(db: Session, action: str, ids: list[int], form: dict[str, str]) -> str:
    """Εκτελεί την ενέργεια και επιστρέφει το μήνυμα για τον χρήστη (σηκώνει ActionError)."""
    note = parse_note(form.get("note"))
    assets = load_assets(db, ids)
    if action == "move":
        target = form.get("location_id", "")
        if not target.isdigit():
            raise ActionError("Επιλέξτε χώρο.")
        result = move_assets(db, assets, int(target), note)
        return summary_message(result, "Μετακινήθηκαν" if result.count != 1 else "Μετακινήθηκε")
    if action == "status":
        result = change_status(db, assets, form.get("status", ""), note)
        return summary_message(result, "Άλλαξε η κατάσταση σε")
    raise ActionError("Άγνωστη ενέργεια.")


@router.post("/assets/{code}/move")
async def asset_move(code: str, request: Request, db: Db) -> Response:
    """FR-AST-06: μετακίνηση ενός είδους (και των υποστοιχείων του)."""
    return await _single(code, request, db, "move")


@router.post("/assets/{code}/status")
async def asset_status(code: str, request: Request, db: Db) -> Response:
    """FR-AST-07: αλλαγή κατάστασης ενός είδους."""
    return await _single(code, request, db, "status")


async def _single(code: str, request: Request, db: Session, action: str) -> Response:
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    form = await _form(request)
    try:
        message = _apply(db, action, [detail.asset.id], form)
    except ActionError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        flash(request, message)
    return RedirectResponse(asset_url(detail.asset.code) + "#istoriko", status_code=303)


@router.post("/assets/bulk")
async def asset_bulk(request: Request, db: Db) -> Response:
    """FR-AST-09: μαζική μετακίνηση/κατάσταση στα επιλεγμένα ή σε όλα τα είδη του φίλτρου."""
    raw = await request.form()
    form = {k: v for k, v in raw.items() if isinstance(v, str)}
    back = safe_next(form.get("return_to"))
    if not back.startswith("/assets"):
        back = "/assets"
    if form.get("action") == "labels":  # FR-AST-09: εκτύπωση ετικετών (μόνο ανάγνωση)
        if form.get("scope") == "all":
            return RedirectResponse(
                "/assets/labels?all=1&" + form.get("list_query", ""), status_code=303
            )
        ids = [v for v in raw.getlist("ids") if isinstance(v, str) and v.isdigit()]
        if not ids:
            flash(request, "Δεν επιλέχθηκε κανένα είδος.", "error")
            return RedirectResponse(back, status_code=303)
        return RedirectResponse("/assets/labels?ids=" + ",".join(ids), status_code=303)
    try:
        if form.get("scope") == "all":
            query = parse_query(dict(parse_qsl(form.get("list_query", ""))))
            ids = [r.id for r in all_rows(db, query)]
        else:
            ids = [int(v) for v in raw.getlist("ids") if isinstance(v, str) and v.isdigit()]
        message = _apply(db, form.get("action", ""), ids, form)
    except ActionError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        flash(request, message)
    return RedirectResponse(back, status_code=303)


@router.post("/assets/{code}/link-kt")
async def asset_link_kt(code: str, request: Request, db: Db) -> Response:
    """FR-AST-08: σύνδεση τοπικού είδους με κωδικό ΚΤ."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    form = await _form(request)
    try:
        asset = link_kt(db, detail.asset, form.get("kt_code", ""))
    except CreateError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(asset_url(detail.asset.code), status_code=303)
    db.commit()
    flash(request, f"Το είδος συνδέθηκε με τον κωδικό {asset.kt_code}.")
    return RedirectResponse(asset_url(asset.code), status_code=303)


@router.post("/assets/{code}/parent")
async def asset_set_parent(code: str, request: Request, db: Db) -> Response:
    """Ορισμός/αφαίρεση γονικού είδους (υποστοιχείο)."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    form = await _form(request)
    try:
        set_parent(db, detail.asset, form.get("parent_code") or None)
    except CreateError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        flash(request, "Ενημερώθηκε το γονικό είδος.")
    return RedirectResponse(asset_url(detail.asset.code) + "#stoixeia", status_code=303)


# ── Συστατικά (M2-T04) ──


async def _component_action(
    code: str, request: Request, db: Session, op: str, cid: int | None
) -> Response:
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    asset = detail.asset
    form = await _form(request)
    try:
        if op == "add":
            add_component(db, asset, form.get("text"), form.get("kind") or None)
            message = "Προστέθηκε συστατικό."
        elif op == "update" and cid is not None:
            update_component(db, asset, cid, form.get("text"), form.get("kind") or None)
            message = "Το συστατικό ενημερώθηκε."
        elif op == "remove" and cid is not None:
            remove_component(db, asset, cid)
            message = "Το συστατικό αφαιρέθηκε."
        else:
            raise ComponentError("Άγνωστη ενέργεια.")
    except ComponentError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        flash(request, message)
    return RedirectResponse(asset_url(asset.code) + "#systatika", status_code=303)


@router.post("/assets/{code}/components")
async def component_add(code: str, request: Request, db: Db) -> Response:
    """Προσθήκη τοπικού συστατικού (origin=local)."""
    return await _component_action(code, request, db, "add", None)


@router.post("/assets/{code}/components/{cid}")
async def component_update(code: str, cid: int, request: Request, db: Db) -> Response:
    """Αλλαγή τοπικού συστατικού."""
    return await _component_action(code, request, db, "update", cid)


@router.post("/assets/{code}/components/{cid}/delete")
async def component_delete(code: str, cid: int, request: Request, db: Db) -> Response:
    """Αφαίρεση συστατικού (και επίσημου που αντικαταστάθηκε)."""
    return await _component_action(code, request, db, "remove", cid)
