"""Αρχική σελίδα (προσωρινή — ο πίνακας ελέγχου έρχεται στο M3-T05)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from app.web.deps import render

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> Response:
    return render(request, "home/index.html")
