"""SAM administration tables (SPEC_ENHANCEMENTS 7.3..7.8, 7.10): holding companies, class of service versions, product enrollments, company overrides, blocked banks."""
from __future__ import annotations

from sqlalchemy import Index, Text  # noqa: F401

from app.models.base import *  # noqa: F403


class HoldingCompany(Mixin, Base):
    """SAM-40/41: top-level customer relationship; can nest (holding -> sub-holding -> company)."""
    __tablename__ = "holding_company"
    code: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    parent_holding_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    cif: Mapped[str | None] = mapped_column(String(24), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="US")
    segment: Mapped[str] = mapped_column(String(32), default="corporate")
    relationship_manager_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    treasury_officer_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    risk_rating: Mapped[str] = mapped_column(String(8), default="medium")
    kyc_status: Mapped[str] = mapped_column(String(12), default="current")
    default_cos: Mapped[str | None] = mapped_column(String(24), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active|suspended|closed
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    policies_json: Mapped[dict] = mapped_column(JSON, default=dict)  # SAM-47 shared policies
    limits_json: Mapped[dict] = mapped_column(JSON, default=dict)    # SAM-45 aggregate limits


class CosVersion(Mixin, Base):
    """SAM-67/70: a Class of Service version. The active version with the latest effective date applies."""
    __tablename__ = "cos_version"
    code: Mapped[str] = mapped_column(String(24), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(100))
    definition_json: Mapped[dict] = mapped_column(JSON, default=dict)  # included, available, limits, settings, overridable_upward
    effective_from: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|retired
    __table_args__ = (Index("uq_cos_version", "code", "version", unique=True),)


class ProductEnrollment(Mixin, Base):
    """SAM-63: a company's enrollment in a product."""
    __tablename__ = "product_enrollment"
    company_id: Mapped[str] = company_fk()
    product_code: Mapped[str] = mapped_column(String(8), index=True)
    features_json: Mapped[list] = mapped_column(JSON, default=list)
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|ended
    credit_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    enrolled_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ended_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    __table_args__ = (Index("ix_enroll_company_product", "company_id", "product_code"),)


class CompanyOverride(Mixin, Base):
    """SAM-53: a company value that differs from its CoS."""
    __tablename__ = "company_override"
    company_id: Mapped[str] = company_fk()
    key: Mapped[str] = mapped_column(String(48))
    value: Mapped[str] = mapped_column(String(60))
    cos_value: Mapped[str | None] = mapped_column(String(60), nullable=True)
    credit_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|removed
    __table_args__ = (Index("ix_override_company_key", "company_id", "key"),)


class BlockedBank(Mixin, Base):
    """SAM-28/Phase 20: a routing number or BIC no company may add."""
    __tablename__ = "blocked_bank"
    identifier: Mapped[str] = mapped_column(String(34), unique=True)
    identifier_type: Mapped[str] = mapped_column(String(4))
    reason: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(8), default="blocked")  # blocked|released


class TxnCodeMap(Mixin, Base):
    """SAM-76/AGT-27: how a host transaction code maps to the master type, BAI2 code and ISO bank transaction code."""
    __tablename__ = "txn_code_map"
    host_code: Mapped[str] = mapped_column(String(24), unique=True)
    master_type: Mapped[str] = mapped_column(String(40))
    bai2_code: Mapped[str] = mapped_column(String(4))
    iso_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    groups_json: Mapped[list] = mapped_column(JSON, default=list)
    split_by_context: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|retired


class Personnel(Mixin, Base):
    """SAM-94/97/99: a bank employee record. Comes from the HR feed (FI-126); the link to a staff login gives or removes SAM access."""
    __tablename__ = "personnel"
    employee_id: Mapped[str] = mapped_column(String(24), unique=True)
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    title: Mapped[str | None] = mapped_column(String(80), nullable=True)
    department: Mapped[str | None] = mapped_column(String(60), nullable=True)
    team: Mapped[str | None] = mapped_column(String(40), nullable=True)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(40), nullable=True)
    manager_employee_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active|on_leave|terminated
    start_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    end_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    sso_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    limits_json: Mapped[dict] = mapped_column(JSON, default=dict)  # SAM-97: approval limits in ten-thousandths, for example {"wire_release": 50000000000}
    skills_json: Mapped[list] = mapped_column(JSON, default=list)
    reassigned_to: Mapped[str | None] = mapped_column(String(24), nullable=True)  # SAM-96: who received the open work when this person left


class SystemParam(Mixin, Base):
    """SAM-103: a global setting that has been changed from its default. Settings nobody changed have no row."""
    __tablename__ = "system_param"
    key: Mapped[str] = mapped_column(String(80), unique=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"v": value}
