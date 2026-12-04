"""Αρχική σελίδα — πίνακας ελέγχου (M3-T05) — και «Σχετικά» (FR-SYS-07)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.services.assets import describe_event
from app.services.dashboard import about, build_dashboard
from app.web.assets import asset_url
from app.web.deps import get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Db, settings: Cfg) -> Response:
    board = build_dashboard(db, settings, date.today().year)
    return render(
        request,
        "home/index.html",
        {
            "board": board,
            "asset_url": asset_url,
            "describe_event": lambda e: describe_event(db, e),
        },
    )


@router.get("/about", response_class=HTMLResponse)
def about_page(request: Request, settings: Cfg) -> Response:
    """FR-SYS-07: έκδοση, έκδοση σχήματος, τελευταίο αντίγραφο ασφαλείας."""
    return render(request, "home/about.html", {"info": about(settings)})
