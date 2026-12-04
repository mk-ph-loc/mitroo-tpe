"""Κοινές εξαρτήσεις των routers: βάση, templates, ρυθμίσεις."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.domain.enums import (
    AssetStatus,
    CampaignState,
    CheckResult,
    ComponentKind,
    ComponentOrigin,
    EventOrigin,
    EventType,
    ImageKind,
    SoftwareLicense,
    TicketHandler,
    TicketPriority,
    TicketStatus,
)
from app.domain.maintenance import interval_label
from app.domain.tickets import format_cost
from app.web.menu import MAIN_MENU, SEARCH_ACTION, active_key

APP_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"
DEFAULT_TZ = "Europe/Athens"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["app_version"] = __version__
templates.env.globals["main_menu"] = MAIN_MENU
templates.env.globals["search_action"] = SEARCH_ACTION


def format_date(
    value: date | datetime | None, tz: str = DEFAULT_TZ, with_time: bool = False
) -> str:
    """Εμφάνιση `dd/mm/yyyy` (και `HH:MM`) στη ζώνη της εφαρμογής· naive datetime = UTC."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        local = aware.astimezone(ZoneInfo(tz))
        return local.strftime("%d/%m/%Y %H:%M" if with_time else "%d/%m/%Y")
    return value.strftime("%d/%m/%Y")


def _app_tz() -> str:
    return str(templates.env.globals.get("app_timezone", DEFAULT_TZ))


def _date_filter(value: date | datetime | None) -> str:
    return format_date(value, _app_tz())


def _datetime_filter(value: date | datetime | None) -> str:
    return format_date(value, _app_tz(), with_time=True)


def _labeler(enum: type[Any]) -> Any:
    """Τιμή λεξιλογίου → ελληνική ετικέτα (άγνωστη τιμή → η ίδια η τιμή)."""

    def label(value: str | None) -> str:
        try:
            return str(enum(value).label)
        except ValueError:
            return value or ""

    return label


templates.env.globals.update(
    status_label=_labeler(AssetStatus),
    component_kind_label=_labeler(ComponentKind),
    component_origin_label=_labeler(ComponentOrigin),
    event_type_label=_labeler(EventType),
    event_origin_label=_labeler(EventOrigin),
    campaign_state_label=_labeler(CampaignState),
    result_label=_labeler(CheckResult),
    ticket_status_label=_labeler(TicketStatus),
    ticket_priority_label=_labeler(TicketPriority),
    ticket_handler_label=_labeler(TicketHandler),
    license_label=_labeler(SoftwareLicense),
    image_kind_label=_labeler(ImageKind),
)
templates.env.filters["date"] = _date_filter
templates.env.filters["datetime"] = _datetime_filter
templates.env.filters["money"] = format_cost
templates.env.globals["maintenance_interval"] = interval_label


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    """Session ανά αίτημα· commit γίνεται ρητά από τον router/service."""
    with request.app.state.session_factory() as session:
        yield session


FLASH_KEY = "flash"


def flash(request: Request, message: str, kind: str = "status") -> None:
    """Μήνυμα που εμφανίζεται μία φορά στην επόμενη σελίδα (μετά από redirect)."""
    request.session[FLASH_KEY] = {"message": message, "kind": kind}


def render(
    request: Request, template: str, context: dict[str, Any] | None = None, status_code: int = 200
) -> HTMLResponse:
    """Template με κοινά στοιχεία: csrf_token, σύνδεση, ενεργή ενότητα μενού, αναζήτηση."""
    from app.web.security import csrf_token, is_authenticated

    ctx = {
        "csrf_token": csrf_token(request),
        "logged_in": is_authenticated(request),
        "active_section": active_key(request.url.path),
        "search_q": request.query_params.get("q", ""),
        "flash": request.session.pop(FLASH_KEY, None) if "session" in request.scope else None,
        **(context or {}),
    }
    return templates.TemplateResponse(request, template, ctx, status_code=status_code)
