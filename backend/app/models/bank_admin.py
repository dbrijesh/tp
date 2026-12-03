"""Bank admin future-state foundations (SPEC_BANK_ADMIN section 2 and 11): business event store, risk scores, policy core, versioned config core, audit seals, model inventory.
Later phases add their own tables here or in sibling files. The FTS5 table `search_doc` is a virtual table created by the migration, not a model."""
from __future__ import annotations

from sqlalchemy import Index, Text  # noqa: F401

from app.models.base import *  # noqa: F403


class BizEvent(IdMixin, Base):
    """SAM-122: one append-only row per business event. Written through EventPort.publish() only."""
    __tablename__ = "biz_event"
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    type: Mapped[str] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(12), default="system")  # client_user|staff|agent|system
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    on_behalf_of: Mapped[str | None] = mapped_column(GUID, nullable=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    holding_company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    subject_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    session_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    device_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    risk_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    correlation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    causation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(10), default="live")  # live|backfill
    __table_args__ = (
        Index("ix_biz_event_company_time", "company_id", "occurred_at"),
        Index("ix_biz_event_type_time", "type", "occurred_at"),
        Index("ix_biz_event_session", "session_id"),
        Index("ix_biz_event_subject", "subject_type", "subject_id"),
    )


class EventDeliveryRetry(IdMixin, Base):
    """SAM-125: a subscriber that failed on an event. BJ-33 retries these; the writer is never blocked."""
    __tablename__ = "event_delivery_retry"
    event_id: Mapped[str] = mapped_column(GUID, index=True)
    subscriber: Mapped[str] = mapped_column(String(40))
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    last_error: Mapped[str | None] = mapped_column(String(400), nullable=True)
    next_try_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class RiskScore(IdMixin, Base):
    """SAM-130: every score carries its reasons and the scorer version."""
    __tablename__ = "risk_score"
    scorer: Mapped[str] = mapped_column(String(24))
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[str] = mapped_column(String(40))
    score: Mapped[int] = mapped_column(Integer)
    band: Mapped[str] = mapped_column(String(10))
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    model_version: Mapped[str] = mapped_column(String(24))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (Index("ix_risk_score_subject", "subject_type", "subject_id", "at"),)


class Policy(Mixin, Base):
    """SAM-133: a named policy of one kind (approval, session, admin_change, alert). The active version is what the engine evaluates."""
    __tablename__ = "policy"
    kind: Mapped[str] = mapped_column(String(16), index=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(String(400), nullable=True)
    active_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PolicyVersion(Mixin, Base):
    __tablename__ = "policy_version"
    policy_id: Mapped[str] = fk("policy.id")
    n: Mapped[int] = mapped_column(Integer)
    body_json: Mapped[dict] = mapped_column(JSON)
    tests_json: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(12), default="draft")  # draft|active|superseded
    tests_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    __table_args__ = (Index("ux_policy_version", "policy_id", "n", unique=True),)


class PolicyDecision(IdMixin, Base):
    """SAM-136: why a decision came out the way it did, kept so the support desk and copilot can explain it later."""
    __tablename__ = "policy_decision"
    policy_id: Mapped[str] = mapped_column(GUID, index=True)
    policy_version: Mapped[int] = mapped_column(Integer)
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[str] = mapped_column(String(40))
    facts_hash: Mapped[str] = mapped_column(String(64))
    facts_json: Mapped[dict] = mapped_column(JSON, default=dict)
    decision: Mapped[str] = mapped_column(String(24))
    obligations_json: Mapped[list] = mapped_column(JSON, default=list)
    matched_rule: Mapped[str | None] = mapped_column(String(64), nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (Index("ix_policy_decision_subject", "subject_type", "subject_id"),)


class ConfigObject(Mixin, Base):
    """SAM-137: one configurable thing (a parameter, calendar, product, flag, campaign...). Its history is in config_version."""
    __tablename__ = "config_object"
    kind: Mapped[str] = mapped_column(String(24))
    key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    __table_args__ = (Index("ux_config_object", "kind", "key", unique=True),)


class ConfigVersion(Mixin, Base):
    __tablename__ = "config_version"
    object_id: Mapped[str] = fk("config_object.id")
    n: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(12), default="draft")  # draft|in_review|approved|scheduled|active|superseded|rolled_back
    body_json: Mapped[dict] = mapped_column(JSON)
    maker_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    checkers_json: Mapped[list] = mapped_column(JSON, default=list)
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    comment: Mapped[str | None] = mapped_column(String(300), nullable=True)
    __table_args__ = (Index("ux_config_version", "object_id", "n", unique=True),)


class ModelInventory(Mixin, Base):
    """SAM-132 and SAM-314: every scorer version and every agent, with owner, purpose, inputs and validation."""
    __tablename__ = "model_inventory"
    kind: Mapped[str] = mapped_column(String(12))  # scorer|agent|policy_engine
    key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    owner: Mapped[str] = mapped_column(String(80), default="Bank admin product team")
    purpose: Mapped[str] = mapped_column(String(300), default="")
    inputs_json: Mapped[list] = mapped_column(JSON, default=list)
    validated_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="approved")  # draft|approved|retired
    __table_args__ = (Index("ux_model_inventory", "kind", "key", "version", unique=True),)


class AuditSeal(IdMixin, Base):
    """SAM-331: a signed checkpoint over a range of audit entries. A seal links to the one before it, so removing a range is detectable."""
    __tablename__ = "audit_seal"
    from_seq: Mapped[int] = mapped_column(Integer)
    to_seq: Mapped[int] = mapped_column(Integer, index=True)
    entries: Mapped[int] = mapped_column(Integer)
    root_hash: Mapped[str] = mapped_column(String(64))
    prev_seal_hash: Mapped[str] = mapped_column(String(64))
    seal_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(String(64))
    sealed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    sealed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
