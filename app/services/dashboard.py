"""Πίνακας αρχικής σελίδας (M3-T05, docs/05 §1 «Αρχική») και «Σχετικά» (FR-SYS-07)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import __version__
from app.config import Settings
from app.db.models import Event, Snapshot
from app.domain.enums import AssetStatus
from app.services.assets import AssetQuery, all_rows
from app.services.backup import BackupInfo, list_backups, schema_revision
from app.services.maintenance import TaskRow, due_tasks
from app.services.pending import compute_pending
from app.services.reports import ReportParams, report_obsolete
from app.services.tickets import open_count

BACKUP_WARN_AFTER = timedelta(hours=36)  # ημερήσιο cron + περιθώριο
RECENT_EVENTS = 10
TOP_CATEGORIES = 8


@dataclass(frozen=True)
class Bar:
    label: str
    value: int
    link: str


@dataclass(frozen=True)
class BackupStatus:
    latest: BackupInfo | None
    count: int
    stale: bool

    @property
    def age_text(self) -> str:
        if self.latest is None:
            return "κανένα"
        delta = datetime.now(UTC) - self.latest.created
        hours = int(delta.total_seconds() // 3600)
        return f"πριν από {hours} ώρες" if hours < 48 else f"πριν από {hours // 24} ημέρες"


@dataclass(frozen=True)
class Dashboard:
    total: int
    quantity: int
    local: int
    by_location: list[Bar]
    by_category: list[Bar]
    by_status: list[Bar]
    max_location: int
    max_category: int
    recent: list[Event]
    snapshot: Snapshot | None
    backup: BackupStatus
    to_replace: int
    to_upgrade: int
    pending_open: int = 0
    tickets_open: int = 0
    maintenance_due: list[TaskRow] = field(default_factory=list)


def backup_status(settings: Settings, now: datetime | None = None) -> BackupStatus:
    backups = list_backups(settings.paths.backups)
    latest = backups[0] if backups else None
    now = now or datetime.now(UTC)
    stale = latest is None or now - latest.created > BACKUP_WARN_AFTER
    return BackupStatus(latest, len(backups), stale)


def build_dashboard(session: Session, settings: Settings, current_year: int) -> Dashboard:
    rows = all_rows(session, AssetQuery())
    loc_counts: Counter[tuple[int | None, str, int]] = Counter(
        (r.location_id, r.location, r.location_sort) for r in rows
    )
    cat_counts: Counter[tuple[int | None, str]] = Counter((r.category_id, r.category) for r in rows)
    status_counts = Counter(r.status for r in rows)

    by_location = [
        Bar(name, n, f"/assets?location_id={lid}" if lid else "/assets")
        for (lid, name, _sort), n in sorted(loc_counts.items(), key=lambda kv: (kv[0][2], kv[0][1]))
    ]
    by_category = [
        Bar(name, n, f"/assets?category_id={cid}" if cid else "/assets")
        for (cid, name), n in cat_counts.most_common(TOP_CATEGORIES)
    ]
    by_status = [
        Bar(s.label, status_counts[s.value], f"/assets?status={s.value}")
        for s in AssetStatus
        if status_counts[s.value]
    ]
    recent = list(
        session.scalars(
            select(Event)
            .where(Event.origin != "import")
            .options(joinedload(Event.asset))
            .order_by(Event.ts.desc(), Event.id.desc())
            .limit(RECENT_EVENTS)
        )
    )
    snapshot = session.scalars(
        select(Snapshot).where(Snapshot.state == "final").order_by(Snapshot.inventory_date.desc())
    ).first()
    r07 = report_obsolete(session, ReportParams(), current_year)
    counts = {s.title: s.count for s in r07.sections}
    return Dashboard(
        total=len(rows),
        quantity=sum(r.quantity for r in rows),
        local=sum(1 for r in rows if r.is_local),
        by_location=by_location,
        by_category=by_category,
        by_status=by_status,
        max_location=max((b.value for b in by_location), default=1),
        max_category=max((b.value for b in by_category), default=1),
        recent=recent,
        snapshot=snapshot,
        backup=backup_status(settings),
        to_replace=counts.get("Προς αντικατάσταση", 0),
        to_upgrade=counts.get("Προς αναβάθμιση", 0),
        pending_open=compute_pending(session).open_count,
        tickets_open=open_count(session),
        maintenance_due=due_tasks(session, datetime.now(ZoneInfo(settings.app.timezone)).date()),
    )


@dataclass(frozen=True)
class About:
    version: str
    schema: str | None
    database: str
    backup: BackupStatus
    python: str


def about(settings: Settings) -> About:
    import platform

    return About(
        version=__version__,
        schema=schema_revision(settings.paths.db),
        database=str(settings.paths.db),
        backup=backup_status(settings),
        python=platform.python_version(),
    )
