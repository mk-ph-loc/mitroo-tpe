"""SQLAlchemy models πυρήνα (docs/03 §3). Μετά το M1 αυτός ο κώδικας είναι η αυθεντική πηγή.

Αναβάλλεται μαζί με τον πίνακά του: `asset.receipt_id` (M7). Το σχεδιάγραμμα χώρου ζει στον
πίνακα `floor_plan` (M5-T02, ADR-0014) αντί για το αρχικό `location.plan_attachment_id`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UTCDateTime, check_in, utcnow
from app.domain.enums import (
    KT_CODE_GLOB,
    LOCAL_CODE_GLOB,
    AssetStatus,
    AttachmentKind,
    CampaignState,
    CheckResult,
    ComponentKind,
    ComponentOrigin,
    EventOrigin,
    EventType,
    ImageKind,
    PendingKind,
    SnapshotSource,
    SnapshotState,
    SoftwareLicense,
    TicketHandler,
    TicketPriority,
    TicketStatus,
)


class Setting(Base):
    """Ρυθμίσεις εφαρμογής που αλλάζουν από το UI (κεφαλίδα εντύπων, κανόνες κ.λπ.)."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=True)


class Location(Base):
    """Χώρος· `official_name` όπως στο Κτηματολόγιο."""

    __tablename__ = "location"

    id: Mapped[int] = mapped_column(primary_key=True)
    official_name: Mapped[str] = mapped_column(String(200), unique=True)
    display_name: Mapped[str | None] = mapped_column(String(200))
    building: Mapped[str | None] = mapped_column(String(100))
    floor: Mapped[str | None] = mapped_column(String(50))
    responsible: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(default=True, server_default="1")

    assets: Mapped[list[Asset]] = relationship(back_populates="location")
    seats: Mapped[list[Seat]] = relationship(
        back_populates="location", cascade="all, delete-orphan", order_by="Seat.sort"
    )
    # Χωρίς cascade το ORM θα έκανε NULL το location_id (= σχέδιο κτιρίου) στη διαγραφή χώρου.
    plan: Mapped[FloorPlan | None] = relationship(
        back_populates="location", uselist=False, cascade="all, delete-orphan"
    )


class Category(Base):
    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("category.id", ondelete="SET NULL"))
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    rules: Mapped[list[CategoryRule]] = relationship(
        back_populates="category", cascade="all, delete-orphan", order_by="CategoryRule.priority"
    )


class CategoryRule(Base):
    """Κανόνας αυτόματης κατηγοριοποίησης: regex στην περιγραφή, μικρότερο priority πρώτα."""

    __tablename__ = "category_rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("category.id", ondelete="CASCADE"), index=True
    )
    pattern: Mapped[str] = mapped_column(String(500))
    priority: Mapped[int] = mapped_column(Integer, default=100, server_default="100")

    category: Mapped[Category] = relationship(back_populates="rules")


class Asset(Base):
    """Είδος του τρέχοντος μητρώου (ADR-0004: ΚΤ και/ή τοπικός κωδικός)."""

    __tablename__ = "asset"
    __table_args__ = (
        CheckConstraint("kt_code IS NOT NULL OR local_code IS NOT NULL", name="has_code"),
        CheckConstraint(f"kt_code IS NULL OR kt_code GLOB '{KT_CODE_GLOB}'", name="kt_code_format"),
        CheckConstraint(
            f"local_code IS NULL OR local_code GLOB '{LOCAL_CODE_GLOB}'", name="local_code_format"
        ),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint("parent_asset_id IS NULL OR parent_asset_id <> id", name="not_own_parent"),
        check_in("status", AssetStatus.values(), name="status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kt_code: Mapped[str | None] = mapped_column(String(20), unique=True)
    local_code: Mapped[str | None] = mapped_column(String(20), unique=True)
    description: Mapped[str] = mapped_column(String(500))
    model_key: Mapped[str | None] = mapped_column(String(300), index=True)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("category.id", ondelete="SET NULL"), index=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("location.id", ondelete="SET NULL"), index=True
    )
    parent_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL"), index=True
    )
    # Θέση εργαστηρίου (M5-T01, migration 0005)· στο τέλος του πίνακα στη βάση (ALTER ADD).
    seat_id: Mapped[int | None] = mapped_column(
        ForeignKey("seat.id", ondelete="SET NULL"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(20), default=AssetStatus.UNKNOWN.value, server_default=AssetStatus.UNKNOWN.value
    )
    serial: Mapped[str | None] = mapped_column(String(100))
    hostname: Mapped[str | None] = mapped_column(String(100))
    mac: Mapped[str | None] = mapped_column(String(17))
    ip: Mapped[str | None] = mapped_column(String(45))
    switch_port: Mapped[str | None] = mapped_column(String(50))
    acquired_year: Mapped[int | None] = mapped_column(Integer)
    funding: Mapped[str | None] = mapped_column(String(200))
    warranty_until: Mapped[date | None] = mapped_column(Date)
    tags: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)
    custom_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    plan_x: Mapped[float | None] = mapped_column(Float)
    plan_y: Mapped[float | None] = mapped_column(Float)
    first_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("snapshot.id", ondelete="SET NULL")
    )
    last_seen_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("snapshot.id", ondelete="SET NULL")
    )
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    location: Mapped[Location | None] = relationship(back_populates="assets")
    seat: Mapped[Seat | None] = relationship(back_populates="assets")
    category: Mapped[Category | None] = relationship()
    parent: Mapped[Asset | None] = relationship(
        remote_side=[id], back_populates="subitems", foreign_keys=[parent_asset_id]
    )
    subitems: Mapped[list[Asset]] = relationship(
        back_populates="parent", foreign_keys=[parent_asset_id]
    )
    components: Mapped[list[Component]] = relationship(
        back_populates="asset", cascade="all, delete-orphan", order_by="Component.ord"
    )
    events: Mapped[list[Event]] = relationship(back_populates="asset", order_by="Event.ts")
    attachments: Mapped[list[Attachment]] = relationship(
        back_populates="asset", order_by="Attachment.created_at"
    )

    @property
    def code(self) -> str:
        """Κωδικός εμφάνισης: ΚΤ αν υπάρχει, αλλιώς τοπικός."""
        return self.kt_code or self.local_code or ""


class Component(Base):
    """Συστατικό χωρίς ΚΤ (γραμμές «- …» της απογραφής)."""

    __tablename__ = "component"
    __table_args__ = (
        check_in("kind", ComponentKind.values(), name="kind"),
        check_in("origin", ComponentOrigin.values(), name="origin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default=ComponentKind.OTHER.value)
    text: Mapped[str] = mapped_column(String(500))
    parsed_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    origin: Mapped[str] = mapped_column(String(10), default=ComponentOrigin.OFFICIAL.value)
    ord: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    asset: Mapped[Asset] = relationship(back_populates="components")


class Snapshot(Base):
    """Απογραφή· με `state=final` είναι αμετάβλητη (triggers στη migration 0001)."""

    __tablename__ = "snapshot"
    __table_args__ = (
        check_in("state", SnapshotState.values(), name="state"),
        check_in("source_type", SnapshotSource.values(), name="source_type"),
        CheckConstraint(
            "(state = 'final') = (finalized_at IS NOT NULL)", name="finalized_iff_final"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    inventory_no: Mapped[str] = mapped_column(String(50), index=True)
    inventory_date: Mapped[date] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String(10), default=SnapshotState.PREVIEW.value)
    source_type: Mapped[str] = mapped_column(String(10))
    source_filename: Mapped[str | None] = mapped_column(String(300))
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    school_name: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finalized_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    items: Mapped[list[SnapshotItem]] = relationship(
        back_populates="snapshot", order_by="SnapshotItem.id", passive_deletes=True
    )


class SnapshotItem(Base):
    """Γραμμή απογραφής όπως εισήχθη (ακατέργαστα κείμενα + JSON συστατικών/υποστοιχείων)."""

    __tablename__ = "snapshot_item"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "kt_code"),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshot.id", ondelete="CASCADE"))
    kt_code: Mapped[str] = mapped_column(String(20), index=True)
    description: Mapped[str] = mapped_column(String(500))
    location_name: Mapped[str | None] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status_text: Mapped[str | None] = mapped_column(String(100))
    comment_text: Mapped[str | None] = mapped_column(Text)
    components_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    subitems_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    parent_kt_code: Mapped[str | None] = mapped_column(String(20))
    serial_candidate: Mapped[str | None] = mapped_column(String(100))
    row_hash: Mapped[str | None] = mapped_column(String(40))

    snapshot: Mapped[Snapshot] = relationship(back_populates="items")


class Event(Base):
    """Επιχειρησιακό ιστορικό είδους (FR-AST: ιστορικό)."""

    __tablename__ = "event"
    __table_args__ = (
        check_in("type", EventType.values(), name="type"),
        check_in("origin", EventOrigin.values(), name="origin"),
        Index(None, "asset_id", "ts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Χωρίς CASCADE: τα είδη αποσύρονται, δεν διαγράφονται — το ιστορικό μένει.
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    type: Mapped[str] = mapped_column(String(20))
    data_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    origin: Mapped[str] = mapped_column(String(10), default=EventOrigin.UI.value)

    asset: Mapped[Asset] = relationship(back_populates="events")


class AuditLog(Base):
    """Τεχνικό ίχνος κάθε αλλαγής (FR-SYS-05): πότε, τι, παλιά → νέα τιμή."""

    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "entity", "entity_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(50))
    action: Mapped[str] = mapped_column(String(20))
    before_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    after_json: Mapped[Any] = mapped_column(JSON, nullable=True)


class Attachment(Base):
    """Φωτογραφία ή έγγραφο είδους (FR-AST-10, M2-T05).

    Το αρχείο ζει στο `paths.files/attachments/<2 πρώτα>/<stored_name>` (όνομα τυχαίο UUID +
    επέκταση από τον πραγματικό τύπο)· το αρχικό όνομα κρατιέται μόνο για εμφάνιση.
    """

    __tablename__ = "attachment"
    __table_args__ = (
        check_in("kind", AttachmentKind.values(), name="kind"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Χωρίς CASCADE: τα είδη δεν διαγράφονται (αποσύρονται)· η διαγραφή συνημμένου είναι ρητή.
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    original_name: Mapped[str] = mapped_column(String(200))
    stored_name: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    caption: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    asset: Mapped[Asset] = relationship(back_populates="attachments")


class PendingAck(Base):
    """«Περάστηκε στο Κτηματολόγιο» (FR-INV-06, ADR-0003, M4-T05, migration `0003`).

    Οι εκκρεμότητες **υπολογίζονται**· εδώ σημειώνεται μόνο ότι μια συγκεκριμένη αλλαγή
    (κωδικός + είδος + νέα τιμή) καταχωρίστηκε. Αν αλλάξει ξανά η τιμή, ξαναεμφανίζεται.
    """

    __tablename__ = "pending_ack"
    __table_args__ = (
        check_in("kind", PendingKind.values(), name="kind"),
        UniqueConstraint("kt_code", "kind", "to_value"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kt_code: Mapped[str] = mapped_column(String(20), index=True)  # ΚΤ ή τοπικός κωδικός
    kind: Mapped[str] = mapped_column(String(10))
    to_value: Mapped[str] = mapped_column(String(300), default="")
    acked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    note: Mapped[str | None] = mapped_column(String(300))


class Campaign(Base):
    """Καμπάνια φυσικής απογραφής (FR-INV-07/08, docs/04 Ροή Β, migration `0004`)."""

    __tablename__ = "campaign"
    __table_args__ = (check_in("state", CampaignState.values(), name="state"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(10), default=CampaignState.OPEN.value)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    linked_snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("snapshot.id"))
    notes: Mapped[str | None] = mapped_column(Text)

    checks: Mapped[list[CampaignCheck]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan", order_by="CampaignCheck.id"
    )
    linked_snapshot: Mapped[Snapshot | None] = relationship()


class CampaignCheck(Base):
    """Ένα είδος στη λίστα ελέγχου μιας καμπάνιας."""

    __tablename__ = "campaign_check"
    __table_args__ = (
        check_in("result", CheckResult.values(), name="result"),
        UniqueConstraint("campaign_id", "asset_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaign.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    expected_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    result: Mapped[str] = mapped_column(String(10), default=CheckResult.UNCHECKED.value)
    found_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    observed_status: Mapped[str | None] = mapped_column(String(20))
    comment: Mapped[str | None] = mapped_column(String(300))
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    campaign: Mapped[Campaign] = relationship(back_populates="checks")
    asset: Mapped[Asset] = relationship()
    expected_location: Mapped[Location | None] = relationship(foreign_keys=[expected_location_id])
    found_location: Mapped[Location | None] = relationship(foreign_keys=[found_location_id])


class Seat(Base):
    """Θέση εργαστηρίου (Θ1…Θn) σε έναν χώρο (FR-LOC-04, M5-T01, migration `0005`)."""

    __tablename__ = "seat"
    __table_args__ = (UniqueConstraint("location_id", "label"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(
        ForeignKey("location.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(20))
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    plan_x: Mapped[float | None] = mapped_column(Float)
    plan_y: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str | None] = mapped_column(String(300))

    location: Mapped[Location] = relationship(back_populates="seats")
    assets: Mapped[list[Asset]] = relationship(back_populates="seat")


class FloorPlan(Base):
    """Σχεδιάγραμμα χώρου ή γενικό κτιρίου (FR-LOC-02, M5-T02, ADR-0014, migration `0006`).

    Ένα ανά χώρο (`location_id` μοναδικό)· `location_id` NULL = γενικό σχεδιάγραμμα κτιρίου
    (ένα, το εξασφαλίζει το service). Αρχείο στο `paths.files/plans/<ab>/<stored_name>`.
    `width`/`height`: pixel ή μονάδες viewBox — για την αναλογία πλευρών.
    """

    __tablename__ = "floor_plan"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("width > 0 AND height > 0", name="dimensions_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("location.id", ondelete="CASCADE"), unique=True
    )
    original_name: Mapped[str] = mapped_column(String(200))
    stored_name: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    width: Mapped[float] = mapped_column(Float)
    height: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    location: Mapped[Location | None] = relationship(back_populates="plan")


class Ticket(Base):
    """Βλάβη/αίτημα τεχνικής υποστήριξης (FR-TEC-01, M6-T01, migration `0007`).

    Αφορά είδος, θέση ή χώρο (ή κανένα — γενικό αίτημα, π.χ. δίκτυο). Όταν ανοίγει από είδος
    κρατά και τον χώρο/θέση εκείνης της στιγμής. Κόστος σε λεπτά του ευρώ (`cost_cents`).
    """

    __tablename__ = "ticket"
    __table_args__ = (
        check_in("status", TicketStatus.values(), name="status"),
        check_in("priority", TicketPriority.values(), name="priority"),
        check_in("handler", TicketHandler.values(), name="handler"),
        CheckConstraint("cost_cents IS NULL OR cost_cents >= 0", name="cost_not_negative"),
        Index("ix_ticket_status_opened", "status", "opened_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL"), index=True
    )
    seat_id: Mapped[int | None] = mapped_column(
        ForeignKey("seat.id", ondelete="SET NULL"), index=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("location.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=TicketStatus.OPEN.value)
    priority: Mapped[str] = mapped_column(String(10), default=TicketPriority.NORMAL.value)
    handler: Mapped[str] = mapped_column(String(20), default=TicketHandler.SELF.value)
    external_ref: Mapped[str | None] = mapped_column(String(100))
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cost_cents: Mapped[int | None] = mapped_column(Integer)
    resolution: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    asset: Mapped[Asset | None] = relationship()
    seat: Mapped[Seat | None] = relationship()
    location: Mapped[Location | None] = relationship()
    notes: Mapped[list[TicketNote]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="TicketNote.ts"
    )


class TicketNote(Base):
    """Σημείωση/ενέργεια σε βλάβη· οι αλλαγές κατάστασης γράφονται με `status_from/to`."""

    __tablename__ = "ticket_note"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("ticket.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    text: Mapped[str | None] = mapped_column(Text)
    status_from: Mapped[str | None] = mapped_column(String(20))
    status_to: Mapped[str | None] = mapped_column(String(20))

    ticket: Mapped[Ticket] = relationship(back_populates="notes")


class MaintenanceTask(Base):
    """Εργασία συντήρησης (FR-TEC-03, M6-T03, migration `0008`).

    Αφορά **το πολύ ένα** από: είδος, χώρο, κατηγορία — ή κανένα (γενική εργασία
    εργαστηρίου/σχολείου). `every_days` NULL = μία φορά (μετά την ολοκλήρωση γίνεται ανενεργή).
    `next_due` είναι τοπική ημερομηνία (χωρίς ώρα).
    """

    __tablename__ = "maintenance_task"
    __table_args__ = (
        CheckConstraint(
            "every_days IS NULL OR (every_days >= 1 AND every_days <= 3650)", name="every_days"
        ),
        CheckConstraint(
            "(asset_id IS NOT NULL) + (location_id IS NOT NULL) + (category_id IS NOT NULL) <= 1",
            name="one_target",
        ),
        Index("ix_maintenance_task_active_due", "active", "next_due"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL"), index=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("location.id", ondelete="SET NULL"), index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("category.id", ondelete="SET NULL"), index=True
    )
    every_days: Mapped[int | None] = mapped_column(Integer)
    next_due: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    asset: Mapped[Asset | None] = relationship()
    location: Mapped[Location | None] = relationship()
    category: Mapped[Category | None] = relationship()
    logs: Mapped[list[MaintenanceLog]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="MaintenanceLog.done_at.desc()",
    )


class MaintenanceLog(Base):
    """Ολοκλήρωση εργασίας συντήρησης: πότε έγινε (`done_at`, aware UTC) και σημείωση."""

    __tablename__ = "maintenance_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("maintenance_task.id", ondelete="CASCADE"), index=True
    )
    done_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    task: Mapped[MaintenanceTask] = relationship(back_populates="logs")


class Software(Base):
    """Λογισμικό του καταλόγου (FR-TEC-04, M6-T04, migration `0009`).

    `platforms`: τιμές του `Platform` χωρισμένες με κόμμα (π.χ. «windows,linux»).
    Μοναδικό ζεύγος όνομα + έκδοση (ελέγχεται στο service χωρίς πεζά-κεφαλαία/τόνους).
    """

    __tablename__ = "software"
    __table_args__ = (check_in("license", SoftwareLicense.values(), name="license"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str | None] = mapped_column(String(50))
    license: Mapped[str] = mapped_column(String(20), default=SoftwareLicense.OPEN_SOURCE.value)
    platforms: Mapped[str | None] = mapped_column(String(100))
    course: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(String(500))
    install_hint: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    installs: Mapped[list[SoftwareInstall]] = relationship(
        back_populates="software", cascade="all, delete-orphan"
    )


class OsImage(Base):
    """Εικόνα λειτουργικού συστήματος (LTSP image, εικόνα Windows…) — FR-TEC-04."""

    __tablename__ = "os_image"
    __table_args__ = (check_in("kind", ImageKind.values(), name="kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default=ImageKind.LTSP.value)
    version: Mapped[str | None] = mapped_column(String(50))
    built_at: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    installs: Mapped[list[SoftwareInstall]] = relationship(
        back_populates="os_image", cascade="all, delete-orphan"
    )
    stations: Mapped[list[AssetImage]] = relationship(
        back_populates="os_image", cascade="all, delete-orphan"
    )


class AssetImage(Base):
    """Ποιες εικόνες ΛΣ τρέχει ένας σταθμός (π.χ. dual boot: LTSP + Windows)."""

    __tablename__ = "asset_image"
    __table_args__ = (UniqueConstraint("asset_id", "os_image_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), index=True)
    os_image_id: Mapped[int] = mapped_column(
        ForeignKey("os_image.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    asset: Mapped[Asset] = relationship()
    os_image: Mapped[OsImage] = relationship(back_populates="stations")


class SoftwareInstall(Base):
    """Εγκατάσταση λογισμικού σε **ένα** από: είδος (σταθμό) ή εικόνα ΛΣ (CHECK `one_target`)."""

    __tablename__ = "software_install"
    __table_args__ = (
        CheckConstraint("(asset_id IS NULL) != (os_image_id IS NULL)", name="one_target"),
        Index(
            "uq_software_install_asset",
            "software_id",
            "asset_id",
            unique=True,
            sqlite_where=text("asset_id IS NOT NULL"),
        ),
        Index(
            "uq_software_install_image",
            "software_id",
            "os_image_id",
            unique=True,
            sqlite_where=text("os_image_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    software_id: Mapped[int] = mapped_column(
        ForeignKey("software.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="CASCADE"), index=True
    )
    os_image_id: Mapped[int | None] = mapped_column(
        ForeignKey("os_image.id", ondelete="CASCADE"), index=True
    )
    installed_at: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    software: Mapped[Software] = relationship(back_populates="installs")
    asset: Mapped[Asset | None] = relationship()
    os_image: Mapped[OsImage | None] = relationship(back_populates="installs")


class LanScan(Base):
    """Εισαγωγή σάρωσης δικτύου (FR-TEC-05, M6-T05, migration `0010`).

    `state`: `preview` (μόλις ανέβηκε) → `applied` (εφαρμόστηκαν επιλεγμένες αλλαγές· μένει ως
    καταγραφή «ποιες συσκευές φάνηκαν»).
    """

    __tablename__ = "lan_scan"
    __table_args__ = (CheckConstraint("state IN ('preview', 'applied')", name="state"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(20))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id", ondelete="SET NULL"))
    scanned_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(10), default="preview")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    applied_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    location: Mapped[Location | None] = relationship()
    rows: Mapped[list[LanScanRow]] = relationship(
        back_populates="scan", cascade="all, delete-orphan", order_by="LanScanRow.id"
    )


class LanScanRow(Base):
    """Συσκευή μιας σάρωσης· `matched_asset_id` = αντιστοίχιση (`match`: mac | hostname | ip |
    manual) που βρέθηκε στην προεπισκόπηση ή ορίστηκε στην εφαρμογή."""

    __tablename__ = "lan_scan_row"
    __table_args__ = (
        CheckConstraint(
            "match IS NULL OR match IN ('mac', 'hostname', 'ip', 'manual')", name="match"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("lan_scan.id", ondelete="CASCADE"), index=True)
    ip: Mapped[str | None] = mapped_column(String(45))
    mac: Mapped[str | None] = mapped_column(String(17), index=True)
    hostname: Mapped[str | None] = mapped_column(String(100))
    vendor: Mapped[str | None] = mapped_column(String(200))
    alive: Mapped[bool | None] = mapped_column()
    comment: Mapped[str | None] = mapped_column(String(300))
    matched_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL"), index=True
    )
    match: Mapped[str | None] = mapped_column(String(10))
    applied: Mapped[bool] = mapped_column(default=False, server_default="0")

    scan: Mapped[LanScan] = relationship(back_populates="rows")
    asset: Mapped[Asset | None] = relationship()
