"""Phase 21 governance tables: time-limited unmask grants (ENT-28) and break-glass sessions (ENT-29)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class UnmaskGrant(Mixin, Base):
    """A staff member was allowed to see one masked field for 30 minutes, with a reason. Logged to R-SAM-19."""
    __tablename__ = "unmask_grant"
    staff_user_id: Mapped[str] = fk("user.id")
    company_id: Mapped[str] = company_fk()
    object_type: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[str] = mapped_column(GUID)
    field: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(300))
    case_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    __table_args__ = (Index("ix_unmask_lookup", "staff_user_id", "object_id", "field"),)


class BreakGlass(Mixin, Base):
    """ENT-29: emergency access for 2 hours. Needs a second platform admin; everything done under it is flagged for review."""
    __tablename__ = "break_glass"
    staff_user_id: Mapped[str] = fk("user.id")
    reason: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="requested")  # requested|active|expired|rejected|ended
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
