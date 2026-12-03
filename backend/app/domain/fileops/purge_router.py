"""Purge jobs (PJ-01..18) and legal holds (SAM-37). A dry run only reports; a real run needs the approver right. Retention is set in System settings."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.fileops import purge
from app.models.fileops import LegalHold, PurgeLog
from app.models.identity import Company

router = APIRouter(tags=["purge"])


def _log(r: PurgeLog) -> dict:
    return {"id": r.id, "job_code": r.job_code, "dry_run": r.dry_run, "status": r.status, "retention_days": r.retention_days, "cutoff": r.cutoff, "counts": r.counts_json, "oldest": r.oldest, "newest": r.newest,
            "skipped_hold": r.skipped_hold, "more_remaining": r.more_remaining, "error": r.error, "trigger": r.trigger, "at": r.created_at}


@router.get("/fileops/purge/jobs")
async def jobs(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    out = []
    for code, j in purge.JOBS.items():
        last = await db.scalar(select(PurgeLog).where(PurgeLog.job_code == code).order_by(PurgeLog.created_at.desc()).limit(1))
        d = purge.retention_days(code)
        out.append({"code": code, "name": j.name, "retention_days": d, "default_days": j.days, "never": d == 0, "setting": purge.key(code), "note": j.note, "tables": [t.table for t in j.targets] + ([j.custom] if j.custom else []),
                    "last": _log(last) if last else None})
    return {"items": out}


class RunIn(BaseModel):
    dry_run: bool = True


@router.post("/fileops/purge/{code}/run")
async def run_purge(code: str, body: RunIn, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if code not in purge.JOBS:
        raise AppError("NOT_FOUND", "Purge job not found.")
    need = "bo.fileops.operate" if body.dry_run else "bo.fileops.approve"  # a dry run only reports; removing data is the approver's call
    if not ctx.has(need):
        raise AppError("FORBIDDEN", "Removing data needs the approver right. Run it as a dry run to see what would go." if not body.dry_run else "You do not have permission to do this.", {"permission": need})
    r = await purge.run(db, code, dry_run=body.dry_run, user_id=ctx.user_id)
    await audit(db, ctx, "purge.run" if not body.dry_run else "purge.dry_run", "purge_job", code, after={"counts": r.counts_json, "skipped_hold": r.skipped_hold})
    return _log(r)


@router.get("/fileops/purge/logs")
async def logs(job: str | None = None, limit: int = Query(50, le=200), ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(PurgeLog).order_by(PurgeLog.created_at.desc()).limit(limit)
    if job:
        stmt = stmt.where(PurgeLog.job_code == job)
    return {"items": [_log(r) for r in (await db.scalars(stmt)).all()]}


class HoldIn(BaseModel):
    company_id: str
    account_id: str | None = None
    reason: str = Field(min_length=3, max_length=300)


@router.get("/sam/legal-holds")
async def list_holds(status: str | None = None, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(LegalHold).order_by(LegalHold.created_at.desc())
    if status:
        stmt = stmt.where(LegalHold.status == status)
    names = {c.id: c.name for c in (await db.scalars(select(Company))).all()}
    return {"items": [{**to_dict(h), "company_name": names.get(h.company_id)} for h in (await db.scalars(stmt)).all()]}


@router.get("/sam/legal-holds/clients")
async def hold_clients(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Just enough to choose a client for a hold, so file operations staff do not need the client directory right."""
    return {"items": [{"id": c.id, "name": c.name} for c in (await db.scalars(select(Company).where(Company.parent_company_id.is_(None)).order_by(Company.name))).all()]}


@router.post("/sam/legal-holds")
async def place_hold(body: HoldIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    """Placing a hold only protects data, so it takes effect at once. Releasing one needs a different person (below)."""
    if await db.get(Company, body.company_id) is None:
        raise AppError("NOT_FOUND", "Company not found.")
    h = LegalHold(id=uuid7(), company_id=body.company_id, account_id=body.account_id, reason=body.reason, placed_by=ctx.user_id, status="active")
    db.add(h)
    await audit(db, ctx, "legal_hold.placed", "company", body.company_id, after={"account_id": body.account_id, "reason": body.reason}, company_id=body.company_id)
    return to_dict(h)


class ReleaseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/sam/legal-holds/{hid}/release")
async def release_hold(hid: str, body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.fileops.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    h = await db.get(LegalHold, hid)
    if h is None or h.status != "active":
        raise AppError("NOT_FOUND", "No active hold with that ID.")
    if h.placed_by == ctx.user_id:
        raise AppError("FORBIDDEN", "A different person must release a hold.", {"rule": "sod"})
    h.status, h.released_at, h.released_by, h.release_reason = "released", utcnow(), ctx.user_id, body.reason
    await audit(db, ctx, "legal_hold.released", "company", h.company_id, after={"reason": body.reason}, company_id=h.company_id)
    return to_dict(h)
