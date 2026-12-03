"""Digital onboarding and KYB (SPEC_BANK_ADMIN 3.1, SAM-141..154) and Customer 360 health (3.2)."""
from __future__ import annotations

from sqlalchemy import Index, Text  # noqa: F401

from app.models.base import *  # noqa: F403


class OnboardingCase(Mixin, Base):
    """SAM-142: every application, self-service or bank-started, is one case moving through the stage pipeline in onboarding/stages.yaml."""
    __tablename__ = "onboarding_case"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # the Prospect company created with the case (SAM-51)
    channel: Mapped[str] = mapped_column(String(8), default="self")  # self|bank
    reference: Mapped[str] = mapped_column(String(16), unique=True)
    stage: Mapped[str] = mapped_column(String(24), default="application")
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|blocked|declined|activated
    owner_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    segment: Mapped[str] = mapped_column(String(24), default="small_business")
    application_json: Mapped[dict] = mapped_column(JSON, default=dict)
    contact_verified_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {email: bool, phone: bool}
    access_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)  # sha256 of the applicant's access code (SAM-141)
    risk_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    risk_reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    waivers_json: Mapped[list] = mapped_column(JSON, default=list)  # [{stage, by, reason, at}]
    sla_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {stage: {started_at, paused_ms, paused_since, target_hours, breached_at}}
    next_step_text: Mapped[str | None] = mapped_column(String(300), nullable=True)  # plain words shown to the applicant (SAM-151)
    notes_json: Mapped[list] = mapped_column(JSON, default=list)  # internal only, never shown to the applicant
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OnboardingStageEvent(IdMixin, Base):
    __tablename__ = "onboarding_stage_event"
    case_id: Mapped[str] = fk("onboarding_case.id")
    stage: Mapped[str] = mapped_column(String(24))
    event: Mapped[str] = mapped_column(String(24))  # entered|completed|waived|blocked|unblocked|declined|reopened
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    actor_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)


class KybCheck(Mixin, Base):
    """One check of one type (registry, ownership, sanctions, tin) for a case. A new run adds a row; the latest per type counts."""
    __tablename__ = "kyb_check"
    case_id: Mapped[str] = fk("onboarding_case.id")
    type: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|passed|review|failed
    request_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class BeneficialOwner(Mixin, Base):
    """SAM-144: owners of 25% or more and one control person. Date of birth and ID number are encrypted at rest and shown masked."""
    __tablename__ = "beneficial_owner"
    case_id: Mapped[str] = fk("onboarding_case.id")
    name: Mapped[str] = mapped_column(String(160))
    dob_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    id_number_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    id_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="US")
    ownership_pct: Mapped[int] = mapped_column(Integer, default=0)
    is_control_person: Mapped[bool] = mapped_column(Boolean, default=False)


class SanctionsHit(Mixin, Base):
    __tablename__ = "sanctions_hit"
    case_id: Mapped[str] = fk("onboarding_case.id")
    party: Mapped[str] = mapped_column(String(160))
    party_role: Mapped[str] = mapped_column(String(16))  # business|trade_name|owner|control|signer
    list_entry: Mapped[str] = mapped_column(String(160))
    list_name: Mapped[str] = mapped_column(String(24), default="demo_sdn")
    score: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|cleared|confirmed
    disposition_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    disposition_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class OnboardingDocument(Mixin, Base):
    """SAM-148: one checklist item. The applicant sees the status and the reason a document was rejected."""
    __tablename__ = "onboarding_document"
    case_id: Mapped[str] = fk("onboarding_case.id")
    item: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(120))
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(10), default="requested")  # requested|uploaded|accepted|rejected|waived
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(160), nullable=True)
    extracted_json: Mapped[dict] = mapped_column(JSON, default=dict)
    flags_json: Mapped[list] = mapped_column(JSON, default=list)


class EsignEnvelope(Mixin, Base):
    """SAM-149: one envelope per signer set, from the simulated e-sign provider (FI-150)."""
    __tablename__ = "esign_envelope"
    case_id: Mapped[str] = fk("onboarding_case.id")
    provider_ref: Mapped[str] = mapped_column(String(32), unique=True)
    agreement: Mapped[str] = mapped_column(String(40))
    signers_json: Mapped[list] = mapped_column(JSON, default=list)  # [{name, email, status: sent|viewed|signed|declined, at}]
    status: Mapped[str] = mapped_column(String(10), default="sent")  # sent|viewed|signed|declined
    certificate_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ClientHealth(IdMixin, Base):
    """SAM-160: four parts, each 0-100 with reasons, computed nightly (BJ-36) and on demand. Shown to bank staff only."""
    __tablename__ = "client_health"
    company_id: Mapped[str] = mapped_column(GUID, index=True)
    as_of: Mapped[str] = mapped_column(String(10), index=True)
    adoption: Mapped[int] = mapped_column(Integer)
    usage: Mapped[int] = mapped_column(Integer)
    fraud_risk: Mapped[int] = mapped_column(Integer)
    attrition_risk: Mapped[int] = mapped_column(Integer)
    overall: Mapped[int] = mapped_column(Integer)
    reasons_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (Index("ux_client_health", "company_id", "as_of", unique=True),)


class NbpSuggestion(Mixin, Base):
    """SAM-161: a next-best-product suggestion with its reason and what happened to it."""
    __tablename__ = "nbp_suggestion"
    company_id: Mapped[str] = mapped_column(GUID, index=True)
    product_code: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|accepted|dismissed|enrolled
    outcome: Mapped[str | None] = mapped_column(String(200), nullable=True)
    __table_args__ = (Index("ux_nbp", "company_id", "product_code", unique=True),)
