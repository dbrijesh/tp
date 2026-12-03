"""Calendar and cut-off management and the flow monitor (SPEC_BANK_ADMIN 5.3, 5.4). Staff routes live under /sam/calendar and /sam/aiops. The calendar API for every module
(`/calendar/next-business-day`, `/calendar/cutoff`) is open to any signed-in user and reads the one calendar service."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.aiops import service as aiops
from app.calendar_admin import service as cal
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.models.identity import Company
from app.models.ops30 import AiopsAlert, CutoffExtension, OpsIncident, RunbookRun, SimFault
from app.models.platform import BusinessCalendar, Holiday
from app.policy import configcore

router = APIRouter(tags=["sam-ops30"])


def _row(o) -> dict:
    return {c.name: (getattr(o, c.name).isoformat() if hasattr(getattr(o, c.name), "isoformat") else (str(getattr(o, c.name)) if c.type.python_type.__name__ == "Decimal" and getattr(o, c.name) is not None else getattr(o, c.name))) for c in o.__table__.columns}


# ---- calendar API for every module (SAM-247) ----------------------------------------------------------------------
@router.get("/calendar/next-business-day")
async def next_business_day(rail: str = Query(...), from_: str = Query(None, alias="from"), currency: str = "USD", ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    try:
        start = date.fromisoformat(from_) if from_ else clock.today()
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date like 2026-12-01.") from None
    c = calendars.calendar_for(rail, currency)
    return {"rail": rail, "calendar": c, "from": start.isoformat(), "next_business_day": calendars.next_business_day(c, start).isoformat(), "is_business_day": calendars.is_business_day(c, start)}


@router.get("/calendar/cutoff")
async def cutoff(rail: str = Query(...), day: str = Query(None, alias="date"), product: str = "*", ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    try:
        d = date.fromisoformat(day) if day else clock.today()
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date like 2026-12-01.") from None
    now = clock.now() if d == clock.today() else datetime.combine(d, datetime.min.time(), tzinfo=clock.tz).replace(hour=8)
    st = calendars.cutoff_status(rail, now, product, company_id=ctx.company_id if not ctx.is_bank else None)
    return {**st, "date": d.isoformat(), "next_business_day": calendars.next_business_day(st["calendar"], d).isoformat()}


@router.get("/calendar/client-view")
async def client_view(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    """SAM-246: one cut-off calendar for the rails the client uses, with today's next cut-off and the next closures."""
    await _ensure(db)
    from app.models.payments import Payment

    used = set((await db.scalars(select(Payment.rail).where(Payment.company_id == ctx.company_id).distinct())).all()) if not ctx.is_bank else set()
    rails = []
    today = clock.today()
    for c in sorted(calendars.cutoffs, key=lambda c: (c.rail, c.product)):
        pay_rails = {"ach": {"ach_credit", "ach_debit"}, "ach_same_day": {"ach_credit", "ach_debit"}}.get(c.rail, {c.rail})
        if used and not (pay_rails & used) and c.rail not in ("positive_pay_decision",):
            continue
        st = calendars.cutoff_status(next(iter(pay_rails)), clock.now(), c.product, company_id=ctx.company_id if not ctx.is_bank else None)
        rails.append({"rail": c.rail, "label": c.label, "cutoff": st["cutoff"], "state": st["state"], "minutes_left": st["minutes_left"], "open": st["open"], "next_business_day": calendars.next_business_day(st["calendar"], today).isoformat()})
    closures = sorted(h.date for h in (await db.scalars(select(Holiday).where(Holiday.calendar_code == "USD-FED", Holiday.date >= today.isoformat()).order_by(Holiday.date).limit(5))).all())
    return {"rails": rails, "next_closures": closures}


async def _ensure(db: AsyncSession) -> None:
    if not calendars.calendars:
        await calendars.load(db)


# ---- calendar changes (SAM-241..244, 248) -------------------------------------------------------------------------
class ChangeIn(BaseModel):
    change_type: str
    calendar_codes: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    name: str | None = None
    rail: str | None = None
    product: str | None = None
    time: str | None = None
    title: str | None = None
    comment: str | None = None


@router.get("/sam/calendar/calendars")
async def calendar_list(ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    counts = dict((await db.execute(select(Holiday.calendar_code, func.count()).group_by(Holiday.calendar_code))).all())
    return {"items": [{"code": c.code, "name": c.name, "currency": c.currency, "rail": c.rail, "is_24x7": c.is_24x7, "holidays": counts.get(c.code, 0), "interface": cal.FEED.get(c.code, "FI-158") if c.code not in ("USD-RTP", "USD-FEDNOW") else None}
                      for c in (await db.scalars(select(BusinessCalendar).order_by(BusinessCalendar.code))).all()],
            "cutoffs": [{"rail": c.rail, "product": c.product, "time": c.time, "tz": c.tz, "label": c.label} for c in calendars.cutoffs]}


@router.get("/sam/calendar/holidays")
async def holiday_list(code: str, year: int | None = None, ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(Holiday).where(Holiday.calendar_code == code).order_by(Holiday.date)
    if year:
        q = q.where(Holiday.date.like(f"{year}-%"))
    return {"items": [{"date": h.date, "name": h.name} for h in (await db.scalars(q)).all()]}


@router.get("/sam/calendar/changes")
async def changes(ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await cal.changes(db)}


@router.post("/sam/calendar/simulate")
async def simulate(body: ChangeIn, ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    imp = await cal.simulate(db, body.model_dump(exclude={"comment", "title"}, exclude_none=True))
    return {**imp, "notice": cal.draft_notice(imp["change"], imp)}


@router.post("/sam/calendar/changes")
async def propose(body: ChangeIn, ctx: Ctx = Depends(require_bo("bo.calendar.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await _ensure(db)
    return await cal.propose(db, ctx, body.model_dump(exclude={"comment"}, exclude_none=True), body.comment)


@router.post("/sam/calendar/changes/{key}/{n}/submit")
async def submit(key: str, n: int, ctx: Ctx = Depends(require_bo("bo.calendar.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await cal.submit(db, ctx, key, n)
    return {"state": v.state}


class ApproveIn(BaseModel):
    reason: str | None = None


@router.post("/sam/calendar/changes/{key}/{n}/approve")
async def approve(key: str, n: int, body: ApproveIn, ctx: Ctx = Depends(require_bo("bo.calendar.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await cal.approve(db, ctx, key, n, body.reason)
    return {"state": v.state}


class ReleaseIn(BaseModel):
    send_notice: bool = False
    effective_at: str | None = None


@router.post("/sam/calendar/changes/{key}/{n}/release")
async def release(key: str, n: int, body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.calendar.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    when = None
    if body.effective_at:
        try:
            when = datetime.fromisoformat(body.effective_at)
        except ValueError:
            raise AppError("VALIDATION_ERROR", "Use a time like 2026-12-10T08:00:00+00:00.") from None
    return await cal.release(db, ctx, key, n, body.send_notice, when)


class LoadIn(BaseModel):
    calendar: str
    year: int


@router.post("/sam/calendar/loads")
async def holiday_load(body: LoadIn, ctx: Ctx = Depends(require_bo("bo.calendar.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    await _ensure(db)
    return await cal.load_holidays(db, ctx, body.calendar, body.year)


@router.get("/sam/calendar/export")
async def export(ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    """SAM-248: every calendar version, who approved it and the impact counts, for examiners."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["key", "version", "state", "type", "title", "dates_or_time", "maker", "approved_by", "effective_at", "payments_moved", "recurring_moved", "clients_affected", "notice_status"])
    for c in await cal.changes(db):
        imp = c.get("impact") or {}
        w.writerow([c["key"], c["version"], c["state"], c["change_type"], c["title"], ";".join(c["dates"] or []) or c.get("time") or "", c["maker_id"], ";".join(a.get("user_id", "") for a in c["approvals"]), c["effective_at"] or "",
                    imp.get("payments", 0), imp.get("recurring", 0), c["clients"] or 0, (c["notice"] or {}).get("status", "")])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=calendar-changes.csv"})


# ---- cut-off console (SAM-245) ------------------------------------------------------------------------------------
@router.get("/sam/calendar/console")
async def console(ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    return await cal.console(db)


class ExtendIn(BaseModel):
    rail: str
    minutes: int
    reason: str
    company_id: str | None = None


@router.post("/sam/calendar/extensions")
async def extend(body: ExtendIn, ctx: Ctx = Depends(require_bo("bo.cutoff.extend")), db: AsyncSession = Depends(get_db, scope="function")):
    await _ensure(db)
    if body.company_id and await db.get(Company, body.company_id) is None:
        raise AppError("NOT_FOUND", "That client does not exist.")
    return await cal.extend(db, ctx, body.rail, body.minutes, body.reason, body.company_id)


class DecideIn(BaseModel):
    approve: bool
    reason: str | None = None


@router.post("/sam/calendar/extensions/{eid}/decision")
async def extension_decision(eid: str, body: DecideIn, ctx: Ctx = Depends(require_bo("bo.calendar.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return await cal.decide_extension(db, ctx, eid, body.approve, body.reason)


@router.get("/sam/calendar/extensions")
async def extensions(ctx: Ctx = Depends(require_bo("bo.calendar.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_row(e) for e in (await db.scalars(select(CutoffExtension).order_by(CutoffExtension.created_at.desc()).limit(50))).all()]}


# ---- flow monitor (SAM-250..254, 258) ------------------------------------------------------------------------------
@router.get("/sam/aiops/flow")
async def flow(hours: int = Query(24, ge=1, le=168), ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    return await aiops.metrics(db, None, hours)


@router.get("/sam/aiops/flow/{rail}/{hop}/items")
async def flow_items(rail: str, hop: str, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    if hop not in aiops.cfg()["hops"]:
        raise AppError("NOT_FOUND", "That hop does not exist.")
    return {"items": await aiops.hop_items(db, rail, hop)}


@router.get("/sam/aiops/stuck")
async def stuck(rail: str | None = None, hop: str | None = None, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await aiops.stuck_items(db, None, rail, hop)}


@router.get("/sam/aiops/sla")
async def sla(ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    await _ensure(db)
    return {"items": await aiops.predict_sla(db)}


@router.get("/sam/aiops/partners")
async def partners(ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await aiops.partners(db)}


@router.get("/sam/aiops/alerts")
async def alerts(status: str | None = None, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(AiopsAlert).order_by(AiopsAlert.created_at.desc()).limit(200)
    if status:
        q = q.where(AiopsAlert.status == status)
    return {"items": [_row(a) for a in (await db.scalars(q)).all()]}


@router.post("/sam/aiops/alerts/{aid}/ack")
async def ack_alert(aid: str, ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.get(AiopsAlert, aid)
    if a is None or a.status != "open":
        raise AppError("NOT_FOUND", "There is no open alert with that id.")
    a.status = "acknowledged"
    await audit(db, ctx, "aiops.alert_acknowledged", "aiops_alert", a.id, after={"alert_id": a.id}, reason="Operator acknowledged")
    return {"status": a.status}


@router.post("/sam/aiops/detect")
async def detect_now(ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    await _ensure(db)
    return await aiops.detect(db, ctx)


# ---- runbooks and incidents (SAM-255..257, 260, 261) ----------------------------------------------------------------
@router.get("/sam/aiops/runbooks")
async def runbook_list(ctx: Ctx = Depends(require_bo("bo.aiops.view"))):
    return {"items": list(aiops.runbooks().values())}


@router.get("/sam/aiops/runs")
async def runs(alert_id: str | None = None, status: str | None = None, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(RunbookRun).order_by(RunbookRun.created_at.desc(), RunbookRun.step_no).limit(300)
    if alert_id:
        q = q.where(RunbookRun.alert_id == alert_id)
    if status:
        q = q.where(RunbookRun.status == status)
    return {"items": [_row(r) for r in (await db.scalars(q)).all()]}


@router.post("/sam/aiops/runs/{rid}/decision")
async def run_decision(rid: str, body: DecideIn, ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await aiops.decide_step(db, ctx, rid, body.approve, "bo.aiops.approve" in ctx.ent.perms)
    return _row(r)


@router.post("/sam/aiops/runs/{rid}/reverse")
async def run_reverse(rid: str, ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    return _row(await aiops.reverse_step(db, ctx, rid))


@router.get("/sam/aiops/incidents")
async def incidents(status: str | None = None, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(OpsIncident).order_by(OpsIncident.created_at.desc()).limit(100)
    if status:
        q = q.where(OpsIncident.status == status)
    return {"items": [_row(i) for i in (await db.scalars(q)).all()]}


@router.get("/sam/aiops/incidents/{iid}/report")
async def incident_report(iid: str, ctx: Ctx = Depends(require_bo("bo.aiops.view")), db: AsyncSession = Depends(get_db_read)):
    inc = await db.get(OpsIncident, iid)
    if inc is None:
        raise AppError("NOT_FOUND", "That incident does not exist.")
    return inc.report_json or await aiops.incident_report(db, inc)


class AcceptIn(BaseModel):
    accept: bool


@router.post("/sam/aiops/incidents/{iid}/decision")
async def incident_decision(iid: str, body: AcceptIn, ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    return _row(await aiops.decide_incident(db, ctx, iid, body.accept))


class BannerIn(BaseModel):
    text: str | None = None


@router.post("/sam/aiops/incidents/{iid}/banner")
async def incident_banner(iid: str, body: BannerIn, ctx: Ctx = Depends(require_bo("bo.aiops.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _row(await aiops.confirm_banner(db, ctx, iid, body.text))


@router.post("/sam/aiops/incidents/{iid}/resolve")
async def incident_resolve(iid: str, ctx: Ctx = Depends(require_bo("bo.aiops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    return _row(await aiops.resolve_incident(db, ctx, iid))


# ---- dev panel faults (SAM-259) -----------------------------------------------------------------------------------
class FaultIn(BaseModel):
    kind: str
    rail: str | None = None
    hop: str | None = None
    partner: str | None = None
    factor: float = 4.0


@router.get("/sam/aiops/faults")
async def faults(ctx: Ctx = Depends(require_bo("bo.dev.simulator")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_row(f) for f in (await db.scalars(select(SimFault).order_by(SimFault.created_at.desc()).limit(50))).all()], "kinds": list(aiops.FAULT_KINDS), "hops": list(aiops.cfg()["hops"]),
            "partners": sorted({*aiops.cfg()["network_partner"].values(), "PAY_HUB", "CORE", "SCREENING"})}


@router.post("/sam/aiops/faults")
async def fault_inject(body: FaultIn, ctx: Ctx = Depends(require_bo("bo.dev.simulator")), db: AsyncSession = Depends(get_db, scope="function")):
    return await aiops.inject_fault(db, ctx, body.kind, body.rail, body.hop, body.partner, body.factor)


@router.post("/sam/aiops/faults/{fid}/clear")
async def fault_clear(fid: str, ctx: Ctx = Depends(require_bo("bo.dev.simulator")), db: AsyncSession = Depends(get_db, scope="function")):
    return await aiops.clear_fault(db, ctx, fid)
