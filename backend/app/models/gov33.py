"""Governance, feature flags, retention and privacy, phase 33 (SPEC_BANK_ADMIN 6.3, 6.5)."""
from __future__ import annotations

from sqlalchemy import Index, Text

from app.models.base import *  # noqa: F403


class FlagState(Mixin, Base):
    """SAM-279..282: the runtime state of one flag. The definition (targeting, expiry, owner) is a config object of kind `flag`; this row holds what changes while it runs."""
    __tablename__ = "flag_state"
    key: Mapped[str] = mapped_column(String(80), unique=True)
    killed: Mapped[bool] = mapped_column(Boolean, default=False)
    killed_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    stage: Mapped[int] = mapped_column(Integer, default=-1)  # index into the rollout stages; -1 = no rollout running
    stage_since: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    paused_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class FlagEval(Mixin, Base):
    """SAM-281: sampled evaluation counts per flag and day, so stale flags can be found."""
    __tablename__ = "flag_eval"
    key: Mapped[str] = mapped_column(String(80))
    day: Mapped[str] = mapped_column(String(10))
    n: Mapped[int] = mapped_column(Integer, default=0)
    on_n: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (Index("ux_flag_eval", "key", "day", unique=True),)


class FlagEvent(Mixin, Base):
    """SAM-284 R-SAM-64: every kill, restore, stage move and automatic pause."""
    __tablename__ = "flag_event"
    key: Mapped[str] = mapped_column(String(80), index=True)
    action: Mapped[str] = mapped_column(String(20))  # kill | restore | stage | pause | resume | auto_pause
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class ConfigEvent(Mixin, Base):
    """SAM-277, 278, 284 R-SAM-65: rollbacks and promotions between environments."""
    __tablename__ = "config_event"
    action: Mapped[str] = mapped_column(String(16))  # rollback | export | import
    kind: Mapped[str | None] = mapped_column(String(24), nullable=True)
    key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    env: Mapped[str | None] = mapped_column(String(8), nullable=True)
    items: Mapped[int] = mapped_column(Integer, default=1)
    summary: Mapped[str | None] = mapped_column(String(400), nullable=True)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class RetentionHold(Mixin, Base):
    """SAM-300: a hold on a company, account, user, case or whole data class. Held data is skipped by every purge and anonymise run."""
    __tablename__ = "retention_hold"
    scope_type: Mapped[str] = mapped_column(String(12))  # company | account | user | case | data_class
    scope_id: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(String(300))
    requester: Mapped[str] = mapped_column(String(120))
    review_date: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | released
    legal_hold_id: Mapped[str | None] = mapped_column(GUID, nullable=True)  # the SAM-37 row that stops the file purge jobs, for a company or account hold
    placed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    released_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_retention_hold_scope", "scope_type", "scope_id"),)


class RetentionRun(Mixin, Base):
    """SAM-301: one retention run, dry or real, with counts per class and the certificate of destruction for a real one."""
    __tablename__ = "retention_run"
    mode: Mapped[str] = mapped_column(String(6))  # dry | real
    status: Mapped[str] = mapped_column(String(16), default="done")  # pending_approval | done | failed | cancelled
    trigger: Mapped[str] = mapped_column(String(10), default="manual")
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    rule_versions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    counts_json: Mapped[dict] = mapped_column(JSON, default=dict)  # data class -> {table: n}
    skipped_json: Mapped[dict] = mapped_column(JSON, default=dict)  # data class -> why it was skipped
    total: Mapped[int] = mapped_column(Integer, default=0)
    oldest: Mapped[str | None] = mapped_column(String(32), nullable=True)
    newest: Mapped[str | None] = mapped_column(String(32), nullable=True)
    keys_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    signature: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class PrivacyRequest(Mixin, Base):
    """SAM-302: an access, correction or deletion request, from intake to closure, with a timer per jurisdiction."""
    __tablename__ = "privacy_request"
    kind: Mapped[str] = mapped_column(String(12))  # access | correction | deletion
    subject_type: Mapped[str] = mapped_column(String(12))  # user | individual
    subject_ref: Mapped[str] = mapped_column(String(120))  # a login id, or a name and contact for someone outside the portal
    subject_user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    jurisdiction: Mapped[str] = mapped_column(String(8), default="US")
    status: Mapped[str] = mapped_column(String(14), default="intake")  # intake | verified | discovered | reviewed | fulfilled | closed | rejected
    due_at: Mapped[datetime] = mapped_column(UTCDateTime)
    verified_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    inventory_json: Mapped[list] = mapped_column(JSON, default=list)
    conflicts_json: Mapped[list] = mapped_column(JSON, default=list)
    plan_json: Mapped[dict] = mapped_column(JSON, default=dict)
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[str | None] = mapped_column(String(500), nullable=True)
    opened_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
