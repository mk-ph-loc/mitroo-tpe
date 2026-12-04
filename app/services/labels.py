"""Ετικέτες QR σε φύλλα A4 (FR-AST-11, M2-T07) και δημόσια σελίδα προορισμού QR.

Οι διατάξεις αντιστοιχούν σε συνηθισμένα φύλλα αυτοκόλλητων A4. Οι διαστάσεις ζουν σε κλάσεις
CSS (`.labels-<key>`), αφού το CSP απαγορεύει τα inline στυλ (ADR-0011).
"""

from __future__ import annotations

from dataclasses import dataclass

from markupsafe import Markup
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.db.models import Asset
from app.domain.enums import AssetStatus
from app.services.asset_actions import MAX_BULK
from app.services.qr import qr_svg, qr_url


@dataclass(frozen=True)
class Layout:
    key: str
    label: str
    cols: int
    rows: int
    qr_mm: float

    @property
    def per_page(self) -> int:
        return self.cols * self.rows


LAYOUTS: dict[str, Layout] = {
    layout.key: layout
    for layout in (
        Layout("3x8", "24 ανά σελίδα — 70 × 37 mm", 3, 8, 26),
        Layout("3x7", "21 ανά σελίδα — 70 × 42,3 mm", 3, 7, 30),
        Layout("2x7", "14 ανά σελίδα — 99,1 × 38,1 mm", 2, 7, 28),
        Layout("4x10", "40 ανά σελίδα — 52,5 × 29,7 mm", 4, 10, 20),
    )
}
DEFAULT_LAYOUT = "3x8"


@dataclass(frozen=True)
class Label:
    code: str
    description: str
    location: str
    qr: Markup


@dataclass(frozen=True)
class LabelSheet:
    layout: Layout
    skip: int
    labels: list[Label | None]  # None = κενή θέση (παράλειψη σε μισοχρησιμοποιημένο φύλλο)

    @property
    def pages(self) -> list[list[Label | None]]:
        size = self.layout.per_page
        return [self.labels[i : i + size] for i in range(0, len(self.labels), size)] or [[]]

    @property
    def count(self) -> int:
        return sum(1 for label in self.labels if label is not None)


def get_layout(key: str | None) -> Layout:
    return LAYOUTS.get(key or "", LAYOUTS[DEFAULT_LAYOUT])


def build_sheet(
    settings: Settings, assets: list[Asset], layout: Layout, skip: int = 0
) -> LabelSheet:
    """Ετικέτες με τη σειρά που δόθηκαν· `skip` κενές θέσεις στην αρχή (0 … θέσεις σελίδας − 1)."""
    skip = max(0, min(skip, layout.per_page - 1))
    labels: list[Label | None] = [None] * skip
    for asset in assets[:MAX_BULK]:
        labels.append(
            Label(
                code=asset.code,
                description=asset.description,
                location=asset.location.official_name if asset.location else "",
                qr=qr_svg(qr_url(settings, asset.code), layout.qr_mm, label=asset.code),
            )
        )
    return LabelSheet(layout, skip, labels)


def assets_by_ids(session: Session, ids: list[int]) -> list[Asset]:
    """Είδη με τη σειρά των ids (αγνοούνται τα ανύπαρκτα)."""
    unique = list(dict.fromkeys(ids))[:MAX_BULK]
    found = {
        a.id: a
        for a in session.scalars(
            select(Asset).where(Asset.id.in_(unique)).options(joinedload(Asset.location))
        )
    }
    return [found[i] for i in unique if i in found]


@dataclass(frozen=True)
class PublicInfo:
    """Ό,τι δείχνει η δημόσια σελίδα QR — χωρίς σειριακό, δίκτυο, σημειώσεις ή ιστορικό."""

    code: str
    description: str
    category: str
    location: str
    status: str


def public_info(asset: Asset) -> PublicInfo:
    return PublicInfo(
        code=asset.code,
        description=asset.description,
        category=asset.category.name if asset.category else "",
        location=asset.location.official_name if asset.location else "",
        status=AssetStatus(asset.status).label,
    )
