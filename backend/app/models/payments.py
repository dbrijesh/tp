from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from app.models.base import *  # noqa: F403


class Payee(Mixin, Base):
    __tablename__ = "payee"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(140), index=True)
    type: Mapped[str] = mapped_column(String(10), default="business")  # business|consumer
    address_json: Mapped[dict] = mapped_column(JSON, default=dict)
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # pending_approval|active|suspended|deleted
    cool_off_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    verification_json: Mapped[dict] = mapped_column(JSON, default=dict)
    default_rail: Mapped[str | None] = mapped_column(String(16), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="US")
    code: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)  # NOTE-29 user-defined recipient code, unique per company
    short_name: Mapped[str | None] = mapped_column(String(30), nullable=True)
    screening_status: Mapped[str] = mapped_column(String(12), default="clear")  # clear|hit|whitelisted
    last_paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    pending_change_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class PayeeAccount(Mixin, Base):
    __tablename__ = "payee_account"
    company_id: Mapped[str] = company_fk()
    payee_id: Mapped[str] = fk("payee.id")
    rail_set: Mapped[list] = mapped_column(JSON, default=list)
    account_number_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    last4: Mapped[str] = mapped_column(String(4), default="")
    routing_number: Mapped[str | None] = mapped_column(String(9), nullable=True)
    bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    local_clearing_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bank_country: Mapped[str] = mapped_column(String(2), default="US")
    intermediary_bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    account_type: Mapped[str] = mapped_column(String(10), default="checking")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # NOTE-18/29/34: recipient account status, prenote tracking, allowed SEC codes, hub sync
    status: Mapped[str] = mapped_column(String(14), default="active", server_default="active")  # active|hold|prenote|prenote_failed
    prenote_payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    prenote_sent_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    prenote_matures_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    prenote_return_code: Mapped[str | None] = mapped_column(String(6), nullable=True)
    sec_codes_json: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    default_sec: Mapped[str | None] = mapped_column(String(4), nullable=True)
    hub_sync_status: Mapped[str] = mapped_column(String(16), default="Not required", server_default="Not required")  # Pending sync|Sent|Synced|Rejected|Not required


class ApprovedBank(Mixin, Base):
    __tablename__ = "approved_bank"
    company_id: Mapped[str] = company_fk()
    bank_identifier: Mapped[str] = mapped_column(String(34))
    identifier_type: Mapped[str] = mapped_column(String(4))  # aba|bic
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # pending|active|rejected
    __table_args__ = (UniqueConstraint("company_id", "bank_identifier", name="uq_approved_bank"),)


class BankDirectory(Base):
    __tablename__ = "bank_directory"
    identifier: Mapped[str] = mapped_column(String(34), primary_key=True)
    type: Mapped[str] = mapped_column(String(4), primary_key=True)  # aba|bic
    name: Mapped[str] = mapped_column(String(120), index=True)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(60), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="US")
    ach_participant: Mapped[bool] = mapped_column(Boolean, default=False)
    wire_participant: Mapped[bool] = mapped_column(Boolean, default=False)
    rtp_participant: Mapped[bool] = mapped_column(Boolean, default=False)
    fednow_participant: Mapped[bool] = mapped_column(Boolean, default=False)


class Payment(Mixin, Base):
    __tablename__ = "payment"
    company_id: Mapped[str] = company_fk()
    reference: Mapped[str] = mapped_column(String(24), index=True)
    customer_reference: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rail: Mapped[str] = mapped_column(String(20))  # book|ach_credit|ach_debit|wire_domestic|wire_intl|instant|check|card
    payment_type: Mapped[str] = mapped_column(String(32))
    payment_subtype: Mapped[str | None] = mapped_column(String(40), nullable=True)
    entry_mode: Mapped[str] = mapped_column(String(16), default="single")  # single|template|template_group|batch|import|recurring|api|ai_draft
    sec_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    same_day_ach: Mapped[bool] = mapped_column(Boolean, default=False)
    addenda_type: Mapped[str | None] = mapped_column(String(12), nullable=True)
    is_prenote: Mapped[bool] = mapped_column(Boolean, default=False)
    debit_account_id: Mapped[str | None] = mapped_column(GUID, ForeignKey("account.id"), nullable=True, index=True)
    credit_account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)  # internal / book / loan target
    payee_id: Mapped[str | None] = mapped_column(GUID, ForeignKey("payee.id"), nullable=True, index=True)
    payee_account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    one_time_payee_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    payee_name: Mapped[str | None] = mapped_column(String(140), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    debit_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    debit_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    base_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    fx_deal_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    fx_rate: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    value_date: Mapped[str] = mapped_column(String(10))
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    settlement_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    purpose_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    remittance_text: Mapped[str | None] = mapped_column(String(400), nullable=True)
    charges: Mapped[str | None] = mapped_column(String(3), nullable=True)  # OUR|SHA|BEN
    status: Mapped[str] = mapped_column(String(24))
    status_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    direction: Mapped[str] = mapped_column(String(3), default="OUT")  # OUT|IN
    batch_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    template_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    template_group_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    recurring_series_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    file_import_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    risk_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_band: Mapped[str | None] = mapped_column(String(10), nullable=True)
    risk_factors_json: Mapped[list] = mapped_column(JSON, default=list)
    iso_message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    uetr: Mapped[str | None] = mapped_column(String(36), nullable=True)
    imad: Mapped[str | None] = mapped_column(String(28), nullable=True)
    omad: Mapped[str | None] = mapped_column(String(28), nullable=True)
    trace_number: Mapped[str | None] = mapped_column(String(15), nullable=True)
    ach_batch_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    ach_entry_desc: Mapped[str | None] = mapped_column(String(10), nullable=True)
    e2e_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fees_json: Mapped[dict] = mapped_column(JSON, default=dict)
    fee_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    return_code: Mapped[str | None] = mapped_column(String(6), nullable=True)
    noc_code: Mapped[str | None] = mapped_column(String(6), nullable=True)
    reject_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    format_error_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    hold_type: Mapped[str | None] = mapped_column(String(12), nullable=True)  # fraud|sanctions|funds|callback
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    international: Mapped[bool] = mapped_column(Boolean, default=False)
    is_b2c: Mapped[bool] = mapped_column(Boolean, default=False)
    dc: Mapped[str] = mapped_column(String(1), default="C")  # for ACH: credit(C)/debit(D) of beneficiary
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    fraud_case_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    duplicate_override_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approvals_done: Mapped[int] = mapped_column(Integer, default=0)
    approvals_required: Mapped[int] = mapped_column(Integer, default=0)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    transmitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    returned_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    released_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    api_client: Mapped[str | None] = mapped_column(String(40), nullable=True)
    behaviour_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attachments_json: Mapped[list] = mapped_column(JSON, default=list)
    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_payment_ref"),
        Index("ix_pay_company_status", "company_id", "status", "value_date"),
        Index("ix_pay_company_rail", "company_id", "rail", "payment_type", "payment_subtype", "value_date"),
        Index("ix_pay_company_debit", "company_id", "debit_account_id", "value_date"),
        Index("ix_pay_company_payee", "company_id", "payee_id"),
        Index("ix_pay_company_created", "company_id", "created_at"),
        Index("ix_pay_company_sec", "company_id", "sec_code"),
        Index("ix_pay_uetr", "uetr"),
        Index("ix_pay_trace", "trace_number"),
    )


class PaymentAddenda(Base):
    __tablename__ = "payment_addenda"
    payment_id: Mapped[str] = mapped_column(GUID, ForeignKey("payment.id"), primary_key=True)
    type: Mapped[str] = mapped_column(String(8), primary_key=True)  # TXP|DED|CTX|PPD+
    fields_json: Mapped[dict] = mapped_column(JSON, default=dict)


class PaymentEvent(IdMixin, Base):
    __tablename__ = "payment_event"
    payment_id: Mapped[str] = mapped_column(GUID, ForeignKey("payment.id"), index=True)
    company_id: Mapped[str] = company_fk()
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)


class PaymentBatch(Mixin, Base):
    __tablename__ = "payment_batch"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    rail: Mapped[str] = mapped_column(String(20))
    type: Mapped[str] = mapped_column(String(32))
    count: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    status: Mapped[str] = mapped_column(String(24), default="DRAFT")
    batch_number: Mapped[str | None] = mapped_column(String(12), nullable=True)


class PaymentTemplate(Mixin, Base):
    __tablename__ = "payment_template"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    template_type: Mapped[str] = mapped_column(String(24))  # wire_domestic|wire_intl|ach_ccd|ach_ppd|ach_ctx|ach_iat|tax|child_support|rtp|fednow
    rail: Mapped[str] = mapped_column(String(20))
    payment_type: Mapped[str] = mapped_column(String(32))
    payment_subtype: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sec_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="repetitive")  # repetitive|semi_repetitive
    editable_fields: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="active")  # pending_approval|active|suspended
    debit_account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    payee_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="payment")  # payment|transfer


class TemplateGroup(Mixin, Base):
    __tablename__ = "template_group"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    group_type: Mapped[str] = mapped_column(String(16), default="general", server_default="general")  # NOTE-35


class TemplateGroupMember(Base):
    __tablename__ = "template_group_member"
    group_id: Mapped[str] = mapped_column(GUID, ForeignKey("template_group.id"), primary_key=True)
    template_id: Mapped[str] = mapped_column(GUID, ForeignKey("payment_template.id"), primary_key=True, index=True)


class RecurringSeries(Mixin, Base):
    __tablename__ = "recurring_series"
    company_id: Mapped[str] = company_fk()
    kind: Mapped[str] = mapped_column(String(10), default="payment")  # payment|transfer
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    schedule_json: Mapped[dict] = mapped_column(JSON, default=dict)
    end_rule_json: Mapped[dict] = mapped_column(JSON, default=dict)
    next_run_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active|paused|ended
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    template_payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    generated_count: Mapped[int] = mapped_column(Integer, default=0)
    lead_days: Mapped[int] = mapped_column(Integer, default=3)


class FileImport(Mixin, Base):
    __tablename__ = "file_import"
    company_id: Mapped[str] = company_fk()
    kind: Mapped[str] = mapped_column(String(16), default="payments")  # payments|payees|positive_pay|invoices
    format: Mapped[str] = mapped_column(String(16))  # nacha|csv|pain001|fixed
    filename: Mapped[str] = mapped_column(String(120))
    file_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="received")  # received|validating|validated|submitted|rejected|partially_rejected
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_ok: Mapped[int] = mapped_column(Integer, default=0)
    rows_error: Mapped[int] = mapped_column(Integer, default=0)
    profile_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    errors_json: Mapped[list] = mapped_column(JSON, default=list)
    rows_json: Mapped[list] = mapped_column(JSON, default=list)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    debit_account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class ImportProfile(Mixin, Base):
    __tablename__ = "import_profile"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(80))
    format: Mapped[str] = mapped_column(String(16), default="csv")
    mapping_json: Mapped[dict] = mapped_column(JSON, default=dict)
    target: Mapped[str] = mapped_column(String(16), default="payments")  # payments|check_issues


class FxQuote(IdMixin, Base):
    __tablename__ = "fx_quote"
    company_id: Mapped[str] = company_fk()
    pair: Mapped[str] = mapped_column(String(7))
    side: Mapped[str] = mapped_column(String(4), default="SELL")
    buy_currency: Mapped[str] = mapped_column(String(3))
    sell_currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Money)
    rate: Mapped[Decimal] = mapped_column(Money)
    mid_rate: Mapped[Decimal] = mapped_column(Money)
    spread_bps: Mapped[Decimal] = mapped_column(Money)
    converted_amount: Mapped[Decimal] = mapped_column(Money)
    tenor: Mapped[str] = mapped_column(String(8), default="SPOT")
    value_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class FxDeal(Mixin, Base):
    __tablename__ = "fx_deal"
    company_id: Mapped[str] = company_fk()
    deal_reference: Mapped[str] = mapped_column(String(20))
    quote_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    pair: Mapped[str] = mapped_column(String(7))
    buy_currency: Mapped[str] = mapped_column(String(3))
    sell_currency: Mapped[str] = mapped_column(String(3))
    buy_amount: Mapped[Decimal] = mapped_column(Money)
    sell_amount: Mapped[Decimal] = mapped_column(Money)
    rate: Mapped[Decimal] = mapped_column(Money)
    tenor: Mapped[str] = mapped_column(String(8), default="SPOT")
    trade_date: Mapped[str] = mapped_column(String(10))
    value_date: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|utilised|matured|cancelled
    utilised_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))


class RfpRequest(Mixin, Base):
    __tablename__ = "rfp_request"
    company_id: Mapped[str] = company_fk()
    direction: Mapped[str] = mapped_column(String(3))  # IN|OUT
    network: Mapped[str] = mapped_column(String(8), default="RTP")
    counterparty_name: Mapped[str] = mapped_column(String(120))
    counterparty_account_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    message: Mapped[str | None] = mapped_column(String(200), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|paid|declined|expired|cancelled
    payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(40), nullable=True)
    details_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # counterparty routing/account for paying an inbound RfP


class FeeSchedule(Mixin, Base):
    __tablename__ = "fee_schedule"
    tier: Mapped[str] = mapped_column(String(16), default="standard")
    rail: Mapped[str] = mapped_column(String(20))
    product: Mapped[str] = mapped_column(String(32), default="*")
    fee: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    description: Mapped[str | None] = mapped_column(String(120), nullable=True)


class GpiEvent(IdMixin, Base):
    __tablename__ = "gpi_event"
    payment_id: Mapped[str] = mapped_column(GUID, ForeignKey("payment.id"), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    hop: Mapped[int] = mapped_column(Integer, default=0)
    bank_name: Mapped[str] = mapped_column(String(120))
    bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    status: Mapped[str] = mapped_column(String(8))  # ACSP|ACCC|RJCT
    fee_deducted: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
