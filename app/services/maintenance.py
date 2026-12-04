"""Πρόγραμμα συντήρησης (M6-T03, FR-TEC-03, Π12).

Επαναλαμβανόμενες (ή μίας φοράς) εργασίες με επόμενη προθεσμία· η **ολοκλήρωση** γράφει
`maintenance_log` (ημερομηνία + σημείωση) και μεταθέτει την προθεσμία κατά `every_days` από
την ημερομηνία εκτέλεσης (`domain.maintenance.next_due_after`). Οι εργασίες μίας φοράς γίνονται
ανενεργές μετά την ολοκλήρωση. Κάθε αλλαγή γράφει `audit_log` (entity `maintenance_task`).
Οι ολοκληρώσεις εμφανίζονται στο Βιβλίο Συμβάντων (τύπος «Συντήρηση»).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Asset, AuditLog, Category, Location, MaintenanceLog, MaintenanceTask
from app.domain.fields import FieldError, multiline_text, optional_text, parse_date
from app.domain.maintenance import (
    STATE_ORDER,
    SUGGESTED,
    DueState,
    due_state,
    interval_label,
    next_due_after,
    parse_every_days,
)
from app.domain.text import search_key, sort_key

TITLE_MAX = 200
TEXT_MAX = 5000
NOTE_MAX = 2000
NOON = time(12, 0)  # ώρα καταχώρισης για ολοκλήρωση με παλαιότερη ημερομηνία

LABELS = {
    "title": "Εργασία",
    "description": "Περιγραφή / βήματα",
    "every_days": "Συχνότητα (ημέρες)",
    "next_due": "Επόμενη εκτέλεση",
    "target": "Αφορά",
    "asset": "Είδος",
    "location": "Χώρος",
    "category": "Κατηγορία",
    "active": "Ενεργή",
    "done_on": "Ημερομηνία εκτέλεσης",
    "note": "Σημείωση",
}


class MaintenanceError(ValueError):
    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def target_label(task: MaintenanceTask) -> str:
    if task.asset is not None:
        return f"{task.asset.code} {task.asset.description}"
    if task.location is not None:
        return task.location.official_name
    if task.category is not None:
        return f"Όλα: {task.category.name}"
    return "Γενική"


def _audit(session: Session, task: MaintenanceTask, action: str, **data: Any) -> None:
    session.add(AuditLog(entity="maintenance_task", entity_id=str(task.id), action=action, **data))


def _text(form: Mapping[str, str], name: str, max_len: int, multiline: bool = False) -> str | None:
    try:
        if multiline:
            return multiline_text(form.get(name), max_len)
        return optional_text(form.get(name), max_len)
    except FieldError as exc:
        raise MaintenanceError(f"{LABELS[name]}: {exc}", name) from None


def _date(form: Mapping[str, str], name: str) -> date | None:
    try:
        return parse_date(form.get(name))
    except FieldError as exc:
        raise MaintenanceError(f"{LABELS[name]}: {exc}", name) from None


def _target(session: Session, form: Mapping[str, str]) -> dict[str, Any]:
    """Το πολύ ένα από `asset` (κωδικός), `location` (id), `category` (id)."""
    from app.services.assets import normalize_code

    raw_asset = (form.get("asset") or "").strip()
    raw_loc = (form.get("location") or "").strip()
    raw_cat = (form.get("category") or "").strip()
    if sum(bool(v) for v in (raw_asset, raw_loc, raw_cat)) > 1:
        raise MaintenanceError("Επιλέξτε είδος ή χώρο ή κατηγορία — όχι περισσότερα.", "target")
    target: dict[str, Any] = {"asset": None, "location": None, "category": None}
    if raw_asset:
        code = normalize_code(raw_asset)
        asset = (
            session.scalar(
                select(Asset).where((Asset.kt_code == code) | (Asset.local_code == code))
            )
            if code
            else None
        )
        if asset is None:
            raise MaintenanceError("Άγνωστος κωδικός είδους.", "asset")
        target["asset"] = asset
    elif raw_loc:
        location = session.get(Location, int(raw_loc)) if raw_loc.isdigit() else None
        if location is None:
            raise MaintenanceError("Άγνωστος χώρος.", "location")
        target["location"] = location
    elif raw_cat:
        category = session.get(Category, int(raw_cat)) if raw_cat.isdigit() else None
        if category is None:
            raise MaintenanceError("Άγνωστη κατηγορία.", "category")
        target["category"] = category
    return target


def parse_fields(
    session: Session, form: Mapping[str, str], today: date, *, with_active: bool
) -> dict[str, Any]:
    """Επικύρωση φόρμας· σφάλμα → `MaintenanceError` με το πεδίο."""
    title = _text(form, "title", TITLE_MAX)
    if not title:
        raise MaintenanceError("Γράψτε την εργασία.", "title")
    try:
        every_days = parse_every_days(form.get("every_days"))
    except ValueError as exc:
        raise MaintenanceError(f"{LABELS['every_days']}: {exc}", "every_days") from None
    active = form.get("active") == "1" if with_active else True
    next_due = _date(form, "next_due")
    if active and next_due is None:
        raise MaintenanceError("Ορίστε την επόμενη εκτέλεση.", "next_due")
    return {
        "title": title,
        "description": _text(form, "description", TEXT_MAX, multiline=True),
        "every_days": every_days,
        "next_due": next_due,
        "active": active,
        **_target(session, form),
    }


def _snapshot(task: MaintenanceTask) -> dict[str, Any]:
    return {
        "title": task.title,
        "description": task.description,
        "every_days": task.every_days,
        "next_due": task.next_due.isoformat() if task.next_due else None,
        "active": task.active,
        "target": target_label(task),
    }


def create_task(session: Session, form: Mapping[str, str], today: date) -> MaintenanceTask:
    """FR-TEC-03: νέα εργασία (πάντα ενεργή)."""
    values = parse_fields(session, form, today, with_active=False)
    task = MaintenanceTask(**values)
    session.add(task)
    session.flush()
    _audit(session, task, "create", after_json=_snapshot(task))
    return task


def get_task(session: Session, task_id: int) -> MaintenanceTask | None:
    return session.scalar(
        select(MaintenanceTask)
        .where(MaintenanceTask.id == task_id)
        .options(selectinload(MaintenanceTask.logs))
    )


def update_task(
    session: Session, task: MaintenanceTask, form: Mapping[str, str], today: date
) -> list[str]:
    """Επεξεργασία· επιστρέφει τις ετικέτες των πεδίων που άλλαξαν."""
    values = parse_fields(session, form, today, with_active=True)
    before = _snapshot(task)
    for name, value in values.items():
        setattr(task, name, value)
    after = _snapshot(task)
    changed = {k: (before[k], after[k]) for k in after if before[k] != after[k]}
    if not changed:
        return []
    session.flush()
    _audit(
        session,
        task,
        "update",
        before_json={k: v[0] for k, v in changed.items()},
        after_json={k: v[1] for k, v in changed.items()},
    )
    return [LABELS[k] for k in changed]


def done_timestamp(done_on: date, today: date, tz: str) -> datetime:
    """Σήμερα → τώρα· παλαιότερη ημερομηνία → 12:00 τοπική ώρα εκείνης της ημέρας."""
    if done_on == today:
        return datetime.now(UTC)
    return datetime.combine(done_on, NOON, ZoneInfo(tz)).astimezone(UTC)


def complete_task(
    session: Session, task: MaintenanceTask, form: Mapping[str, str], today: date, tz: str
) -> MaintenanceLog:
    """FR-TEC-03: ολοκλήρωση με ημερομηνία (προεπιλογή σήμερα) και σημείωση."""
    done_on = _date(form, "done_on") or today
    if done_on > today:
        raise MaintenanceError("Η ημερομηνία εκτέλεσης δεν μπορεί να είναι μελλοντική.", "done_on")
    note = _text(form, "note", NOTE_MAX, multiline=True)
    log = MaintenanceLog(done_at=done_timestamp(done_on, today, tz), note=note)
    task.logs.append(log)
    before = {"next_due": task.next_due.isoformat() if task.next_due else None}
    if task.every_days:
        task.next_due = next_due_after(done_on, task.every_days)
    else:
        task.next_due = None
        task.active = False
    session.flush()
    _audit(
        session,
        task,
        "done",
        before_json=before,
        after_json={
            "done_on": done_on.isoformat(),
            "note": note,
            "next_due": task.next_due.isoformat() if task.next_due else None,
            "active": task.active,
        },
    )
    return log


def delete_task(session: Session, task: MaintenanceTask) -> None:
    """Διαγραφή μόνο χωρίς ολοκληρώσεις — αλλιώς χάνεται ιστορικό (απενεργοποίηση αντί γι' αυτό)."""
    if task.logs:
        raise MaintenanceError(
            "Η εργασία έχει ολοκληρώσεις στο ιστορικό — απενεργοποιήστε την αντί να τη διαγράψετε."
        )
    _audit(session, task, "delete", before_json=_snapshot(task))
    session.delete(task)
    session.flush()


def add_suggested(session: Session, titles: list[str], next_due: date) -> int:
    """Προσθήκη προτεινόμενων εργασιών (Π12) — όσες δεν υπάρχουν ήδη με ίδιο τίτλο."""
    existing = {search_key(t) for t in session.scalars(select(MaintenanceTask.title))}
    wanted = {search_key(t) for t in titles}
    added = 0
    for title, every_days, description in SUGGESTED:
        key = search_key(title)
        if key not in wanted or key in existing:
            continue
        task = MaintenanceTask(
            title=title, description=description, every_days=every_days, next_due=next_due
        )
        session.add(task)
        session.flush()
        _audit(session, task, "create", after_json={**_snapshot(task), "suggested": True})
        existing.add(key)
        added += 1
    return added


def suggested_available(session: Session) -> list[tuple[str, str]]:
    """Προτεινόμενες που δεν υπάρχουν ακόμη: (τίτλος, συχνότητα)."""
    existing = {search_key(t) for t in session.scalars(select(MaintenanceTask.title))}
    return [
        (title, interval_label(days))
        for title, days, _ in SUGGESTED
        if search_key(title) not in existing
    ]


# ── Λίστες ──


@dataclass(frozen=True)
class TaskRow:
    task: MaintenanceTask
    state: DueState
    last_done: MaintenanceLog | None

    @property
    def target(self) -> str:
        return target_label(self.task)

    @property
    def interval(self) -> str:
        return interval_label(self.task.every_days)


def _rows(session: Session, today: date, only_active: bool = False) -> list[TaskRow]:
    stmt = select(MaintenanceTask).options(
        selectinload(MaintenanceTask.logs),
        selectinload(MaintenanceTask.asset),
        selectinload(MaintenanceTask.location),
        selectinload(MaintenanceTask.category),
    )
    if only_active:
        stmt = stmt.where(MaintenanceTask.active.is_(True))
    rows = [
        TaskRow(t, due_state(t.next_due, t.active, today), t.logs[0] if t.logs else None)
        for t in session.scalars(stmt)
    ]
    rows.sort(key=lambda r: (r.task.next_due or date.max, sort_key(r.task.title)))
    return rows


def grouped_tasks(session: Session, today: date) -> list[tuple[DueState, list[TaskRow]]]:
    """Ομάδες κατά κατάσταση προθεσμίας (εκπρόθεσμες πρώτα)· μόνο μη κενές."""
    rows = _rows(session, today)
    return [
        (state, group) for state in STATE_ORDER if (group := [r for r in rows if r.state == state])
    ]


def due_tasks(session: Session, today: date) -> list[TaskRow]:
    """Για την αρχική: εκπρόθεσμες, σημερινές και προσεχώς (7 ημέρες)."""
    return [
        r
        for r in _rows(session, today, only_active=True)
        if r.state in (DueState.OVERDUE, DueState.TODAY, DueState.SOON)
    ]


def checklist(session: Session, today: date, until: date | None) -> list[TaskRow]:
    """Π12 εκτύπωση: ενεργές εργασίες με προθεσμία έως `until` (None = όλες οι ενεργές)."""
    rows = _rows(session, today, only_active=True)
    if until is not None:
        rows = [r for r in rows if r.task.next_due is not None and r.task.next_due <= until]
    return rows


def asset_tasks(session: Session, asset: Asset) -> list[MaintenanceTask]:
    return list(
        session.scalars(
            select(MaintenanceTask)
            .where(MaintenanceTask.asset_id == asset.id)
            .order_by(MaintenanceTask.active.desc(), MaintenanceTask.next_due)
        )
    )


def logs_between(
    session: Session, start: datetime | None, end: datetime | None
) -> list[MaintenanceLog]:
    """Ολοκληρώσεις περιόδου (για το Βιβλίο Συμβάντων)."""
    stmt = select(MaintenanceLog).options(
        selectinload(MaintenanceLog.task).selectinload(MaintenanceTask.asset),
        selectinload(MaintenanceLog.task).selectinload(MaintenanceTask.location),
        selectinload(MaintenanceLog.task).selectinload(MaintenanceTask.category),
    )
    if start is not None:
        stmt = stmt.where(MaintenanceLog.done_at >= start)
    if end is not None:
        stmt = stmt.where(MaintenanceLog.done_at < end)
    return list(session.scalars(stmt))
