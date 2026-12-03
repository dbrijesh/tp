"""Phase 21 governance (SPEC_ENHANCEMENTS 6.5-6.6): staff access reviews with escalation (ENT-19, SAM-101), unmask with reason and expiry (ENT-28), break-glass (ENT-29)."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.entitlements import service as ents
from app.entitlements.catalog import STAFF_LABELS
from app.models.accounts import Account
from app.models.ent2 import RecertCampaign, RecertItem
from app.models.enh21 import BreakGlass, UnmaskGrant
from app.models.identity import User

UNMASK_MINUTES = 30
BREAK_GLASS_HOURS = 2
CASE_REQUIRED_ROLES = {"account_researcher", "help_desk_2"}
STAFF_ROLE_PREFIX = "staff_role:"


# ---- staff access reviews (SAM-101) ------------------------------------------------------------------------------------------------
async def open_staff_campaign(s: AsyncSession, ctx, name: str, due_on: str | None, dormant_days: int = 60) -> RecertCampaign:
    """One line per staff member's role. Dormant staff (no sign-in for N days) are pre-flagged so reviewers see them first."""
    camp = RecertCampaign(id=uuid7(), company_id=None, name=name, audience="bank", due_on=due_on, created_by=ctx.user_id)
    s.add(camp)
    now = utcnow()
    for u in (await s.scalars(select(User).where(User.user_type == "bank", User.status == "active", User.staff_role.is_not(None)))).all():
        idle = (now - u.last_login_at).days if u.last_login_at else None
        risk = "Never signed in" if idle is None else (f"No sign-in for {idle} days" if idle > dormant_days else None)
        if risk is None and u.staff_role in ("platform_admin", "sam_super_admin"):
            risk = "Full administrative access"
        s.add(RecertItem(id=uuid7(), campaign_id=camp.id, user_id=u.id, subject_desc=f"Staff role: {STAFF_LABELS.get(u.staff_role, u.staff_role)}", permission_code=STAFF_ROLE_PREFIX + u.staff_role,
                         last_used_at=u.last_login_at, risk_flag=risk))
    await audit(s, ctx, "ent.recert.opened", "recert_campaign", camp.id, after={"name": name, "audience": "bank"})
    await s.flush()
    return camp


async def decide_staff_item(s: AsyncSession, ctx, item: RecertItem, decision: str) -> RecertItem:
    if decision not in ("certify", "revoke"):
        raise AppError("VALIDATION_ERROR", "Choose certify or revoke.")
    if item.user_id == ctx.user_id:
        raise AppError("SELF_APPROVAL", "You cannot certify your own access.")
    item.decision, item.decided_by, item.decided_at = decision, ctx.user_id, utcnow()
    if decision == "revoke":
        u = await s.get(User, item.user_id)
        if u is not None and u.staff_role == (item.permission_code or "").removeprefix(STAFF_ROLE_PREFIX):
            u.staff_role = None
        ents.invalidate(item.user_id)
    await audit(s, ctx, f"ent.recert.{decision}", "recert_item", item.id, after={"user_id": item.user_id, "what": item.subject_desc})
    return item


async def escalate_overdue(s: AsyncSession) -> int:
    """Un-actioned lines in a campaign past its due date are marked escalated to the bank. Run daily (BJ-13)."""
    today = clock.today().isoformat()
    n = 0
    for camp in (await s.scalars(select(RecertCampaign).where(RecertCampaign.status == "open", RecertCampaign.due_on.is_not(None), RecertCampaign.due_on < today))).all():
        for it in (await s.scalars(select(RecertItem).where(RecertItem.campaign_id == camp.id, RecertItem.decision.is_(None), RecertItem.escalated.is_(False)))).all():
            it.escalated = True
            n += 1
    return n


async def close_campaign(s: AsyncSession, ctx, camp: RecertCampaign) -> RecertCampaign:
    pending = (await s.scalars(select(RecertItem.id).where(RecertItem.campaign_id == camp.id, RecertItem.decision.is_(None)))).all()
    if pending:
        raise AppError("VALIDATION_ERROR", f"{len(pending)} lines still need a decision. Certify or revoke them, then close the campaign.")
    camp.status = "closed"
    await audit(s, ctx, "ent.recert.closed", "recert_campaign", camp.id)
    return camp


# ---- unmask (ENT-28) ---------------------------------------------------------------------------------------------------------------------
async def unmask_account(s: AsyncSession, ctx, account_id: str, reason: str, case_no: str | None) -> dict:
    u = ctx.user
    if u.staff_role in CASE_REQUIRED_ROLES and not case_no:
        raise AppError("VALIDATION_ERROR", "Your role needs a case number to see a full account number.")
    a = await s.get(Account, account_id)
    if a is None:
        raise AppError("NOT_FOUND", "Account not found.")
    exp = utcnow() + timedelta(minutes=UNMASK_MINUTES)
    s.add(UnmaskGrant(id=uuid7(), staff_user_id=u.id, company_id=a.company_id, object_type="account", object_id=a.id, field="account_number", reason=reason, case_no=case_no, expires_at=exp, created_by=u.id))
    await audit(s, ctx, "sam.unmask", "account", a.id, after={"field": "account_number", "case_no": case_no, "expires_at": exp.isoformat()}, reason=reason, company_id=a.company_id)
    return {"account_id": a.id, "account_number": security.decrypt(a.account_number_enc) if a.account_number_enc else None, "expires_at": exp.isoformat(), "valid_minutes": UNMASK_MINUTES}


async def unmasked_value(s: AsyncSession, ctx, account_id: str) -> dict:
    g = await s.scalar(select(UnmaskGrant).where(UnmaskGrant.staff_user_id == ctx.user_id, UnmaskGrant.object_id == account_id, UnmaskGrant.field == "account_number",
                                                   UnmaskGrant.expires_at > utcnow()).order_by(UnmaskGrant.expires_at.desc()).limit(1))
    a = await s.get(Account, account_id)
    if a is None:
        raise AppError("NOT_FOUND", "Account not found.")
    if g is None:
        return {"account_id": a.id, "account_number": security.mask_account(a.account_number_last4), "masked": True, "note": "Give a reason to see the full number. Access lasts 30 minutes."}
    return {"account_id": a.id, "account_number": security.decrypt(a.account_number_enc) if a.account_number_enc else None, "masked": False, "expires_at": g.expires_at.isoformat()}


# ---- break-glass (ENT-29) ----------------------------------------------------------------------------------------------------------------
async def request_break_glass(s: AsyncSession, ctx, reason: str) -> BreakGlass:
    if ctx.user.staff_role != "platform_admin":
        raise AppError("FORBIDDEN", "Only a platform administrator can ask for emergency access.")
    open_ = await s.scalar(select(BreakGlass.id).where(BreakGlass.staff_user_id == ctx.user_id, BreakGlass.status.in_(["requested", "active"])))
    if open_:
        raise AppError("CONFLICT", "You already have an emergency access request open.")
    bg = BreakGlass(id=uuid7(), staff_user_id=ctx.user_id, reason=reason, created_by=ctx.user_id)
    s.add(bg)
    await audit(s, ctx, "breakglass.requested", "break_glass", bg.id, reason=reason)
    return bg


async def decide_break_glass(s: AsyncSession, ctx, bg: BreakGlass, approve: bool) -> BreakGlass:
    if bg.status != "requested":
        raise AppError("ALREADY_ACTIONED")
    if bg.staff_user_id == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A second platform administrator must approve emergency access.")
    if not approve:
        bg.status = "rejected"
    else:
        bg.status, bg.approved_by = "active", ctx.user_id
        bg.starts_at = utcnow()
        bg.expires_at = bg.starts_at + timedelta(hours=BREAK_GLASS_HOURS)
    ents.invalidate(bg.staff_user_id)
    await audit(s, ctx, "breakglass.approved" if approve else "breakglass.rejected", "break_glass", bg.id)
    return bg


async def end_break_glass(s: AsyncSession, ctx, bg: BreakGlass) -> BreakGlass:
    if bg.status == "active":
        bg.status = "ended"
        bg.expires_at = utcnow()
        ents.invalidate(bg.staff_user_id)
        await audit(s, ctx, "breakglass.ended", "break_glass", bg.id)
    return bg


async def expire_break_glass(s: AsyncSession) -> int:
    rows = (await s.scalars(select(BreakGlass).where(BreakGlass.status == "active", BreakGlass.expires_at <= utcnow()))).all()
    for r in rows:
        r.status = "expired"
        ents.invalidate(r.staff_user_id)
    return len(rows)


async def active_break_glass(s: AsyncSession, user_id: str) -> BreakGlass | None:
    return await s.scalar(select(BreakGlass).where(BreakGlass.staff_user_id == user_id, BreakGlass.status == "active", BreakGlass.expires_at > utcnow()).limit(1))


async def break_glass_activity(s: AsyncSession, bg: BreakGlass) -> list[dict]:
    """Everything the person did while the emergency role was on, for the reviewer."""
    from app.models.platform import AuditEvent
    if bg.starts_at is None:
        return []
    end = bg.expires_at or utcnow()
    rows = (await s.scalars(select(AuditEvent).where(AuditEvent.actor_user_id == bg.staff_user_id, AuditEvent.occurred_at >= bg.starts_at, AuditEvent.occurred_at <= end,
                                                     AuditEvent.action.not_like("breakglass.%")).order_by(AuditEvent.occurred_at))).all()
    return [{"at": r.occurred_at.isoformat(), "action": r.action, "object_type": r.object_type, "object_id": r.object_id} for r in rows]
