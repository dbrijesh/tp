"""ACH authorization rules and PEP+ sync (SPEC_ENHANCEMENTS NOTE-16, NOTE-17). Rules are made by one person and approved by another, sent to PEP+ through FI-037 and acknowledged through FI-038."""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.accounts import Account
from app.models.ops import AchFilterRule, PPException

router = APIRouter(tags=["ach-rules"])
COMPANY_ID_RE = re.compile(r"^[A-Za-z0-9]{10}$")
EXPIRY_WARNING_DAYS = 14


def matches(rule: AchFilterRule, amount: Decimal, today: str | None = None) -> tuple[bool, str | None]:
    """Does this rule allow an entry of this amount today? Returns (allowed, reason code when not)."""
    today = today or clock.today().isoformat()
    if rule.approval_status != "approved":
        return False, "UNAUTHORISED_ORIGINATOR"
    if rule.effective_date and rule.effective_date > today:
        return False, "UNAUTHORISED_ORIGINATOR"
    if rule.expires_at and rule.expires_at < today:
        return False, "EXPIRED_AUTH"
    if rule.rule_type == "single" and rule.exact_amount is not None and amount != rule.exact_amount:
        return False, "OVER_MAX_AMOUNT"
    if rule.rule_type != "single" and rule.max_amount is not None and amount > rule.max_amount:  # legacy filter rules carry max_amount with type "any"
        return False, "OVER_MAX_AMOUNT"
    return True, None


class RuleIn(BaseModel):
    account_id: str
    company_ach_id: str
    company_name: str | None = Field(default=None, max_length=80)
    sec_codes: list[str] = []
    direction: str = Field(default="debit", pattern="^(debit|credit|both)$")
    rule_type: str = Field(pattern="^(single|threshold|any)$")
    amount: str | None = None
    effective_date: date | None = None
    expires_at: date | None = None
    description: str | None = Field(default=None, max_length=200)


def _amount(v: str | None) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        d = Decimal(v)
    except InvalidOperation as e:
        raise AppError("VALIDATION_ERROR", "The amount is not a number.") from e
    if d <= 0:
        raise AppError("VALIDATION_ERROR", "The amount must be above zero.")
    return d


async def _build(db: AsyncSession, ctx: Ctx, b: RuleIn, status: str = "pending") -> AchFilterRule:
    a = await db.get(Account, b.account_id)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Account not found.")
    ctx.need("achfilter.edit", a.id)
    if not COMPANY_ID_RE.match(b.company_ach_id):
        raise AppError("VALIDATION_ERROR", "The ACH company ID is 10 letters or digits.")
    known = {x[0] for x in R.SEC_CODES}
    bad = [c for c in b.sec_codes if c not in known]
    if bad:
        raise AppError("VALIDATION_ERROR", f"{bad[0]} is not a valid SEC code.")
    amt = _amount(b.amount)
    if b.rule_type in ("single", "threshold") and amt is None:
        raise AppError("VALIDATION_ERROR", "Enter the amount for this rule type.")
    if b.expires_at and b.effective_date and b.expires_at < b.effective_date:
        raise AppError("VALIDATION_ERROR", "The expiry date must be after the effective date.")
    if b.expires_at and b.expires_at < clock.today():
        raise AppError("VALIDATION_ERROR", "The expiry date is in the past.")
    return AchFilterRule(id=uuid7(), company_id=a.company_id, account_id=a.id, mode="allow_listed", direction="debit" if b.direction == "both" else b.direction, originator_company_id=b.company_ach_id.upper(),
                         originator_name=b.company_name, max_amount=amt if b.rule_type == "threshold" else None, exact_amount=amt if b.rule_type == "single" else None, sec_codes=b.sec_codes,
                         expires_at=b.expires_at.isoformat() if b.expires_at else None, effective_date=b.effective_date.isoformat() if b.effective_date else None, rule_type=b.rule_type,
                         description=b.description, approval_status=status, sync_status="Not required", created_by=ctx.user_id)


@router.post("/ach-auth-rules")
async def create_rule(body: RuleIn, ctx: Ctx = Depends(require("achfilter.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await _build(db, ctx, body)
    db.add(r)
    await audit(db, ctx, "achrule.created", "ach_filter_rule", r.id, after=body.model_dump(mode="json"))
    return to_dict(r)


@router.get("/ach-auth-rules")
async def list_rules(account_id: str | None = None, status: str | None = None, sync_status: str | None = None, ctx: Ctx = Depends(require("achfilter.view")),
                     db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AchFilterRule).where(AchFilterRule.company_id.in_(ctx.company_ids), AchFilterRule.mode == "allow_listed")
    if account_id:
        q = q.where(AchFilterRule.account_id == account_id)
    if status:
        q = q.where(AchFilterRule.approval_status == status)
    if sync_status:
        q = q.where(AchFilterRule.sync_status == sync_status)
    today = clock.today().isoformat()
    rows = (await db.scalars(q.order_by(AchFilterRule.created_at.desc()))).all()
    return {"items": [{**to_dict(r), "sync_status": "Expired" if r.expires_at and r.expires_at < today else r.sync_status} for r in rows]}


@router.post("/ach-auth-rules/{rid}/approve")
async def approve(rid: str, ctx: Ctx = Depends(require("achfilter.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Maker-checker: a different person approves. Approval queues the rule for PEP+ (FI-037)."""
    r = await get_scoped(db, ctx, AchFilterRule, rid)
    ctx.need("achfilter.edit", r.account_id)
    if r.approval_status != "pending":
        raise AppError("ALREADY_ACTIONED", "This rule is not waiting for approval.")
    if r.created_by == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A different person must approve this rule.")
    r.approval_status, r.approved_by, r.sync_status = "approved", ctx.user_id, "Pending sync"
    a = await db.get(Account, r.account_id)
    if "ach_filter" not in (a.services_json or []):
        a.services_json = [*(a.services_json or []), "ach_filter"]
    await audit(db, ctx, "achrule.approved", "ach_filter_rule", r.id)
    return to_dict(r)


@router.post("/ach-auth-rules/{rid}/reject")
async def reject(rid: str, ctx: Ctx = Depends(require("achfilter.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, AchFilterRule, rid)
    if r.approval_status != "pending":
        raise AppError("ALREADY_ACTIONED", "This rule is not waiting for approval.")
    if r.created_by == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A different person must review this rule.")
    r.approval_status = "rejected"
    await audit(db, ctx, "achrule.rejected", "ach_filter_rule", r.id)
    return to_dict(r)


@router.post("/ach-auth-rules/from-exception/{eid}")
async def pay_and_add_rule(eid: str, rule_type: str = "threshold", ctx: Ctx = Depends(require("achfilter.decision")), db: AsyncSession = Depends(get_db, scope="function")):
    """'Pay and add rule': pays the ACH exception and drafts a rule for its originator, which still needs approval."""
    from app.domain.pospay import service as pp

    e = await get_scoped(db, ctx, PPException, eid)
    if e.kind != "ach" or not e.originator_company_id:
        raise AppError("VALIDATION_ERROR", "Only ACH exceptions with an originator ID can create a rule.")
    ctx.need("achfilter.decision", e.account_id)
    if rule_type not in ("single", "threshold", "any"):
        raise AppError("VALIDATION_ERROR", "Rule type must be single, threshold or any.")
    ctx.need("achfilter.edit", e.account_id)
    await pp.decide(db, ctx, e, "pay")
    r = await _build(db, ctx, RuleIn(account_id=e.account_id, company_ach_id=e.originator_company_id, company_name=e.originator_name, sec_codes=[e.sec_code] if e.sec_code else [],
                                     rule_type=rule_type, amount=format(e.amount, "f") if rule_type != "any" else None, description=f"Created from exception {e.ach_entry_ref}"))
    db.add(r)
    await audit(db, ctx, "achrule.from_exception", "ach_filter_rule", r.id, after={"exception": e.id})
    return {"rule": to_dict(r), "exception_status": e.status}


async def expiry_alerts(s: AsyncSession) -> int:
    """Alert 14 days before a rule expires (once per rule)."""
    limit = (clock.today() + timedelta(days=EXPIRY_WARNING_DAYS)).isoformat()
    n = 0
    for r in (await s.scalars(select(AchFilterRule).where(AchFilterRule.approval_status == "approved", AchFilterRule.expires_at.is_not(None), AchFilterRule.expires_at <= limit,
                                                          AchFilterRule.expires_at >= clock.today().isoformat(), AchFilterRule.expiry_alerted.is_(False)))).all():
        await alerts.emit(s, "fraud.ach_rule_expiring", r.company_id, title=f"ACH rule for {r.originator_name or r.originator_company_id} expires {r.expires_at}", link="/fraud/ach-filters", dedupe_key=f"achexp:{r.id}")
        r.expiry_alerted = True
        n += 1
    return n


# ---- PEP+ sync (FI-037 out, FI-038 ack) ---------------------------------------------------------------------------------------------
async def pending_for_sync(s: AsyncSession) -> list[AchFilterRule]:
    return list((await s.scalars(select(AchFilterRule).where(AchFilterRule.approval_status == "approved", AchFilterRule.sync_status.in_(("Pending sync", "Rejected by PEP+"))).order_by(AchFilterRule.created_at))).all())


async def apply_ack(s: AsyncSession, key: str, ok: bool, reason: str | None) -> bool:
    r = await s.scalar(select(AchFilterRule).where(AchFilterRule.id.startswith(key)).limit(1))
    if r is None:
        return False
    r.sync_status, r.sync_reason, r.synced_at = ("Synced", None, utcnow()) if ok else ("Rejected by PEP+", (reason or "Rejected by PEP+")[:160], utcnow())
    return True


_ = date
