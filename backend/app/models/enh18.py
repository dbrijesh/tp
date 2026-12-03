"""Field-note gap tables (SPEC_ENHANCEMENTS 2, 10): import and export profile designer, import history."""
from __future__ import annotations

from sqlalchemy import Index, Text  # noqa: F401

from app.models.base import *  # noqa: F403


class ProfileV2(Mixin, Base):
    """NOTE-24/26/28: import and export profiles. `kind` is import|export; `profile_type` says what it produces (wire_standard, ach_user, transfer, ...)."""
    __tablename__ = "profile_v2"
    company_id: Mapped[str] = company_fk()
    kind: Mapped[str] = mapped_column(String(8), default="import")  # import|export
    profile_type: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(240), nullable=True)
    visibility: Mapped[str] = mapped_column(String(8), default="private")  # public|private
    owner_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    format: Mapped[str] = mapped_column(String(12), default="delimited")  # delimited|fixed|excel|pain001|nacha|bai2
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)  # delimiter, qualifier, header_rows, trailer_rows, date_format, amount_format, encoding, widths, batch rules
    mapping_json: Mapped[dict] = mapped_column(JSON, default=dict)  # target field -> {"column": name|index, "default": x, "transforms": [...]} (import) | columns list (export)
    validation_mode: Mapped[str] = mapped_column(String(10), default="partial")  # partial|all_or_nothing
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (Index("ix_profilev2_company_kind", "company_id", "kind"),)


class ImportRun(Mixin, Base):
    """NOTE-08/27: one row per uploaded import file for the import history (all import types)."""
    __tablename__ = "import_run"
    company_id: Mapped[str] = company_fk()
    profile_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    profile_name: Mapped[str] = mapped_column(String(80))
    profile_type: Mapped[str] = mapped_column(String(24))
    file_name: Mapped[str] = mapped_column(String(160))
    uploaded_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    records_total: Mapped[int] = mapped_column(Integer, default=0)
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    accepted_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    status: Mapped[str] = mapped_column(String(14), default="validated")  # validated|imported|partial|rejected
    errors_json: Mapped[list] = mapped_column(JSON, default=list)
    failed_text: Mapped[str | None] = mapped_column(Text, nullable=True)  # failed records in the original format for fix and re-upload
    created_ids_json: Mapped[list] = mapped_column(JSON, default=list)


class InitiationSet(Mixin, Base):
    """NOTE-36/37: payments created together from a template group run or a multi-template selection."""
    __tablename__ = "initiation_set"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(12))  # group|selection
    group_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    payment_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    totals_json: Mapped[dict] = mapped_column(JSON, default=dict)


class ReportFavourite(Mixin, Base):
    """RPT2-10."""
    __tablename__ = "report_favourite"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    report_id: Mapped[str] = mapped_column(String(16))
    __table_args__ = (Index("uq_report_fav", "user_id", "report_id", unique=True),)


class ReportPreset(Mixin, Base):
    """RPT2-03: saved parameter sets, private or shared inside the company."""
    __tablename__ = "report_preset"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    report_id: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(80))
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)


class ReportSubscription(Mixin, Base):
    """RPT2-05/06/07: a schedule for a catalogue report, with delivery and bursting."""
    __tablename__ = "report_subscription"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    report_id: Mapped[str] = mapped_column(String(16), index=True)
    variant: Mapped[str] = mapped_column(String(10), default="summary")
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    frequency: Mapped[str] = mapped_column(String(16))  # daily|business_days|weekly|monthly_nth|monthly_last_bd|on_event
    day: Mapped[int | None] = mapped_column(Integer, nullable=True)  # weekday 1-7 (weekly) or business day number (monthly_nth)
    time_of_day: Mapped[str] = mapped_column(String(5), default="07:00")
    event: Mapped[str | None] = mapped_column(String(24), nullable=True)  # on_event: file_loaded:FI-001 etc.
    format: Mapped[str] = mapped_column(String(8), default="pdf")
    delivery_json: Mapped[dict] = mapped_column(JSON, default=lambda: {"inbox": True})
    burst_by: Mapped[str] = mapped_column(String(10), default="none")  # none|account|entity
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class UserReport(Mixin, Base):
    """RPT2-13: designer reports built on the semantic layer."""
    __tablename__ = "user_report"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    name: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(32))
    spec_json: Mapped[dict] = mapped_column(JSON, default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
