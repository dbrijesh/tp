"""Fraud locks, phase 31 (SPEC_BANK_ADMIN ENT-41): a deny that wins over every allow, placed by the fraud module or an analyst, with a reason and an expiry."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class FraudLock(Mixin, Base):
    __tablename__ = "fraud_lock"
    scope: Mapped[str] = mapped_column(String(12))  # user | company | permission
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    permission: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(String(300))
    case_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(12), default="analyst")  # analyst | fraud_module
    placed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | released
    released_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_fraud_lock_active", "status", "scope"),)
