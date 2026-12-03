"""Change risk, fraud link, evidence packs, control tests and copilot plans, phase 34 (SPEC_BANK_ADMIN 7.1, 7.2, 7.3)."""
from __future__ import annotations

from sqlalchemy import Index, Text

from app.models.base import *  # noqa: F403


class ChangeRisk(Mixin, Base):
    """SAM-317..320: one scored admin change. `status` is where it stands: ok, step_up, second_approval, held, released, reversed or escalated."""
    __tablename__ = "change_risk"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    change_type: Mapped[str] = mapped_column(String(32))
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True)  # the event or object this came from
    summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    score: Mapped[int] = mapped_column(Integer, default=0)
    band: Mapped[str] = mapped_column(String(10), default="low")
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    friction: Mapped[str] = mapped_column(String(16), default="none")  # none | step_up | second_admin | hold_callback
    rule_key: Mapped[str | None] = mapped_column(String(60), nullable=True)  # the sequence rule that matched, if any
    status: Mapped[str] = mapped_column(String(16), default="ok")
    lock_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    __table_args__ = (Index("ix_change_risk_company_time", "company_id", "occurred_at"),)


class CallbackTask(Mixin, Base):
    """SAM-319: call the client on a number on file before a held change goes ahead."""
    __tablename__ = "callback_task"
    change_risk_id: Mapped[str] = fk("change_risk.id")
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    number_on_file: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | verified | denied | escalated
    due_at: Mapped[datetime] = mapped_column(UTCDateTime)
    outcome_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    done_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FraudSignal(Mixin, Base):
    """SAM-322, 323 (FI-163): admin events and scores out to the fraud module, and signals back."""
    __tablename__ = "fraud_signal"
    direction: Mapped[str] = mapped_column(String(4))  # out | in
    kind: Mapped[str] = mapped_column(String(24))  # admin_event | lock_user | lock_company | lock_permission | raise_approvals | require_callback
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    action_taken: Mapped[str | None] = mapped_column(String(300), nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class AuditEngagement(Mixin, Base):
    """SAM-336: an auditor's access to evidence, for one engagement and a stated period."""
    __tablename__ = "audit_engagement"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    name: Mapped[str] = mapped_column(String(120))
    starts_on: Mapped[str] = mapped_column(String(10))
    ends_on: Mapped[str] = mapped_column(String(10))


class EvidencePack(Mixin, Base):
    """SAM-335: a built evidence pack. The ZIP is on disk; this row holds what went in and the hash of its manifest."""
    __tablename__ = "evidence_pack"
    framework: Mapped[str] = mapped_column(String(20))
    controls_json: Mapped[list] = mapped_column(JSON, default=list)
    period_from: Mapped[str] = mapped_column(String(10))
    period_to: Mapped[str] = mapped_column(String(10))
    scope: Mapped[str | None] = mapped_column(String(80), nullable=True)
    file_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    manifest_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chain_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    chain_checked: Mapped[int] = mapped_column(Integer, default=0)
    files: Mapped[int] = mapped_column(Integer, default=0)
    built_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class ControlTestResult(Mixin, Base):
    """SAM-337: one run of one control test. A failure also opens a ControlException."""
    __tablename__ = "control_test_result"
    test_key: Mapped[str] = mapped_column(String(40), index=True)
    control_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    passed: Mapped[bool] = mapped_column(Boolean, default=True)
    detail: Mapped[str | None] = mapped_column(String(400), nullable=True)
    ran_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class ControlException(Mixin, Base):
    __tablename__ = "control_exception"
    test_key: Mapped[str] = mapped_column(String(40), index=True)
    detail: Mapped[str | None] = mapped_column(String(400), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | resolved
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)


class CopilotPlan(Mixin, Base):
    """SAM-309, 310: a draft plan from the copilot. Nothing runs until a person approves it; each step then goes through its own checker."""
    __tablename__ = "copilot_plan"
    requested_by: Mapped[str] = mapped_column(GUID, index=True)
    text: Mapped[str] = mapped_column(String(500))
    steps_json: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[int] = mapped_column(Integer, default=0)
    band: Mapped[str] = mapped_column(String(10), default="low")
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft | running | done | failed | rejected
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
