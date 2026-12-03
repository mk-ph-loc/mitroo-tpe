"""Εξοπλισμός: λίστα ειδών και καρτέλα είδους (FR-AST-01..04, ανάγνωση)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.services.assets import (
    GROUPS,
    PER_PAGE_CHOICES,
    SORTS,
    AssetQuery,
    filter_options,
    get_asset_detail,
    list_assets,
    normalize_code,
)
from app.web.deps import get_db, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]

RESULTS_ID = "results"
# Παράμετροι URL της λίστας (σειρά = σειρά στο query string).
LIST_PARAMS = (
    "q",
    "location_id",
    "category_id",
    "status",
    "model",
    "os",
    "snapshot_id",
    "local",
    "sub",
    "group",
    "sort",
    "desc",
    "per",
    "page",
)
FILTER_PARAMS = ("location_id", "category_id", "status", "model", "os", "snapshot_id", "local")


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def _flag(value: str | None) -> bool:
    return value in {"1", "on", "true"}


def parse_query(params: Mapping[str, str]) -> AssetQuery:
    """Query string → `AssetQuery` (άκυρες τιμές αγνοούνται)."""
    return AssetQuery(
        q=params.get("q", ""),
        location_id=_int(params.get("location_id")),
        category_id=_int(params.get("category_id")),
        status=params.get("status", ""),
        model=params.get("model", ""),
        os=params.get("os", ""),
        snapshot_id=_int(params.get("snapshot_id")),
        local_only=_flag(params.get("local")),
        with_subitems=_flag(params.get("sub")),
        group=params.get("group", ""),
        sort=params.get("sort", "code"),
        desc=_flag(params.get("desc")),
        page=_int(params.get("page")) or 1,
        per_page=_int(params.get("per")) or 0,
    ).normalized()


def query_params(query: AssetQuery) -> dict[str, str]:
    """`AssetQuery` → παράμετροι URL χωρίς τις προεπιλογές (καθαρά, μοιραζόμενα URL)."""
    defaults = AssetQuery()
    values: dict[str, object] = {
        "q": query.q,
        "location_id": query.location_id,
        "category_id": query.category_id,
        "status": query.status,
        "model": query.model,
        "os": query.os,
        "snapshot_id": query.snapshot_id,
        "local": "1" if query.local_only else "",
        "sub": "1" if query.with_subitems else "",
        "group": query.group,
        "sort": query.sort if query.sort != defaults.sort else "",
        "desc": "1" if query.desc else "",
        "per": query.per_page if query.per_page != defaults.per_page else "",
        "page": query.page if query.page != 1 else "",
    }
    return {k: str(v) for k, v in values.items() if v not in (None, "")}


def list_url(params: Mapping[str, str], **changes: object) -> str:
    """URL της λίστας με αλλαγές· αλλαγή φίλτρου/ταξινόμησης → πρώτη σελίδα."""
    merged = dict(params)
    if "page" not in changes:
        merged.pop("page", None)
    for key, value in changes.items():
        if value in (None, "", False):
            merged.pop(key, None)
        else:
            merged[key] = "1" if value is True else str(value)
    ordered = [(k, merged[k]) for k in LIST_PARAMS if k in merged]
    return "/assets" + ("?" + urlencode(ordered) if ordered else "")


def asset_url(code: str) -> str:
    return "/assets/" + quote(code, safe="")


def _is_results_request(request: Request) -> bool:
    """Αίτημα HTMX μόνο για τα αποτελέσματα (όχι επαναφορά ιστορικού → πλήρης σελίδα)."""
    h = request.headers
    return (
        h.get("hx-request") == "true"
        and h.get("hx-target") == RESULTS_ID
        and h.get("hx-history-restore-request") != "true"
    )


@router.get("/assets", response_class=HTMLResponse)
def asset_list(request: Request, db: Db) -> Response:
    """FR-AST-01..03: λίστα ειδών με φίλτρα, ομαδοποίηση, σελιδοποίηση."""
    query = parse_query(request.query_params)
    params = query_params(query)

    # Αναζήτηση με σκέτο κωδικό (κεφαλίδα, σάρωση) → κατευθείαν στην καρτέλα.
    only_q = query.q and not any(params.get(k) for k in FILTER_PARAMS)
    code = normalize_code(query.q) if only_q and not _is_results_request(request) else None
    if code and get_asset_detail(db, code) is not None:
        return RedirectResponse(asset_url(code), status_code=303)

    page = list_assets(db, query)
    context = {
        "query": query,
        "params": params,
        "page": page,
        "list_url": lambda **changes: list_url(params, **changes),
        "asset_url": asset_url,
        "groups": GROUPS,
        "sorts": SORTS,
        "per_page_choices": PER_PAGE_CHOICES,
        "active_filters": any(params.get(k) for k in (*FILTER_PARAMS, "q")),
    }
    if _is_results_request(request):
        response = render(request, "partials/asset_results.html", context)
        # Καθαρό URL στη γραμμή διευθύνσεων (χωρίς κενές παραμέτρους της φόρμας).
        response.headers["HX-Push-Url"] = list_url(params, page=params.get("page"))
        return response
    context["options"] = filter_options(db)
    return render(request, "assets/list.html", context)


@router.get("/assets/{code}", response_class=HTMLResponse)
def asset_detail(code: str, request: Request, db: Db) -> Response:
    """FR-AST-04: καρτέλα είδους (ανάγνωση)."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    canonical = detail.asset.code
    if code != canonical:  # π.χ. /assets/kt900001 → /assets/ΚΤ-900001
        return RedirectResponse(asset_url(canonical), status_code=301)
    return render(request, "assets/detail.html", {"d": detail, "asset_url": asset_url})
