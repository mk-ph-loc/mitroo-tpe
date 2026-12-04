"""Σχεδιαγράμματα χώρων και κτιρίου (FR-LOC-02, M5-T02, ADR-0014).

Ένα σχεδιάγραμμα ανά χώρο και ένα γενικό κτιρίου (`location=None`). Νέο ανέβασμα
**αντικαθιστά** το προηγούμενο: το παλιό αρχείο σβήνεται από τον καλούντα **μετά** το commit.
Αποθήκευση: `paths.files/plans/<ab>/<uuid><ext>`, 0640, ατομική εγγραφή· μπαίνει στα backup.
Κάθε αλλαγή: `audit_log` entity `floor_plan` (create/update/delete).
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuditLog, FloorPlan, Location
from app.domain.plans import prepare_plan
from app.domain.uploads import JPEG, PNG, UploadError, display_name

PLANS_DIR = "plans"
BUILDING = "building"


def max_bytes(settings: Settings) -> int:
    return settings.uploads.max_mb * 1024 * 1024


def file_path(settings: Settings, plan: FloorPlan) -> Path:
    name = plan.stored_name
    return settings.paths.files / PLANS_DIR / name[:2] / name


def get_plan(session: Session, location: Location | None) -> FloorPlan | None:
    """Σχεδιάγραμμα χώρου ή (με `None`) το γενικό του κτιρίου."""
    where = (
        FloorPlan.location_id.is_(None)
        if location is None
        else FloorPlan.location_id == location.id
    )
    return session.scalar(select(FloorPlan).where(where))


def get_plan_by_id(session: Session, plan_id: int) -> FloorPlan | None:
    return session.get(FloorPlan, plan_id)


def _info(plan: FloorPlan, location: Location | None) -> dict[str, object]:
    return {
        "location": location.official_name if location else BUILDING,
        "name": plan.original_name,
        "type": plan.content_type,
        "size": plan.size_bytes,
        "sha256": plan.sha256,
    }


def _display_name(filename: str | None, content_type: str, extension: str) -> str:
    if content_type == JPEG.content_type:
        return display_name(filename, JPEG)
    if content_type == PNG.content_type:
        return display_name(filename, PNG)
    base = display_name(filename, PNG)  # ίδιος καθαρισμός, άλλη επέκταση
    return base[: -len(PNG.extension)] + extension


def save_plan(
    session: Session,
    settings: Settings,
    location: Location | None,
    filename: str | None,
    data: bytes,
) -> tuple[FloorPlan, Path | None]:
    """Ελέγχει/καθαρίζει και αποθηκεύει. Δεν κάνει commit.

    Επιστρέφει το νέο σχεδιάγραμμα και το αρχείο του παλιού (για σβήσιμο μετά το commit).
    Αν η συναλλαγή αποτύχει, ο καλών σβήνει το νέο αρχείο (`discard_file(file_path(...))`).
    """
    if len(data) > max_bytes(settings):
        raise UploadError(f"Το αρχείο ξεπερνά τα {settings.uploads.max_mb} MB.")
    prepared = prepare_plan(data)
    digest = hashlib.sha256(prepared.content).hexdigest()
    old = get_plan(session, location)
    if old is not None and old.sha256 == digest:
        raise UploadError("Το ίδιο σχεδιάγραμμα υπάρχει ήδη.")

    plan = FloorPlan(
        location_id=location.id if location else None,
        original_name=_display_name(filename, prepared.content_type, prepared.extension),
        stored_name=uuid.uuid4().hex + prepared.extension,
        content_type=prepared.content_type,
        size_bytes=len(prepared.content),
        sha256=digest,
        width=prepared.width,
        height=prepared.height,
    )
    target = file_path(settings, plan)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(fd, "wb") as fh:
        fh.write(prepared.content)
    part.replace(target)

    old_path = None
    before = None
    if old is not None:
        old_path = file_path(settings, old)
        before = _info(old, location)
        session.delete(old)
        session.flush()  # ελευθερώνει το μοναδικό location_id πριν από την εισαγωγή
    session.add(plan)
    session.flush()
    session.add(
        AuditLog(
            entity="floor_plan",
            entity_id=str(plan.id),
            action="update" if old is not None else "create",
            before_json=before,
            after_json=_info(plan, location),
        )
    )
    session.flush()
    return plan, old_path


def delete_plan(session: Session, settings: Settings, location: Location | None) -> Path:
    """Διαγράφει το σχεδιάγραμμα· επιστρέφει το αρχείο για σβήσιμο **μετά** το commit."""
    plan = get_plan(session, location)
    if plan is None:
        raise UploadError("Δεν υπάρχει σχεδιάγραμμα.")
    path = file_path(settings, plan)
    session.add(
        AuditLog(
            entity="floor_plan",
            entity_id=str(plan.id),
            action="delete",
            before_json=_info(plan, location),
        )
    )
    session.delete(plan)
    session.flush()
    return path
