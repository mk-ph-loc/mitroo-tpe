"""Αναφορές (μενού «Αναφορές»): κατάλογος, R01, R02 — HTML/εκτύπωση/XLSX/CSV (FR-REP-01/03)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.services.asset_edit import category_options
from app.services.assets import location_options, status_options
from app.services.reports import (
    GroupedReport,
    ReportParams,
    export_grouped,
    export_pivot,
    load_rules,
    pivot_location_category,
    report_by_category,
    report_by_location,
    report_by_model,
    report_obsolete,
    save_rules,
)
from app.web.assets import asset_url
from app.web.deps import get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]

# Κατάλογος (docs/05 §2): κωδικός → (τίτλος, URL ή None, έκδοση που έρχεται)
CATALOG: list[tuple[str, str, str | None, str]] = [
    ("R01", "Εξοπλισμός ανά χώρο", "/reports/r01", ""),
    ("R02", "Εξοπλισμός ανά κατηγορία", "/reports/r02", ""),
    ("R03", "Εξοπλισμός ανά μοντέλο", "/reports/r03", ""),
    ("R04", "Πίνακας χώρος × κατηγορία", "/reports/r04", ""),
    ("R05", "Σύγκριση απογραφών", "/reports/r05", ""),
    ("R06", "Εκκρεμότητες Κτηματολογίου", "/inventory/pending", ""),
    ("R07", "Απαρχαιωμένα / πλάνο αναβάθμισης", "/reports/r07", ""),
    ("R08", "Προς απόσυρση / αποσυρμένα", None, "v0.7"),
    ("R09", "Βιβλίο Συμβάντων", "/tech/log", ""),
    ("R10", "Λογισμικό ανά σταθμό / εικόνα", "/lab/r10", ""),
    ("R11", "Δίκτυο (hostname / IP / MAC / θύρα)", "/lab/network", ""),
    ("R12", "Φύλλο ελέγχου απογραφής ανά χώρο", "/reports/r12", ""),
    ("R13", "Αναφορά καμπάνιας", "/campaigns", ""),
    ("R14", "Ετήσια έκθεση εργαστηρίου", None, "v0.7"),
    ("—", "Δυναμική αναφορά (φίλτρα, στήλες, ομαδοποίηση)", "/reports/custom", ""),
]
BUILDERS: dict[str, Callable[[Session, ReportParams], GroupedReport]] = {
    "r01": report_by_location,
    "r02": report_by_category,
    "r03": report_by_model,
    "r07": lambda db, params: report_obsolete(db, params, date.today().year),
}
PIVOT = "r04"
CUSTOM = "custom"
CUSTOM_DISPLAY_LIMIT = 2000


@router.get("/reports", response_class=HTMLResponse)
def reports_index(request: Request, db: Db) -> Response:
    from app.services.custom_report import list_saved

    return render(request, "reports/index.html", {"catalog": CATALOG, "saved": list_saved(db)})


def _params(request: Request) -> ReportParams:
    q = request.query_params
    return ReportParams.build(
        q.getlist("loc"), q.getlist("cat"), q.getlist("status"), q.get("sub") == "1"
    )


def _snapshot_id(request: Request) -> int | None:
    raw = request.query_params.get("snap", "")
    return int(raw) if raw.isdigit() else None


def _query_string(request: Request) -> str:
    return urlencode(
        [
            (k, v)
            for k, v in request.query_params.multi_items()
            if k in ("loc", "cat", "status", "sub", "snap")
        ]
    )


def _export(
    code: str, request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    builder = BUILDERS.get(code)
    now = datetime.now(ZoneInfo(settings.app.timezone))
    stamp = now.strftime("%d/%m/%Y %H:%M")
    if code == CUSTOM:
        from app.services.custom_report import build, export_custom, parse_columns
        from app.web.assets import parse_query

        result = build(
            db,
            parse_query(request.query_params),
            parse_columns(request.query_params.getlist("col")),
        )
        export = export_custom(
            result, stamp, request.query_params.get("title") or "Δυναμική αναφορά"
        )
    elif code == PIVOT:
        try:
            pivot = pivot_location_category(db, _params(request), _snapshot_id(request))
        except LookupError:
            return Response(
                "Άγνωστη απογραφή", status_code=404, media_type="text/plain; charset=utf-8"
            )
        export = export_pivot(pivot, stamp)
    elif builder is not None:
        export = export_grouped(builder(db, _params(request)), stamp)
    else:
        return Response("Άγνωστη αναφορά", status_code=404, media_type="text/plain; charset=utf-8")
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    filename = f"mitroo-tpe_{code}_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/reports/{code}.xlsx")
def report_xlsx(code: str, request: Request, db: Db, settings: Cfg) -> Response:
    return _export(code, request, db, settings, "xlsx")


@router.get("/reports/{code}.csv")
def report_csv(code: str, request: Request, db: Db, settings: Cfg) -> Response:
    return _export(code, request, db, settings, "csv")


# Μετά τις εξαγωγές: το «{code}» αλλιώς θα έπιανε και το «r01.xlsx».
@router.get("/reports/{code}", response_class=HTMLResponse)
def report_page(code: str, request: Request, db: Db) -> Response:
    builder = BUILDERS.get(code)
    params = _params(request)
    qs = _query_string(request)
    if code == PIVOT:
        return _pivot_page(request, db, params, qs)
    if code == CUSTOM:
        return _custom_page(request, db)
    if builder is None:
        return render(
            request, "reports/index.html", {"catalog": CATALOG, "missing": code}, status_code=404
        )
    report = builder(db, params)
    return render(
        request,
        "reports/grouped.html",
        {
            "report": report,
            "code": code,
            "params": params,
            "locations": location_options(db),
            "categories": category_options(db),
            "statuses": status_options(),
            "export_xlsx": f"/reports/{code}.xlsx" + (f"?{qs}" if qs else ""),
            "export_csv": f"/reports/{code}.csv" + (f"?{qs}" if qs else ""),
            "asset_url": asset_url,
            "rules_url": "/reports/r07/rules" if code == "r07" else None,
        },
    )


def _pivot_page(request: Request, db: Session, params: ReportParams, qs: str) -> Response:
    from sqlalchemy import select

    from app.db.models import Snapshot

    snap = _snapshot_id(request)
    try:
        pivot = pivot_location_category(db, params, snap)
    except LookupError:
        return render(
            request, "reports/index.html", {"catalog": CATALOG, "missing": "R04"}, status_code=404
        )
    snapshots = [
        (str(s.id), f"{s.inventory_no} / {s.inventory_date:%d/%m/%Y}")
        for s in db.scalars(
            select(Snapshot)
            .where(Snapshot.state == "final")
            .order_by(Snapshot.inventory_date.desc())
        )
    ]
    return render(
        request,
        "reports/pivot.html",
        {
            "pivot": pivot,
            "params": params,
            "snap": str(snap or ""),
            "snapshots": snapshots,
            "locations": location_options(db),
            "categories": category_options(db),
            "statuses": status_options(),
            "export_xlsx": f"/reports/{PIVOT}.xlsx" + (f"?{qs}" if qs else ""),
            "export_csv": f"/reports/{PIVOT}.csv" + (f"?{qs}" if qs else ""),
        },
    )


# ── Κανόνες R07 (ρυθμιζόμενοι) ──


@router.get("/reports/r07/rules", response_class=HTMLResponse)
def r07_rules_form(request: Request, db: Db) -> Response:
    return render(request, "reports/r07_rules.html", {"rules": load_rules(db), "errors": {}})


@router.post("/reports/r07/rules", response_class=HTMLResponse)
async def r07_rules_save(request: Request, db: Db) -> Response:
    from fastapi.responses import RedirectResponse

    from app.domain.obsolescence import Rules, parse_list
    from app.web.deps import flash

    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    errors: dict[str, str] = {}
    numbers: dict[str, float] = {}
    for name, label in (
        ("min_ram_gb", "RAM"),
        ("min_disk_gb", "Δίσκος"),
        ("max_age_years", "Ηλικία"),
    ):
        raw = form.get(name, "").replace(",", ".").strip()
        try:
            value = float(raw) if raw else 0.0
        except ValueError:
            value = -1
        if value < 0 or value > 100000:
            errors[name] = f"{label}: θετικός αριθμός."
        numbers[name] = value
    rules = Rules(
        categories=parse_list(form.get("categories")),
        obsolete_os=parse_list(form.get("obsolete_os")),
        cpu_patterns=parse_list(form.get("cpu_patterns")),
        min_ram_gb=numbers["min_ram_gb"],
        min_disk_gb=numbers["min_disk_gb"],
        max_age_years=int(numbers["max_age_years"]),
    )
    if errors:
        return render(
            request, "reports/r07_rules.html", {"rules": rules, "errors": errors}, status_code=422
        )
    if form.get("reset") == "1":
        rules = Rules()
    save_rules(db, rules)
    db.commit()
    flash(request, "Οι κανόνες αποθηκεύτηκαν.")
    return RedirectResponse("/reports/r07", status_code=303)


# ── Δυναμική αναφορά (FR-REP-02) ──


def _custom_page(request: Request, db: Session) -> Response:
    from app.services.assets import GROUPS, SORTS, filter_options
    from app.services.custom_report import COLUMNS, build, parse_columns
    from app.web.assets import parse_query, query_params

    query = parse_query(request.query_params)
    columns = parse_columns(request.query_params.getlist("col"))
    result = build(db, query, columns)
    params = query_params(query)
    params.pop("page", None)
    params.pop("per", None)
    full = [*params.items(), *(("col", c.key) for c in columns)]
    qs = urlencode(full)
    return render(
        request,
        "reports/custom.html",
        {
            "result": result,
            "query": query,
            "params": params,
            "selected": {c.key for c in columns},
            "all_columns": COLUMNS.values(),
            "options": filter_options(db),
            "groups": GROUPS,
            "sorts": SORTS,
            "limit": CUSTOM_DISPLAY_LIMIT,
            "query_string": qs,
            "export_xlsx": "/reports/custom.xlsx" + (f"?{qs}" if qs else ""),
            "export_csv": "/reports/custom.csv" + (f"?{qs}" if qs else ""),
            "asset_url": asset_url,
        },
    )


@router.post("/reports/custom/save")
async def custom_save(request: Request, db: Db) -> Response:
    from fastapi.responses import RedirectResponse

    from app.services.custom_report import SavedReportError, save_report
    from app.web.deps import flash

    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    query = form.get("query", "")
    try:
        saved = save_report(db, form.get("name"), query)
    except SavedReportError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse("/reports/custom" + (f"?{query}" if query else ""), status_code=303)
    db.commit()
    flash(request, f"Αποθηκεύτηκε η αναφορά «{saved.name}».")
    return RedirectResponse(saved.url, status_code=303)


@router.post("/reports/saved/{report_id}/delete")
async def custom_delete(report_id: int, request: Request, db: Db) -> Response:
    from fastapi.responses import RedirectResponse

    from app.services.custom_report import SavedReportError, delete_saved
    from app.web.deps import flash

    try:
        delete_saved(db, report_id)
    except SavedReportError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        flash(request, "Η αποθηκευμένη αναφορά διαγράφηκε.")
    return RedirectResponse("/reports", status_code=303)
