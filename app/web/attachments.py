"""Συνημμένα/φωτογραφίες ειδών: upload, προβολή/λήψη, διαγραφή (FR-AST-10, M2-T05)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.config import Settings
from app.domain.uploads import UploadError
from app.services.assets import get_asset_detail
from app.services.attachments import (
    delete_attachment,
    discard_file,
    file_path,
    get_attachment,
    max_bytes,
    save_attachment,
)
from app.web.assets import asset_url
from app.web.deps import flash, get_db, get_settings_dep, render

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]
MAX_FILES = 10


@router.post("/assets/{code}/attachments")
async def attachment_upload(code: str, request: Request, db: Db, settings: Cfg) -> Response:
    """Ανέβασμα 1–10 αρχείων (JPEG/PNG/PDF) με προαιρετική λεζάντα."""
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    asset = detail.asset
    back = RedirectResponse(asset_url(asset.code) + "#synimmena", status_code=303)
    limit = max_bytes(settings)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > limit * MAX_FILES + 1024 * 1024:
        flash(
            request,
            f"Πολύ μεγάλο αίτημα (έως {MAX_FILES} αρχεία × {settings.uploads.max_mb} MB).",
            "error",
        )
        return back

    form = await request.form(max_files=MAX_FILES + 1)
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
    caption = form.get("caption")
    if not uploads:
        flash(request, "Επιλέξτε τουλάχιστον ένα αρχείο.", "error")
        return back
    if len(uploads) > MAX_FILES:
        flash(request, f"Έως {MAX_FILES} αρχεία τη φορά.", "error")
        return back

    saved, errors, written = [], [], []
    for upload in uploads:
        data = await upload.read(limit + 1)
        try:
            att = save_attachment(
                db,
                settings,
                asset,
                upload.filename,
                data,
                caption if isinstance(caption, str) else None,
            )
        except UploadError as exc:
            errors.append(f"{upload.filename}: {exc}")
            continue
        written.append(file_path(settings, att))
        saved.append(att.original_name)
    try:
        db.commit()
    except Exception:
        db.rollback()
        for path in written:
            discard_file(path)
        raise
    if saved:
        flash(
            request,
            f"Ανέβηκαν {len(saved)} αρχεία." if len(saved) > 1 else f"Ανέβηκε το «{saved[0]}».",
        )
    if errors:
        message = " · ".join(errors)
        flash(request, (f"Ανέβηκαν {len(saved)}· " if saved else "") + message, "error")
    return back


@router.get("/attachments/{attachment_id}")
def attachment_file(
    attachment_id: int, request: Request, db: Db, settings: Cfg, download: int = 0
) -> Response:
    """Προβολή (εικόνες/PDF inline) ή λήψη (`?download=1`)."""
    att = get_attachment(db, attachment_id)
    path = file_path(settings, att) if att else None
    if att is None or path is None or not path.is_file():
        return Response("Δεν βρέθηκε", status_code=404, media_type="text/plain; charset=utf-8")
    return FileResponse(
        path,
        media_type=att.content_type,
        filename=att.original_name,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/assets/{code}/attachments/{attachment_id}/delete")
async def attachment_delete(
    code: str, attachment_id: int, request: Request, db: Db, settings: Cfg
) -> Response:
    detail = get_asset_detail(db, code)
    if detail is None:
        return render(request, "assets/not_found.html", {"code": code}, status_code=404)
    try:
        path = delete_attachment(db, settings, detail.asset, attachment_id)
    except UploadError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        db.commit()
        discard_file(path)
        flash(request, "Το συνημμένο διαγράφηκε.")
    return RedirectResponse(asset_url(detail.asset.code) + "#synimmena", status_code=303)
