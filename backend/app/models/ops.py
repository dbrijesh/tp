from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403

# ---- Approvals --------------------------------------------------------------------------------


class ApprovalRule(Mixin, Base):
    __tablename__ = "approval_rule"
    company_id: Mapped[str] = company_fk()
    object_type: Mapped[str] = mapped_column(String(24), default="payment")
    name: Mapped[str] = mapped_column(String(100), default="")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    conditions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    levels_json: Mapped[list] = mapped_column(JSON, default=list)  # [{"k":1,"users":[...],"roles":[...]}]
    ordered: Mapped[bool] = mapped_column(Boolean, default=True)
    separate_release: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    rule_version: Mapped[int] = mapped_column(Integer, default=1)


class ApprovalRequest(Mixin, Base):
    __tablename__ = "approval_request"
    company_id: Mapped[str] = company_fk()
    object_type: Mapped[str] = mapped_column(String(24))  # payment|payee|template|user_change|limit|pospay|import|transfer|bank
    object_id: Mapped[str] = mapped_column(GUID, index=True)
    rule_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    levels_json: Mapped[list] = mapped_column(JSON, default=list)
    current_level: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|approved|rejected|expired|cancelled
    summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    initiator_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_apprreq_company_status", "company_id", "status"),)


class ApprovalAction(IdMixin, Base):
    __tablename__ = "approval_action"
    request_id: Mapped[str] = mapped_column(GUID, ForeignKey("approval_request.id"), index=True)
    level: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(GUID)
    action: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    mfa_event_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    delegated_from: Mapped[str | None] = mapped_column(GUID, nullable=True)


class Delegation(Mixin, Base):
    __tablename__ = "delegation"
    company_id: Mapped[str] = company_fk()
    from_user_id: Mapped[str] = mapped_column(GUID, index=True)
    to_user_id: Mapped[str] = mapped_column(GUID, index=True)
    start: Mapped[str] = mapped_column(String(10))
    end: Mapped[str] = mapped_column(String(10))


# ---- Positive pay & checks --------------------------------------------------------------------


class CheckIssue(Mixin, Base):
    __tablename__ = "check_issue"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    check_number: Mapped[str] = mapped_column(String(12))
    amount: Mapped[Decimal] = mapped_column(Money)
    issue_date: Mapped[str] = mapped_column(String(10), index=True)
    payee_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    void: Mapped[bool] = mapped_column(Boolean, default=False)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), default="outstanding")  # outstanding|paid|void|stale|returned
    paid_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    source: Mapped[str] = mapped_column(String(12), default="manual")  # manual|file|portal|payment
    payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    arps_status: Mapped[str] = mapped_column(String(10), default="not_sent", server_default="not_sent")  # not_sent|sent|acked|correction
    arps_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    additional_payees: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")  # extra payee lines (NOTE-15)
    __table_args__ = (Index("ix_checkissue_acct_num", "account_id", "check_number"),)


class PresentedItem(Mixin, Base):
    __tablename__ = "presented_item"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    check_number: Mapped[str] = mapped_column(String(12))
    amount: Mapped[Decimal] = mapped_column(Money)
    presented_date: Mapped[str] = mapped_column(String(10), index=True)
    presentment: Mapped[int] = mapped_column(Integer, default=1)  # 1st / 2nd presentment (CDA)
    payee_name_ocr: Mapped[str | None] = mapped_column(String(120), nullable=True)
    image_front_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_back_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    channel: Mapped[str] = mapped_column(String(10), default="clearing")  # clearing|teller
    match_status: Mapped[str] = mapped_column(String(16), default="unmatched")
    check_issue_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class PPException(Mixin, Base):
    __tablename__ = "pp_exception"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    kind: Mapped[str] = mapped_column(String(8))  # check|ach
    presented_item_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    ach_entry_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    check_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    issued_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    payee_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    issued_payee_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    originator_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    originator_company_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    sec_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|paid|returned|defaulted
    decision_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decision_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decision_cutoff_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    return_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    exception_date: Mapped[str] = mapped_column(String(10), index=True)
    image_front_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_back_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    pending_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    trail_json: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")  # FI-136: every step from the host file to the final disposition, in order
    final_status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # paid|returned|defaulted|cleared once the bank confirms (FI-136)
    final_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_ppexc_company_status", "company_id", "status", "exception_date"),)


class AchFilterRule(Mixin, Base):
    __tablename__ = "ach_filter_rule"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    mode: Mapped[str] = mapped_column(String(12), default="allow_listed")  # block_all|allow_all|allow_listed
    direction: Mapped[str] = mapped_column(String(6), default="debit")  # debit|credit
    originator_company_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    originator_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    max_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    sec_codes: Mapped[list] = mapped_column(JSON, default=list)
    expires_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # NOTE-16/17: PEP+ authorization rules
    rule_type: Mapped[str] = mapped_column(String(10), default="any", server_default="any")  # single|threshold|any
    exact_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approval_status: Mapped[str] = mapped_column(String(10), default="approved", server_default="approved")  # draft|pending|approved|rejected (legacy rows are approved)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    sync_status: Mapped[str] = mapped_column(String(20), default="Not required", server_default="Not required")  # Pending sync|Sent|Synced|Rejected by PEP+|Expired|Not required
    sync_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expiry_alerted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    source: Mapped[str] = mapped_column(String(10), default="portal", server_default="portal")  # portal|PEP+ (FI-127: rules made or changed directly in PEP+)
    rule_ref: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)  # the reference both sides use to match a rule


class StopPayment(Mixin, Base):
    __tablename__ = "stop_payment"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    check_from: Mapped[str] = mapped_column(String(12))
    check_to: Mapped[str | None] = mapped_column(String(12), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    reason: Mapped[str] = mapped_column(String(120))
    duration_months: Mapped[int] = mapped_column(Integer, default=6)
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|cancelled|expired
    fee: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    # NOTE-01/02: stop type, optional match fields, host lifecycle, ACH stops
    kind: Mapped[str] = mapped_column(String(8), default="single", server_default="single")  # single|range|multi|ach
    payee: Mapped[str | None] = mapped_column(String(120), nullable=True)
    issue_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(12), nullable=True)  # lost|stolen|duplicate|disputed|other
    amount_tolerance: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    host_status: Mapped[str] = mapped_column(String(12), default="Active", server_default="Active")  # Pending|Active|Rejected|Expired|Released|Hit
    host_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)  # groups the lines of a multiple stop
    ach_company_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ach_from: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ach_to: Mapped[str | None] = mapped_column(String(10), nullable=True)
    hit_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


# ---- Liquidity ---------------------------------------------------------------------------------


class SweepStructure(Mixin, Base):
    __tablename__ = "sweep_structure"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    master_account_id: Mapped[str] = fk("account.id")
    structure_type: Mapped[str] = mapped_column(String(16), default="zba")  # zba|target|threshold|loan|investment
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SweepRule(Mixin, Base):
    __tablename__ = "sweep_rule"
    company_id: Mapped[str] = company_fk()
    structure_id: Mapped[str] = fk("sweep_structure.id")
    master_account_id: Mapped[str] = fk("account.id")
    sub_account_id: Mapped[str] = fk("account.id")
    type: Mapped[str] = mapped_column(String(16))  # zba|target|threshold|bidirectional|loan|investment
    target: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    threshold: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    direction: Mapped[str] = mapped_column(String(12), default="to_master")  # to_master|from_master|both
    schedule: Mapped[str] = mapped_column(String(12), default="eod")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SweepExecution(IdMixin, Base):
    __tablename__ = "sweep_execution"
    company_id: Mapped[str] = company_fk()
    rule_id: Mapped[str] = mapped_column(GUID, index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    from_account_id: Mapped[str] = mapped_column(GUID)
    to_account_id: Mapped[str] = mapped_column(GUID)
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    status: Mapped[str] = mapped_column(String(10), default="completed")
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ForecastEntry(Mixin, Base):
    __tablename__ = "forecast_entry"
    company_id: Mapped[str] = company_fk()
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    date: Mapped[str] = mapped_column(String(10), index=True)
    category: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(Money)
    source: Mapped[str] = mapped_column(String(10), default="manual")  # model|scheduled|manual
    description: Mapped[str | None] = mapped_column(String(160), nullable=True)
    scenario: Mapped[str | None] = mapped_column(String(40), nullable=True)


class CashAdjustment(Mixin, Base):
    __tablename__ = "cash_adjustment"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    business_date: Mapped[str] = mapped_column(String(10))
    label: Mapped[str] = mapped_column(String(80))
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")


# ---- Receivables, loans, cards -----------------------------------------------------------------


class LockboxBatch(Mixin, Base):
    __tablename__ = "lockbox_batch"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    lockbox_number: Mapped[str] = mapped_column(String(12))
    batch_date: Mapped[str] = mapped_column(String(10), index=True)
    batch_number: Mapped[str] = mapped_column(String(12))
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    exception_count: Mapped[int] = mapped_column(Integer, default=0)


class LockboxItem(Mixin, Base):
    __tablename__ = "lockbox_item"
    company_id: Mapped[str] = company_fk()
    batch_id: Mapped[str] = fk("lockbox_batch.id")
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    payer_name: Mapped[str] = mapped_column(String(120))
    check_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    invoice_numbers: Mapped[list] = mapped_column(JSON, default=list)
    remittance_status: Mapped[str] = mapped_column(String(14), default="matched")  # matched|unmatched|missing_remit
    decision: Mapped[str | None] = mapped_column(String(12), nullable=True)  # accept|reject|hold
    decision_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    image_front_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_back_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    remittance_image_key: Mapped[str | None] = mapped_column(String(80), nullable=True)


class RdcDeposit(Mixin, Base):
    __tablename__ = "rdc_deposit"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    deposit_date: Mapped[str] = mapped_column(String(10), index=True)
    total: Mapped[Decimal] = mapped_column(Money)
    item_count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(14), default="received")  # received|processing|accepted|rejected|car_lar_mismatch
    reference: Mapped[str] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)


class RdcItem(Mixin, Base):
    __tablename__ = "rdc_item"
    company_id: Mapped[str] = company_fk()
    deposit_id: Mapped[str] = fk("rdc_deposit.id")
    check_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    car_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    lar_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    micr: Mapped[str | None] = mapped_column(String(60), nullable=True)
    image_front_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_back_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), default="accepted")


class VirtualAccount(Mixin, Base):
    __tablename__ = "virtual_account"
    company_id: Mapped[str] = company_fk()
    parent_account_id: Mapped[str] = fk("account.id")
    virtual_number: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(String(16), default="collections")  # collections|payments_on_behalf
    reference: Mapped[str | None] = mapped_column(String(60), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")
    balance: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    received_ytd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))


class OpenInvoice(Mixin, Base):
    __tablename__ = "open_invoice"
    company_id: Mapped[str] = company_fk()
    invoice_number: Mapped[str] = mapped_column(String(40), index=True)
    customer_name: Mapped[str] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|matched|paid


class ReceivableMatch(Mixin, Base):
    __tablename__ = "receivable_match"
    company_id: Mapped[str] = company_fk()
    transaction_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    invoice_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    confidence: Mapped[int] = mapped_column(Integer, default=0)
    method: Mapped[str] = mapped_column(String(10), default="auto")  # auto|manual
    status: Mapped[str] = mapped_column(String(10), default="suggested")  # suggested|confirmed|rejected


class Loan(Mixin, Base):
    __tablename__ = "loan"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    loan_type: Mapped[str] = mapped_column(String(16))  # term|revolver|lc
    principal: Mapped[Decimal] = mapped_column(Money)
    original_principal: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    credit_limit: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    available_credit: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    rate: Mapped[Decimal] = mapped_column(Money)
    rate_index: Mapped[str] = mapped_column(String(24), default="SOFR + 2.25%")
    accrued_interest: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    maturity_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    next_due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    next_due_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")
    lc_beneficiary: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lc_expiry: Mapped[str | None] = mapped_column(String(10), nullable=True)
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)


class LoanSchedule(Base):
    __tablename__ = "loan_schedule"
    loan_id: Mapped[str] = mapped_column(GUID, ForeignKey("loan.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    due_date: Mapped[str] = mapped_column(String(10))
    principal: Mapped[Decimal] = mapped_column(Money)
    interest: Mapped[Decimal] = mapped_column(Money)
    balance: Mapped[Decimal] = mapped_column(Money)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)


class CardProgram(Mixin, Base):
    __tablename__ = "card_program"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    credit_limit: Mapped[Decimal] = mapped_column(Money)
    statement_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    spend_mtd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    payment_account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class Card(Mixin, Base):
    __tablename__ = "card"
    company_id: Mapped[str] = company_fk()
    program_id: Mapped[str] = fk("card_program.id")
    holder_name: Mapped[str] = mapped_column(String(100))
    last4: Mapped[str] = mapped_column(String(4))
    card_type: Mapped[str] = mapped_column(String(10), default="physical")  # physical|virtual
    status: Mapped[str] = mapped_column(String(12), default="active")  # requested|active|suspended|closed
    credit_limit: Mapped[Decimal] = mapped_column(Money)
    spend_mtd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    mcc_blocks: Mapped[list] = mapped_column(JSON, default=list)
    single_use: Mapped[bool] = mapped_column(Boolean, default=False)
    expires: Mapped[str | None] = mapped_column(String(7), nullable=True)
    pending_limit: Mapped[Decimal | None] = mapped_column(Money, nullable=True)


class CardTransaction(IdMixin, Base):
    __tablename__ = "card_transaction"
    company_id: Mapped[str] = company_fk()
    card_id: Mapped[str] = fk("card.id")
    at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    merchant: Mapped[str] = mapped_column(String(120))
    mcc: Mapped[str] = mapped_column(String(4))
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    status: Mapped[str] = mapped_column(String(10), default="posted")  # authorized|posted|declined
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
