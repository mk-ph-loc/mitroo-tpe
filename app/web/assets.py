"""Εξοπλισμός — λίστα ειδών (FR-AST-01).

Προσωρινή σελίδα: δέχεται την αναζήτηση της κεφαλίδας· φίλτρα, ομαδοποίηση και
σελιδοποίηση έρχονται στο M1-T08.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from app.web.deps import render

router = APIRouter()


@router.get("/assets", response_class=HTMLResponse)
def asset_list(request: Request, q: str = "") -> Response:
    return render(request, "assets/list.html", {"q": q.strip()})
