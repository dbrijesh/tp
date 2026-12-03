"""SAM home, activity and payment trace (SPEC_ENHANCEMENTS 7.1, 7.2, 7.6: SAM-01, SAM-17, SAM-18, SAM-21).
A cross-company search needs a reason, and the search itself is audited."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.comms import CrmCase
from app.models.fileops import FileInstance, JobRun, StagedRecord
from app.models.identity import Company, LoginEvent
from app.models.ops import PPException
from app.models.payments import Payment, PaymentEvent
from app.models.platform import AuditEvent

router = APIRouter(tags=["sam-research"])


# ---- payment trace (SAM-17, SAM-18) ---------------------------------------------------------------------------------------------------
@router.get("/sam/trace")
async def trace(q: str = Query(min_length=4, max_length=60), reason: str = Query(min_length=5, max_length=200), ctx: Ctx = Depends(require_bo("bo.ops.view")),
                db: AsyncSession = Depends(get_db_write, scope="function")):
    """Finds a payment by reference, id, ACH trace number, UETR or customer reference in any company, and builds one timeline from the portal, the audit trail and the files it travelled in."""
    q = q.strip()
    p = await db.scalar(select(Payment).where(or_(Payment.id == q, Payment.reference == q, Payment.trace_number == q, Payment.uetr == q, Payment.customer_reference == q)).limit(1))
    if p is None:
        await audit(db, ctx, "sam.trace.not_found", "payment", None, after={"q": q}, reason=reason)
        raise AppError("NOT_FOUND", "No payment matches that reference, trace number or UETR.")
    await audit(db, ctx, "sam.trace", "payment", p.id, after={"q": q}, reason=reason, company_id=p.company_id)
    events: list[dict] = []
    for e in (await db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == p.id).order_by(PaymentEvent.at))).all():
        events.append({"at": e.at.isoformat(), "source": "portal", "title": f"{(e.from_status or 'new').replace('_', ' ').lower()} to {e.to_status.replace('_', ' ').lower()}", "detail": e.reason, "actor": e.actor})
    for a in (await db.scalars(select(AuditEvent).where(AuditEvent.object_id == p.id, AuditEvent.action != "sam.trace").order_by(AuditEvent.occurred_at))).all():
        events.append({"at": a.occurred_at.isoformat(), "source": "audit", "title": a.action, "detail": a.reason, "actor": a.actor_user_id})
    files: list[dict] = []
    key = p.trace_number or p.reference
    if key:
        hits = (await db.execute(select(StagedRecord.load_id, StagedRecord.record_no, StagedRecord.record_type, StagedRecord.status).where(StagedRecord.raw.like(f"%{key}%")).limit(50))).all()
        for load_id, rec_no, rec_type, st in hits:
            run = await db.scalar(select(JobRun).where(JobRun.load_id == load_id))
            fi = await db.get(FileInstance, run.file_instance_id) if run and run.file_instance_id else None
            if run is None:
                continue
            files.append({"load_id": load_id, "interface": fi.interface_code if fi else run.job_code, "file": fi.name if fi else None, "direction": fi.direction if fi else None, "record_no": rec_no,
                          "record_type": rec_type, "record_status": st, "run_id": run.id, "run_status": run.status})
            events.append({"at": run.started_at.isoformat(), "source": "file", "title": f"{fi.interface_code if fi else run.job_code} record {rec_no} ({st})", "detail": fi.name if fi else None, "actor": "fileops"})
    events.sort(key=lambda x: x["at"])
    co = await db.get(Company, p.company_id)
    return {"payment": {"id": p.id, "reference": p.reference, "company": co.name if co else None, "rail": p.rail, "status": p.status, "amount": format(p.amount, "f"), "currency": p.currency,
                        "trace_number": p.trace_number, "uetr": p.uetr, "value_date": p.value_date}, "timeline": events, "files": files}


# ---- activity (SAM-21) -----------------------------------------------------------------------------------------------------------------------------
@router.get("/sam/activity")
async def activity(company_id: str | None = None, actor: str | None = None, action: str | None = None, actor_type: str | None = Query(None, pattern="^(client|bank|system)$"),
                   limit: int = Query(100, le=500), ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AuditEvent).order_by(AuditEvent.occurred_at.desc()).limit(limit)
    if company_id:
        q = q.where(AuditEvent.company_id == company_id)
    if actor:
        q = q.where(AuditEvent.actor_user_id == actor)
    if action:
        q = q.where(AuditEvent.action.like(f"{action}%"))
    if actor_type:
        q = q.where(AuditEvent.actor_type == actor_type)
    rows = (await db.scalars(q)).all()
    return {"items": [{"at": r.occurred_at.isoformat(), "action": r.action, "object_type": r.object_type, "object_id": r.object_id, "actor": r.actor_user_id, "actor_type": r.actor_type,
                       "company_id": r.company_id, "outcome": r.outcome} for r in rows]}


@router.get("/sam/activity/analytics")
async def analytics(days: int = Query(7, ge=1, le=30), ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-22: activity by hour of day and weekday, plus companies with unusual admin activity (many grants in a short time)."""
    since = utcnow() - timedelta(days=days)
    rows = (await db.execute(select(AuditEvent.occurred_at, AuditEvent.action, AuditEvent.company_id).where(AuditEvent.occurred_at >= since))).all()
    heat: dict[str, int] = {}
    grants: dict[str, int] = {}
    for at, act, cid in rows:
        k = f"{at.astimezone(clock.tz).isoweekday()}-{at.astimezone(clock.tz).hour:02d}"
        heat[k] = heat.get(k, 0) + 1
        if "grant" in act and cid:
            grants[cid] = grants.get(cid, 0) + 1
    unusual = [{"company_id": c, "grants": n} for c, n in sorted(grants.items(), key=lambda x: -x[1]) if n >= 10]
    return {"days": days, "events": len(rows), "heatmap": heat, "unusual_admin_activity": unusual}


# ---- home tiles (SAM-01) -----------------------------------------------------------------------------------------------------------------------------
@router.get("/sam/home")
async def home(ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.fileops import service as fo

    today = clock.today()
    last_week = today - timedelta(days=7)
    hour_ago = utcnow() - timedelta(hours=1)
    online = await db.scalar(select(func.count(func.distinct(LoginEvent.user_id))).where(LoginEvent.at >= hour_ago, LoginEvent.outcome == "success")) or 0

    async def volume(d) -> dict:  # noqa: ANN001
        rows = (await db.execute(select(Payment.rail, func.count(), func.sum(Payment.base_amount)).where(Payment.value_date == d.isoformat(), Payment.status != "DRAFT").group_by(Payment.rail))).all()
        return {r: {"count": n, "value": format(v or Decimal(0), "f")} for r, n, v in rows}

    board = await fo.counts_by_status(db)
    open_pp = await db.scalar(select(func.count()).select_from(PPException).where(PPException.status == "open")) or 0
    total_pp = await db.scalar(select(func.count()).select_from(PPException).where(PPException.exception_date == today.isoformat())) or 0
    cases = dict((await db.execute(select(CrmCase.status, func.count()).group_by(CrmCase.status))).all())
    return {"users_online": online, "payments_today": await volume(today), "payments_same_day_last_week": await volume(last_week), "files": board,
            "positive_pay": {"open": open_pp, "today_total": total_pp, "decided_pct": round(100 * (1 - open_pp / total_pp)) if total_pp else None, "cutoff": "14:00"}, "crm_cases": cases,
            "note": "Sanctions hits, incidents, system health and agent proposals appear here once those modules exist."}
