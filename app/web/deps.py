"""Κοινές εξαρτήσεις των routers: βάση, templates, ρυθμίσεις."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["app_version"] = __version__


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    """Session ανά αίτημα· commit γίνεται ρητά από τον router/service."""
    with request.app.state.session_factory() as session:
        yield session


def render(
    request: Request, template: str, context: dict[str, Any] | None = None, status_code: int = 200
) -> HTMLResponse:
    """Template με κοινά στοιχεία: csrf_token, σύνδεση."""
    from app.web.security import csrf_token, is_authenticated

    ctx = {
        "csrf_token": csrf_token(request),
        "logged_in": is_authenticated(request),
        **(context or {}),
    }
    return templates.TemplateResponse(request, template, ctx, status_code=status_code)
