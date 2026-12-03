"""Βάση ORM: naming convention, τύπος UTC ημερομηνίας, βοηθητικά CHECK."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Dialect, MetaData, TypeDecorator
from sqlalchemy.orm import DeclarativeBase

# Σταθερά ονόματα constraints: απαραίτητα για τις batch migrations του SQLite.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    """Τρέχουσα στιγμή σε UTC (aware)."""
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Αποθηκεύει ημερομηνία-ώρα ως UTC (naive στο SQLite) και επιστρέφει aware UTC.

    Naive τιμές που δίνονται από τον κώδικα απορρίπτονται — πάντα aware (CLAUDE.md:
    αποθήκευση ISO/UTC, εμφάνιση σε Europe/Athens).
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Απαιτείται ημερομηνία με ζώνη ώρας (aware datetime)")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        assert isinstance(value, datetime)
        return value.replace(tzinfo=UTC)


def check_in(column: str, values: Iterable[str], name: str) -> CheckConstraint:
    """CHECK `column IN (...)`· οι τιμές προέρχονται από τα enums του domain."""
    quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return CheckConstraint(f"{column} IN ({quoted})", name=name)
