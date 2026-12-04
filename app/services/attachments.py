"""Συνημμένα και φωτογραφίες ειδών (FR-AST-10, M2-T05).

Αποθήκευση: `paths.files/attachments/<ab>/<uuid><ext>` — όνομα τυχαίο, επέκταση από τον
πραγματικό τύπο, ατομική εγγραφή (`.part` → rename), δικαιώματα 0640. Όριο μεγέθους από
`uploads.max_mb`. Κάθε προσθήκη/διαγραφή: event `edited` (`attachment`) + `audit_log`.
Τα αρχεία μπαίνουν στα ημερήσια αντίγραφα ασφαλείας (tar του `paths.files`).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Asset, Attachment, AuditLog, Event
from app.domain.enums import EventOrigin, EventType
from app.domain.fields import FieldError, optional_text
from app.domain.uploads import UploadError, clean_file, display_name, sniff

ATTACHMENTS_DIR = "attachments"


def max_bytes(settings: Settings) -> int:
    return settings.uploads.max_mb * 1024 * 1024


def attachments_root(settings: Settings) -> Path:
    return settings.paths.files / ATTACHMENTS_DIR


def file_path(settings: Settings, attachment: Attachment) -> Path:
    name = attachment.stored_name
    return attachments_root(settings) / name[:2] / name


def _log(session: Session, asset: Asset, att: Attachment, action: str) -> None:
    info = {"name": att.original_name, "kind": att.kind, "size": att.size_bytes}
    asset.events.append(
        Event(
            type=EventType.EDITED,
            origin=EventOrigin.UI,
            data_json={"attachment": {"action": action, **info}},
        )
    )
    session.add(
        AuditLog(
            entity="attachment",
            entity_id=str(att.id),
            action="create" if action == "add" else "delete",
            before_json={"asset": asset.code, **info, "sha256": att.sha256}
            if action == "remove"
            else None,
            after_json={"asset": asset.code, **info, "sha256": att.sha256}
            if action == "add"
            else None,
        )
    )


def save_attachment(
    session: Session,
    settings: Settings,
    asset: Asset,
    filename: str | None,
    data: bytes,
    caption: str | None = None,
) -> Attachment:
    """Ελέγχει, καθαρίζει και αποθηκεύει ένα αρχείο. Δεν κάνει commit.

    Αν η συναλλαγή δεν ολοκληρωθεί, ο καλών καλεί `discard_file` για το αρχείο που γράφτηκε.
    """
    if not data:
        raise UploadError("Το αρχείο είναι κενό.")
    if len(data) > max_bytes(settings):
        raise UploadError(f"Το αρχείο ξεπερνά τα {settings.uploads.max_mb} MB.")
    try:
        caption = optional_text(caption, 300)
    except FieldError as exc:
        raise UploadError(f"Λεζάντα: {exc}") from exc
    file_type = sniff(data)
    content = clean_file(data, file_type)
    digest = hashlib.sha256(content).hexdigest()
    duplicate = session.scalar(
        select(Attachment).where(Attachment.asset_id == asset.id, Attachment.sha256 == digest)
    )
    if duplicate is not None:
        raise UploadError(f"Το ίδιο αρχείο υπάρχει ήδη («{duplicate.original_name}»).")

    stored = uuid.uuid4().hex + file_type.extension
    attachment = Attachment(
        kind=file_type.kind.value,
        original_name=display_name(filename, file_type),
        stored_name=stored,
        content_type=file_type.content_type,
        size_bytes=len(content),
        sha256=digest,
        caption=caption,
    )
    target = file_path(settings, attachment)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(fd, "wb") as fh:
        fh.write(content)
    part.replace(target)

    asset.attachments.append(attachment)
    session.flush()
    _log(session, asset, attachment, "add")
    session.flush()
    return attachment


def get_attachment(session: Session, attachment_id: int) -> Attachment | None:
    return session.get(Attachment, attachment_id)


def delete_attachment(
    session: Session, settings: Settings, asset: Asset, attachment_id: int
) -> Path:
    """Διαγράφει την εγγραφή· επιστρέφει το αρχείο που πρέπει να σβηστεί **μετά** το commit."""
    attachment = session.get(Attachment, attachment_id)
    if attachment is None or attachment.asset_id != asset.id:
        raise UploadError("Το συνημμένο δεν βρέθηκε σε αυτό το είδος.")
    path = file_path(settings, attachment)
    _log(session, asset, attachment, "remove")
    session.delete(attachment)
    session.flush()
    return path


def discard_file(path: Path) -> None:
    """Σβήνει αρχείο (μετά από διαγραφή ή αποτυχημένη αποθήκευση)· σιωπηλά αν λείπει."""
    path.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        path.parent.rmdir()  # αν άδειασε ο υποφάκελος
