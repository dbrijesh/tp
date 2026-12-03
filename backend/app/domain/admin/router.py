"""Client administration endpoints (SPEC 9.1 ADMIN). Every endpoint declares its permission via require()."""
from __future__ import annotations

import csv
import io
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import security
from app.core.audit import audit, verify_chain
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import paginate_offset, to_dict
from app.core.types import utcnow, uuid7
from app.domain.admin import service as svc
from app.entitlements import service as ents
from app.entitlements.catalog import PERM_SERVICE, PERMISSIONS, SERVICES
from app.models.accounts import Account
from app.models.comms import ContactPoint
from app.models.entitlements import CompanyService, LimitDef, PendingAdminChange, Role, RolePermission, UserGrant, UserRole
from app.models.identity import Company, Device, LegalEntity, LoginEvent, MfaFactor, User, UserSession
from app.models.platform import ApiClient, AuditEvent, Document, EntitlementReview, EntitlementReviewItem, WebhookDelivery, WebhookSubscription

router = APIRouter(prefix="/admin", tags=["admin"])

DEMO_ADMIN_PERMS = {"view": "admin.users.view", "edit": "admin.users.edit"}


# ====================================================== users ===================================================
async def _user_summary(s: AsyncSession, u: User) -> dict:
    roles = (await s.execute(select(Role.id, Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id))).all()
    return {"id": u.id, "login_id": u.login_id, "display_name": u.display_name, "email": u.email, "mobile": u.mobile, "status": u.status,
            "roles": [{"id": r[0], "name": r[1]} for r in roles], "last_login_at": u.last_login_at, "locked": bool(u.locked_until and u.locked_until > utcnow()),
            "can_grant": u.can_grant}


@router.get("/users")
async def list_users(q: str | None = None, status: str | None = None, role: str | None = None, limit: int = Query(100, le=500), cursor: str | None = None,
                     ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(User).where(User.company_id == ctx.company_id, User.status != "deleted")
    if q:
        stmt = stmt.where(or_(User.login_id.ilike(f"%{q}%"), User.display_name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    if status:
        stmt = stmt.where(User.status == status)
    if role:
        stmt = stmt.where(User.id.in_(select(UserRole.user_id).join(Role).where(Role.name == role)))
    page = await paginate_offset(db, stmt.order_by(User.display_name), limit, cursor)
    return {**page, "items": [await _user_summary(db, u) for u in page["items"]]}


@router.get("/users/{user_id}")
async def user_detail(user_id: str, ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await get_scoped(db, ctx, User, user_id)
    grants = (await db.scalars(select(UserGrant).where(UserGrant.user_id == u.id))).all()
    direct = sorted(g.permission_code for g in grants if g.account_id is None)
    authority: dict[str, list[str]] = {}
    for g in grants:
        if g.account_id:
            authority.setdefault(g.permission_code, []).append(g.account_id)
    limits = (await db.scalars(select(LimitDef).where(LimitDef.company_id == u.company_id, LimitDef.scope == "user", LimitDef.scope_id == u.id))).all()
    logins = (await db.scalars(select(LoginEvent).where(LoginEvent.user_id == u.id, LoginEvent.outcome != "password_ok")
                               .order_by(LoginEvent.at.desc()).limit(30))).all()
    devices = (await db.scalars(select(Device).where(Device.user_id == u.id).order_by(Device.last_seen.desc()).limit(10))).all()
    mfa = (await db.scalars(select(MfaFactor).where(MfaFactor.user_id == u.id))).all()
    ent = await ents.load(db, u)
    return {**await _user_summary(db, u), "timezone": u.timezone, "direct_permissions": direct, "account_authority": authority,
            "effective_permissions": sorted(ent.perms), "limits": [to_dict(L) for L in limits], "mfa": [{"type": m.type, "label": m.label} for m in mfa],
            "logins": [{"at": e.at, "outcome": e.outcome, "ip": e.ip, "geo": e.geo_json, "new_device": e.new_device} for e in logins],
            "devices": [{"label": d.label, "last_seen": d.last_seen} for d in devices]}


class LimitIn(BaseModel):
    rail: str = "*"
    sec_code: str | None = None
    currency: str | None = None
    per_txn: str | None = None
    daily: str | None = None
    weekly: str | None = None
    monthly: str | None = None


class UserIn(BaseModel):
    login_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=2, max_length=120)
    email: str | None = None
    mobile: str | None = None
    role_ids: list[str] = []
    permissions: list[str] = []
    account_authority: dict[str, list[str] | None] = {}
    limits: list[LimitIn] = []
    timezone: str = "America/New_York"
    mfa_method: str = "totp"


def _perm_closure(perms: list[str]) -> list[str]:
    return list(dict.fromkeys(perms))


@router.post("/users")
async def create_user(body: UserIn, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_user_create")
    await _validate_roles_and_perms(db, ctx, body.role_ids, body.permissions)
    p = body.model_dump()
    return await svc.submit(db, ctx, "user_create", p, f"Add user {body.display_name} ({body.login_id})",
                            {"before": None, "after": {"login_id": body.login_id, "display_name": body.display_name, "roles": body.role_ids, "extra_permissions": body.permissions}})


async def _validate_roles_and_perms(db: AsyncSession, ctx: Ctx, role_ids: list[str], perms: list[str]) -> None:
    all_perms = list(perms)
    for rid in role_ids:
        r = await db.get(Role, rid)
        if r is None or (r.company_id not in (None, ctx.company_id)):
            raise AppError("NOT_FOUND", "Role not found.")
        all_perms += (await db.scalars(select(RolePermission.permission_code).where(RolePermission.role_id == rid))).all()
    enabled = await svc.company_services(db, ctx.company_id)
    # roles are filtered by company services at evaluation time, but granting directly beyond the company is refused:
    await svc.validate_grant(db, ctx, [p for p in perms])
    _ = enabled, all_perms
    if not ctx.user.can_grant:
        for rid in role_ids:
            rp = (await db.scalars(select(RolePermission.permission_code).where(RolePermission.role_id == rid))).all()
            over = [p for p in rp if not ctx.ent.has(p) and PERM_SERVICE.get(p) in enabled]
            if over:
                raise AppError("FORBIDDEN", f"You cannot assign this role: it includes '{over[0]}', which you do not hold. "
                                            "Ask the bank to mark you as 'can grant'.", {"permissions": over[:10]})


class UserPatch(BaseModel):
    display_name: str | None = None
    email: str | None = None
    mobile: str | None = None
    timezone: str | None = None
    role_ids: list[str] | None = None
    permissions: list[str] | None = None
    account_authority: dict[str, list[str] | None] | None = None
    limits: list[LimitIn] | None = None
    can_grant: bool | None = None


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserPatch, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await get_scoped(db, ctx, User, user_id)
    await auth.require_step_up(db, request, ctx, "admin_user_edit")
    data = body.model_dump(exclude_unset=True)
    if data.get("role_ids") is not None or data.get("permissions") is not None:
        await _validate_roles_and_perms(db, ctx, data.get("role_ids") or [], data.get("permissions") or [])
    before = await _user_summary(db, u)
    data["user_id"] = u.id
    return await svc.submit(db, ctx, "user_update", data, f"Edit user {u.display_name}", {"before": before, "after": data})


class ActionIn(BaseModel):
    reason: str | None = None


async def _user_action(kind: str, summary: str, user_id: str, ctx: Ctx, db: AsyncSession, request: Request, extra: dict | None = None):
    u = await get_scoped(db, ctx, User, user_id)
    await auth.require_step_up(db, request, ctx, f"admin_{kind}")
    if u.id == ctx.user_id and kind in ("user_status",):
        raise AppError("FORBIDDEN", "You cannot change your own status.")
    return await svc.submit(db, ctx, kind, {"user_id": u.id, **(extra or {})}, f"{summary} {u.display_name}", {"before": {"status": u.status}, "after": extra or {}})


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_reset_password", "Reset password for", user_id, ctx, db, request)


@router.post("/users/{user_id}/reset-mfa")
async def reset_mfa(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_reset_mfa", "Reset MFA for", user_id, ctx, db, request)


@router.post("/users/{user_id}/unlock")
async def unlock(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_unlock", "Unlock", user_id, ctx, db, request)


@router.post("/users/{user_id}/suspend")
async def suspend(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_status", "Suspend", user_id, ctx, db, request, {"action": "suspend"})


@router.post("/users/{user_id}/unsuspend")
async def unsuspend(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_status", "Unsuspend", user_id, ctx, db, request, {"action": "unsuspend"})


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, request: Request, ctx: Ctx = Depends(require("admin.users.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _user_action("user_status", "Delete", user_id, ctx, db, request, {"action": "delete"})


@router.get("/users/{user_id}/clone-template")
async def clone_user(user_id: str, ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ADM-02 clone: returns a prefilled add-user payload copied from another user (roles, grants, authority, limits)."""
    d = await user_detail(user_id, ctx, db)
    return {"role_ids": [r["id"] for r in d["roles"]], "permissions": d["direct_permissions"], "account_authority": d["account_authority"],
            "limits": [{k: L[k] for k in ("rail", "sec_code", "currency", "per_txn", "daily", "weekly", "monthly")} for L in d["limits"]]}


@router.get("/users/{user_id}/sessions")
async def user_sessions(user_id: str, ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await get_scoped(db, ctx, User, user_id)
    rows = (await db.scalars(select(UserSession).where(UserSession.user_id == u.id).order_by(UserSession.created_at.desc()).limit(20))).all()
    return {"items": [{"id": r.id, "ip": r.ip, "geo": r.geo_json, "created_at": r.created_at, "revoked_at": r.revoked_at, "risk_score": r.risk_score} for r in rows]}


# ====================================================== roles ===================================================
@router.get("/permissions")
async def permission_tree(ctx: Ctx = Depends(require("admin.roles.edit", None))):
    enabled = {s for s in ctx.ent.services}
    svcs = [{"code": c, "name": n, "category": cat, "enabled": c in enabled, "permissions": [
        {"code": p[0], "description": p[1], "action": p[3]} for p in PERMISSIONS if p[2] == c]} for c, n, cat in SERVICES]
    return {"services": svcs}


@router.get("/roles")
async def list_roles(ctx: Ctx = Depends(require(any_of=["admin.roles.edit", "admin.users.view", "admin.entitlements.view"])), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Role).where(or_(Role.company_id.is_(None), Role.company_id == ctx.company_id), Role.role_type == "client")
                             .order_by(Role.is_system.desc(), Role.name))).all()
    out = []
    for r in rows:
        perms = (await db.scalars(select(RolePermission.permission_code).where(RolePermission.role_id == r.id))).all()
        n_users = await db.scalar(select(func.count()).select_from(UserRole).join(User, User.id == UserRole.user_id).where(UserRole.role_id == r.id,
                                                                                                                         User.company_id == ctx.company_id)) or 0
        out.append({"id": r.id, "name": r.name, "description": r.description, "is_system": r.is_system, "permissions": sorted(perms), "user_count": n_users})
    return {"items": out}


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = None
    permissions: list[str]


@router.post("/roles")
async def create_role(body: RoleIn, request: Request, ctx: Ctx = Depends(require("admin.roles.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_role")
    await svc.validate_grant(db, ctx, body.permissions)
    return await svc.submit(db, ctx, "role_upsert", body.model_dump(), f"Create role {body.name}", {"before": None, "after": body.model_dump()})


@router.patch("/roles/{role_id}")
async def update_role(role_id: str, body: RoleIn, request: Request, ctx: Ctx = Depends(require("admin.roles.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(Role, role_id)
    if r is None or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND")
    await auth.require_step_up(db, request, ctx, "admin_role")
    await svc.validate_grant(db, ctx, body.permissions)
    before = (await db.scalars(select(RolePermission.permission_code).where(RolePermission.role_id == r.id))).all()
    return await svc.submit(db, ctx, "role_upsert", {**body.model_dump(), "role_id": role_id}, f"Edit role {r.name}",
                            {"before": {"name": r.name, "permissions": sorted(before)}, "after": body.model_dump()})


@router.delete("/roles/{role_id}")
async def delete_role(role_id: str, request: Request, ctx: Ctx = Depends(require("admin.roles.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(Role, role_id)
    if r is None or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND")
    await auth.require_step_up(db, request, ctx, "admin_role")
    return await svc.submit(db, ctx, "role_delete", {"role_id": role_id}, f"Delete role {r.name}", {"before": {"name": r.name}, "after": None})


# ================================================= entitlements matrix ==========================================
@router.get("/entitlements")
async def entitlements_matrix(q: str | None = None, service: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view")),
                              db: AsyncSession = Depends(get_db, scope="function")):
    """ADM-04: grid of users x services showing which actions each user holds."""
    stmt = select(User).where(User.company_id == ctx.company_id, User.status.in_(("active", "pending_activation", "suspended")))
    if q:
        stmt = stmt.where(or_(User.login_id.ilike(f"%{q}%"), User.display_name.ilike(f"%{q}%")))
    users = (await db.scalars(stmt.order_by(User.display_name))).all()
    enabled = await svc.company_services(db, ctx.company_id)
    services = [{"code": c, "name": n, "enabled": c in enabled} for c, n, _ in SERVICES if not service or c == service]
    out = []
    for u in users:
        ent = await ents.load(db, u)
        by: dict[str, list[str]] = {}
        for p in ent.perms:
            sv = PERM_SERVICE.get(p)
            if sv and (not service or sv == service):
                by.setdefault(sv, []).append(p)
        roles = (await db.scalars(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id))).all()
        out.append({"id": u.id, "login_id": u.login_id, "display_name": u.display_name, "status": u.status, "roles": roles,
                    "by_service": {k: sorted(v) for k, v in by.items()}, "restricted": bool(ent.restrictions)})
    return {"services": services, "users": out}


class EntChange(BaseModel):
    user_id: str
    grant: list[str] = []
    revoke: list[str] = []
    role_ids: list[str] | None = None


class EntBulk(BaseModel):
    changes: list[EntChange]
    reason: str | None = None


async def _ent_diff(db: AsyncSession, ctx: Ctx, body: EntBulk) -> list[dict]:
    diff = []
    for ch in body.changes:
        u = await get_scoped(db, ctx, User, ch.user_id)
        before = await ents.load(db, u)
        cur_roles = set((await db.scalars(select(UserRole.role_id).where(UserRole.user_id == u.id))).all())
        diff.append({"user_id": u.id, "login_id": u.login_id, "display_name": u.display_name, "grant": ch.grant, "revoke": ch.revoke,
                     "roles_before": sorted(cur_roles), "roles_after": sorted(ch.role_ids) if ch.role_ids is not None else sorted(cur_roles),
                     "permissions_before": len(before.perms)})
    return diff


@router.post("/entitlements/preview")
async def entitlements_preview(body: EntBulk, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Diff preview before submit (ADM-04)."""
    return {"diff": await _ent_diff(db, ctx, body)}


@router.patch("/entitlements")
async def entitlements_update(body: EntBulk, request: Request, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_entitlements")
    allp = [p for c in body.changes for p in c.grant]
    await svc.validate_grant(db, ctx, allp)
    for c in body.changes:
        if c.role_ids:
            await _validate_roles_and_perms(db, ctx, c.role_ids, [])
    diff = await _ent_diff(db, ctx, body)
    return await svc.submit(db, ctx, "entitlements_bulk", body.model_dump(), f"Entitlement changes for {len(body.changes)} user(s)", {"before": None, "after": diff})


# ============================================== limits / settings / pending ====================================
@router.get("/limits")
async def limits(user_id: str | None = None, ctx: Ctx = Depends(require("admin.limits.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(LimitDef).where(LimitDef.company_id == ctx.company_id)
    if user_id:
        stmt = stmt.where(LimitDef.scope == "user", LimitDef.scope_id == user_id)
    rows = (await db.scalars(stmt.order_by(LimitDef.scope, LimitDef.rail))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id))).all()}
    return {"items": [{**to_dict(L), "scope_name": "Company (set by the bank)" if L.scope == "company" else names.get(L.scope_id, L.scope_id)} for L in rows],
            "company_limits_editable": False}


class UserLimitsIn(BaseModel):
    user_id: str
    limits: list[LimitIn]


@router.put("/limits")
async def set_limits(body: UserLimitsIn, request: Request, ctx: Ctx = Depends(require("admin.limits.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await get_scoped(db, ctx, User, body.user_id)
    await auth.require_step_up(db, request, ctx, "admin_limits")
    # user limits can never exceed company limits (6.3)
    from decimal import Decimal

    comp = (await db.scalars(select(LimitDef).where(LimitDef.company_id == ctx.company_id, LimitDef.scope == "company"))).all()
    for L in body.limits:
        for c in comp:
            if c.rail in (L.rail, "*") and c.per_txn is not None and L.per_txn and Decimal(L.per_txn) > c.per_txn and c.sec_code is None:
                raise AppError("LIMIT_EXCEEDED", f"A user limit cannot exceed the company per-transaction limit of {c.per_txn:,.2f} for {c.rail}.")
    return await svc.submit(db, ctx, "limits_update", body.model_dump(), "Change user limits", {"before": None, "after": body.model_dump()})


@router.get("/company-settings")
async def company_settings(ctx: Ctx = Depends(require("admin.settings.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(Company, ctx.company_id)
    return {"settings": c.settings_json, "base_currency": c.base_currency, "name": c.name}


class SettingsIn(BaseModel):
    settings: dict


ALLOWED_SETTINGS = {"dual_administration", "initiator_cannot_approve", "payee_cool_off_hours", "default_pospay_decision", "pospay_cutoff", "allowed_mfa_methods",
                    "allow_email_otp_fallback", "allow_multiple_sessions", "ip_allow_list", "mandatory_alerts", "base_currency", "fiscal_year_start_month",
                    "step_up_threshold", "separate_release", "prefunding_rails", "stale_check_days", "data_retention_display_years", "intl_callback_threshold",
                    "fx_watchlist", "ach_exposure_limit", "reverse_pospay", "teller_pospay", "transfer_controls", "ach_release_windows", "prenote_wait_days"}


@router.patch("/company-settings")
async def update_settings(body: SettingsIn, request: Request, ctx: Ctx = Depends(require("admin.settings.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    unknown = set(body.settings) - ALLOWED_SETTINGS
    if unknown:
        raise AppError("VALIDATION_ERROR", f"Unknown setting: {sorted(unknown)[0]}")
    await auth.require_step_up(db, request, ctx, "admin_settings")
    cur = ctx.settings
    diff = {"before": {k: cur.get(k) for k in body.settings}, "after": body.settings}
    return await svc.submit(db, ctx, "company_settings", {"settings": body.settings}, "Change company settings", diff)


@router.get("/pending-changes")
async def pending_changes(status: str | None = "pending", ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(PendingAdminChange).where(PendingAdminChange.company_id == ctx.company_id)
    if status and status != "all":
        stmt = stmt.where(PendingAdminChange.status == status)
    rows = (await db.scalars(stmt.order_by(PendingAdminChange.created_at.desc()).limit(200))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id))).all()}
    return {"items": [{**to_dict(r, exclude={"payload_json"}), "requested_by_name": names.get(r.requested_by), "can_decide": r.requested_by != ctx.user_id and r.status == "pending"}
                      for r in rows]}


class DecideIn(BaseModel):
    reason: str | None = None


@router.post("/pending-changes/{change_id}/approve")
async def approve_change(change_id: str, body: DecideIn, request: Request, ctx: Ctx = Depends(require("admin.users.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_approve")
    return await svc.decide(db, ctx, change_id, True, body.reason)


@router.post("/pending-changes/{change_id}/reject")
async def reject_change(change_id: str, body: DecideIn, ctx: Ctx = Depends(require("admin.users.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return await svc.decide(db, ctx, change_id, False, body.reason)


# ================================================= audit =====================================================
def _audit_stmt(ctx: Ctx, q: str | None, action: str | None, actor: str | None, object_type: str | None, outcome: str | None, frm: str | None, to: str | None):  # noqa: ANN202
    stmt = select(AuditEvent).where(AuditEvent.company_id.in_(ctx.company_ids))
    if action:
        stmt = stmt.where(AuditEvent.action.like(f"{action}%"))
    if actor:
        stmt = stmt.where(AuditEvent.actor_user_id == actor)
    if object_type:
        stmt = stmt.where(AuditEvent.object_type == object_type)
    if outcome:
        stmt = stmt.where(AuditEvent.outcome == outcome)
    if frm:
        stmt = stmt.where(AuditEvent.occurred_at >= frm)
    if to:
        stmt = stmt.where(AuditEvent.occurred_at <= to + "T23:59:59.999Z")
    if q:
        stmt = stmt.where(or_(AuditEvent.action.ilike(f"%{q}%"), AuditEvent.object_id == q, AuditEvent.reason.ilike(f"%{q}%")))
    return stmt


@router.get("/audit")
async def audit_log(q: str | None = None, action: str | None = None, actor: str | None = None, object_type: str | None = None, outcome: str | None = None,
                    date_from: str | None = None, date_to: str | None = None, limit: int = Query(100, le=500), cursor: str | None = None,
                    ctx: Ctx = Depends(require("admin.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = _audit_stmt(ctx, q, action, actor, object_type, outcome, date_from, date_to).order_by(AuditEvent.seq.desc())
    page = await paginate_offset(db, stmt, limit, cursor, count=True)
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    return {**page, "items": [{**to_dict(e, exclude={"prev_hash", "user_agent"}), "actor_name": names.get(e.actor_user_id)} for e in page["items"]]}


@router.get("/audit/export")
async def audit_export(q: str | None = None, action: str | None = None, actor: str | None = None, object_type: str | None = None,
                       date_from: str | None = None, date_to: str | None = None, ctx: Ctx = Depends(require("admin.audit.view")),
                       db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(_audit_stmt(ctx, q, action, actor, object_type, None, date_from, date_to).order_by(AuditEvent.seq.desc()).limit(50000))).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["seq", "occurred_at", "actor_user_id", "actor_type", "ip", "action", "object_type", "object_id", "outcome", "reason"])
    for e in rows:
        w.writerow([e.seq, e.occurred_at.isoformat(), e.actor_user_id, e.actor_type, e.ip, e.action, e.object_type, e.object_id, e.outcome, e.reason])
    await audit(db, ctx, "audit.exported", "audit_event", None, after={"rows": len(rows)})
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=audit.csv"})


@router.get("/audit/verify")
async def audit_verify(ctx: Ctx = Depends(require("admin.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await verify_chain(db)


# ============================================ company profile / reviews ======================================
@router.get("/company-profile")
async def company_profile(ctx: Ctx = Depends(require("admin.settings.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ADM-11: legal entities, addresses, authorised signers (view only), service agreements (documents)."""
    c = await db.get(Company, ctx.company_id)
    les = (await db.scalars(select(LegalEntity).where(LegalEntity.company_id.in_(ctx.company_ids)))).all()
    docs = (await db.scalars(select(Document).where(Document.company_id == ctx.company_id, Document.kind == "agreement"))).all()
    services = (await db.scalars(select(CompanyService).where(CompanyService.company_id == ctx.company_id))).all()
    return {"company": {"id": c.id, "name": c.name, "segment": c.segment, "tier": c.tier, "environment": c.environment, "base_currency": c.base_currency},
            "legal_entities": [{"id": e.id, "name": e.name, "country": e.country, "tax_id": f"••••{(e.tax_id or '')[-4:]}", "address": e.address_json} for e in les],
            "authorised_signers": (c.settings_json or {}).get("signers", []),
            "services": [{"code": x.service_code, "enabled": x.enabled} for x in services],
            "agreements": [{"id": d.id, "title": d.title, "date": d.document_date} for d in docs]}


@router.get("/reviews")
async def reviews(ctx: Ctx = Depends(require("admin.review.run")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(EntitlementReview).where(EntitlementReview.company_id == ctx.company_id).order_by(EntitlementReview.created_at.desc()))).all()
    out = []
    for r in rows:
        items = (await db.scalars(select(EntitlementReviewItem).where(EntitlementReviewItem.review_id == r.id))).all()
        out.append({**to_dict(r), "total": len(items), "decided": sum(1 for i in items if i.decision != "pending")})
    return {"items": out}


@router.post("/reviews")
async def start_review(ctx: Ctx = Depends(require("admin.review.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = EntitlementReview(id=uuid7(), company_id=ctx.company_id, title=f"Entitlement review {utcnow():%Y} Q{(utcnow().month - 1) // 3 + 1}",
                          due_date=(utcnow() + timedelta(days=30)).strftime("%Y-%m-%d"), created_by=ctx.user_id)
    db.add(r)
    for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id, User.status == "active"))).all():
        ent = await ents.load(db, u)
        roles = (await db.scalars(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id))).all()
        db.add(EntitlementReviewItem(review_id=r.id, user_id=u.id, snapshot_json={"login_id": u.login_id, "display_name": u.display_name, "roles": roles,
                                                                                    "permissions": len(ent.perms), "last_login_at": str(u.last_login_at)}))
    await audit(db, ctx, "admin.review_started", "entitlement_review", r.id)
    return {"id": r.id}


@router.get("/reviews/{review_id}")
async def review_detail(review_id: str, ctx: Ctx = Depends(require("admin.review.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, EntitlementReview, review_id)
    items = (await db.scalars(select(EntitlementReviewItem).where(EntitlementReviewItem.review_id == r.id))).all()
    return {**to_dict(r), "items": [to_dict(i) for i in items]}


class ReviewDecision(BaseModel):
    user_id: str
    decision: str = Field(pattern="^(confirm|revoke)$")


@router.post("/reviews/{review_id}/decide")
async def review_decide(review_id: str, body: ReviewDecision, ctx: Ctx = Depends(require("admin.review.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, EntitlementReview, review_id)
    item = await db.get(EntitlementReviewItem, (r.id, body.user_id))
    if item is None:
        raise AppError("NOT_FOUND")
    item.decision, item.decided_by, item.decided_at = body.decision, ctx.user_id, utcnow()
    if body.decision == "revoke":  # revoking goes through the normal dual-admin path
        await svc.submit(db, ctx, "entitlements_bulk", {"changes": [{"user_id": body.user_id, "grant": [], "revoke": [], "role_ids": []}]},
                         f"Revoke access (review) for {item.snapshot_json.get('display_name')}", {"before": item.snapshot_json, "after": {"roles": []}})
    remaining = await db.scalar(select(func.count()).select_from(EntitlementReviewItem).where(EntitlementReviewItem.review_id == r.id,
                                                                                               EntitlementReviewItem.decision == "pending"))
    if not remaining:
        r.status, r.completed_at = "completed", utcnow()
    await audit(db, ctx, "admin.review_decision", "entitlement_review", r.id, after=body.model_dump())
    return {"ok": True, "remaining": remaining}


# ============================================ API credentials & webhooks (ADM-12) ============================
OPEN_SCOPES = ["balances.read", "transactions.read", "payments.write", "payments.read", "positive_pay.read", "positive_pay.write"]


class ApiClientIn(BaseModel):
    name: str
    scopes: list[str]
    ip_allow: list[str] = []
    rate_limit_per_min: int = 120


@router.get("/api-clients")
async def api_clients(ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ApiClient).where(ApiClient.company_id == ctx.company_id))).all()
    return {"items": [{**to_dict(r, exclude={"secret_hash"})} for r in rows], "available_scopes": OPEN_SCOPES}


@router.post("/api-clients")
async def create_api_client(body: ApiClientIn, request: Request, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_api")
    bad = [x for x in body.scopes if x not in OPEN_SCOPES]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown scope {bad[0]}")
    secret = security.new_token(32)
    c = ApiClient(id=uuid7(), company_id=ctx.company_id, name=body.name, client_id=f"cli_{security.new_token(9)}", secret_hash=security.sha256(secret),
                  scopes_json=body.scopes, ip_allow_json=body.ip_allow, rate_limit_per_min=body.rate_limit_per_min, created_by=ctx.user_id)
    db.add(c)
    await audit(db, ctx, "admin.api_client_created", "api_client", c.id, after={"name": body.name, "scopes": body.scopes})
    return {"id": c.id, "client_id": c.client_id, "client_secret": secret, "note": "Copy the secret now. It is not shown again."}


@router.post("/api-clients/{client_id}/rotate")
async def rotate_api_client(client_id: str, request: Request, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, ApiClient, client_id)
    await auth.require_step_up(db, request, ctx, "admin_api")
    secret = security.new_token(32)
    c.secret_hash = security.sha256(secret)
    await audit(db, ctx, "admin.api_client_rotated", "api_client", c.id)
    return {"client_id": c.client_id, "client_secret": secret}


@router.post("/api-clients/{client_id}/revoke")
async def revoke_api_client(client_id: str, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, ApiClient, client_id)
    c.status = "revoked"
    await audit(db, ctx, "admin.api_client_revoked", "api_client", c.id)
    return {"ok": True}


class WebhookIn(BaseModel):
    url: str
    events: list[str]


WEBHOOK_EVENTS = ["payment.status_changed", "transaction.posted", "positive_pay.exception_created", "alert"]


@router.get("/webhooks")
async def webhooks(ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(WebhookSubscription).where(WebhookSubscription.company_id == ctx.company_id))).all()
    return {"items": [to_dict(r, exclude={"secret"}) for r in rows], "available_events": WEBHOOK_EVENTS}


@router.post("/webhooks")
async def create_webhook(body: WebhookIn, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    bad = [e for e in body.events if e not in WEBHOOK_EVENTS]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown event {bad[0]}")
    secret = security.new_token(24)
    w = WebhookSubscription(id=uuid7(), company_id=ctx.company_id, url=body.url, events_json=body.events, secret=secret, created_by=ctx.user_id)
    db.add(w)
    await audit(db, ctx, "admin.webhook_created", "webhook", w.id, after={"url": body.url, "events": body.events})
    return {"id": w.id, "secret": secret, "note": "Use this secret to verify the X-Signature (HMAC-SHA256) header."}


@router.delete("/webhooks/{wid}")
async def delete_webhook(wid: str, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await get_scoped(db, ctx, WebhookSubscription, wid)
    w.active = False
    return {"ok": True}


@router.get("/webhooks/{wid}/deliveries")
async def webhook_deliveries(wid: str, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await get_scoped(db, ctx, WebhookSubscription, wid)
    rows = (await db.scalars(select(WebhookDelivery).where(WebhookDelivery.subscription_id == w.id).order_by(WebhookDelivery.created_at.desc()).limit(100))).all()
    return {"items": [to_dict(r, exclude={"payload_json"}) for r in rows]}


@router.post("/webhooks/{wid}/test")
async def test_webhook(wid: str, ctx: Ctx = Depends(require("admin.api.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.domain.integrations import webhooks as wh

    w = await get_scoped(db, ctx, WebhookSubscription, wid)
    d = await wh.enqueue(db, w, "test", {"message": "Test event from Demo Bank Treasury"})
    await db.flush()
    await wh.attempt_delivery(db, d.id)
    return {"delivery_id": d.id, "status": d.status}


_ = (ContactPoint, Account)
