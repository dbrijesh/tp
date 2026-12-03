from __future__ import annotations

from app.models.base import *  # noqa: F403


class Service(Base):
    __tablename__ = "service"
    code: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(32))


class CompanyService(Mixin, Base):
    __tablename__ = "company_service"
    company_id: Mapped[str] = company_fk()
    service_code: Mapped[str] = mapped_column(String(48), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Permission(Base):
    __tablename__ = "permission"
    code: Mapped[str] = mapped_column(String(80), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))
    service_code: Mapped[str] = mapped_column(String(48), index=True)
    action: Mapped[str] = mapped_column(String(16))


class Role(Mixin, Base):
    __tablename__ = "role"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    role_type: Mapped[str] = mapped_column(String(8), default="client")  # client|bank


class RolePermission(Base):
    __tablename__ = "role_permission"
    role_id: Mapped[str] = mapped_column(GUID, ForeignKey("role.id"), primary_key=True)
    permission_code: Mapped[str] = mapped_column(String(80), primary_key=True)


class UserRole(Base):
    __tablename__ = "user_role"
    user_id: Mapped[str] = mapped_column(GUID, ForeignKey("user.id"), primary_key=True)
    role_id: Mapped[str] = mapped_column(GUID, ForeignKey("role.id"), primary_key=True)


class UserGrant(Mixin, Base):
    """Per user, per permission, optionally per account (account-level authority)."""
    __tablename__ = "user_grant"
    user_id: Mapped[str] = fk("user.id")
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    permission_code: Mapped[str] = mapped_column(String(80), index=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    scope_json: Mapped[dict] = mapped_column(JSON, default=dict)


class LimitDef(Mixin, Base):
    __tablename__ = "limit_def"
    company_id: Mapped[str] = company_fk()
    scope: Mapped[str] = mapped_column(String(8))  # company|user|account
    scope_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    rail: Mapped[str] = mapped_column(String(24), default="*")
    sec_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    per_txn: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    daily: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    weekly: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    monthly: Mapped[Decimal | None] = mapped_column(Money, nullable=True)


class LimitUsage(Base):
    __tablename__ = "limit_usage"
    limit_def_id: Mapped[str] = mapped_column(GUID, ForeignKey("limit_def.id"), primary_key=True)
    period_key: Mapped[str] = mapped_column(String(16), primary_key=True)  # D:2026-10-02 | W:2026-W40 | M:2026-10
    used_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))


class PendingAdminChange(Mixin, Base):
    __tablename__ = "pending_admin_change"
    company_id: Mapped[str] = company_fk()
    change_type: Mapped[str] = mapped_column(String(48))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    diff_json: Mapped[dict] = mapped_column(JSON, default=dict)
    requested_by: Mapped[str] = mapped_column(GUID)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected|applied
    approvals_json: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
