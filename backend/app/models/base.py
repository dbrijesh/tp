from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.types import GUID, Money, UTCDateTime, utcnow, uuid7

__all__ = [
    "Base", "Mapped", "mapped_column", "ForeignKey", "String", "Integer", "Boolean", "Text", "JSON", "GUID", "Money",
    "UTCDateTime", "Mixin", "IdMixin", "uuid7", "utcnow", "datetime", "date", "Decimal", "Any", "pk", "fk", "company_fk",
]


def pk() -> Mapped[str]:
    return mapped_column(GUID, primary_key=True, default=uuid7)


def fk(target: str, nullable: bool = False, index: bool = True) -> Mapped[str]:
    return mapped_column(GUID, ForeignKey(target), nullable=nullable, index=index)


def company_fk() -> Mapped[str]:
    return mapped_column(GUID, ForeignKey("company.id"), index=True)


class IdMixin:
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)


class Mixin(IdMixin):
    """id + created_at, updated_at, created_by, version (optimistic locking) on every mutable table."""

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    created_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
