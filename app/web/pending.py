"""Εκκρεμότητες Κτηματολογίου (M4-T05, FR-INV-06, R06): «Τι πρέπει να περάσω στο inventory.sch.gr».

Δηλώνεται **πριν** από τον router των απογραφών (το `/inventory/{id}` θα έπιανε το `pending`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.services import pending as pd
from app.web.deps import flash, format_date, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]
URL = "/inventory/pending"


def _show_all(request: Request) -> bool:
    return request.query_params.get("all") == "1"


@router.get(URL)
def pending_page(request: Request, db: Db) -> Response:
    result = pd.compute_pending(db)
    show_all = _show_all(request)
    groups = [
        (kind, pd.ACTIONS[kind], result.of_kind(kind, include_acked=show_all))
        for kind in pd.KIND_ORDER
    ]
    return render(
        request,
        "inventory/pending.html",
        {
            "result": result,
            "groups": groups,
            "counts": result.counts(),
            "show_all": show_all,
            "query": "?all=1" if show_all else "",
        },
    )


def _export(
    request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    tz = settings.app.timezone
    now = datetime.now(ZoneInfo(tz))
    export = pd.export_pending(
        pd.compute_pending(db),
        now.strftime("%d/%m/%Y %H:%M"),
        _show_all(request),
        lambda value: format_date(value, tz, with_time=True),
    )
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    filename = f"mitroo-tpe_ekkremotites_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get(URL + ".xlsx")
def pending_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    return _export(request, db, settings, "xlsx")


@router.get(URL + ".csv")
def pending_csv(request: Request, db: Db, settings: Cfg) -> Response:
    return _export(request, db, settings, "csv")


def _back(form_value: object) -> str:
    return URL + ("?all=1" if form_value == "1" else "")


@router.post(URL + "/ack")
async def pending_ack(request: Request, db: Db) -> Response:
    """«✔ Περάστηκε» για μία ή πολλές εκκρεμότητες (πεδίο `key` = `κωδικός|ομάδα|τιμή`)."""
    form = await request.form()
    keys = [k for raw in form.getlist("key") if isinstance(raw, str) if (k := pd.parse_key(raw))]
    note = form.get("note")
    if not keys:
        flash(request, "Δεν επιλέχθηκε καμία εκκρεμότητα.", "error")
        return RedirectResponse(_back(form.get("all")), status_code=303)
    done = pd.acknowledge(db, keys, note if isinstance(note, str) else None)
    db.commit()
    flash(
        request,
        f"Σημειώθηκαν {done} ως περασμένες στο Κτηματολόγιο."
        if done != 1
        else "Σημειώθηκε 1 ως περασμένη στο Κτηματολόγιο.",
    )
    return RedirectResponse(_back(form.get("all")), status_code=303)


@router.post(URL + "/unack")
async def pending_unack(request: Request, db: Db) -> Response:
    form = await request.form()
    key = pd.parse_key(str(form.get("unkey") or ""))
    if key is not None and pd.unacknowledge(db, *key):
        db.commit()
        flash(request, "Αναιρέθηκε το «Περάστηκε».")
    else:
        flash(request, "Δεν βρέθηκε σημείωση «Περάστηκε».", "error")
    return RedirectResponse(_back(form.get("all")), status_code=303)
