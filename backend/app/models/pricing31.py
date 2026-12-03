"""Product and pricing studio, phase 31 (SPEC_BANK_ADMIN 6.1): monthly usage counters, each company's plan, and plan changes with proration."""
from __future__ import annotations

from sqlalchemy import Index, Numeric  # noqa: F401

from app.models.base import *  # noqa: F403


class UsageCounter(Mixin, Base):
    """SAM-271: how much of a metered thing a company used in a month. BJ-41 rebuilds the current month from source rows, so a rerun gives the same numbers."""
    __tablename__ = "usage_counter"
    company_id: Mapped[str] = company_fk()
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    metric: Mapped[str] = mapped_column(String(30))
    qty: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (Index("uq_usage_counter", "company_id", "period", "metric", unique=True),)


class CompanyPlan(Mixin, Base):
    """SAM-268: the plan a company is on now. `plan_version` pins the price list that applies to it."""
    __tablename__ = "company_plan"
    company_id: Mapped[str] = company_fk()
    plan_key: Mapped[str] = mapped_column(String(30))
    plan_version: Mapped[int] = mapped_column(Integer, default=0)  # 0 = the seed price list
    since: Mapped[str] = mapped_column(String(10))
    __table_args__ = (Index("uq_company_plan", "company_id", unique=True),)


class PlanChange(Mixin, Base):
    """SAM-269: a request to move to another plan. Upgrades start now with proration; downgrades start on the first day of next month."""
    __tablename__ = "plan_change"
    company_id: Mapped[str] = company_fk()
    from_plan: Mapped[str] = mapped_column(String(30))
    to_plan: Mapped[str] = mapped_column(String(30))
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    effective_date: Mapped[str] = mapped_column(String(10))
    proration_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="applied")  # scheduled | applied | cancelled
    __table_args__ = (Index("ix_plan_change_due", "status", "effective_date"),)
