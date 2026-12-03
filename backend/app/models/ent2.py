"""Fine-grained entitlements (SPEC_ENHANCEMENTS 6, 10): grants with effect/scope/conditions, groups, templates, SoD, recertification, data access events."""
from __future__ import annotations

from app.models.base import *  # noqa: F403


class Grant(Mixin, Base):
    """ENT-05: {subject, permission, effect, data_scope, field_scope, conditions, valid_from, valid_to, granted_by, approved_by, reason}."""
    __tablename__ = "ent_grant"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # null = bank-level / institution grant
    subject_type: Mapped[str] = mapped_column(String(8))  # user|role|group
    subject_id: Mapped[str] = mapped_column(GUID, index=True)
    permission_code: Mapped[str] = mapped_column(String(120), index=True)  # a code, or a prefix ending in ".*" (covers the whole branch of the tree)
    effect: Mapped[str] = mapped_column(String(5), default="allow")  # allow|deny
    data_scope: Mapped[dict] = mapped_column(JSON, default=dict)  # {"accounts": [...], "entities": [...], "currencies": [...], "sec_codes": [...], "countries": [...]}
    field_scope: Mapped[dict] = mapped_column(JSON, default=dict)  # {"account_number": "masked|full|edit", ...}
    conditions: Mapped[dict] = mapped_column(JSON, default=dict)  # ENT-07
    obligations: Mapped[list] = mapped_column(JSON, default=list)  # ENT-08
    valid_from: Mapped[str | None] = mapped_column(String(10), nullable=True)
    valid_to: Mapped[str | None] = mapped_column(String(10), nullable=True)
    granted_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|pending|revoked|expired


class UserGroup(Mixin, Base):
    __tablename__ = "user_group"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)


class UserGroupMember(Base):
    __tablename__ = "user_group_member"
    group_id: Mapped[str] = mapped_column(GUID, ForeignKey("user_group.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, ForeignKey("user.id"), primary_key=True)


class EntitlementTemplate(Mixin, Base):
    """ENT-21: company or bank-level template by job role; grants_json is a list of grant dicts without subject."""
    __tablename__ = "entitlement_template"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    audience: Mapped[str] = mapped_column(String(8), default="client")  # client|bank
    grants_json: Mapped[list] = mapped_column(JSON, default=list)


class SodRule(Base):
    __tablename__ = "sod_rule"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(String(400))
    severity: Mapped[str] = mapped_column(String(6), default="warn")  # block|warn
    audience: Mapped[str] = mapped_column(String(8), default="client")
    left_json: Mapped[list] = mapped_column(JSON, default=list)  # permission patterns (fnmatch)
    right_json: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class SodViolation(Mixin, Base):
    __tablename__ = "sod_violation"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    user_id: Mapped[str] = fk("user.id")
    rule_code: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(6))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|justified|resolved
    justification: Mapped[str | None] = mapped_column(String(400), nullable=True)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)


class EntitlementChange(Mixin, Base):
    """ENT-25 change basket: edits collect here with the simulation and SoD result, then go through dual administration."""
    __tablename__ = "entitlement_change"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    target_user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    items_json: Mapped[list] = mapped_column(JSON, default=list)  # [{op: add_grant|revoke_grant|add_role|..., ...}]
    diff_json: Mapped[dict] = mapped_column(JSON, default=dict)
    simulate_json: Mapped[dict] = mapped_column(JSON, default=dict)
    sod_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft|pending|approved|rejected|applied
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approvals_json: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str | None] = mapped_column(String(300), nullable=True)


class PermissionUsage(Base):
    __tablename__ = "permission_usage"
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    permission_code: Mapped[str] = mapped_column(String(120), primary_key=True)
    last_used_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    use_count: Mapped[int] = mapped_column(Integer, default=1)


class RecertCampaign(Mixin, Base):
    __tablename__ = "recert_campaign"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    audience: Mapped[str] = mapped_column(String(8), default="client")  # client|bank
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|closed
    due_on: Mapped[str | None] = mapped_column(String(10), nullable=True)


class RecertItem(Mixin, Base):
    __tablename__ = "recert_item"
    campaign_id: Mapped[str] = fk("recert_campaign.id")
    user_id: Mapped[str] = fk("user.id")
    subject_desc: Mapped[str] = mapped_column(String(300))
    permission_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    grant_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    role_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    risk_flag: Mapped[str | None] = mapped_column(String(80), nullable=True)  # set by AGT-20 / usage analysis
    decision: Mapped[str | None] = mapped_column(String(8), nullable=True)  # certify|revoke
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)


class DataAccessEvent(Mixin, Base):
    """ENT-28: unmask / cross-company research / impersonation with reason, case number and 30-minute expiry. Feeds R-SAM-19."""
    __tablename__ = "data_access_event"
    staff_user_id: Mapped[str] = fk("user.id")
    kind: Mapped[str] = mapped_column(String(20))  # unmask|cross_company|research|break_glass
    resource: Mapped[str] = mapped_column(String(200))
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    reason: Mapped[str] = mapped_column(String(300))
    case_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AdminScope(Mixin, Base):
    """ENT-26 delegated administration: which entities/accounts/permissions an admin may grant."""
    __tablename__ = "admin_scope"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    user_id: Mapped[str] = fk("user.id")
    level: Mapped[str] = mapped_column(String(16))  # bank_super|bank_admin|client_super|client_admin
    scope_json: Mapped[dict] = mapped_column(JSON, default=dict)
