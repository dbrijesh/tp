"""Session intelligence (SPEC_BANK_ADMIN 3.3, SAM-166..175): device and behaviour signals, the actions taken on them, and bulk termination requests."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class SessionSignal(IdMixin, Base):
    """SAM-169: one signal seen on a session. `source` says whether it came from the device intelligence provider, the behaviour feed, our own detection, or the dev panel."""
    __tablename__ = "session_signal"
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    signal: Mapped[str] = mapped_column(String(32))  # emulator|remote_access_tool|vpn_proxy|rooted_jailbroken|automation_framework|impossible_travel|hijack|behaviour|...
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(10), default="provider")  # provider|behaviour|detector|injected


class SessionAction(IdMixin, Base):
    """SAM-167/172/173: what was done to a session and why. The reasons come from the policy decision so the support desk can explain it later."""
    __tablename__ = "session_action"
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(20))  # step_up|restrict|terminate|terminate_lock|terminate_all
    trigger: Mapped[str] = mapped_column(String(40))  # the signal or rule that caused it, or "staff"
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    notice: Mapped[str | None] = mapped_column(String(300), nullable=True)  # what the user is told (SAM-173)
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)  # a staff member when the action was manual
    __table_args__ = (Index("ix_session_action_sess_act", "session_id", "action"),)


class SessionBulkRequest(Mixin, Base):
    """SAM-168: ending many sessions at once shows the count and a sample first; above 50 it needs a second person."""
    __tablename__ = "session_bulk_request"
    scope: Mapped[str] = mapped_column(String(10))  # user|company|rule
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|approved|done|cancelled
    reason: Mapped[str] = mapped_column(String(300))
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
