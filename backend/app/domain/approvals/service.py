"""Approval & workflow engine (APPR-01..10). One engine for payments, payees, templates, imports, banks, and (via admin) users/limits/rules.
Supports the fixed model (N approvals per payment type) and configurable variable approvers (rule builder with 'any K of these users/roles' levels)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.entitlements import service as ents
from app.models.entitlements import Role, UserRole
from app.models.identity import User
from app.models.ops import ApprovalAction, ApprovalRequest, ApprovalRule, Delegation

Callback = Callable[[AsyncSession, ApprovalRequest, "Ctx | None"], Awaitable[None]]
ON_APPROVED: dict[str, Callback] = {}
ON_REJECTED: dict[str, Callback] = {}

# permission needed to approve each object type (checked per user when resolving eligibility)
APPROVE_PERM = {"payment": "payments.approve", "payee": "payees.approve", "template": "payments.approve", "import": "payments.approve", "bank": "payees.approve",
                "transfer": "transfers.approve", "pospay": "pospay.decision"}


def on_approved(object_type: str):  # noqa: ANN201
    def deco(fn: Callback) -> Callback:
        ON_APPROVED[object_type] = fn
        return fn

    return deco


def on_rejected(object_type: str):  # noqa: ANN201
    def deco(fn: Callback) -> Callback:
        ON_REJECTED[object_type] = fn
        return fn

    return deco


# ---- rule matching ----------------------------------------------------------------------------------------------
def _cond_match(c: dict, facts: dict) -> bool:  # noqa: C901
    if c.get("rails") and facts.get("rail") not in c["rails"]:
        return False
    if c.get("payment_types") and facts.get("payment_type") not in c["payment_types"]:
        return False
    if c.get("payment_subtypes") and facts.get("payment_subtype") not in c["payment_subtypes"]:
        return False
    if c.get("currencies") and facts.get("currency") not in c["currencies"]:
        return False
    amt = Decimal(str(facts.get("base_amount") or facts.get("amount") or 0))
    if c.get("amount_min") not in (None, "") and amt < Decimal(str(c["amount_min"])):
        return False
    if c.get("amount_max") not in (None, "") and amt > Decimal(str(c["amount_max"])):
        return False
    if c.get("debit_account_ids") and facts.get("debit_account_id") not in c["debit_account_ids"]:
        return False
    if c.get("group_ids") and not (set(facts.get("group_ids") or []) & set(c["group_ids"])):
        return False
    if c.get("payee") == "new" and not facts.get("new_payee"):
        return False
    if c.get("payee") == "existing" and facts.get("new_payee"):
        return False
    if c.get("countries") and facts.get("country") not in c["countries"]:
        return False
    if c.get("source") == "template" and not facts.get("from_template"):
        return False
    if c.get("source") == "free_form" and facts.get("from_template"):
        return False
    if c.get("initiators") and facts.get("initiator_id") not in c["initiators"]:
        return False
    if c.get("entry_modes") and facts.get("entry_mode") not in c["entry_modes"]:
        return False
    return True


RULE_TYPE = {"batch": "payment", "import": "payment", "transfer": "payment", "bank": "payee"}  # object types that share another type's rules


async def match_rule(s: AsyncSession, company_id: str, object_type: str, facts: dict) -> ApprovalRule | None:
    object_type = RULE_TYPE.get(object_type, object_type)
    rules = (await s.scalars(select(ApprovalRule).where(ApprovalRule.company_id == company_id, ApprovalRule.object_type == object_type, ApprovalRule.active.is_(True))
                             .order_by(ApprovalRule.priority, ApprovalRule.created_at))).all()
    for r in rules:
        if _cond_match(r.conditions_json or {}, facts):
            return r
    return None


async def resolve_level(s: AsyncSession, company_id: str, level: dict, object_type: str, exclude_user: str | None = None) -> list[str]:
    """All users who could satisfy this level: named users plus anyone holding a named role, limited to those who hold the approve permission."""
    ids = set(level.get("users") or [])
    roles = level.get("roles") or []
    if roles:
        rows = (await s.scalars(select(UserRole.user_id).join(Role, Role.id == UserRole.role_id).join(User, User.id == UserRole.user_id)
                                .where(Role.name.in_(roles), or_(Role.company_id.is_(None), Role.company_id == company_id), User.company_id == company_id, User.status == "active"))).all()
        ids |= set(rows)
    perm = APPROVE_PERM.get(object_type, "payments.approve")
    out = []
    for uid in ids:
        u = await s.get(User, uid)
        if u is None or u.status != "active" or u.company_id != company_id or uid == exclude_user:
            continue
        ent = await ents.load(s, u)
        if object_type in ("payment", "batch", "template", "import", "transfer"):  # any rail-level approve permission is enough here; the rail check happens on action
            if not any(p.endswith(".approve") and (p.startswith("payments.") or p.startswith("transfers.")) for p in ent.perms):
                continue
        elif not ent.has(perm) and not any(p == perm for p in ent.perms):
            continue
        out.append(uid)
    return sorted(out)


async def create_request(s: AsyncSession, ctx: Ctx, object_type: str, object_id: str, facts: dict, summary: str, amount: Decimal | None = None,
                         currency: str | None = None, company_id: str | None = None, auto: bool = False) -> ApprovalRequest:
    """Pick the matching rule and open a request. Zero levels = auto-approved (e.g. owner of a single-admin company)."""
    cid = company_id or ctx.company_id
    rule = None if auto else await match_rule(s, cid, object_type, facts)  # `auto`: a company control says no approval is needed
    initiator_excluded = bool(ctx.setting("initiator_cannot_approve", True))
    levels = []
    if rule:
        for i, lv in enumerate(rule.levels_json or []):
            eligible = await resolve_level(s, cid, lv, object_type, exclude_user=ctx.user_id if initiator_excluded else None)
            levels.append({"index": i, "name": lv.get("name") or f"Level {i + 1}", "k": int(lv.get("k", 1)), "eligible": eligible, "approvals": [], "done": False})
    for lv in levels:  # a level cannot require more approvals than there are eligible people
        if lv["k"] > max(len(lv["eligible"]), 0) and lv["eligible"]:
            lv["k"] = len(lv["eligible"])
    rid = uuid7()
    from app.approvalpol import service as apol  # bank approval policies on top of the company's own rule: the strictest wins (ENT-34, ENT-37)

    pol = await apol.overlay(s, ctx, cid, object_type, facts, object_id, rid, sum(int(lv["k"]) for lv in levels))
    if pol:
        approvers = [u for u in (await s.scalars(select(User.id).where(User.company_id == cid, User.status == "active", User.user_type == "client"))).all() if u != (ctx.user_id if initiator_excluded else None)]
        if pol["extra_k"]:
            elig = await resolve_level(s, cid, {"users": approvers}, object_type, exclude_user=ctx.user_id if initiator_excluded else None)
            levels.append({"index": len(levels), "name": "Bank policy", "k": min(pol["extra_k"], len(elig)) if elig else pol["extra_k"], "eligible": elig, "approvals": [], "done": False})
        for role in pol["roles"]:
            if not any(role in (lv.get("roles") or []) for lv in (rule.levels_json if rule else [])):
                elig = await resolve_level(s, cid, {"roles": [role.title() if role.islower() else role, role]}, object_type, exclude_user=ctx.user_id if initiator_excluded else None)
                levels.append({"index": len(levels), "name": f"Bank policy: {role}", "k": 1, "eligible": elig, "approvals": [], "done": False})
        extra = [o["type"].replace("_", " ") for o in pol["obligations"]]
        if extra:
            summary = f"{summary} (policy asks for: {', '.join(extra)})"
    req = ApprovalRequest(id=rid, company_id=cid, object_type=object_type, object_id=object_id, rule_id=rule.id if rule else None, levels_json=levels, current_level=0,
                          status="pending", summary=summary, amount=amount, currency=currency, initiator_id=ctx.user_id, created_by=ctx.user_id)
    req.levels_json = levels
    s.add(req)
    await s.flush()
    if not levels or all(lv["k"] == 0 for lv in levels):
        req.status = "approved"
        await _approved(s, req, ctx)
    elif any(not lv["eligible"] for lv in levels):
        # nobody can approve: keep it pending but flag so the UI can explain (the admin must fix rules/entitlements)
        req.summary = f"{summary} (no eligible approver at {next(lv['name'] for lv in levels if not lv['eligible'])})"
    else:
        active = _active_levels(req, rule.ordered if rule else True)
        users = sorted({u for lv in active for u in lv["eligible"]})
        await alerts.emit(s, "pay.needs_approval", cid, user_ids=users, title=f"Approval needed: {summary}", link=f"/approvals?id={req.id}",
                          extra={"amount": amount}, dedupe_key=f"appr:{req.id}")
        for u in users:
            bus.publish("approval.requested", {"company_id": cid, "user_id": u, "request_id": req.id, "object_type": object_type, "summary": summary})
    return req


def _active_levels(req: ApprovalRequest, ordered: bool) -> list[dict]:
    lv = req.levels_json or []
    if ordered:
        return [lv[req.current_level]] if req.current_level < len(lv) else []
    return [x for x in lv if not x["done"]]


async def _rule_ordered(s: AsyncSession, req: ApprovalRequest) -> bool:
    if not req.rule_id:
        return True
    r = await s.get(ApprovalRule, req.rule_id)
    return r.ordered if r else True


async def delegators_for(s: AsyncSession, user_id: str, company_id: str) -> list[str]:
    today = clock.today().isoformat()
    rows = (await s.scalars(select(Delegation.from_user_id).where(Delegation.company_id == company_id, Delegation.to_user_id == user_id, Delegation.start <= today, Delegation.end >= today))).all()
    return list(rows)


async def can_act(s: AsyncSession, ctx: Ctx, req: ApprovalRequest) -> tuple[bool, str | None, str | None]:
    """Returns (allowed, level_name, delegated_from)."""
    if req.status != "pending":
        return False, None, None
    if ctx.setting("initiator_cannot_approve", True) and req.initiator_id == ctx.user_id:
        return False, None, None
    acted = {a for lv in req.levels_json for a in lv["approvals"]}
    if ctx.user_id in acted:
        return False, None, None
    ordered = await _rule_ordered(s, req)
    delegators = await delegators_for(s, ctx.user_id, req.company_id)
    for lv in _active_levels(req, ordered):
        if ctx.user_id in lv["eligible"]:
            return True, lv["name"], None
        for d in delegators:
            if d in lv["eligible"] and d not in acted and d != req.initiator_id:
                return True, lv["name"], d
    return False, None, None


async def act(s: AsyncSession, ctx: Ctx, req: ApprovalRequest, action: str, reason: str | None = None, mfa_event_id: str | None = None) -> ApprovalRequest:
    if req.status != "pending":
        raise AppError("ALREADY_ACTIONED", "This item is no longer waiting for approval.")
    if ctx.setting("initiator_cannot_approve", True) and req.initiator_id == ctx.user_id:
        raise AppError("SELF_APPROVAL")  # APPR-03
    acted = {a for lv in req.levels_json for a in lv["approvals"]}
    if ctx.user_id in acted:
        raise AppError("ALREADY_ACTIONED", "You have already approved this item.")  # APPR-03 same user twice
    ok, level_name, delegated = await can_act(s, ctx, req)
    if not ok:
        raise AppError("FORBIDDEN", "You are not an approver for this item at its current level.")
    if action == "reject":
        if not reason:
            raise AppError("VALIDATION_ERROR", "Give a reason so the initiator knows what to fix.")
        req.status = "rejected"
        s.add(ApprovalAction(id=uuid7(), request_id=req.id, level=req.current_level, user_id=ctx.user_id, action="reject", reason=reason, mfa_event_id=mfa_event_id, delegated_from=delegated))
        await audit(s, ctx, f"approval.{req.object_type}.rejected", req.object_type, req.object_id, reason=reason)
        cb = ON_REJECTED.get(req.object_type)
        if cb:
            await cb(s, req, ctx)
        return req
    levels = [dict(x) for x in req.levels_json]
    ordered = await _rule_ordered(s, req)
    target = next((lv for lv in (levels[req.current_level:req.current_level + 1] if ordered else [x for x in levels if not x["done"]])
                   if ctx.user_id in lv["eligible"] or (delegated and delegated in lv["eligible"])), None)
    assert target is not None
    who = delegated or ctx.user_id
    target["approvals"] = [*target["approvals"], who]
    if len(target["approvals"]) >= target["k"]:
        target["done"] = True
    req.levels_json = levels
    s.add(ApprovalAction(id=uuid7(), request_id=req.id, level=target["index"], user_id=ctx.user_id, action="approve", reason=reason, mfa_event_id=mfa_event_id, delegated_from=delegated))
    await audit(s, ctx, f"approval.{req.object_type}.approved", req.object_type, req.object_id, after={"level": target["name"], "delegated_from": delegated}, reason=reason)
    if all(lv["done"] for lv in levels):
        req.status = "approved"
        await _approved(s, req, ctx)
    else:
        if ordered and target["done"]:
            req.current_level = target["index"] + 1
            nxt = levels[req.current_level]
            await alerts.emit(s, "pay.needs_approval", req.company_id, user_ids=nxt["eligible"], title=f"Approval needed: {req.summary}", link=f"/approvals?id={req.id}",
                              dedupe_key=f"appr:{req.id}:{req.current_level}")
            for u in nxt["eligible"]:
                bus.publish("approval.requested", {"company_id": req.company_id, "user_id": u, "request_id": req.id, "object_type": req.object_type, "summary": req.summary})
    return req


async def _approved(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    cb = ON_APPROVED.get(req.object_type)
    if cb:
        await cb(s, req, ctx)


# ---- inbox / queries ---------------------------------------------------------------------------------------------------
async def _item(s: AsyncSession, ctx: Ctx, r: ApprovalRequest, names: dict) -> dict:
    ok, lvl, deleg = await can_act(s, ctx, r)
    return {"id": r.id, "object_type": r.object_type, "object_id": r.object_id, "summary": r.summary, "amount": r.amount, "currency": r.currency, "status": r.status,
            "created_at": r.created_at, "initiator": names.get(r.initiator_id), "initiator_id": r.initiator_id, "can_act": ok, "level": lvl, "delegated_from": deleg,
            "levels": [{"name": lv["name"], "k": lv["k"], "done": lv["done"], "approved_by": [names.get(u, u) for u in lv["approvals"]],
                        "eligible": [names.get(u, u) for u in lv["eligible"]]} for lv in r.levels_json], "current_level": r.current_level}


async def inbox(s: AsyncSession, ctx: Ctx, limit: int = 100, scope: str = "mine", object_type: str | None = None, offset: int = 0) -> dict:
    stmt = select(ApprovalRequest).where(ApprovalRequest.company_id.in_(ctx.company_ids), ApprovalRequest.status == "pending")
    if object_type:
        stmt = stmt.where(ApprovalRequest.object_type == object_type)
    rows = (await s.scalars(stmt.order_by(ApprovalRequest.created_at.desc()).limit(2000))).all()
    names = {u.id: u.display_name for u in (await s.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    items = []
    for r in rows:
        it = await _item(s, ctx, r, names)
        if scope == "mine" and not it["can_act"]:
            continue
        if scope == "others" and it["can_act"]:
            continue
        items.append(it)
    return {"items": items[offset:offset + limit], "total": len(items)}


async def expire_due(s: AsyncSession) -> int:
    """APPR-06: items not fully approved by the rail cut-off on their value date go to EXPIRED with notification."""
    from app.core.calendars import calendars
    from app.models.payments import Payment

    today = clock.today().isoformat()
    n = 0
    pays = (await s.scalars(select(Payment).where(Payment.status == "PENDING_APPROVAL", Payment.value_date <= today))).all()
    for p in pays:
        rail = "ach_same_day" if p.same_day_ach else p.rail
        st = calendars.cutoff_status(rail if rail not in ("ach_credit", "ach_debit") else "ach", product="*", currency=p.currency)
        if p.value_date < today or (st["business_day"] and not st["open"]):
            from app.domain.payments import statemachine as sm

            await sm.transition(s, p, "EXPIRED", "system", "Not fully approved before the cut-off on the value date. Re-date it to send.")
            req = await s.scalar(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id, ApprovalRequest.status == "pending"))
            if req:
                req.status = "expired"
            n += 1
    return n


_ = (func, timedelta, utcnow, Any)
