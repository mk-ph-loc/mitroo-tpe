"""Απογραφές (M4-T04): ανέβασμα PDF/CSV/XLSX, αντιστοίχιση στηλών, προεπισκόπηση,
απόρριψη ή οριστικοποίηση με συγχρονισμό του μητρώου (docs/04 Ροή Α, FR-INV-02..04)."""

from __future__ import annotations

import json
import re
import secrets
import time
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.config import Settings
from app.domain.diff import KIND_ORDER, ChangeKind
from app.domain.enums import SnapshotSource, SnapshotState
from app.importers.pdf_ktimatologio import ParseError, parse_pdf
from app.importers.tabular import (
    FIELD_LABELS,
    FIELDS,
    REQUIRED,
    guess_mapping,
    parse_mapping,
    parse_table,
    read_table,
)
from app.services import inventory as inv
from app.web.deps import flash, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]

TOKEN = re.compile(r"^[0-9a-f]{32}$")
PREVIEW_ROWS = 5


PENDING_TTL = 24 * 3600  # δευτ.: εγκαταλειμμένες εισαγωγές CSV/XLSX σβήνονται μετά από μία ημέρα


def _imports_dir(settings: Settings) -> Path:
    path = settings.paths.files / "imports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _prune_pending(folder: Path) -> None:
    limit = time.time() - PENDING_TTL
    for item in folder.glob("*.*"):
        if item.suffix in (".bin", ".json") and item.stat().st_mtime < limit:
            item.unlink(missing_ok=True)


def _max_bytes(settings: Settings) -> int:
    return settings.uploads.max_mb * 1024 * 1024


def _parse_date(raw: object) -> date | None:
    text = str(raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _source_type(filename: str, data: bytes) -> SnapshotSource | None:
    if data.startswith(b"%PDF-"):
        return SnapshotSource.PDF
    suffix = Path(filename).suffix.lower()
    if suffix == ".xlsx" and data.startswith(b"PK"):
        return SnapshotSource.XLSX
    if suffix == ".csv":
        return SnapshotSource.CSV
    return None


def _index(request: Request, db: Session, error: str | None = None, values: Any = None) -> Response:
    return render(
        request,
        "inventory/index.html",
        {
            "snapshots": inv.list_snapshots(db),
            "error": error,
            "values": values or {},
            "max_mb": get_settings_dep(request).uploads.max_mb,
        },
        status_code=400 if error else 200,
    )


@router.get("/inventory")
def inventory_index(request: Request, db: Db) -> Response:
    return _index(request, db)


@router.post("/inventory/upload")
async def inventory_upload(request: Request, db: Db, settings: Cfg) -> Response:
    """FR-INV-02: ανέβασμα αρχείου. PDF → απευθείας προεπισκόπηση· CSV/XLSX → αντιστοίχιση."""
    limit = _max_bytes(settings)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > limit + 1024 * 1024:
        return _index(request, db, f"Πολύ μεγάλο αρχείο (έως {settings.uploads.max_mb} MB).")
    form = await request.form(max_files=2)
    upload = form.get("file")
    values = {
        k: str(form.get(k) or "") for k in ("inventory_no", "inventory_date", "note", "force")
    }
    if not isinstance(upload, UploadFile) or not upload.filename:
        return _index(request, db, "Επιλέξτε αρχείο PDF, CSV ή XLSX.", values)
    data = await upload.read(limit + 1)
    if len(data) > limit:
        return _index(
            request, db, f"Πολύ μεγάλο αρχείο (έως {settings.uploads.max_mb} MB).", values
        )
    filename = Path(upload.filename).name
    source = _source_type(filename, data)
    if source is None:
        return _index(request, db, "Υποστηρίζονται μόνο αρχεία PDF, CSV ή XLSX.", values)
    force = values["force"] == "1"

    if source is SnapshotSource.PDF:
        try:
            parsed = parse_pdf(data)
        except ParseError as exc:
            return _index(request, db, f"Το PDF δεν διαβάστηκε: {exc}", values)
        return _create(request, db, parsed, source, filename, data, values["note"], force, values)

    # CSV/XLSX: χρειάζονται αριθμός/ημερομηνία και αντιστοίχιση στηλών
    when = _parse_date(values["inventory_date"])
    if not values["inventory_no"].strip() or when is None:
        return _index(request, db, "Για CSV/XLSX δώστε αριθμό και ημερομηνία απογραφής.", values)
    try:
        table = read_table(filename, data)
    except ParseError as exc:
        return _index(request, db, f"Το αρχείο δεν διαβάστηκε: {exc}", values)
    if not table.headers:
        return _index(request, db, "Το αρχείο δεν έχει γραμμή επικεφαλίδων.", values)
    token = secrets.token_hex(16)
    folder = _imports_dir(settings)
    _prune_pending(folder)
    (folder / f"{token}.bin").write_bytes(data)
    meta = {
        "filename": filename,
        "inventory_no": values["inventory_no"].strip(),
        "inventory_date": when.isoformat(),
        "note": values["note"],
        "force": force,
    }
    (folder / f"{token}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return RedirectResponse(f"/inventory/map/{token}", status_code=303)


def _create(
    request: Request,
    db: Session,
    parsed: Any,
    source: SnapshotSource,
    filename: str,
    data: bytes,
    note: str,
    force: bool,
    values: Any,
) -> Response:
    try:
        snapshot = inv.create_preview(db, parsed, source, filename, data, note, force=force)
        db.commit()
    except inv.DuplicateImportError as exc:
        db.rollback()
        return _index(
            request,
            db,
            f"{exc} Αν θέλετε οπωσδήποτε νέα εισαγωγή, επιλέξτε «Εισαγωγή παρ' όλα αυτά».",
            {**(values or {}), "duplicate": True},
        )
    except inv.InventoryError as exc:
        db.rollback()
        return _index(request, db, str(exc), values)
    flash(request, f"Η απογραφή {snapshot.inventory_no} είναι σε προεπισκόπηση.")
    return RedirectResponse(f"/inventory/{snapshot.id}", status_code=303)


def _pending(settings: Settings, token: str) -> tuple[bytes, dict[str, Any]] | None:
    if not TOKEN.match(token):
        return None
    folder = _imports_dir(settings)
    raw, meta = folder / f"{token}.bin", folder / f"{token}.json"
    if not raw.is_file() or not meta.is_file():
        return None
    return raw.read_bytes(), json.loads(meta.read_text(encoding="utf-8"))


def _drop_pending(settings: Settings, token: str) -> None:
    folder = _imports_dir(settings)
    for suffix in (".bin", ".json"):
        (folder / f"{token}{suffix}").unlink(missing_ok=True)


def _mapping_page(
    request: Request,
    token: str,
    data: bytes,
    meta: dict[str, Any],
    mapping: dict[str, int],
    error: str | None = None,
) -> Response:
    table = read_table(meta["filename"], data)
    return render(
        request,
        "inventory/map.html",
        {
            "token": token,
            "meta": meta,
            "headers": table.headers,
            "sample": table.rows[:PREVIEW_ROWS],
            "row_count": len(table.rows),
            "fields": [(f, FIELD_LABELS[f], f in REQUIRED) for f in FIELDS],
            "mapping": mapping,
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("/inventory/map/{token}")
def inventory_map(token: str, request: Request, settings: Cfg) -> Response:
    pending = _pending(settings, token)
    if pending is None:
        flash(request, "Η εισαγωγή έληξε ή δεν βρέθηκε· ανεβάστε ξανά το αρχείο.", "error")
        return RedirectResponse("/inventory", status_code=303)
    data, meta = pending
    table = read_table(meta["filename"], data)
    return _mapping_page(request, token, data, meta, guess_mapping(table.headers))


@router.post("/inventory/map/{token}")
async def inventory_map_submit(token: str, request: Request, db: Db, settings: Cfg) -> Response:
    pending = _pending(settings, token)
    if pending is None:
        flash(request, "Η εισαγωγή έληξε ή δεν βρέθηκε· ανεβάστε ξανά το αρχείο.", "error")
        return RedirectResponse("/inventory", status_code=303)
    data, meta = pending
    form = await request.form()
    if form.get("action") == "cancel":
        _drop_pending(settings, token)
        flash(request, "Η εισαγωγή ακυρώθηκε.")
        return RedirectResponse("/inventory", status_code=303)
    table = read_table(meta["filename"], data)
    fields = {k: str(v) for k, v in form.items() if isinstance(v, str)}
    mapping = parse_mapping(fields, len(table.headers))
    try:
        parsed = parse_table(
            table, mapping, meta["inventory_no"], date.fromisoformat(meta["inventory_date"])
        )
    except ParseError as exc:
        return _mapping_page(request, token, data, meta, mapping, str(exc))
    source = (
        SnapshotSource.XLSX if meta["filename"].lower().endswith(".xlsx") else SnapshotSource.CSV
    )
    response = _create(
        request, db, parsed, source, meta["filename"], data, meta["note"], meta["force"], meta
    )
    if response.status_code == 303:
        _drop_pending(settings, token)
    return response


# ── Προβολή απογραφής ──


def _groups(result: Any) -> list[tuple[ChangeKind, list[Any]]]:
    if result is None:
        return []
    return [(kind, result.of_kind(kind)) for kind in KIND_ORDER if result.of_kind(kind)]


@router.get("/inventory/{snapshot_id}")
def inventory_detail(snapshot_id: int, request: Request, db: Db) -> Response:
    snapshot = inv.get_snapshot(db, snapshot_id)
    if snapshot is None:
        return render(request, "inventory/not_found.html", {"snapshot_id": snapshot_id}, 404)
    is_preview = snapshot.state == SnapshotState.PREVIEW.value
    comparison = inv.compare(db, snapshot)
    return render(
        request,
        "inventory/detail.html",
        {
            "snapshot": snapshot,
            "is_preview": is_preview,
            "info": inv.preview_info(db, snapshot),
            "comparison": comparison,
            "previous_groups": _groups(comparison.against_previous),
            "registry_groups": _groups(comparison.against_registry) if is_preview else [],
            "added": comparison.against_registry.of_kind(ChangeKind.ADDED) if is_preview else [],
            "removed_actions": [
                ("missing", "Δεν βρέθηκαν (missing)"),
                ("disposed", "Αποσύρθηκαν (disposed)"),
                ("ignore", "Καμία αλλαγή"),
            ],
        },
    )


@router.post("/inventory/{snapshot_id}/discard")
def inventory_discard(snapshot_id: int, request: Request, db: Db) -> Response:
    snapshot = inv.get_snapshot(db, snapshot_id)
    if snapshot is None:
        return render(request, "inventory/not_found.html", {"snapshot_id": snapshot_id}, 404)
    try:
        inv.discard_preview(db, snapshot)
        db.commit()
    except inv.InventoryError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/inventory/{snapshot_id}", status_code=303)
    flash(request, "Η προεπισκόπηση απορρίφθηκε.")
    return RedirectResponse("/inventory", status_code=303)


def _options(form: Any) -> inv.SyncOptions:
    links: dict[str, int] = {}
    for key, value in form.items():
        if key.startswith("link_") and isinstance(value, str) and value.isdigit():
            links[key[5:]] = int(value)
    return inv.SyncOptions(
        add=form.get("add") == "1",
        move=form.get("move") == "1",
        describe=form.get("describe") == "1",
        quantity=form.get("quantity") == "1",
        status=form.get("status") == "1",
        reparent=form.get("reparent") == "1",
        removed=str(form.get("removed") or "missing"),
        links=links,
    )


SYNC_LABELS = {
    "added": "νέα είδη",
    "linked": "συνδέσεις με τοπικά",
    "reappeared": "επανεμφανίσεις",
    "removed": "αφαιρέθηκαν",
    "moved": "μετακινήσεις",
    "status": "καταστάσεις",
    "described": "περιγραφές",
    "quantity": "ποσότητες",
    "reparented": "υποστοιχεία",
}


@router.post("/inventory/{snapshot_id}/finalize")
async def inventory_finalize(snapshot_id: int, request: Request, db: Db) -> Response:
    """FR-INV-04: οριστικοποίηση (αμετάβλητη) + συγχρονισμός με τις επιλογές της φόρμας."""
    snapshot = inv.get_snapshot(db, snapshot_id)
    if snapshot is None:
        return render(request, "inventory/not_found.html", {"snapshot_id": snapshot_id}, 404)
    form = await request.form()
    try:
        report = inv.finalize(db, snapshot, _options(form))
        db.commit()
    except inv.InventoryError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/inventory/{snapshot_id}", status_code=303)
    parts = [f"{SYNC_LABELS.get(k, k)}: {v}" for k, v in report.counts.items()]
    if report.new_locations:
        parts.append("νέοι χώροι: " + ", ".join(report.new_locations))
    flash(
        request,
        "Η απογραφή οριστικοποιήθηκε. "
        + ("Μητρώο: " + " · ".join(parts) + "." if parts else "Καμία αλλαγή στο μητρώο."),
    )
    return RedirectResponse(f"/inventory/{snapshot_id}", status_code=303)
