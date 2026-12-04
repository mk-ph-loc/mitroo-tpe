"""Αναφορές απογραφών (M4-T07): R05 σύγκριση, R12 φύλλο ελέγχου, R13 αναφορά καμπάνιας.

Δηλώνεται **πριν** από τον router των αναφορών (το `/reports/{code}` θα έπιανε τα r05/r12).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Snapshot
from app.domain.enums import CheckResult
from app.exporters.csv_export import to_csv
from app.exporters.table import Export
from app.exporters.xlsx import to_xlsx
from app.services import campaigns as cs
from app.services import inventory_reports as ir
from app.services.assets import location_options
from app.web.deps import get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]
Fmt = Literal["xlsx", "csv"]


def _now(settings: Settings) -> datetime:
    return datetime.now(ZoneInfo(settings.app.timezone))


def _file(export: Export, topic: str, fmt: Fmt, now: datetime) -> Response:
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


def _plain(text: str, status: int = 404) -> Response:
    return Response(text, status_code=status, media_type="text/plain; charset=utf-8")


# ── R05 ──


def _pair(request: Request, snaps: list[Snapshot]) -> tuple[int, int] | None:
    q = request.query_params
    a, b = q.get("a", ""), q.get("b", "")
    if a.isdigit() and b.isdigit():
        return int(a), int(b)
    if len(snaps) >= 2:  # προεπιλογή: οι δύο τελευταίες οριστικές
        return snaps[1].id, snaps[0].id
    return None


@router.get("/reports/r05")
def report_r05(request: Request, db: Db) -> Response:
    snaps = ir.final_snapshots(db)
    pair = _pair(request, snaps)
    comparison = None
    error = None
    if pair is not None:
        try:
            comparison = ir.compare_snapshots(db, *pair)
        except LookupError as exc:
            error = str(exc)
    return render(
        request,
        "reports/r05.html",
        {
            "snapshots": snaps,
            "comparison": comparison,
            "pair": pair,
            "error": error,
            "query": f"?a={pair[0]}&b={pair[1]}" if pair else "",
        },
        status_code=404 if error else 200,
    )


def _r05_export(request: Request, db: Session, settings: Settings, fmt: Fmt) -> Response:
    pair = _pair(request, ir.final_snapshots(db))
    if pair is None:
        return _plain("Χρειάζονται δύο απογραφές.", 400)
    try:
        cmp = ir.compare_snapshots(db, *pair)
    except LookupError:
        return _plain("Άγνωστη απογραφή.")
    now = _now(settings)
    return _file(ir.export_comparison(cmp, now.strftime("%d/%m/%Y %H:%M")), "r05", fmt, now)


@router.get("/reports/r05.xlsx")
def report_r05_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    return _r05_export(request, db, settings, "xlsx")


@router.get("/reports/r05.csv")
def report_r05_csv(request: Request, db: Db, settings: Cfg) -> Response:
    return _r05_export(request, db, settings, "csv")


# ── R12 ──


@router.get("/reports/r12")
def report_r12(request: Request, db: Db, settings: Cfg) -> Response:
    ids = [int(v) for v in request.query_params.getlist("loc") if v.isdigit()]
    return render(
        request,
        "print/checksheet.html",
        {
            "sheets": ir.check_sheets(db, ids) if ids else [],
            "locations": location_options(db),
            "selected": {str(i) for i in ids},
            "school": settings.school,
            "printed": _now(settings).strftime("%d/%m/%Y"),
        },
    )


# ── R13 ──


@router.get("/campaigns/{campaign_id}/report")
def report_r13(campaign_id: int, request: Request, db: Db) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return render(request, "campaigns/not_found.html", {"campaign_id": campaign_id}, 404)
    report = ir.campaign_report(db, campaign)
    return render(
        request,
        "campaigns/report.html",
        {
            "report": report,
            "campaign": campaign,
            "sections": [
                (r, report.of_result(r)) for r in ir.RESULT_ORDER if r is not CheckResult.FOUND
            ],
            "found_count": len(report.of_result(CheckResult.FOUND)),
        },
    )


def _r13_export(campaign_id: int, db: Session, settings: Settings, fmt: Fmt) -> Response:
    campaign = cs.get_campaign(db, campaign_id)
    if campaign is None:
        return _plain("Άγνωστη καμπάνια.")
    now = _now(settings)
    export = ir.export_campaign(ir.campaign_report(db, campaign), now.strftime("%d/%m/%Y %H:%M"))
    return _file(export, f"kampania-{campaign_id}", fmt, now)


@router.get("/campaigns/{campaign_id}/report.xlsx")
def report_r13_xlsx(campaign_id: int, db: Db, settings: Cfg) -> Response:
    return _r13_export(campaign_id, db, settings, "xlsx")


@router.get("/campaigns/{campaign_id}/report.csv")
def report_r13_csv(campaign_id: int, db: Db, settings: Cfg) -> Response:
    return _r13_export(campaign_id, db, settings, "csv")


# ── FR-INV-10: χρονολόγιο ──


@router.get("/inventory/timeline")
def inventory_timeline(request: Request, db: Db) -> Response:
    return render(request, "inventory/timeline.html", {"tl": ir.timeline(db)})


def _timeline_export(db: Session, settings: Settings, fmt: Fmt) -> Response:
    now = _now(settings)
    return _file(
        ir.export_timeline(ir.timeline(db), now.strftime("%d/%m/%Y %H:%M")), "xronologio", fmt, now
    )


@router.get("/inventory/timeline.xlsx")
def inventory_timeline_xlsx(db: Db, settings: Cfg) -> Response:
    return _timeline_export(db, settings, "xlsx")


@router.get("/inventory/timeline.csv")
def inventory_timeline_csv(db: Db, settings: Cfg) -> Response:
    return _timeline_export(db, settings, "csv")
