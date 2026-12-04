"""Αναφορές (μενού «Αναφορές»): κατάλογος, R01, R02 — HTML/εκτύπωση/XLSX/CSV (FR-REP-01/03)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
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
    report_by_category,
    report_by_location,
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
    ("R03", "Ανά μοντέλο", None, "v0.3"),
    ("R04", "Πίνακας χώρος × κατηγορία", None, "v0.3"),
    ("R05", "Σύγκριση απογραφών", None, "v0.4"),
    ("R06", "Εκκρεμότητες Κτηματολογίου", None, "v0.4"),
    ("R07", "Απαρχαιωμένα / πλάνο αναβάθμισης", None, "v0.3"),
    ("R08", "Προς απόσυρση / αποσυρμένα", None, "v0.7"),
    ("R09", "Βιβλίο Συμβάντων", None, "v0.6"),
    ("R10", "Λογισμικό ανά σταθμό", None, "v0.6"),
    ("R11", "Δίκτυο", None, "v0.6"),
    ("R12", "Φύλλο ελέγχου απογραφής ανά χώρο", None, "v0.4"),
    ("R13", "Αναφορά καμπάνιας", None, "v0.4"),
    ("R14", "Ετήσια έκθεση εργαστηρίου", None, "v0.7"),
]
BUILDERS: dict[str, Callable[[Session, ReportParams], GroupedReport]] = {
    "r01": report_by_location,
    "r02": report_by_category,
}


@router.get("/reports", response_class=HTMLResponse)
def reports_index(request: Request) -> Response:
    return render(request, "reports/index.html", {"catalog": CATALOG})


def _params(request: Request) -> ReportParams:
    q = request.query_params
    return ReportParams.build(
        q.getlist("loc"), q.getlist("cat"), q.getlist("status"), q.get("sub") == "1"
    )


def _query_string(request: Request) -> str:
    return urlencode(
        [
            (k, v)
            for k, v in request.query_params.multi_items()
            if k in ("loc", "cat", "status", "sub")
        ]
    )


def _export(
    code: str, request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    builder = BUILDERS.get(code)
    if builder is None:
        return Response("Άγνωστη αναφορά", status_code=404, media_type="text/plain; charset=utf-8")
    now = datetime.now(ZoneInfo(settings.app.timezone))
    export = export_grouped(builder(db, _params(request)), now.strftime("%d/%m/%Y %H:%M"))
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
    if builder is None:
        return render(
            request, "reports/index.html", {"catalog": CATALOG, "missing": code}, status_code=404
        )
    params = _params(request)
    report = builder(db, params)
    qs = _query_string(request)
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
        },
    )
