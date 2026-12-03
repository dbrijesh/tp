"""Approvals endpoints (SPEC 9.1 APPROVALS): inbox, act, bulk, rules (+simulator), delegations, fixed approval table."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import registries as R
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.admin import service as admin_svc
from app.domain.approvals import service as svc
from app.entitlements import service as ents
from app.models.identity import User
from app.models.ops import ApprovalAction, ApprovalRequest, ApprovalRule, Delegation

router = APIRouter(tags=["approvals"])
# object-specific permission checks before acting (e.g. per-rail approve permission for payments); registered by owning modules
ACT_CHECKS: dict[str, Callable[[AsyncSession, Ctx, ApprovalRequest], Awaitable[None]]] = {}


async def _load(db: AsyncSession, ctx: Ctx, rid: str) -> ApprovalRequest:
    r = await db.get(ApprovalRequest, rid)
    if r is None or r.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    return r


@router.get("/approvals")
async def inbox(scope: str = Query("mine", pattern="^(mine|others|all)$"), object_type: str | None = None, limit: int = Query(100, le=500), offset: int = 0,
                ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Approval inbox (APPR-04): mine = I can act now; others = waiting on someone else."""
    return await svc.inbox(db, ctx, limit, scope, object_type, offset)


@router.get("/approvals/{rid}")
async def approval_detail(rid: str, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await _load(db, ctx, rid)
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    item = await svc._item(db, ctx, r, names)
    acts = (await db.scalars(select(ApprovalAction).where(ApprovalAction.request_id == r.id).order_by(ApprovalAction.at))).all()
    item["actions"] = [{"user": names.get(a.user_id, a.user_id), "action": a.action, "reason": a.reason, "at": a.at.isoformat(), "level": a.level,
                        "delegated_from": names.get(a.delegated_from) if a.delegated_from else None} for a in acts]
    return item


class ActIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


async def _step_up_if_needed(db: AsyncSession, request: Request, ctx: Ctx, reqs: list[ApprovalRequest]) -> None:
    thr = float(ctx.setting("step_up_threshold", 10000))
    total = sum(float(r.amount or 0) for r in reqs)  # AUTH-03: above-threshold approvals need a fresh MFA proof
    if any(float(r.amount or 0) >= thr for r in reqs) or total >= thr:
        await auth.require_step_up(db, request, ctx, "approve_payments", {"count": len(reqs), "total": f"{total:.2f}", "currency": reqs[0].currency if reqs else None})


@router.post("/approvals/{rid}/approve")
async def approve(rid: str, body: ActIn, request: Request, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await _load(db, ctx, rid)
    if r.object_type in ACT_CHECKS:
        await ACT_CHECKS[r.object_type](db, ctx, r)
    await _step_up_if_needed(db, request, ctx, [r])
    r = await svc.act(db, ctx, r, "approve", body.reason)
    return {"id": r.id, "status": r.status}


@router.post("/approvals/{rid}/reject")
async def reject(rid: str, body: ActIn, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await _load(db, ctx, rid)
    if r.object_type in ACT_CHECKS:
        await ACT_CHECKS[r.object_type](db, ctx, r)
    r = await svc.act(db, ctx, r, "reject", body.reason)
    return {"id": r.id, "status": r.status}


class BulkIn(BaseModel):
    request_ids: list[str] = Field(min_length=1, max_length=200)
    action: str = Field(pattern="^(approve|reject)$")
    reason: str | None = None


@router.post("/approvals/bulk")
async def bulk(body: BulkIn, request: Request, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """APPR-04: bulk approve with ONE step-up challenge for the whole action, showing the total."""
    reqs = [await _load(db, ctx, i) for i in body.request_ids]
    if body.action == "approve":
        await _step_up_if_needed(db, request, ctx, reqs)
    results, errors = [], []
    for r in reqs:
        try:
            async with db.begin_nested():
                if r.object_type in ACT_CHECKS:
                    await ACT_CHECKS[r.object_type](db, ctx, r)
                r = await svc.act(db, ctx, r, body.action, body.reason)
            results.append({"id": r.id, "status": r.status})
        except AppError as e:
            errors.append({"id": r.id, "code": e.code, "message": e.message})
    return {"done": results, "failed": errors, "total": len(reqs)}


# ---------------------------------------------------- rules (APPR-01, 02, 09, 10) -------------------------------------------------
class LevelIn(BaseModel):
    name: str | None = None
    k: int = Field(default=1, ge=1, le=10)
    roles: list[str] = []
    users: list[str] = []


class RuleIn(BaseModel):
    object_type: str = "payment"
    name: str = Field(min_length=2, max_length=100)
    priority: int = Field(default=100, ge=1, le=10000)
    conditions: dict = {}
    levels: list[LevelIn] = []
    ordered: bool = True
    separate_release: bool = False
    active: bool = True


CONDITION_KEYS = {"rails", "payment_types", "payment_subtypes", "currencies", "amount_min", "amount_max", "debit_account_ids", "group_ids", "payee", "countries", "source",
                  "initiators", "entry_modes"}


def _validate_rule(body: RuleIn) -> None:
    bad = set(body.conditions) - CONDITION_KEYS
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown condition '{sorted(bad)[0]}'.")
    if len(body.levels) > 6:
        raise AppError("VALIDATION_ERROR", "A rule can have at most 6 approval levels.")
    for lv in body.levels:
        if not lv.roles and not lv.users:
            raise AppError("VALIDATION_ERROR", "Each level needs at least one role or user.")


@router.get("/approval-rules")
async def list_rules(object_type: str | None = None, include_history: bool = False, ctx: Ctx = Depends(require("admin.approval_rules.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ApprovalRule).where(ApprovalRule.company_id == ctx.company_id)
    if object_type:
        stmt = stmt.where(ApprovalRule.object_type == object_type)
    if not include_history:
        stmt = stmt.where(ApprovalRule.active.is_(True))
    rows = (await db.scalars(stmt.order_by(ApprovalRule.object_type, ApprovalRule.priority))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id))).all()}
    return {"items": [{**to_dict(r), "users_resolved": {u: names.get(u) for lv in (r.levels_json or []) for u in lv.get("users", [])}} for r in rows]}


@router.post("/approval-rules")
async def create_rule(body: RuleIn, request: Request, ctx: Ctx = Depends(require("admin.approval_rules.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    _validate_rule(body)
    await auth.require_step_up(db, request, ctx, "admin_approval_rule")
    return await admin_svc.submit(db, ctx, "approval_rule_upsert", body.model_dump(), f"Add approval rule '{body.name}'", {"before": None, "after": body.model_dump()})


@router.put("/approval-rules/{rule_id}")
async def update_rule(rule_id: str, body: RuleIn, request: Request, ctx: Ctx = Depends(require("admin.approval_rules.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ApprovalRule, rule_id)
    _validate_rule(body)
    await auth.require_step_up(db, request, ctx, "admin_approval_rule")
    return await admin_svc.submit(db, ctx, "approval_rule_upsert", {**body.model_dump(), "rule_id": r.id}, f"Change approval rule '{r.name}' (new version {r.rule_version + 1})",
                                  {"before": {"name": r.name, "priority": r.priority, "conditions": r.conditions_json, "levels": r.levels_json}, "after": body.model_dump()})


@router.delete("/approval-rules/{rule_id}")
async def delete_rule(rule_id: str, request: Request, ctx: Ctx = Depends(require("admin.approval_rules.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ApprovalRule, rule_id)
    await auth.require_step_up(db, request, ctx, "admin_approval_rule")
    return await admin_svc.submit(db, ctx, "approval_rule_delete", {"rule_id": r.id}, f"Remove approval rule '{r.name}'", {"before": {"name": r.name}, "after": None})


@admin_svc.handler("approval_rule_upsert")
async def _rule_upsert(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    """APPR-10: every change creates a new version; the previous version is kept inactive for the history."""
    version = 1
    if p.get("rule_id"):
        old = await s.get(ApprovalRule, p["rule_id"])
        if old is None or old.company_id != company_id:
            raise AppError("NOT_FOUND")
        old.active = False
        version = old.rule_version + 1
    r = ApprovalRule(id=uuid7(), company_id=company_id, object_type=p["object_type"], name=p["name"], priority=p["priority"], conditions_json=p["conditions"],
                     levels_json=[{"name": lv.get("name"), "k": lv["k"], "roles": lv["roles"], "users": lv["users"]} for lv in p["levels"]], ordered=p["ordered"],
                     separate_release=p["separate_release"], active=p["active"], rule_version=version, created_by=by)
    s.add(r)
    return {"rule_id": r.id, "version": version}


@admin_svc.handler("approval_rule_delete")
async def _rule_delete(s: AsyncSession, company_id: str, by: str, p: dict) -> dict:
    r = await s.get(ApprovalRule, p["rule_id"])
    if r is None or r.company_id != company_id:
        raise AppError("NOT_FOUND")
    r.active = False
    return {"rule_id": r.id}


class SimIn(BaseModel):
    object_type: str = "payment"
    rail: str | None = None
    payment_type: str | None = None
    payment_subtype: str | None = None
    amount: str = "0"
    currency: str = "USD"
    debit_account_id: str | None = None
    new_payee: bool = False
    country: str | None = None
    from_template: bool = False
    initiator_id: str | None = None
    entry_mode: str = "single"


@router.post("/approval-rules/simulate")
async def simulate(body: SimIn, ctx: Ctx = Depends(require("admin.approval_rules.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """APPR-09: enter a sample payment, see which rule matches and who would need to approve."""
    facts = {**body.model_dump(), "base_amount": body.amount}
    initiator = body.initiator_id or ctx.user_id
    rule = await svc.match_rule(db, ctx.company_id, body.object_type, facts)
    if rule is None:
        return {"matched": None, "message": "No rule matches: the item needs no approval."}
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id))).all()}
    levels = []
    for i, lv in enumerate(rule.levels_json or []):
        elig = await svc.resolve_level(db, ctx.company_id, lv, body.object_type, exclude_user=initiator if ctx.setting("initiator_cannot_approve", True) else None)
        levels.append({"order": i + 1, "name": lv.get("name") or f"Level {i + 1}", "approvals_needed": lv.get("k", 1), "eligible": [names.get(u, u) for u in elig]})
    return {"matched": {"id": rule.id, "name": rule.name, "priority": rule.priority, "version": rule.rule_version, "ordered": rule.ordered, "separate_release": rule.separate_release},
            "levels": levels}


class FixedIn(BaseModel):
    payment_type: str
    approvals: int = Field(ge=0, le=5)
    separate_release: bool = False


@router.get("/approvals-fixed")
async def fixed_table(ctx: Ctx = Depends(require("admin.approval_rules.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """APPR-01: fixed approval system - N approvals (0-5) per payment type with an optional separate release step."""
    rules = (await db.scalars(select(ApprovalRule).where(ApprovalRule.company_id == ctx.company_id, ApprovalRule.object_type == "payment", ApprovalRule.active.is_(True),
                                                       ApprovalRule.name.like("Fixed:%")))).all()
    by_type = {}
    for r in rules:
        for t in (r.conditions_json or {}).get("payment_types", []):
            by_type[t] = {"approvals": (r.levels_json[0]["k"] if r.levels_json else 0), "separate_release": r.separate_release, "rule_id": r.id}
    types = sorted({n["payment_type"] for n in R.PAYMENT_TREE})
    return {"items": [{"payment_type": t, **by_type.get(t, {"approvals": None, "separate_release": False, "rule_id": None})} for t in types]}


@router.put("/approvals-fixed")
async def set_fixed(body: list[FixedIn], request: Request, ctx: Ctx = Depends(require("admin.approval_rules.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "admin_approval_rule")
    out = []
    for f in body:
        payload = {"object_type": "payment", "name": f"Fixed: {f.payment_type}", "priority": 500, "conditions": {"payment_types": [f.payment_type]}, "ordered": True,
                   "separate_release": f.separate_release, "active": True,
                   "levels": [] if f.approvals == 0 else [{"name": f"{f.approvals} approval(s)", "k": f.approvals, "roles": ["Payment Approver", "Treasury Manager"], "users": []}]}
        existing = await db.scalar(select(ApprovalRule).where(ApprovalRule.company_id == ctx.company_id, ApprovalRule.name == f"Fixed: {f.payment_type}", ApprovalRule.active.is_(True)))
        if existing:
            payload["rule_id"] = existing.id
        out.append(await admin_svc.submit(db, ctx, "approval_rule_upsert", payload, f"Fixed approvals for {f.payment_type}: {f.approvals}", {"before": None, "after": payload}))
    return {"results": out}


# ---------------------------------------------------- delegation (APPR-07) -----------------------------------------------------
class DelegationIn(BaseModel):
    to_user_id: str
    start: date
    end: date


@router.get("/delegations")
async def delegations(ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Delegation).where(Delegation.company_id.in_(ctx.company_ids), (Delegation.from_user_id == ctx.user_id) | (Delegation.to_user_id == ctx.user_id)))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    return {"items": [{**to_dict(d), "from_name": names.get(d.from_user_id), "to_name": names.get(d.to_user_id)} for d in rows]}


@router.post("/delegations")
async def create_delegation(body: DelegationIn, ctx: Ctx = Depends(require("approvals.delegate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Out-of-office delegate for a date range. The delegate must already hold approval permission."""
    if body.end < body.start:
        raise AppError("VALIDATION_ERROR", "The end date must be after the start date.")
    to = await db.get(User, body.to_user_id)
    if to is None or to.company_id not in ctx.company_ids or to.status != "active" or to.id == ctx.user_id:
        raise AppError("VALIDATION_ERROR", "Choose another active user in your company.")
    te = await ents.load(db, to)
    if not any(p.endswith(".approve") for p in te.perms):
        raise AppError("VALIDATION_ERROR", f"{to.display_name} does not hold approval permission, so cannot be a delegate.")
    d = Delegation(id=uuid7(), company_id=ctx.company_id, from_user_id=ctx.user_id, to_user_id=to.id, start=body.start.isoformat(), end=body.end.isoformat(), created_by=ctx.user_id)
    db.add(d)
    await audit(db, ctx, "approval.delegation_created", "delegation", d.id, after=body.model_dump(mode="json"))
    return to_dict(d)


@router.delete("/delegations/{did}")
async def delete_delegation(did: str, ctx: Ctx = Depends(require("approvals.delegate")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await db.get(Delegation, did)
    if d is None or d.from_user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(d)
    return {"ok": True}


_ = clock
