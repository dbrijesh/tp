"""Product and pricing studio routes (SPEC_BANK_ADMIN 6.1). Staff edit price lists and product lifecycle through maker and checker, simulate fee changes, and read usage.
Company administrators compare plans and change their own plan: an upgrade starts now with proration, a downgrade starts next month."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require, require_bo
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.identity import Company
from app.models.pricing31 import PlanChange
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.policy import configcore
from app.pricing import service as pr

router = APIRouter(tags=["pricing"])


def _period(p: str | None) -> str:
    p = p or utcnow().strftime("%Y-%m")
    try:
        datetime.strptime(p, "%Y-%m")
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a month such as 2026-12.") from None
    return p


# ---- the company's own plan -----------------------------------------------------------------------------------
@router.get("/pricing/plans")
async def compare(ctx: Ctx = Depends(require("admin.plan")), db: AsyncSession = Depends(get_db_read)):
    pl = await pr.plans(db)
    cur = await pr.plan_of(db, ctx.company_id)
    names = {c: p["name"] for c, p in (await pr.lifecycle(db)).items()}
    return {"current": cur, "plans": [{"key": p["key"], "name": p["name"], "rank": p.get("rank"), "monthly_fee": p["monthly_fee"], "currency": p.get("currency", "USD"), "products": [{"code": c, "name": names.get(c, c)} for c in p["products"]], "fees": p["fees"]} for p in sorted(pl.values(), key=lambda p: p.get("rank", 5))]}


@router.get("/pricing/my-plan")
async def my_plan(period: str | None = Query(None), ctx: Ctx = Depends(require("admin.plan")), db: AsyncSession = Depends(get_db_read)):
    st = await pr.statement(db, ctx.company_id, _period(period))
    pend = await db.scalar(select(PlanChange).where(PlanChange.company_id == ctx.company_id, PlanChange.status == "scheduled"))
    hist = (await db.scalars(select(PlanChange).where(PlanChange.company_id == ctx.company_id).order_by(PlanChange.created_at.desc()).limit(10))).all()
    return {**st, "scheduled": {"to": pend.to_plan, "effective_date": pend.effective_date, "products_lost": pend.proration_json.get("products_lost", [])} if pend else None,
            "history": [{"from": h.from_plan, "to": h.to_plan, "status": h.status, "effective_date": h.effective_date, "proration": h.proration_json} for h in hist]}


class ChangeIn(BaseModel):
    plan: str


@router.post("/pricing/my-plan/change")
async def change(body: ChangeIn, ctx: Ctx = Depends(require("admin.plan")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pr.change_plan(db, ctx, ctx.company_id, body.plan)


@router.post("/pricing/my-plan/cancel")
async def cancel(ctx: Ctx = Depends(require("admin.plan")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pr.cancel_change(db, ctx, ctx.company_id)


# ---- staff: price lists ---------------------------------------------------------------------------------------
class PlanIn(BaseModel):
    plan: dict
    comment: str | None = None


class SimIn(BaseModel):
    plan: dict
    period: str | None = None


class ReasonIn(BaseModel):
    reason: str | None = None


async def _versions(db: AsyncSession, kind: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for o in (await db.scalars(select(ConfigObject).where(ConfigObject.kind == kind))).all():
        out[o.key] = [{"n": v.n, "state": v.state} for v in (await db.scalars(select(ConfigVersion).where(ConfigVersion.object_id == o.id).order_by(ConfigVersion.n.desc()))).all()]
    return out


@router.get("/sam/pricing/plans")
async def plans(ctx: Ctx = Depends(require_bo("bo.pricing.view")), db: AsyncSession = Depends(get_db_read)):
    pl, vers = await pr.plans(db), await _versions(db, pr.PLAN)
    return {"items": [{**p, "seed": p["key"] in pr.seed_plans(), "versions": vers.get(p["key"], [])} for p in sorted(pl.values(), key=lambda p: p.get("rank", 5))], "metrics": list(pr.METRICS), "models": list(pr.MODELS)}


@router.post("/sam/pricing/plans")
async def propose_plan(body: PlanIn, ctx: Ctx = Depends(require_bo("bo.pricing.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    p = pr.validate_plan(dict(body.plan))
    v = await configcore.propose(db, ctx, pr.PLAN, p["key"], p, body.comment, name=p["name"])
    return {"key": p["key"], "version": v.n, "state": v.state}


@router.post("/sam/pricing/simulate")
async def simulate(body: SimIn, ctx: Ctx = Depends(require_bo("bo.pricing.view")), db: AsyncSession = Depends(get_db_read)):
    return await pr.simulate(db, body.plan, _period(body.period))


def _wf(kind: str, base: str):
    @router.post(f"{base}/{{key}}/{{n}}/submit", name=f"{kind}_submit")
    async def _sub(key: str, n: int, ctx: Ctx = Depends(require_bo("bo.pricing.edit")), db: AsyncSession = Depends(get_db, scope="function")):
        return {"state": (await configcore.submit(db, ctx, kind, key, n)).state}

    @router.post(f"{base}/{{key}}/{{n}}/approve", name=f"{kind}_approve")
    async def _app(key: str, n: int, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.pricing.approve")), db: AsyncSession = Depends(get_db, scope="function")):
        return {"state": (await configcore.approve(db, ctx, kind, key, n, body.reason)).state}

    @router.post(f"{base}/{{key}}/{{n}}/activate", name=f"{kind}_activate")
    async def _act(key: str, n: int, ctx: Ctx = Depends(require_bo("bo.pricing.approve")), db: AsyncSession = Depends(get_db, scope="function")):
        return {"state": (await configcore.activate(db, ctx, kind, key, n)).state}

    @router.post(f"{base}/{{key}}/rollback", name=f"{kind}_rollback")
    async def _rb(key: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.pricing.approve")), db: AsyncSession = Depends(get_db, scope="function")):
        if not body.reason:
            raise AppError("VALIDATION_ERROR", "Say why you are rolling back.")
        return {"state": (await configcore.rollback(db, ctx, kind, key, body.reason)).state}


_wf(pr.PLAN, "/sam/pricing/plans")
_wf(pr.LIFE, "/sam/pricing/lifecycle")


# ---- staff: lifecycle, usage, statements ----------------------------------------------------------------------
@router.get("/sam/pricing/lifecycle")
async def life(ctx: Ctx = Depends(require_bo("bo.pricing.view")), db: AsyncSession = Depends(get_db_read)):
    vers = await _versions(db, pr.LIFE)
    return {"items": [{**v, "next": list(pr.NEXT[v["state"]]), "versions": vers.get(c, [])} for c, v in (await pr.lifecycle(db)).items()]}


class LifeIn(BaseModel):
    code: str
    state: str
    note: str | None = None


@router.post("/sam/pricing/lifecycle")
async def propose_life(body: LifeIn, ctx: Ctx = Depends(require_bo("bo.pricing.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pr.propose_lifecycle(db, ctx, body.code, body.state, body.note)


@router.get("/sam/pricing/usage")
async def usage(period: str | None = Query(None), ctx: Ctx = Depends(require_bo("bo.pricing.view")), db: AsyncSession = Depends(get_db_read)):
    from sqlalchemy import func
    from app.models.pricing31 import UsageCounter

    p = _period(period)
    rows = (await db.execute(select(UsageCounter.metric, func.count(), func.sum(UsageCounter.qty)).where(UsageCounter.period == p).group_by(UsageCounter.metric))).all()
    return {"period": p, "items": [{"metric": m, "companies": c, "qty": int(q or 0)} for m, c, q in rows]}


@router.post("/sam/pricing/usage/rebuild")
async def rebuild(period: str | None = Query(None), ctx: Ctx = Depends(require_bo("bo.pricing.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pr.rebuild_usage(db, _period(period))


@router.get("/sam/pricing/companies/{cid}/statement")
async def statement(cid: str, period: str | None = Query(None), ctx: Ctx = Depends(require_bo("bo.pricing.view")), db: AsyncSession = Depends(get_db_read)):
    if await db.get(Company, cid) is None:
        raise AppError("NOT_FOUND", "That company does not exist.")
    return await pr.statement(db, cid, _period(period))


@router.post("/sam/pricing/companies/{cid}/plan")
async def staff_change(cid: str, body: ChangeIn, ctx: Ctx = Depends(require_bo("bo.pricing.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if await db.get(Company, cid) is None:
        raise AppError("NOT_FOUND", "That company does not exist.")
    return await pr.change_plan(db, ctx, cid, body.plan, via="staff")
