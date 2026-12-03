from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from app.models.base import *  # noqa: F403


class Account(Mixin, Base):
    __tablename__ = "account"
    company_id: Mapped[str] = company_fk()
    legal_entity_id: Mapped[str] = fk("legal_entity.id")
    bank_name: Mapped[str] = mapped_column(String(120), default="Demo Bank")
    is_external: Mapped[bool] = mapped_column(Boolean, default=False)
    account_number_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_number_last4: Mapped[str] = mapped_column(String(4), index=True)
    routing_number: Mapped[str | None] = mapped_column(String(9), nullable=True)
    bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    account_type: Mapped[str] = mapped_column(String(32), index=True)   # category key from ACCT-16
    account_subtype: Mapped[str] = mapped_column(String(48), index=True)
    role: Mapped[str] = mapped_column(String(12), default="standalone")  # master|sub|standalone
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    country: Mapped[str] = mapped_column(String(2), default="US")
    nickname: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|dormant|frozen|closed|pending_open
    opened_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_activity_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    interest_rate: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    interest_bearing: Mapped[bool] = mapped_column(Boolean, default=False)
    overdraft_limit: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    target_balance: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    parent_account_id: Mapped[str | None] = mapped_column(GUID, ForeignKey("account.id"), nullable=True, index=True)
    cda_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    services_json: Mapped[list] = mapped_column(JSON, default=list)  # positive_pay, ach_filter, sweeps, lockbox, rdc, ...
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    branch: Mapped[str | None] = mapped_column(String(60), nullable=True)
    source_format: Mapped[str] = mapped_column(String(12), default="core")  # core|bai2|mt940|mt942|camt052|camt053
    last_refreshed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    multi_currency_parent: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (
        Index("ix_account_company_type", "company_id", "account_type", "account_subtype"),
        Index("ix_account_company_ccy", "company_id", "currency"),
        Index("ix_account_company_entity", "company_id", "legal_entity_id"),
    )


class AccountBalance(Base):
    """Current (latest) balances per account. BAI2 codes documented in app.core.registries.BALANCE_TYPES."""
    __tablename__ = "account_balance"
    account_id: Mapped[str] = mapped_column(GUID, ForeignKey("account.id"), primary_key=True)
    company_id: Mapped[str] = company_fk()
    opening_ledger: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    closing_ledger: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    current_ledger: Mapped[Decimal] = mapped_column(Money, default=Decimal(0), index=True)
    current_available: Mapped[Decimal] = mapped_column(Money, default=Decimal(0), index=True)
    collected: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    opening_available: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    closing_available: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    float_1day: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    float_2plus: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    total_float: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    hold_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    interest_accrued: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    avg_ledger_mtd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    avg_collected_mtd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    avg_ledger_ytd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    avg_collected_ytd: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    cda_first_presentment: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    cda_second_presentment: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    cda_total_presentment: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    cda_funding_requirement: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    base_current_ledger: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    base_current_available: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    as_of: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    prior_day_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    source: Mapped[str] = mapped_column(String(12), default="core")


class AccountGroup(Mixin, Base):
    __tablename__ = "account_group"
    company_id: Mapped[str] = company_fk()
    owner_user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    shared: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AccountGroupMember(Base):
    __tablename__ = "account_group_member"
    group_id: Mapped[str] = mapped_column(GUID, ForeignKey("account_group.id"), primary_key=True)
    account_id: Mapped[str] = mapped_column(GUID, ForeignKey("account.id"), primary_key=True, index=True)


class Book(Mixin, Base):
    __tablename__ = "book"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    base_currency: Mapped[str] = mapped_column(String(3), default="USD")
    access_user_ids: Mapped[list] = mapped_column(JSON, default=list)


class BookAccount(Base):
    __tablename__ = "book_account"
    book_id: Mapped[str] = mapped_column(GUID, ForeignKey("book.id"), primary_key=True)
    account_id: Mapped[str] = mapped_column(GUID, ForeignKey("account.id"), primary_key=True, index=True)


class AccountNickname(Base):
    __tablename__ = "account_nickname"
    account_id: Mapped[str] = mapped_column(GUID, ForeignKey("account.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    nickname: Mapped[str] = mapped_column(String(80))


class BalanceSnapshot(Base):
    __tablename__ = "balance_snapshot"
    account_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    as_of: Mapped[str] = mapped_column(String(10), primary_key=True)  # business date
    balance_type_code: Mapped[str] = mapped_column(String(4), primary_key=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    source: Mapped[str] = mapped_column(String(12), default="core")


class Transaction(IdMixin, Base):
    __tablename__ = "transaction"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    posted_date: Mapped[str] = mapped_column(String(10))
    value_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    report_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    expected_post_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # intraday time
    status: Mapped[str] = mapped_column(String(10), default="posted")  # pending|posted|memo|reversed|returned|held|float|rejected
    dc: Mapped[str] = mapped_column(String(1))  # D|C
    amount: Mapped[Decimal] = mapped_column(Money)  # always positive
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    base_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    bai_type_code: Mapped[str] = mapped_column(String(4))
    bai_group: Mapped[str | None] = mapped_column(String(16), nullable=True)
    category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rail: Mapped[str] = mapped_column(String(16))  # book|internal|ach|wire|intl_wire|rtp|fednow|check_paid|check_deposit|rdc|branch_deposit|cash|atm|lockbox|card|loan|sweep|interest|fee|fx|adjustment|return|zba
    rail_subtype: Mapped[str | None] = mapped_column(String(24), nullable=True)  # SEC code, wire type, instant type
    sec_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    addenda_type: Mapped[str | None] = mapped_column(String(12), nullable=True)
    same_day: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(String(240), default="")
    remittance_text: Mapped[str | None] = mapped_column(String(400), nullable=True)
    addenda_text: Mapped[str | None] = mapped_column(String(400), nullable=True)
    bank_ref: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    customer_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    end_to_end_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    uetr: Mapped[str | None] = mapped_column(String(36), nullable=True)
    imad: Mapped[str | None] = mapped_column(String(28), nullable=True)
    omad: Mapped[str | None] = mapped_column(String(28), nullable=True)
    trace_number: Mapped[str | None] = mapped_column(String(15), nullable=True)
    ach_company_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ach_company_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ach_entry_desc: Mapped[str | None] = mapped_column(String(10), nullable=True)
    batch_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lockbox_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    deposit_ticket: Mapped[str | None] = mapped_column(String(16), nullable=True)
    check_number: Mapped[str | None] = mapped_column(String(12), nullable=True)
    check_issue_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    check_paid_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    pp_status: Mapped[str | None] = mapped_column(String(20), nullable=True)  # matched|exception_paid|exception_returned
    stop_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    image_front_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_back_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    counterparty_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    counterparty_account_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    counterparty_bank: Mapped[str | None] = mapped_column(String(40), nullable=True)
    counterparty_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    ultimate_party: Mapped[str | None] = mapped_column(String(120), nullable=True)
    related_payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    originated_in_portal: Mapped[bool] = mapped_column(Boolean, default=False)
    initiated_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    template_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    recurring_series_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    origination_channel: Mapped[str | None] = mapped_column(String(12), nullable=True)  # portal|import|api|template|recurring
    reconciled: Mapped[bool] = mapped_column(Boolean, default=False)
    matched_invoice: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dispute_open: Mapped[bool] = mapped_column(Boolean, default=False)
    has_note: Mapped[bool] = mapped_column(Boolean, default=False)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    risk_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fraud_case_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    source_format: Mapped[str] = mapped_column(String(12), default="core")
    file_received_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    float_days: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (
        Index("ix_txn_company_posted", "company_id", "posted_date", "id"),
        Index("ix_txn_account_posted", "account_id", "posted_date", "id"),
        Index("ix_txn_company_value", "company_id", "value_date"),
        Index("ix_txn_company_bai", "company_id", "bai_type_code", "posted_date"),
        Index("ix_txn_company_rail", "company_id", "rail", "posted_date"),
        Index("ix_txn_company_amount", "company_id", "amount"),
        Index("ix_txn_account_check", "account_id", "check_number"),
        Index("ix_txn_company_status", "company_id", "status", "posted_date"),
        Index("ix_txn_company_recon", "company_id", "reconciled", "posted_date"),
    )


class TransactionTag(Base):
    __tablename__ = "transaction_tag"
    transaction_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    tag: Mapped[str] = mapped_column(String(40), primary_key=True, index=True)
    company_id: Mapped[str] = mapped_column(GUID, index=True)


class TransactionNote(Mixin, Base):
    __tablename__ = "transaction_note"
    company_id: Mapped[str] = company_fk()
    transaction_id: Mapped[str] = mapped_column(GUID, index=True)
    author_id: Mapped[str] = mapped_column(GUID)
    body: Mapped[str] = mapped_column(Text)


class SavedSearch(Mixin, Base):
    __tablename__ = "saved_search"
    company_id: Mapped[str] = company_fk()
    owner_user_id: Mapped[str] = mapped_column(GUID, index=True)
    screen: Mapped[str] = mapped_column(String(32))  # transactions|payments|positive_pay|...
    name: Mapped[str] = mapped_column(String(100))
    filters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    schedule_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class SavedView(Mixin, Base):
    """Named view / column layout per user per screen (TXN-07, ACCT-18, TXN-12, PAY-25)."""
    __tablename__ = "saved_view"
    company_id: Mapped[str] = company_fk()
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    screen: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("user_id", "screen", "name", name="uq_saved_view"),)


class Statement(IdMixin, Base):
    __tablename__ = "statement"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = fk("account.id")
    period_start: Mapped[str] = mapped_column(String(10))
    period_end: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(12), default="monthly")  # monthly|analysis
    opening_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    closing_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    file_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (Index("ix_statement_acct_period", "account_id", "period_end"),)
