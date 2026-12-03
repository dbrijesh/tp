"""Client health and next best product API (SPEC_BANK_ADMIN 3.2: SAM-160..163). Reads use a read-only session; the nightly job (BJ-36) and the refresh button store results."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.domain.sam.foundations import staff_scope
from app.health import service as hs
from app.models.identity import Company
from app.models.onboarding import ClientHealth, NbpSuggestion

router = APIRouter(tags=["sam-health"])


async def _company(s: AsyncSession, ctx: Ctx, cid: str) -> Company:
    scope = staff_scope(ctx)
    c = await s.get(Company, cid)
    if not c or (scope is not None and cid not in scope):
        raise AppError("NOT_FOUND", "Company not found.")
    return c


@router.get("/sam/health/portfolio")
async def portfolio(ctx: Ctx = Depends(require_bo("bo.health.score")), db: AsyncSession = Depends(get_db_read)):
    """SAM-162: the portfolio sorted by how far each score moved, worst first, with the main driver."""
    return {"items": await hs.portfolio(db, staff_scope(ctx))}


@router.get("/sam/health/companies/{cid}")
async def company_health(cid: str, ctx: Ctx = Depends(require_bo("bo.health.score")), db: AsyncSession = Depends(get_db_read)):
    c = await _company(db, ctx, cid)
    cur = await hs.compute(db, cid, store=False)
    hist = (await db.scalars(select(ClientHealth).where(ClientHealth.company_id == cid).order_by(ClientHealth.as_of.desc()).limit(30))).all()
    sug = (await db.scalars(select(NbpSuggestion).where(NbpSuggestion.company_id == cid).order_by(NbpSuggestion.created_at))).all()
    return {"name": c.name, **cur, "history": [{"as_of": h.as_of, "overall": h.overall} for h in reversed(hist)],
            "suggestions": [{"id": x.id, "product_code": x.product_code, "reason": x.reason, "status": x.status, "outcome": x.outcome} for x in sug]}


@router.get("/sam/health/holdings/{hid}")
async def holding(hid: str, ctx: Ctx = Depends(require_bo("bo.health.score")), db: AsyncSession = Depends(get_db_read)):
    await _company(db, ctx, hid)
    return await hs.holding_rollup(db, hid)


@router.post("/sam/health/refresh")
async def refresh(body: dict = Body(default={}), ctx: Ctx = Depends(require_bo("bo.health.score")), db: AsyncSession = Depends(get_db, scope="function")):
    """BJ-36 on demand: store today's score and refresh the suggestions for one company, or for every company in scope."""
    scope = staff_scope(ctx)
    ids = [body["company_id"]] if body.get("company_id") else [c.id for c in (await db.scalars(select(Company).where(Company.status == "active"))).all() if scope is None or c.id in scope]
    for cid in ids:
        await _company(db, ctx, cid)
        await hs.compute(db, cid)
        await hs.refresh_suggestions(db, cid)
    await audit(db, ctx, "config.health_refreshed", "company", ids[0] if len(ids) == 1 else None, after={"companies": len(ids)}, reason="Scores refreshed")
    return {"companies": len(ids)}


@router.post("/sam/health/suggestions/{sid}")
async def set_suggestion(sid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.health.score")), db: AsyncSession = Depends(get_db, scope="function")):
    """Record what happened to a suggestion: accepted, dismissed or enrolled. Dismissing needs a short reason so the rule can be tuned."""
    x = await db.get(NbpSuggestion, sid)
    if not x:
        raise AppError("NOT_FOUND", "Suggestion not found.")
    await _company(db, ctx, x.company_id)
    st = body.get("status")
    if st not in ("accepted", "dismissed", "enrolled"):
        raise AppError("VALIDATION_ERROR", "Choose accepted, dismissed or enrolled.")
    if st == "dismissed" and len((body.get("outcome") or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why it was dismissed, in a few words.")
    x.status, x.outcome = st, (body.get("outcome") or None)
    await audit(db, ctx, "crm.nbp_" + st, "nbp_suggestion", x.id, after={"product": x.product_code}, reason=x.outcome, company_id=x.company_id)
    return {"id": x.id, "status": x.status}
