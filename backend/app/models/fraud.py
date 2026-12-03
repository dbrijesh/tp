from __future__ import annotations

from app.models.base import *  # noqa: F403


class RiskAssessment(IdMixin, Base):
    __tablename__ = "risk_assessment"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    object_type: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[str] = mapped_column(GUID, index=True)
    score: Mapped[int] = mapped_column(Integer)
    band: Mapped[str] = mapped_column(String(10))
    factors_json: Mapped[list] = mapped_column(JSON, default=list)
    ml_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(24), nullable=True)
    rules_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)


class FraudRule(Mixin, Base):
    __tablename__ = "fraud_rule"
    code: Mapped[str] = mapped_column(String(32), index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # null = bank-wide
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    conditions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    weight: Mapped[int] = mapped_column(Integer, default=100)
    action: Mapped[str] = mapped_column(String(16), default="score")  # score|hold|block|callback
    rule_version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # draft|pending_review|active


class FraudCase(Mixin, Base):
    __tablename__ = "fraud_case"
    company_id: Mapped[str] = company_fk()
    case_number: Mapped[str] = mapped_column(String(20))
    type: Mapped[str] = mapped_column(String(20))  # bec|account_takeover|check_fraud|ach_fraud|insider|mule
    severity: Mapped[str] = mapped_column(String(8), default="medium")
    status: Mapped[str] = mapped_column(String(18), default="open")
    assignee_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    loss_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    recovered_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="analyst")  # hold|positive_pay|client|analyst|scenario
    scenario: Mapped[str | None] = mapped_column(String(40), nullable=True)
    callback_status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # pending|confirmed|not_confirmed


class FraudCaseLink(Base):
    __tablename__ = "fraud_case_link"
    case_id: Mapped[str] = mapped_column(GUID, ForeignKey("fraud_case.id"), primary_key=True)
    object_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    object_id: Mapped[str] = mapped_column(GUID, primary_key=True)


class FraudCaseNote(Mixin, Base):
    __tablename__ = "fraud_case_note"
    case_id: Mapped[str] = fk("fraud_case.id")
    author_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    author_type: Mapped[str] = mapped_column(String(8), default="bank")
    body: Mapped[str] = mapped_column(Text)
    internal: Mapped[bool] = mapped_column(Boolean, default=True)


class SanctionsListEntry(IdMixin, Base):
    __tablename__ = "sanctions_list_entry"
    list_name: Mapped[str] = mapped_column(String(16))  # OFAC|EU|UN|UK
    name: Mapped[str] = mapped_column(String(160), index=True)
    aliases_json: Mapped[list] = mapped_column(JSON, default=list)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    dob: Mapped[str | None] = mapped_column(String(10), nullable=True)
    type: Mapped[str] = mapped_column(String(12), default="entity")  # person|entity|vessel|bank


class ScreeningHit(Mixin, Base):
    __tablename__ = "screening_hit"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    object_type: Mapped[str] = mapped_column(String(16))  # payee|payment|remittance
    object_id: Mapped[str] = mapped_column(GUID, index=True)
    matched_text: Mapped[str] = mapped_column(String(200))
    party_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    entry_id: Mapped[str] = mapped_column(GUID)
    entry_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    list_name: Mapped[str | None] = mapped_column(String(16), nullable=True)
    score: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|true_positive|false_positive
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    whitelisted: Mapped[bool] = mapped_column(Boolean, default=False)


class WatchlistAccount(Mixin, Base):
    __tablename__ = "watchlist_account"
    list_type: Mapped[str] = mapped_column(String(10), default="mule")
    account_number_hash: Mapped[str] = mapped_column(String(64), index=True)
    last4: Mapped[str] = mapped_column(String(4))
    routing_or_bic: Mapped[str | None] = mapped_column(String(34), nullable=True)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)


class SanctionsWhitelist(Mixin, Base):
    __tablename__ = "sanctions_whitelist"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    entry_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)


class CountryRisk(Base):
    __tablename__ = "country_risk"
    country: Mapped[str] = mapped_column(String(2), primary_key=True)
    risk_level: Mapped[str] = mapped_column(String(12), default="standard")  # standard|elevated|high|sanctioned|embargoed
    note: Mapped[str | None] = mapped_column(String(160), nullable=True)
