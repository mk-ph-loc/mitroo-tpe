"""Τεχνικά — μενού «Τεχνικά»: βλάβες/αιτήματα (M6-T01, FR-TEC-01), Βιβλίο Συμβάντων (M6-T02,
FR-TEC-02, R09), πρόγραμμα συντήρησης (M6-T03, FR-TEC-03, Π12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import MaintenanceTask, Ticket
from app.domain.enums import AssetStatus, TicketHandler, TicketPriority, TicketStatus
from app.domain.maintenance import DUE_SOON_DAYS, INTERVALS, due_state, due_text
from app.domain.tickets import TRANSITIONS, action_label, cost_input
from app.exporters.csv_export import to_csv
from app.exporters.xlsx import to_xlsx
from app.services import event_log as el
from app.services import maintenance as ms
from app.services import tickets as ts
from app.services.asset_edit import category_options
from app.services.assets import location_options
from app.web.assets import asset_url
from app.web.deps import flash, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]

# Προτεινόμενη κατάσταση είδους ανά μετάβαση (ο χρήστης μπορεί να την αλλάξει ή να τη σβήσει).
SUGGESTED_ASSET_STATUS = {
    TicketStatus.OPEN.value: AssetStatus.FAULTY.value,
    TicketStatus.RESOLVED.value: AssetStatus.OPERATIONAL.value,
}


def _form(form: Any) -> dict[str, str]:
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def _not_found(request: Request, what: str = "ticket") -> Response:
    return render(request, "tech/not_found.html", {"what": what}, 404)


def _choices() -> dict[str, Any]:
    return {
        "priorities": [(p.value, p.label) for p in TicketPriority],
        "handlers": [(h.value, h.label) for h in TicketHandler],
        "asset_statuses": [(s.value, s.label) for s in AssetStatus],
        "labels": ts.LABELS,
    }


@router.get("/tech")
def tech_home() -> Response:
    return RedirectResponse("/tech/tickets", status_code=303)


@router.get("/tech/tickets")
def tickets_index(request: Request, db: Db) -> Response:
    filters = ts.TicketFilters.from_query(request.query_params)
    rows = ts.list_tickets(db, filters)
    return render(
        request,
        "tech/tickets.html",
        {
            "rows": rows,
            "filters": filters,
            "counts": ts.status_counts(db),
            "locations": location_options(db),
            "statuses": [(s.value, s.label) for s in TicketStatus],
            "handlers": [(h.value, h.label) for h in TicketHandler],
            "total_cost": ts.total_cost(rows),
            "asset_url": asset_url,
        },
    )


def _target_from(request: Request, db: Session, values: dict[str, str]) -> ts.Target:
    return ts.resolve_target(
        db,
        asset_code=values.get("asset") or None,
        seat_id=_int(values.get("seat")),
        location_id=_int(values.get("location")),
    )


def _new_page(
    request: Request,
    target: ts.Target,
    values: dict[str, str],
    errors: dict[str, str],
    db: Session,
    status: int = 200,
) -> Response:
    return render(
        request,
        "tech/ticket_new.html",
        {
            "target": target,
            "values": values,
            "errors": errors,
            "locations": location_options(db),
            "asset_url": asset_url,
            **_choices(),
        },
        status,
    )


@router.get("/tech/tickets/new")
def ticket_new(request: Request, db: Db) -> Response:
    """Νέα βλάβη· `?asset=ΚΤ-…`, `?seat=<id>` ή `?location=<id>` για προσυμπλήρωση."""
    values = dict(request.query_params)
    try:
        target = _target_from(request, db, values)
    except ts.TicketError as exc:
        return _new_page(request, ts.Target(), values, {"target": str(exc)}, db, 404)
    if target.asset is not None:
        values.setdefault("asset_status", AssetStatus.FAULTY.value)
    return _new_page(request, target, values, {}, db)


@router.post("/tech/tickets/new")
async def ticket_create(request: Request, db: Db) -> Response:
    values = _form(await request.form())
    try:
        target = _target_from(request, db, values)
        ticket = ts.create_ticket(db, target, values)
        db.commit()
    except ts.TicketError as exc:
        db.rollback()
        try:
            target = _target_from(request, db, values)
        except ts.TicketError:
            target = ts.Target()
        errors = {exc.field or "title": str(exc)}
        return _new_page(request, target, values, errors, db, 422)
    flash(request, f"Η βλάβη #{ticket.id} καταχωρίστηκε.")
    return RedirectResponse(f"/tech/tickets/{ticket.id}", status_code=303)


def _detail(
    request: Request,
    db: Session,
    ticket: Ticket,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    status: int = 200,
) -> Response:
    actions = [(new, action_label(ticket.status, new)) for new in TRANSITIONS[ticket.status]]
    return render(
        request,
        "tech/ticket_detail.html",
        {
            "t": ticket,
            "actions": actions,
            "suggested": SUGGESTED_ASSET_STATUS,
            "values": values,
            "errors": errors or {},
            "cost_value": cost_input(ticket.cost_cents),
            "asset_url": asset_url,
            **_choices(),
        },
        status,
    )


@router.get("/tech/tickets/{ticket_id}")
def ticket_detail(ticket_id: int, request: Request, db: Db) -> Response:
    ticket = ts.get_ticket(db, ticket_id)
    if ticket is None:
        return _not_found(request)
    return _detail(request, db, ticket)


@router.post("/tech/tickets/{ticket_id}")
async def ticket_update(ticket_id: int, request: Request, db: Db) -> Response:
    ticket = ts.get_ticket(db, ticket_id)
    if ticket is None:
        return _not_found(request)
    values = _form(await request.form())
    try:
        changed = ts.update_ticket(db, ticket, values)
        db.commit()
    except ts.TicketError as exc:
        db.rollback()
        ticket = ts.get_ticket(db, ticket_id)
        assert ticket is not None
        return _detail(request, db, ticket, values, {exc.field or "title": str(exc)}, 422)
    flash(request, ("Αλλαγές: " + ", ".join(changed) + ".") if changed else "Καμία αλλαγή.")
    return RedirectResponse(f"/tech/tickets/{ticket_id}", status_code=303)


@router.post("/tech/tickets/{ticket_id}/status")
async def ticket_status(ticket_id: int, request: Request, db: Db) -> Response:
    ticket = ts.get_ticket(db, ticket_id)
    if ticket is None:
        return _not_found(request)
    values = _form(await request.form())
    try:
        ts.change_status(db, ticket, values.get("new", ""), values)
        db.commit()
        flash(request, f"Η βλάβη #{ticket.id}: {TicketStatus(ticket.status).label}.")
    except ts.TicketError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/tech/tickets/{ticket_id}#xronologio", status_code=303)


@router.post("/tech/tickets/{ticket_id}/notes")
async def ticket_note(ticket_id: int, request: Request, db: Db) -> Response:
    ticket = ts.get_ticket(db, ticket_id)
    if ticket is None:
        return _not_found(request)
    form = await request.form()
    try:
        ts.add_note(db, ticket, str(form.get("note") or ""))
        db.commit()
        flash(request, "Η σημείωση προστέθηκε.")
    except ts.TicketError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(f"/tech/tickets/{ticket_id}#xronologio", status_code=303)


# ── Βιβλίο Συμβάντων (M6-T02, FR-TEC-02, R09) ──


def _log(request: Request, db: Session, settings: Settings) -> tuple[el.EventLog, datetime]:
    tz = settings.app.timezone
    now = datetime.now(ZoneInfo(tz))
    filters = el.LogFilters.from_query(request.query_params, now.date())
    return el.build_log(db, filters, tz), now


@router.get("/tech/log")
def event_log_page(request: Request, db: Db, settings: Cfg) -> Response:
    log, now = _log(request, db, settings)
    tz = settings.app.timezone
    today = now.date()
    return render(
        request,
        "tech/log.html",
        {
            "log": log,
            "f": log.filters,
            "kinds": el.KINDS,
            "locations": location_options(db),
            "school": settings.school,
            "printed": now.strftime("%d/%m/%Y %H:%M"),
            "day_of": lambda e: el.local_day(e, tz),
            "presets": [
                ("Σχολικό έτος", f"from={el.school_year_start(today).isoformat()}&to="),
                ("Τελευταίες 30 ημέρες", f"from={(today - timedelta(days=29)).isoformat()}&to="),
                ("Όλα", "from=&to="),
            ],
            "asset_url": asset_url,
        },
        422 if log.filters.errors else 200,
    )


def _log_export(
    request: Request, db: Session, settings: Settings, fmt: Literal["xlsx", "csv"]
) -> Response:
    log, now = _log(request, db, settings)
    export = el.export_log(log, now.strftime("%d/%m/%Y %H:%M"), settings.app.timezone)
    content = to_xlsx(export) if fmt == "xlsx" else to_csv(export)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    filename = f"mitroo-tpe_vivlio-symvanton_{now:%Y-%m-%d_%H%M}.{fmt}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/tech/log.xlsx")
def event_log_xlsx(request: Request, db: Db, settings: Cfg) -> Response:
    return _log_export(request, db, settings, "xlsx")


@router.get("/tech/log.csv")
def event_log_csv(request: Request, db: Db, settings: Cfg) -> Response:
    return _log_export(request, db, settings, "csv")


# ── Πρόγραμμα συντήρησης (M6-T03, FR-TEC-03, Π12) ──

CHECKLIST_DAYS = 30


def _today(settings: Settings) -> date:
    return datetime.now(ZoneInfo(settings.app.timezone)).date()


def _maint_choices(db: Session, today: date) -> dict[str, Any]:
    return {
        "labels": ms.LABELS,
        "intervals": list(INTERVALS.items()),
        "locations": location_options(db),
        "categories": category_options(db),
        "today": today,
        "due_text": lambda d: due_text(d, today),
        "asset_url": asset_url,
    }


@router.get("/tech/maintenance")
def maintenance_index(request: Request, db: Db, settings: Cfg) -> Response:
    today = _today(settings)
    return render(
        request,
        "tech/maintenance.html",
        {
            "groups": ms.grouped_tasks(db, today),
            "suggested": ms.suggested_available(db),
            "soon_days": DUE_SOON_DAYS,
            **_maint_choices(db, today),
        },
    )


def _maint_form(
    request: Request,
    db: Session,
    today: date,
    task: MaintenanceTask | None,
    values: dict[str, str],
    errors: dict[str, str],
    status: int = 200,
) -> Response:
    return render(
        request,
        "tech/maintenance_new.html" if task is None else "tech/maintenance_detail.html",
        {
            "m": task,
            "values": values,
            "errors": errors,
            "state": due_state(task.next_due, task.active, today) if task else None,
            **_maint_choices(db, today),
        },
        status,
    )


def _task_values(task: MaintenanceTask) -> dict[str, str]:
    return {
        "title": task.title,
        "description": task.description or "",
        "every_days": str(task.every_days or ""),
        "next_due": task.next_due.isoformat() if task.next_due else "",
        "active": "1" if task.active else "",
        "asset": task.asset.code if task.asset else "",
        "location": str(task.location_id or ""),
        "category": str(task.category_id or ""),
    }


@router.get("/tech/maintenance/new")
def maintenance_new(request: Request, db: Db, settings: Cfg) -> Response:
    """Νέα εργασία· `?asset=ΚΤ-…` ή `?location=<id>` για προσυμπλήρωση."""
    today = _today(settings)
    values = {"next_due": today.isoformat(), "every_days": "30", **dict(request.query_params)}
    return _maint_form(request, db, today, None, values, {})


@router.post("/tech/maintenance/new")
async def maintenance_create(request: Request, db: Db, settings: Cfg) -> Response:
    today = _today(settings)
    values = _form(await request.form())
    try:
        task = ms.create_task(db, values, today)
        db.commit()
    except ms.MaintenanceError as exc:
        db.rollback()
        return _maint_form(request, db, today, None, values, {exc.field or "title": str(exc)}, 422)
    flash(request, f"Η εργασία «{task.title}» καταχωρίστηκε.")
    return RedirectResponse("/tech/maintenance", status_code=303)


@router.post("/tech/maintenance/suggested")
async def maintenance_suggested(request: Request, db: Db, settings: Cfg) -> Response:
    form = await request.form()
    titles = [str(v) for v in form.getlist("title")]
    added = ms.add_suggested(db, titles, _today(settings))
    db.commit()
    flash(
        request,
        f"Προστέθηκαν {added} εργασίες με επόμενη εκτέλεση σήμερα — προσαρμόστε τις ημερομηνίες."
        if added
        else "Δεν επιλέχθηκε καμία νέα εργασία.",
    )
    return RedirectResponse("/tech/maintenance", status_code=303)


@router.get("/tech/maintenance/checklist")
def maintenance_checklist(request: Request, db: Db, settings: Cfg) -> Response:
    """Π12 για εκτύπωση: ενεργές εργασίες με προθεσμία έως `until` (κενό = όλες)."""
    today = _today(settings)
    raw = request.query_params.get("until")
    until: date | None
    if raw is None:
        until = today + timedelta(days=CHECKLIST_DAYS)
    elif raw:
        try:
            until = date.fromisoformat(raw)
        except ValueError:
            until = today + timedelta(days=CHECKLIST_DAYS)
    else:
        until = None
    return render(
        request,
        "tech/maintenance_checklist.html",
        {
            "rows": ms.checklist(db, today, until),
            "until": until,
            "school": settings.school,
            "printed": datetime.now(ZoneInfo(settings.app.timezone)).strftime("%d/%m/%Y %H:%M"),
            **_maint_choices(db, today),
        },
    )


@router.get("/tech/maintenance/{task_id}")
def maintenance_detail(task_id: int, request: Request, db: Db, settings: Cfg) -> Response:
    task = ms.get_task(db, task_id)
    if task is None:
        return _not_found(request, "maintenance")
    return _maint_form(request, db, _today(settings), task, _task_values(task), {})


@router.post("/tech/maintenance/{task_id}")
async def maintenance_update(task_id: int, request: Request, db: Db, settings: Cfg) -> Response:
    today = _today(settings)
    task = ms.get_task(db, task_id)
    if task is None:
        return _not_found(request, "maintenance")
    values = _form(await request.form())
    try:
        changed = ms.update_task(db, task, values, today)
        db.commit()
    except ms.MaintenanceError as exc:
        db.rollback()
        task = ms.get_task(db, task_id)
        assert task is not None
        return _maint_form(request, db, today, task, values, {exc.field or "title": str(exc)}, 422)
    flash(request, ("Αλλαγές: " + ", ".join(changed) + ".") if changed else "Καμία αλλαγή.")
    return RedirectResponse(f"/tech/maintenance/{task_id}", status_code=303)


def _return_to(values: dict[str, str], default: str) -> str:
    target = values.get("return_to") or ""
    return target if target.startswith("/tech/maintenance") and "//" not in target else default


@router.post("/tech/maintenance/{task_id}/done")
async def maintenance_done(task_id: int, request: Request, db: Db, settings: Cfg) -> Response:
    task = ms.get_task(db, task_id)
    if task is None:
        return _not_found(request, "maintenance")
    values = _form(await request.form())
    try:
        ms.complete_task(db, task, values, _today(settings), settings.app.timezone)
        db.commit()
        nxt = f" Επόμενη: {task.next_due:%d/%m/%Y}." if task.next_due else ""
        flash(request, f"Ολοκληρώθηκε: «{task.title}».{nxt}")
    except ms.MaintenanceError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    return RedirectResponse(
        _return_to(values, f"/tech/maintenance/{task_id}#istoriko"), status_code=303
    )


@router.post("/tech/maintenance/{task_id}/delete")
def maintenance_delete(task_id: int, request: Request, db: Db) -> Response:
    task = ms.get_task(db, task_id)
    if task is None:
        return _not_found(request, "maintenance")
    try:
        title = task.title
        ms.delete_task(db, task)
        db.commit()
    except ms.MaintenanceError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/tech/maintenance/{task_id}", status_code=303)
    flash(request, f"Η εργασία «{title}» διαγράφηκε.")
    return RedirectResponse("/tech/maintenance", status_code=303)
