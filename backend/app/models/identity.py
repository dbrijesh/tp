from __future__ import annotations

from app.models.base import *  # noqa: F403
from sqlalchemy import Index, UniqueConstraint


class Bank(Mixin, Base):
    __tablename__ = "bank"
    name: Mapped[str] = mapped_column(String(120))
    logo_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(9), default="#54B848")
    timezone: Mapped[str] = mapped_column(String(40), default="America/New_York")
    base_currency: Mapped[str] = mapped_column(String(3), default="USD")
    login_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class Company(Mixin, Base):
    __tablename__ = "company"
    bank_id: Mapped[str] = fk("bank.id")
    parent_company_id: Mapped[str | None] = fk("company.id", nullable=True)
    name: Mapped[str] = mapped_column(String(160))
    short_code: Mapped[str] = mapped_column(String(32), unique=True)
    segment: Mapped[str] = mapped_column(String(32), default="corporate")  # corporate|mid_market|small_business|public|healthcare
    tier: Mapped[str] = mapped_column(String(16), default="standard")
    status: Mapped[str] = mapped_column(String(16), default="active")  # onboarding|active|suspended|closed
    environment: Mapped[str] = mapped_column(String(8), default="prod")  # dev|uat|prod
    base_currency: Mapped[str] = mapped_column(String(3), default="USD")
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    holding_company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # SAM-41
    cos_code: Mapped[str | None] = mapped_column(String(24), nullable=True)  # SAM-68
    cos_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cif: Mapped[str | None] = mapped_column(String(24), nullable=True)
    risk_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class LegalEntity(Mixin, Base):
    __tablename__ = "legal_entity"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(160))
    tax_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="US")
    address_json: Mapped[dict] = mapped_column(JSON, default=dict)


class User(Mixin, Base):
    __tablename__ = "user"
    company_id: Mapped[str | None] = mapped_column(GUID, ForeignKey("company.id"), nullable=True, index=True)
    user_type: Mapped[str] = mapped_column(String(8), default="client")  # client|bank
    login_id: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    mobile: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # pending_activation|pending_approval|active|suspended|locked|deleted
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timezone: Mapped[str] = mapped_column(String(40), default="America/New_York")
    locale: Mapped[str] = mapped_column(String(8), default="en-US")
    landing_page: Mapped[str] = mapped_column(String(64), default="dashboard")
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    security_phrase: Mapped[str | None] = mapped_column(String(80), nullable=True)
    terms_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    first_login_done: Mapped[bool] = mapped_column(Boolean, default=True)
    prefs_json: Mapped[dict] = mapped_column(JSON, default=dict)
    staff_role: Mapped[str | None] = mapped_column(String(32), nullable=True)  # ops|fraud|compliance|specialist|content|platform_admin
    activation_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    can_grant: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("company_id", "login_id", name="uq_user_login"),)


class UserCompanyAccess(Base):
    __tablename__ = "user_company_access"
    user_id: Mapped[str] = mapped_column(GUID, ForeignKey("user.id"), primary_key=True)
    company_id: Mapped[str] = mapped_column(GUID, ForeignKey("company.id"), primary_key=True)


class MfaFactor(Mixin, Base):
    __tablename__ = "mfa_factor"
    user_id: Mapped[str] = fk("user.id")
    type: Mapped[str] = mapped_column(String(16))  # totp|webauthn|hw_token|email_otp
    secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_counter: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Device(Mixin, Base):
    __tablename__ = "device"
    user_id: Mapped[str] = fk("user.id")
    fingerprint_hash: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    trusted: Mapped[bool] = mapped_column(Boolean, default=False)
    info_json: Mapped[dict] = mapped_column(JSON, default=dict)


class UserSession(Mixin, Base):
    __tablename__ = "session"
    user_id: Mapped[str] = fk("user.id")
    device_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    geo_json: Mapped[dict] = mapped_column(JSON, default=dict)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    risk_score: Mapped[int] = mapped_column(Integer, default=0)
    mfa_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    refresh_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    impersonated_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    impersonation_case: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    active_company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class LoginEvent(IdMixin, Base):
    __tablename__ = "login_event"
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    login_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(24))  # success|bad_password|locked|mfa_failed|unknown_user
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    device_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    geo_json: Mapped[dict] = mapped_column(JSON, default=dict)
    new_device: Mapped[bool] = mapped_column(Boolean, default=False)


class StepUpChallenge(IdMixin, Base):
    __tablename__ = "step_up_challenge"
    user_id: Mapped[str] = fk("user.id")
    session_id: Mapped[str] = mapped_column(GUID)
    purpose: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    context_json: Mapped[dict] = mapped_column(JSON, default=dict)


class PasswordReset(IdMixin, Base):
    __tablename__ = "password_reset"
    user_id: Mapped[str] = fk("user.id")
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    mfa_proven: Mapped[bool] = mapped_column(Boolean, default=False)


class RateLimitHit(IdMixin, Base):
    __tablename__ = "rate_limit_hit"
    key: Mapped[str] = mapped_column(String(128), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


Index("ix_login_event_user_at", LoginEvent.user_id, LoginEvent.at)
