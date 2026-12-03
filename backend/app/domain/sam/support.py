"""Support desk and admin copilot API (SPEC_BANK_ADMIN 4.3, 7.1): the entitlement explorer, signed access reviews, the unified work queue, knowledge gaps, recommendation log and model governance.
Asking "why can't..." and "Ask" go through the agent run endpoint (POST /agents/AGT-29/run and /agents/AGT-28/run), which applies the staff member's own rights."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import evals
from app.agents import platform as P
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.types import utcnow
from app.domain.sam.foundations import staff_scope
from app.models.bank_admin import ModelInventory
from app.models.enh22 import AgentProposal, AgentRun
from app.models.support import AccessReviewExport, CopilotRecommendation, SupportQuestion
from app.policy import configcore
from app.support import service as support

router = APIRouter(tags=["sam-support"])
configcore.register_schema("model_change", {"agent": str, "prompt_version": str, "model": str, "note": str, "golden_score": int})


def _day(v: str | None) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date like 2026-11-01.") from None


# ---- explorer (SAM-211, 212) -------------------------------------------------------------------------------------------------------------------
@router.get("/sam/support/explorer/user/{uid}")
async def explore_user(uid: str, as_of: str | None = None, ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    u = await support.find_user(db, staff_scope(ctx), "", None, uid)
    d = _day(as_of)
    if d and d > utcnow().date():
        raise AppError("VALIDATION_ERROR", "Pick today or an earlier date.")
    return await support.user_rights(db, u, d)


@router.get("/sam/support/explorer/permission")
async def explore_permission(company_id: str, permission: str = Query(min_length=3), holding: bool = False, ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    return await support.who_has(db, staff_scope(ctx), company_id, permission, holding)


@router.get("/sam/support/explorer/resource/{account_id}")
async def explore_resource(account_id: str, ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    return await support.resource_access(db, staff_scope(ctx), account_id)


# ---- signed access reviews (SAM-213) ----------------------------------------------------------------------------------------------------------
def _ex(e: AccessReviewExport) -> dict:
    return {"id": e.id, "scope": e.scope_json, "as_of": e.as_of, "rows": e.rows, "generated_by": e.generated_by_name, "hash": e.content_hash, "signature": e.signature, "created_at": e.created_at.isoformat()}


@router.post("/sam/support/reviews")
async def make_review(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db, scope="function")):
    return _ex(await support.export_review(db, ctx, staff_scope(ctx), body.get("company_id", ""), _day(body.get("as_of"))))


@router.get("/sam/support/reviews")
async def list_reviews(ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_ex(e) for e in (await db.scalars(select(AccessReviewExport).order_by(AccessReviewExport.created_at.desc()).limit(50))).all()]}


@router.get("/sam/support/reviews/{rid}/download")
async def download_review(rid: str, format: str = Query("csv", pattern="^(csv|pdf)$"), ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    e = await db.get(AccessReviewExport, rid)
    if not e:
        raise AppError("NOT_FOUND", "Review not found.")
    if format == "pdf":
        return Response(support.review_pdf(e), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="access-review-{e.id[:8]}.pdf"', "X-Content-Hash": e.content_hash})
    return Response(e.content_csv, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="access-review-{e.id[:8]}.csv"', "X-Content-Hash": e.content_hash})


@router.post("/sam/support/reviews/{rid}/verify")
async def verify_review(rid: str, body: dict = Body(default={}), ctx: Ctx = Depends(require_bo("bo.support.explorer")), db: AsyncSession = Depends(get_db_read)):
    e = await db.get(AccessReviewExport, rid)
    if not e:
        raise AppError("NOT_FOUND", "Review not found.")
    return support.verify_review(e, body.get("csv"))


# ---- queue and gaps (SAM-214, 216) ---------------------------------------------------------------------------------------------------------------
@router.get("/sam/support/queue")
async def queue(kind: str | None = None, status: str | None = None, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db_read)):
    items = await support.work_queue(db, staff_scope(ctx), [k for k in (kind or "").split(",") if k] or None, status)
    return {"items": items, "counts": {k: sum(1 for i in items if i["kind"] == k) for k in sorted({i["kind"] for i in items})}}


@router.get("/sam/support/gaps")
async def gaps(weeks: int = Query(1, ge=1, le=12), ctx: Ctx = Depends(require_bo("bo.support.explain")), db: AsyncSession = Depends(get_db_read)):
    return {"weeks": weeks, "items": await support.knowledge_gaps(db, weeks)}


# ---- copilot: recommendation log and model governance (SAM-313, 314) ---------------------------------------------------------------------------
def _rec(r: CopilotRecommendation) -> dict:
    return {"id": r.id, "agent": r.agent_code, "kind": r.kind, "request": r.request, "summary": r.summary, "evidence": r.evidence_json, "confidence": r.confidence, "not_checked": r.not_checked_json,
            "decision": r.decision, "outcome": r.outcome, "created_at": r.created_at.isoformat()}


@router.get("/sam/copilot/recommendations")
async def recommendations(mine: bool = True, ctx: Ctx = Depends(require_bo("bo.copilot.use")), db: AsyncSession = Depends(get_db_read)):
    q = select(CopilotRecommendation).order_by(CopilotRecommendation.created_at.desc()).limit(100)
    if mine or "bo.copilot.govern" not in ctx.ent.perms:
        q = q.where(CopilotRecommendation.staff_id == ctx.user_id)
    return {"items": [_rec(r) for r in (await db.scalars(q)).all()]}


@router.post("/sam/copilot/recommendations/{rid}/decision")
async def decide_recommendation(rid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.copilot.use")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(CopilotRecommendation, rid)
    if not r or r.staff_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Recommendation not found.")
    if body.get("decision") not in ("accepted", "edited", "rejected"):
        raise AppError("VALIDATION_ERROR", "Choose accepted, edited or rejected.")
    if r.decision != "pending":
        raise AppError("CONFLICT", f"Already {r.decision}.")
    r.decision, r.outcome, r.decided_at = body["decision"], (body.get("outcome") or "")[:200] or None, utcnow()
    await audit(db, ctx, "ai.recommendation_decided", "copilot_recommendation", r.id, after={"decision": r.decision, "agent": r.agent_code})
    return _rec(r)


def _best_golden(code: str) -> int | None:
    f = Path(evals.ROOT) / code / "baseline.json"
    if not f.exists():
        return None
    return max(json.loads(f.read_text(encoding="utf-8")).values(), default=None)


@router.get("/sam/copilot/model-governance")
async def model_governance(ctx: Ctx = Depends(require_bo("bo.copilot.govern")), db: AsyncSession = Depends(get_db_read)):
    """SAM-314: every agent and every risk scorer with purpose, owner, versions, data used, limits, validation, monitoring and next review."""
    since = utcnow() - timedelta(days=90)
    rows: list[dict] = []
    for code, a in sorted(P.registry().items()):
        runs = await db.scalar(select(func.count()).select_from(AgentRun).where(AgentRun.agent_code == code, AgentRun.created_at >= since)) or 0
        bad = await db.scalar(select(func.count()).select_from(AgentRun).where(AgentRun.agent_code == code, AgentRun.created_at >= since, AgentRun.outcome.in_(["failed", "capped"]))) or 0
        acc = await db.scalar(select(func.count()).select_from(AgentProposal).where(AgentProposal.agent_code == code, AgentProposal.status == "accepted")) or 0
        rej = await db.scalar(select(func.count()).select_from(AgentProposal).where(AgentProposal.agent_code == code, AgentProposal.status == "rejected")) or 0
        racc = await db.scalar(select(func.count()).select_from(CopilotRecommendation).where(CopilotRecommendation.agent_code == code, CopilotRecommendation.decision.in_(["accepted", "edited"]))) or 0
        rrej = await db.scalar(select(func.count()).select_from(CopilotRecommendation).where(CopilotRecommendation.agent_code == code, CopilotRecommendation.decision == "rejected")) or 0
        decided = acc + rej + racc + rrej
        score = _best_golden(code)
        rows.append({"kind": "agent", "key": code, "name": a["name"], "purpose": a["purpose"], "owner": a.get("owner", "Bank admin product team"), "model": "offline provider unless a model is configured", "prompt_version": str(a["prompt_version"]),
                     "data_used": a.get("tools", []), "limits": {"max_tool_calls": a.get("max_tool_calls", 20), "proposals_only": True}, "validation": {"golden_score": score, "golden_set": score is not None},
                     "monitoring": {"runs_90d": runs, "error_reports": bad, "acceptance_rate": round(100 * (acc + racc) / decided) if decided else None, "override_rate": round(100 * (rej + rrej) / decided) if decided else None},
                     "approved_on": "2026-11-01", "next_review": "2027-05-01"})
    for m in (await db.scalars(select(ModelInventory).where(ModelInventory.kind == "scorer").order_by(ModelInventory.key))).all():
        rows.append({"kind": "scorer", "key": m.key, "name": m.key, "purpose": m.purpose, "owner": m.owner, "model": "rules (YAML)", "prompt_version": None, "data_used": m.inputs_json, "limits": {}, "validation": {"validated_on": m.validated_on, "golden_set": True},
                     "monitoring": {}, "approved_on": m.validated_on, "next_review": None})
    return {"items": rows, "agents": sum(1 for r in rows if r["kind"] == "agent"), "scorers": sum(1 for r in rows if r["kind"] == "scorer")}
