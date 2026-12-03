"""Audit and compliance by design, and copilot plans (SPEC_BANK_ADMIN 7.1, 7.3): controls, control tests, daily seals, evidence packs, auditor engagements and copilot plans."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance import plans
from app.compliance import service as co
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.models.gov34 import AuditEngagement, ControlException, ControlTestResult, CopilotPlan, EvidencePack
from app.models.identity import User

router = APIRouter(tags=["evidence"])


# ---- controls and tests ---------------------------------------------------------------------------------------------------
@router.get("/sam/evidence/controls")
async def controls(ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    latest: dict[str, ControlTestResult] = {}
    for r in (await db.scalars(select(ControlTestResult).order_by(ControlTestResult.ran_at))).all():
        latest[r.test_key] = r
    return {"controls": [{**c, "checks": [{"test": t, "passed": latest[t].passed if t in latest else None, "detail": latest[t].detail if t in latest else None} for t in c["tests"]]} for c in co.controls().values()],
            "tests": list(co.TESTS)}


@router.post("/sam/evidence/tests/run")
async def run_tests(ctx: Ctx = Depends(require_bo("bo.evidence.build")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"results": await co.run_tests(db, ctx)}


@router.get("/sam/evidence/exceptions")
async def exceptions(ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(ControlException).order_by(ControlException.created_at.desc()).limit(100))).all()
    return {"items": [{"id": r.id, "test": r.test_key, "detail": r.detail, "status": r.status, "at": r.created_at.isoformat(), "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None, "note": r.note} for r in rows]}




@router.post("/sam/evidence/seal")
async def seal(ctx: Ctx = Depends(require_bo("bo.audit.seal")), db: AsyncSession = Depends(get_db, scope="function")):
    return await co.daily_seal(db, ctx)


# ---- packs ----------------------------------------------------------------------------------------------------------------------
class PackIn(BaseModel):
    framework: str
    controls: list[str] | None = None
    date_from: str
    date_to: str
    scope: str | None = None


def _pack(p: EvidencePack) -> dict:
    return {"id": p.id, "framework": p.framework, "controls": p.controls_json, "from": p.period_from, "to": p.period_to, "scope": p.scope, "files": p.files, "chain_valid": p.chain_valid, "manifest_hash": p.manifest_hash, "at": p.created_at.isoformat()}


@router.get("/sam/evidence/packs")
async def packs(ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    await _engagement_check(db, ctx)
    return {"items": [_pack(p) for p in (await db.scalars(select(EvidencePack).order_by(EvidencePack.created_at.desc()).limit(100))).all()]}


@router.post("/sam/evidence/packs")
async def build(body: PackIn, ctx: Ctx = Depends(require_bo("bo.evidence.build")), db: AsyncSession = Depends(get_db, scope="function")):
    await _engagement_check(db, ctx, body.date_from, body.date_to)
    return _pack(await co.build_pack(db, ctx, body.framework, body.controls, body.date_from, body.date_to, body.scope))


@router.get("/sam/evidence/packs/{pid}/download")
async def download(pid: str, ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    await _engagement_check(db, ctx)
    p = await db.get(EvidencePack, pid)
    if p is None or not p.file_key:
        raise AppError("NOT_FOUND", "There is no evidence pack with that id.")
    return FileResponse(co.DATA / p.file_key, media_type="application/zip", filename=f"evidence-{p.framework}-{p.period_from}-{p.period_to}.zip")


@router.get("/sam/evidence/packs/{pid}/verify")
async def verify(pid: str, ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    p = await db.get(EvidencePack, pid)
    if p is None or not p.file_key:
        raise AppError("NOT_FOUND", "There is no evidence pack with that id.")
    return co.verify_pack(co.DATA / p.file_key)


# ---- auditor engagements (SAM-336) ------------------------------------------------------------------------------------------------
class EngageIn(BaseModel):
    user_id: str
    name: str
    starts_on: str
    ends_on: str


async def _engagement_check(db: AsyncSession, ctx: Ctx, d_from: str | None = None, d_to: str | None = None) -> None:
    """An auditor sees evidence only while an engagement is open for them; a build is limited to the engagement's dates."""
    me = await db.get(User, ctx.user_id)
    if not me or getattr(me, "staff_role", None) != "auditor":
        return
    today = date.today().isoformat()
    rows = (await db.scalars(select(AuditEngagement).where(AuditEngagement.user_id == ctx.user_id, AuditEngagement.starts_on <= today, AuditEngagement.ends_on >= today))).all()
    if not rows:
        raise AppError("FORBIDDEN", "You have no open audit engagement. Ask compliance to open one for you.")
    if d_from and not any(r.starts_on <= d_from and d_to <= r.ends_on for r in rows):
        raise AppError("FORBIDDEN", "That period is outside your engagement. Choose dates inside it.")


@router.get("/sam/evidence/engagements")
async def engagements(ctx: Ctx = Depends(require_bo("bo.evidence.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [{"id": e.id, "user_id": e.user_id, "name": e.name, "starts_on": e.starts_on, "ends_on": e.ends_on} for e in (await db.scalars(select(AuditEngagement).order_by(AuditEngagement.created_at.desc()))).all()]}


@router.post("/sam/evidence/engagements")
async def engage(body: EngageIn, ctx: Ctx = Depends(require_bo("bo.evidence.engage")), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        ok = date.fromisoformat(body.starts_on) <= date.fromisoformat(body.ends_on)
    except ValueError as e:
        raise AppError("VALIDATION_ERROR", "Write dates like 2026-01-01.") from e
    if not ok:
        raise AppError("VALIDATION_ERROR", "The engagement ends before it starts.")
    if await db.get(User, body.user_id) is None:
        raise AppError("NOT_FOUND", "That user does not exist.")
    e = AuditEngagement(user_id=body.user_id, name=body.name.strip()[:120], starts_on=body.starts_on, ends_on=body.ends_on, created_by=ctx.user_id)
    db.add(e)
    await db.flush()
    await audit(db, ctx, "audit.engagement_opened", "audit_engagement", e.id, after={"user": body.user_id, "from": body.starts_on, "to": body.ends_on}, reason=body.name)
    return {"id": e.id}


# ---- copilot plans ------------------------------------------------------------------------------------------------------------------
class PlanIn(BaseModel):
    text: str
    steps: list[dict] | None = None


class PlanDecision(BaseModel):
    note: str | None = None


def _plan(p: CopilotPlan) -> dict:
    return {"id": p.id, "text": p.text, "steps": p.steps_json, "score": p.score, "band": p.band, "reasons": p.reasons_json, "status": p.status, "requested_by": p.requested_by, "approved_by": p.approved_by,
            "at": p.created_at.isoformat(), "note": p.note}


@router.get("/sam/copilot/plans")
async def plan_list(ctx: Ctx = Depends(require_bo("bo.copilot.use")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_plan(p) for p in await plans.listing(db)], "kinds": {k: v[0] for k, v in plans.KINDS.items()}}


@router.post("/sam/copilot/plans")
async def plan_draft(body: PlanIn, ctx: Ctx = Depends(require_bo("bo.copilot.use")), db: AsyncSession = Depends(get_db, scope="function")):
    return _plan(await plans.draft(db, ctx, body.text, body.steps))


@router.post("/sam/copilot/plans/{pid}/approve")
async def plan_approve(pid: str, body: PlanDecision, ctx: Ctx = Depends(require_bo("bo.copilot.plan")), db: AsyncSession = Depends(get_db, scope="function")):
    return _plan(await plans.decide(db, ctx, pid, True, body.note))


@router.post("/sam/copilot/plans/{pid}/reject")
async def plan_reject(pid: str, body: PlanDecision, ctx: Ctx = Depends(require_bo("bo.copilot.plan")), db: AsyncSession = Depends(get_db, scope="function")):
    return _plan(await plans.decide(db, ctx, pid, False, body.note))
