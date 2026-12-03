"""Client and staff identity, phase 28 (SPEC_BANK_ADMIN 4.1, 4.2): passkeys, push approvals, step-ups, self-service recovery, staff attributes, elevations and access flags."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class Authenticator(Mixin, Base):
    """SAM-188/189/192: one passkey or one paired push device. The public key is all we keep; the private key never leaves the authenticator."""
    __tablename__ = "authenticator"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(8))  # passkey|push
    platform: Mapped[str] = mapped_column(String(10), default="platform")  # platform|roaming (passkeys)
    label: Mapped[str] = mapped_column(String(80))
    public_key_pem: Mapped[str] = mapped_column(Text)
    device_id: Mapped[str | None] = mapped_column(GUID, nullable=True)  # SAM-192: the trusted device this one is bound to
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class PushChallenge(Mixin, Base):
    """SAM-189: a push approval. The portal shows `number`; the authenticator shows three numbers and the user picks the one on screen. `payload_json` carries what is being signed."""
    __tablename__ = "push_challenge"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    session_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    purpose: Mapped[str] = mapped_column(String(30))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    number: Mapped[int] = mapped_column(Integer)
    decoys_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|approved|denied|expired|mismatch
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    answered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    authenticator_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class StepUp(IdMixin, Base):
    """SAM-193: a session proved itself again with a passkey or a push approval. Valid for a short time."""
    __tablename__ = "step_up"
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    method: Mapped[str] = mapped_column(String(20))  # passkey|push_number_match
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class AuthDecision(IdMixin, Base):
    """SAM-193/198: every adaptive authentication answer with its reasons, so staff can show a user's authentication history."""
    __tablename__ = "auth_decision"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    session_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(30))
    decision: Mapped[str] = mapped_column(String(16))  # allow|step_up_passkey|step_up_push|block|hold
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    facts_json: Mapped[dict] = mapped_column(JSON, default=dict)


class RecoveryAttempt(Mixin, Base):
    """SAM-195/196: a self-service unlock or reset. Evidence is kept for the support desk when it fails."""
    __tablename__ = "recovery_attempt"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(12), default="started", index=True)  # started|verified|enroll|done|failed|escalated
    steps_json: Mapped[dict] = mapped_column(JSON, default=dict)
    failure: Mapped[str | None] = mapped_column(String(200), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    enroll_token: Mapped[str | None] = mapped_column(String(64), nullable=True)


class StaffAttribute(Mixin, Base):
    """ENT-30: the attributes a staff member carries. Grants can test them (ENT-32)."""
    __tablename__ = "staff_attribute"
    user_id: Mapped[str] = mapped_column(GUID, unique=True, index=True)
    region: Mapped[str | None] = mapped_column(String(20), nullable=True)
    segment: Mapped[str | None] = mapped_column(String(30), nullable=True)
    institution: Mapped[str | None] = mapped_column(String(40), nullable=True)
    team: Mapped[str | None] = mapped_column(String(40), nullable=True)
    clearance: Mapped[int] = mapped_column(Integer, default=1)
    employment_status: Mapped[str] = mapped_column(String(12), default="active")  # active|leave|terminated
    on_shift: Mapped[bool] = mapped_column(Boolean, default=True)
    device_managed: Mapped[bool] = mapped_column(Boolean, default=True)
    network_zone: Mapped[str] = mapped_column(String(10), default="bank")  # bank|vpn|external
    training_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"aml": "2027-03-01"} expiry per certification
    job_profile: Mapped[str | None] = mapped_column(String(40), nullable=True)
    manager_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class ElevationRequest(Mixin, Base):
    """SAM-206: a time-boxed elevated staff role for one company, with reason and case number. Expires on its own."""
    __tablename__ = "elevation_request"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    role: Mapped[str] = mapped_column(String(32))
    scope_company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reason: Mapped[str] = mapped_column(String(300))
    case_no: Mapped[str] = mapped_column(String(40))
    minutes: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|active|rejected|expired|ended
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    policy_reasons_json: Mapped[list] = mapped_column(JSON, default=list)


class AccessFlag(Mixin, Base):
    """SAM-204/205: one finding of the nightly access scan, shown to the manager as a certification line."""
    __tablename__ = "access_flag"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    kind: Mapped[str] = mapped_column(String(12))  # orphaned|dormant|excess|toxic|training
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open|claimed|certified|revoked|auto_disabled
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    escalated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_access_flag_user_kind", "user_id", "kind"),)


class IdentitySetting(Mixin, Base):
    """Small switches such as the hardware token sunset date (SAM-191). Changes are audited."""
    __tablename__ = "identity_setting"
    key: Mapped[str] = mapped_column(String(60), unique=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
