"""Client administration: dual-admin pending changes engine and change handlers (ADM-01..12, APPR-05/10)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.entitlements import service as ents
from app.entitlements.catalog import ALL_PERM_CODES, PERM_SERVICE
from app.models.entitlements import CompanyService, LimitDef, PendingAdminChange, Role, RolePermission, UserGrant, UserRole
from app.models.identity import Company, MfaFactor, User, UserSession
from app.simulators import notifications

Handler = Callable[[AsyncSession, str, str, dict], Awaitable[dict]]  # (s, company_id, requested_by, payload) -> result
HANDLERS: dict[str, Handler] = {}


def handler(name: str):  # noqa: ANN201
    def deco(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn

    return deco


# ---- engine --------------------------------------------------------------------------------------------------------
async def company_services(s: AsyncSession, company_id: str) -> set[str]:
    return set((await s.scalars(select(CompanyService.service_code).where(CompanyService.company_id == company_id, CompanyService.enabled.is_(True)))).all())


async def validate_grant(s: AsyncSession, ctx: Ctx, perms: list[str]) -> None:
    """A user can never get more than the company has; an admin can't grant beyond their own unless marked 'can grant' (SPEC 6.2)."""
    enabled = await company_services(s, ctx.company_id)
    bad = [p for p in perms if p not in ALL_PERM_CODES]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown permission: {bad[0]}")
    over_company = [p for p in perms if PERM_SERVICE.get(p) not in enabled]
    if over_company:
        raise AppError("FORBIDDEN", f"Your company does not have the service for '{over_company[0]}'. Ask the bank to enable it first.",
                       {"permissions": over_company})
    if not ctx.user.can_grant:
        over_self = [p for p in perms if not ctx.ent.has(p)]
        if over_self:
            raise AppError("FORBIDDEN", f"You cannot grant '{over_self[0]}' because you do not hold it. Ask the bank to mark you as 'can grant'.",
                           {"permissions": over_self})


async def submit(s: AsyncSession, ctx: Ctx, change_type: str, payload: dict, summary: str, diff: dict | None = None) -> dict:
    """Apply immediately if dual administration is off, otherwise queue for a second administrator."""
    if not ctx.setting("dual_administration", True):
        res = await HANDLERS[change_type](s, ctx.company_id, ctx.user_id, payload)
        await audit(s, ctx, f"admin.{change_type}", "pending_change", None, before=(diff or {}).get("before"), after=(diff or {}).get("after"),
                    reason="applied without second approval (dual administration off)")
        return {"status": "applied", "result": res}
    ch = PendingAdminChange(id=uuid7(), company_id=ctx.company_id, change_type=change_type, payload_json=payload, diff_json=diff or {},
                            requested_by=ctx.user_id, status="pending", summary=summary, approvals_json=[], created_by=ctx.user_id)
    s.add(ch)
    await audit(s, ctx, f"admin.{change_type}.requested", "pending_change", ch.id, after={"summary": summary})
    await alerts.emit(s, "admin.change_pending", ctx.company_id, title=f"Admin change awaiting approval: {summary}",
                      body=f"Requested by {ctx.user.display_name}. A second administrator must review it.", link="/admin/approvals",
                      extra={"requested_by": ctx.user_id})
    bus.publish("approval.requested", {"company_id": ctx.company_id, "kind": "admin_change", "id": ch.id})
    await s.flush()
    return {"status": "pending_approval", "change_id": ch.id}


async def decide(s: AsyncSession, ctx: Ctx, change_id: str, approve: bool, reason: str | None) -> dict:
    ch = await s.get(PendingAdminChange, change_id)
    if ch is None or ch.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    if ch.status != "pending":
        raise AppError("ALREADY_ACTIONED")
    if ch.requested_by == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A second administrator must approve this change.")
    ch.approvals_json = [*ch.approvals_json, {"user_id": ctx.user_id, "approve": approve, "reason": reason, "at": utcnow().isoformat()}]
    if not approve:
        ch.status = "rejected"
        await audit(s, ctx, f"admin.{ch.change_type}.rejected", "pending_change", ch.id, reason=reason)
        await alerts.emit(s, "sec.admin_action", ch.company_id, user_id=ch.requested_by, title=f"Your admin change was rejected: {ch.summary}", body=reason)
        return {"status": "rejected"}
    res = await HANDLERS[ch.change_type](s, ch.company_id, ch.requested_by, ch.payload_json)
    ch.status = "applied"
    await audit(s, ctx, f"admin.{ch.change_type}.approved", "pending_change", ch.id, after={"summary": ch.summary, "requested_by": ch.requested_by})
    await alerts.emit(s, "sec.admin_action", ch.company_id, user_id=ch.requested_by, title=f"Your admin change was approved: {ch.summary}")
    return {"status": "applied", "result": res}


# ---- handlers ------------------------------------------------------------------------------------------------------
async def _set_roles(s: AsyncSession, user_id: str, role_ids: list[str]) -> None:
    await s.execute(delete(UserRole).where(UserRole.user_id == user_id))
    for rid in dict.fromkeys(role_ids):
        s.add(UserRole(user_id=user_id, role_id=rid))


async def _set_direct_perms(s: AsyncSession, user_id: str, company_id: str, perms: list[str]) -> None:
    await s.execute(delete(UserGrant).where(UserGrant.user_id == user_id, UserGrant.account_id.is_(None)))
    for p in dict.fromkeys(perms):
        s.add(UserGrant(id=uuid7(), user_id=user_id, company_id=company_id, permission_code=p, account_id=None))


async def _set_authority(s: AsyncSession, user_id: str, company_id: str, authority: dict[str, list[str] | None]) -> None:
    """Account-level authority (note 37): None = unrestricted; list = only these accounts."""
    for key, ids in authority.items():
        await s.execute(delete(UserGrant).where(UserGrant.user_id == user_id, UserGrant.permission_code == key, UserGrant.account_id.is_not(None)))
        if ids is not None:
            for aid in ids:
                s.add(UserGrant(id=uuid7(), user_id=user_id, company_id=company_id, permission_code=key, account_id=aid))


async def _set_user_limits(s: AsyncSession, company_id: str, user_id: str, limits: list[dict]) -> None:
    from decimal import Decimal

    await s.execute(delete(LimitDef).where(LimitDef.company_id == company_id, LimitDef.scope == "user", LimitDef.scope_id == user_id))
    for L in limits:
        s.add(LimitDef(id=uuid7(), company_id=company_id, scope="user", scope_id=user_id, rail=L.get("rail", "*"), sec_code=L.get("sec_code"),
                       currency=L.get("currency"), per_txn=Decimal(str(L["per_txn"])) if L.get("per_txn") not in (None, "") else None,
                       daily=Decimal(str(L["daily"])) if L.get("daily") not in (None, "") else None,
                       weekly=Decimal(str(L["weekly"])) if L.get("weekly") not in (None, "") else None,
                       monthly=Decimal(str(L["monthly"])) if L.get("monthly") not in (None, "") else None))


@handler("user_create")
async def _user_create(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    from sqlalchemy import func

    exists = await s.scalar(select(User.id).where(User.company_id == company_id, func.lower(User.login_id) == p["login_id"].lower()))
    if exists:
        raise AppError("CONFLICT", f"User ID '{p['login_id']}' is already in use.")
    token = security.new_token(24)
    u = User(id=uuid7(), company_id=company_id, user_type="client", login_id=p["login_id"], display_name=p["display_name"], email=p.get("email"),
             mobile=p.get("mobile"), status="pending_activation", password_hash=None, first_login_done=False, must_change_password=True,
             activation_token=security.sha256(token), timezone=p.get("timezone", "America/New_York"), created_by=by)
    s.add(u)
    await s.flush()
    await _set_roles(s, u.id, p.get("role_ids", []))
    if p.get("permissions"):
        await _set_direct_perms(s, u.id, company_id, p["permissions"])
    if p.get("account_authority"):
        await _set_authority(s, u.id, company_id, p["account_authority"])
    if p.get("limits"):
        await _set_user_limits(s, company_id, u.id, p["limits"])
    if u.email:
        link = f"http://localhost:5173/activate?token={token}"
        await notifications.send(s, "email", u.email, f"Hello {u.display_name},\n\nYour eTreasury user '{u.login_id}' is ready. Use this one-time link to "
                                 f"choose your password and set up multi-factor authentication:\n\n{link}\n\nThe link works once.",
                                 subject="Activate your eTreasury access", user_id=u.id, company_id=company_id)
    await alerts.emit(s, "sec.user_added", company_id, title=f"User added: {u.display_name} ({u.login_id})")
    ents.invalidate()
    return {"user_id": u.id, "activation_link_sent": bool(u.email)}


@handler("user_update")
async def _user_update(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    u = await s.get(User, p["user_id"])
    if u is None or u.company_id != company_id:
        raise AppError("NOT_FOUND")
    for k in ("display_name", "email", "mobile", "timezone"):
        if k in p and p[k] is not None:
            setattr(u, k, p[k])
    if "role_ids" in p and p["role_ids"] is not None:
        await _set_roles(s, u.id, p["role_ids"])
    if "permissions" in p and p["permissions"] is not None:
        await _set_direct_perms(s, u.id, company_id, p["permissions"])
    if p.get("account_authority") is not None:
        await _set_authority(s, u.id, company_id, p["account_authority"])
    if p.get("limits") is not None:
        await _set_user_limits(s, company_id, u.id, p["limits"])
    if "can_grant" in p:
        u.can_grant = bool(p["can_grant"])
    ents.invalidate(u.id)
    await alerts.emit(s, "sec.entitlements_changed", company_id, title=f"Access changed for {u.display_name} ({u.login_id})")
    return {"user_id": u.id}


@handler("user_status")
async def _user_status(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    u = await s.get(User, p["user_id"])
    if u is None or u.company_id != company_id:
        raise AppError("NOT_FOUND")
    act = p["action"]
    if act == "suspend":
        u.status = "suspended"
        for sess in (await s.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None)))).all():
            sess.revoked_at = utcnow()
    elif act == "unsuspend":
        u.status = "active" if u.password_hash else "pending_activation"
    elif act == "delete":
        u.status = "deleted"
        u.login_id = f"{u.login_id}~deleted~{u.id[:6]}"
    ents.invalidate(u.id)
    await alerts.emit(s, "sec.admin_action", company_id, title=f"User {act}: {u.display_name}")
    return {"user_id": u.id, "status": u.status}


@handler("user_reset_password")
async def _user_reset_password(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    u = await s.get(User, p["user_id"])
    if u is None or u.company_id != company_id:
        raise AppError("NOT_FOUND")
    token = security.new_token(24)
    u.password_hash = None
    u.must_change_password = True
    u.first_login_done = False
    u.status = "pending_activation"
    u.activation_token = security.sha256(token)
    u.failed_attempts, u.locked_until = 0, None
    for sess in (await s.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None)))).all():
        sess.revoked_at = utcnow()
    if u.email:
        await notifications.send(s, "email", u.email, f"An administrator reset your password. Choose a new one here:\nhttp://localhost:5173/activate?token={token}",
                                 subject="Your password was reset", user_id=u.id, company_id=company_id)
    await alerts.emit(s, "sec.password_changed", company_id, user_id=u.id, title="Your password was reset by an administrator")
    ents.invalidate(u.id)
    return {"user_id": u.id}


@handler("user_reset_mfa")
async def _user_reset_mfa(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    u = await s.get(User, p["user_id"])
    if u is None or u.company_id != company_id:
        raise AppError("NOT_FOUND")
    await s.execute(delete(MfaFactor).where(MfaFactor.user_id == u.id))
    token = security.new_token(24)
    u.activation_token = security.sha256(token)
    if u.email:
        await notifications.send(s, "email", u.email, f"Your MFA enrolment was reset. Set up a new authenticator:\nhttp://localhost:5173/activate?token={token}",
                                 subject="Your MFA was reset", user_id=u.id, company_id=company_id)
    await alerts.emit(s, "sec.mfa_changed", company_id, user_id=u.id, title="Your MFA enrolment was reset by an administrator")
    return {"user_id": u.id}


@handler("user_unlock")
async def _user_unlock(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    u = await s.get(User, p["user_id"])
    if u is None or u.company_id != company_id:
        raise AppError("NOT_FOUND")
    u.failed_attempts, u.locked_until = 0, None
    return {"user_id": u.id}


@handler("role_upsert")
async def _role_upsert(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    if p.get("role_id"):
        r = await s.get(Role, p["role_id"])
        if r is None or r.company_id != company_id or r.is_system:
            raise AppError("FORBIDDEN", "System roles cannot be changed. Copy one to make your own.")
        r.name, r.description = p["name"], p.get("description")
    else:
        r = Role(id=uuid7(), company_id=company_id, name=p["name"], description=p.get("description"), is_system=False, role_type="client", created_by=by)
        s.add(r)
        await s.flush()
    await s.execute(delete(RolePermission).where(RolePermission.role_id == r.id))
    for code in dict.fromkeys(p["permissions"]):
        s.add(RolePermission(role_id=r.id, permission_code=code))
    ents.invalidate()
    return {"role_id": r.id}


@handler("role_delete")
async def _role_delete(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    r = await s.get(Role, p["role_id"])
    if r is None or r.company_id != company_id or r.is_system:
        raise AppError("FORBIDDEN")
    used = await s.scalar(select(UserRole.user_id).where(UserRole.role_id == r.id).limit(1))
    if used:
        raise AppError("CONFLICT", "This role is still assigned to users. Remove it from them first.")
    await s.execute(delete(RolePermission).where(RolePermission.role_id == r.id))
    await s.delete(r)
    return {"role_id": p["role_id"]}


@handler("entitlements_bulk")
async def _entitlements_bulk(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    n = 0
    for ch in p["changes"]:
        u = await s.get(User, ch["user_id"])
        if u is None or u.company_id != company_id:
            continue
        if ch.get("role_ids") is not None:
            await _set_roles(s, u.id, ch["role_ids"])
        cur = set((await s.scalars(select(UserGrant.permission_code).where(UserGrant.user_id == u.id, UserGrant.account_id.is_(None)))).all())
        cur |= set(ch.get("grant", []))
        cur -= set(ch.get("revoke", []))
        await _set_direct_perms(s, u.id, company_id, sorted(cur))
        ents.invalidate(u.id)
        n += 1
    await alerts.emit(s, "sec.entitlements_changed", company_id, title=f"Entitlements changed for {n} user(s)")
    return {"users_changed": n}


@handler("limits_update")
async def _limits_update(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    await _set_user_limits(s, company_id, p["user_id"], p["limits"])
    return {"user_id": p["user_id"]}


@handler("company_settings")
async def _company_settings(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    c = await s.get(Company, company_id)
    c.settings_json = {**(c.settings_json or {}), **p["settings"]}
    if "base_currency" in p["settings"]:
        c.base_currency = p["settings"]["base_currency"]
    return {"settings": c.settings_json}
