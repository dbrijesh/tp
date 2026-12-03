"""Approval policies, the what-if simulator, rule migration and fraud locks (SPEC_BANK_ADMIN 6.2, ENT-34..45)."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvalpol import service as ap
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require, require_bo
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.entitlements import service as ents
from app.models.bank_admin import Policy
from app.models.identity import Company, User
from app.models.ops import ApprovalRule
from app.models.policy31 import FraudLock
from app.policy import core

router = APIRouter(tags=["approval-policy"])


class SimIn(BaseModel):
    body: dict
    days: int = 90


# ---- bank: simulator, explain, taxonomy, rule conversion -----------------------------------------------------------
@router.post("/sam/approval-policies/simulate")
async def simulate(body: SimIn, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    return await ap.simulate(db, body.body, max(1, min(body.days, 90)))


@router.get("/sam/approval-policies/explain/{request_id}")
async def explain(request_id: str, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    return await ap.explain(db, request_id)


@router.get("/sam/taxonomy")
async def taxonomy(ctx: Ctx = Depends(require_bo("bo.policy.view"))):
    t = ap.taxonomy()
    return {"rails": [{"rail": r, **v} for r, v in t["rails"].items()], "received": [{"direction": d, **v} for d, v in t["received"].items()]}


@router.get("/sam/approval-policies/convert-rules")
async def convert_rules(company_id: str | None = Query(None), ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    """ENT-37: each company rule shown as the policy it becomes."""
    q = select(ApprovalRule).where(ApprovalRule.active.is_(True), ApprovalRule.object_type == "payment")
    if company_id:
        q = q.where(ApprovalRule.company_id == company_id)
    return {"items": [{"rule_id": r.id, "company_id": r.company_id, "name": r.name, "policy": ap.rule_to_policy(r)} for r in (await db.scalars(q.limit(200))).all()]}


class OverlayIn(BaseModel):
    on: bool


@router.post("/sam/companies/{cid}/approval-overlay")
async def set_overlay(cid: str, body: OverlayIn, ctx: Ctx = Depends(require_bo("bo.policy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await db.get(Company, cid)
    if co is None:
        raise AppError("NOT_FOUND", "That company does not exist.")
    co.settings_json = {**(co.settings_json or {}), "approval_policy_overlay": body.on}
    await audit(db, ctx, "config.approval_overlay_set", "company", cid, after={"on": body.on}, reason="Approval policy overlay", company_id=cid)
    return {"on": body.on}


# ---- client: own policy within bounds ------------------------------------------------------------------------------------
class PolicyIn(BaseModel):
    body: dict
    tests: list[dict]


@router.get("/approval-policy")
async def my_policy(ctx: Ctx = Depends(require("admin.policy")), db: AsyncSession = Depends(get_db_read)):
    co = await db.get(Company, ctx.company_id)
    cp = (co.settings_json or {}).get("approval_policy")
    banks = (await db.scalars(select(Policy).where(Policy.kind == "approval", Policy.active_version.is_not(None)))).all()
    return {"overlay_on": bool((co.settings_json or {}).get("approval_policy_overlay")), "policy": cp, "bounds": {"max_approvers": ap.MAX_APPROVERS, "allowed_obligations": list(ap.OBLIGATIONS_ALLOWED)},
            "bank_policies": [{"key": p.key, "name": p.name, "description": p.description} for p in banks]}


@router.post("/approval-policy/test")
async def test_policy(body: PolicyIn, ctx: Ctx = Depends(require("admin.policy"))):
    return {"results": core.run_tests(body.body, body.tests), "problems": ap.check_company_policy(body.body, body.tests)}


@router.post("/approval-policy/simulate")
async def my_simulate(body: SimIn, ctx: Ctx = Depends(require("admin.policy")), db: AsyncSession = Depends(get_db_read)):
    return await ap.simulate(db, body.body, max(1, min(body.days, 90)), company_id=ctx.company_id)


@router.put("/approval-policy")
async def save_policy(body: PolicyIn, ctx: Ctx = Depends(require("admin.policy")), db: AsyncSession = Depends(get_db, scope="function")):
    bad = ap.check_company_policy(body.body, body.tests)
    if bad:
        raise AppError("VALIDATION_ERROR", bad[0])
    co = await db.get(Company, ctx.company_id)
    cur = (co.settings_json or {}).get("approval_policy") or {}
    ver = int(cur.get("version", 0)) + 1
    co.settings_json = {**(co.settings_json or {}), "approval_policy": {"body": body.body, "tests": body.tests, "version": ver}}
    await audit(db, ctx, "config.approval_policy_saved", "company", co.id, before={"version": cur.get("version")}, after={"version": ver, "rules": [r.get("id") for r in body.body["rules"]]}, reason="Company approval policy", company_id=co.id)
    return {"version": ver}


# ---- fraud locks (ENT-41) ----------------------------------------------------------------------------------------------
class LockIn(BaseModel):
    scope: str
    user_id: str | None = None
    company_id: str | None = None
    permission: str | None = None
    reason: str
    case_ref: str | None = None
    hours: int = 24


@router.get("/sam/fraud-locks")
async def locks(ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(FraudLock).order_by(FraudLock.created_at.desc()).limit(100))).all()
    now = utcnow()
    return {"items": [{"id": r.id, "scope": r.scope, "user_id": r.user_id, "company_id": r.company_id, "permission": r.permission, "reason": r.reason, "case_ref": r.case_ref, "source": r.source,
                       "expires_at": r.expires_at.isoformat() if r.expires_at else None, "status": "expired" if r.status == "active" and r.expires_at and r.expires_at <= now else r.status} for r in rows]}


@router.post("/sam/fraud-locks")
async def place_lock(body: LockIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.scope not in ("user", "company", "permission"):
        raise AppError("VALIDATION_ERROR", "A lock is on a user, a company or a permission.")
    if not body.reason.strip():
        raise AppError("VALIDATION_ERROR", "Say why you are placing the lock.")
    if not 1 <= body.hours <= 24 * 30:
        raise AppError("VALIDATION_ERROR", "A lock lasts between 1 hour and 30 days. Place it again if you need longer.")
    if (body.scope == "user" and not body.user_id) or (body.scope == "company" and not body.company_id) or (body.scope == "permission" and not body.permission):
        raise AppError("VALIDATION_ERROR", f"Say which {body.scope} to lock.")
    cid = body.company_id
    if body.scope == "user":
        u = await db.get(User, body.user_id)
        if u is None:
            raise AppError("NOT_FOUND", "That user does not exist.")
        cid = cid or u.company_id
    row = FraudLock(id=uuid7(), scope=body.scope, user_id=body.user_id, company_id=body.company_id, permission=body.permission, reason=body.reason, case_ref=body.case_ref, source="analyst",
                    placed_by=ctx.user_id, expires_at=utcnow() + timedelta(hours=body.hours), status="active")
    db.add(row)
    ents.invalidate()
    await audit(db, ctx, "fraud.lock_placed", "fraud_lock", row.id, after={"scope": body.scope, "case": body.case_ref, "hours": body.hours}, reason=body.reason, company_id=cid)
    return {"id": row.id, "expires_at": row.expires_at.isoformat()}


class ReleaseIn(BaseModel):
    reason: str


@router.post("/sam/fraud-locks/{lid}/release")
async def release_lock(lid: str, body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.get(FraudLock, lid)
    if row is None or row.status != "active":
        raise AppError("NOT_FOUND", "There is no active lock with that id.")
    if not body.reason.strip():
        raise AppError("VALIDATION_ERROR", "Say why you are releasing the lock.")
    row.status, row.released_by = "released", ctx.user_id
    ents.invalidate()
    await audit(db, ctx, "fraud.lock_released", "fraud_lock", lid, reason=body.reason, company_id=row.company_id)
    return {"status": "released"}
