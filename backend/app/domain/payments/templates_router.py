"""Payment templates, template groups, recurring series and transfers (PAY-02, PAY-06, XFER-01..06). SPEC 9.1: /payment-templates, /template-groups, /recurring-series, /transfers."""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import registries as R
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db, write_session
from app.core.deps import Ctx, build_ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import conv, to_dict
from app.core.types import utcnow, uuid7
from app.domain.approvals import service as approvals
from app.domain.payments import batches, rules, service as svc
from app.models.ops import ApprovalRequest
from app.models.payments import PaymentBatch, Payment, PaymentTemplate, RecurringSeries, TemplateGroup, TemplateGroupMember

router = APIRouter(tags=["templates"])

TEMPLATE_TYPES = ["wire_domestic", "wire_intl", "ach_ccd", "ach_ppd", "ach_ctx", "ach_iat", "tax", "child_support", "rtp", "fednow"]
DEFAULT_EDITABLE = {"repetitive": ["amount", "value_date"], "semi_repetitive": ["amount", "value_date", "remittance_text", "purpose_code", "customer_reference"]}
EDITABLE_ALLOWED = {"amount", "value_date", "remittance_text", "purpose_code", "customer_reference", "payee_account_id", "charges", "addenda", "same_day_ach", "debit_account_id"}


class TemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    template_type: str
    rail: str
    payment_type: str
    payment_subtype: str | None = None
    mode: str = Field(default="repetitive", pattern="^(repetitive|semi_repetitive)$")
    editable_fields: list[str] | None = None
    debit_account_id: str | None = None
    payee_id: str | None = None
    payload: dict = {}
    kind: str = "payment"


def _tdict(t: PaymentTemplate) -> dict:
    return {**to_dict(t, exclude={"payload_json"}), "payload": t.payload_json}


async def _validate_template(s: AsyncSession, ctx: Ctx, body: TemplateIn) -> dict:
    if body.template_type not in TEMPLATE_TYPES and body.kind == "payment":
        raise AppError("VALIDATION_ERROR", f"Unknown template type {body.template_type}.")
    node = rules.tree_node(body.rail, body.payment_type, body.payment_subtype)
    ctx.need(f"{node['permission']}.initiate")
    ed = body.editable_fields if body.editable_fields is not None else DEFAULT_EDITABLE[body.mode]
    bad = set(ed) - EDITABLE_ALLOWED
    if bad:
        raise AppError("VALIDATION_ERROR", f"Field '{sorted(bad)[0]}' cannot be made editable on a template.")
    # trial-validate with a placeholder amount so broken templates are caught at creation
    payload = {**body.payload, "rail": body.rail, "payment_type": body.payment_type, "payment_subtype": body.payment_subtype, "debit_account_id": body.debit_account_id or body.payload.get("debit_account_id"),
               "payee_id": body.payee_id or body.payload.get("payee_id"), "amount": body.payload.get("amount") or "1.00"}
    await svc._prepare(s, ctx, payload)
    return {"payload": {k: v for k, v in payload.items() if k not in ("amount", "value_date") or k in ed and body.payload.get(k)}, "editable": ed}


@router.get("/payment-templates")
async def list_templates(rail: str | None = None, type: str | None = None, subtype: str | None = None, sec_code: str | None = None, mode: str | None = None, status: str | None = None,
                         payee_id: str | None = None, debit_account_id: str | None = None, created_by: str | None = None, group_id: str | None = None, q: str | None = None,
                         kind: str | None = None, ctx: Ctx = Depends(require("templates.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAY-27: templates screen filters."""
    stmt = select(PaymentTemplate).where(PaymentTemplate.company_id.in_(ctx.company_ids), PaymentTemplate.status != "deleted")
    for col, v in ((PaymentTemplate.rail, rail), (PaymentTemplate.payment_type, type), (PaymentTemplate.payment_subtype, subtype), (PaymentTemplate.sec_code, sec_code), (PaymentTemplate.mode, mode),
                   (PaymentTemplate.status, status), (PaymentTemplate.payee_id, payee_id), (PaymentTemplate.debit_account_id, debit_account_id), (PaymentTemplate.created_by, created_by),
                   (PaymentTemplate.kind, kind)):
        if v:
            stmt = stmt.where(col == v)
    if group_id:
        stmt = stmt.where(PaymentTemplate.id.in_(select(TemplateGroupMember.template_id).where(TemplateGroupMember.group_id == group_id)))
    if q:
        stmt = stmt.where(PaymentTemplate.name.ilike(f"%{q}%"))
    rows = (await db.scalars(stmt.order_by(PaymentTemplate.name))).all()
    return {"items": [_tdict(r) for r in rows], "total": len(rows)}


@router.post("/payment-templates")
async def create_template(body: TemplateIn, request: Request, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Template creation goes through approval (APPR-05, PAY-02)."""
    await auth.require_step_up(db, request, ctx, "template_change")
    v = await _validate_template(db, ctx, body)
    t = PaymentTemplate(id=uuid7(), company_id=ctx.company_id, name=body.name, template_type=body.template_type, rail=body.rail, payment_type=body.payment_type, payment_subtype=body.payment_subtype,
                        sec_code=rules.tree_node(body.rail, body.payment_type, body.payment_subtype).get("sec"), mode=body.mode, editable_fields=v["editable"], status="pending_approval",
                        debit_account_id=body.debit_account_id or body.payload.get("debit_account_id"), payee_id=body.payee_id or body.payload.get("payee_id"), payload_json=v["payload"],
                        kind=body.kind, created_by=ctx.user_id)
    db.add(t)
    await db.flush()
    req = await approvals.create_request(db, ctx, "template", t.id, {"object": "template"}, f"New template: {t.name}")
    await audit(db, ctx, "template.created", "payment_template", t.id, after={"name": t.name, "status": t.status})
    return {**_tdict(t), "approval_request_id": req.id}


@router.put("/payment-templates/{tid}")
async def update_template(tid: str, body: TemplateIn, request: Request, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, PaymentTemplate, tid)
    await auth.require_step_up(db, request, ctx, "template_change")
    v = await _validate_template(db, ctx, body)
    t.payload_json = {**t.payload_json, "_pending": {"name": body.name, "mode": body.mode, "editable": v["editable"], "payload": v["payload"], "debit_account_id": body.debit_account_id,
                                                      "payee_id": body.payee_id}}
    t.status = "pending_approval"
    req = await approvals.create_request(db, ctx, "template", t.id, {"object": "template"}, f"Change to template: {t.name}")
    return {**_tdict(t), "approval_request_id": req.id}


@router.post("/payment-templates/{tid}/status")
async def template_status(tid: str, body: dict, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, PaymentTemplate, tid)
    act = body.get("action")
    if act == "suspend" and t.status == "active":
        t.status = "suspended"
    elif act == "activate" and t.status == "suspended":
        t.status = "active"
    elif act == "delete":
        t.status = "deleted"
    else:
        raise AppError("INVALID_TRANSITION", "That action is not available for this template's status.")
    await audit(db, ctx, f"template.{act}", "payment_template", t.id)
    return _tdict(t)


@approvals.on_approved("template")
async def _template_approved(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    t = await s.get(PaymentTemplate, req.object_id)
    if t is not None:
        pend = (t.payload_json or {}).get("_pending")
        if pend:
            t.name, t.mode, t.editable_fields, t.payload_json = pend["name"], pend["mode"], pend["editable"], pend["payload"]
            if pend.get("debit_account_id"):
                t.debit_account_id = pend["debit_account_id"]
            if pend.get("payee_id"):
                t.payee_id = pend["payee_id"]
        t.status = "active"
        return
    r = await s.get(RecurringSeries, req.object_id)
    if r is not None:
        r.status = "active"
        r.auto_approve = bool((r.template_payload_json or {}).get("_auto_approve"))
        await generate_for_series(s, r, ahead_days=r.lead_days)


@approvals.on_rejected("template")
async def _template_rejected(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    t = await s.get(PaymentTemplate, req.object_id)
    if t is not None:
        pend = (t.payload_json or {}).pop("_pending", None)
        t.payload_json = {k: v for k, v in (t.payload_json or {}).items() if k != "_pending"}
        t.status = "deleted" if pend is None else "active"
        return
    r = await s.get(RecurringSeries, req.object_id)
    if r is not None:
        r.status = "ended"


class UseIn(BaseModel):
    amount: str | None = None
    value_date: date | None = None
    overrides: dict = {}
    submit: bool = False


async def draft_from_template(s: AsyncSession, ctx: Ctx, t: PaymentTemplate, amount: str | None, value_date: date | None, overrides: dict, entry_mode: str = "template",
                              group_id: str | None = None) -> tuple[Payment, list[str]]:
    if t.status != "active":
        raise AppError("VALIDATION_ERROR", f"Template '{t.name}' is {t.status.replace('_', ' ')} and cannot be used.")
    ed = set(t.editable_fields or [])
    for k in overrides:  # only the fields the template allows may change
        if k not in ed:
            raise AppError("FORBIDDEN", f"'{k}' cannot be changed when using the template '{t.name}'.")
    body = {**t.payload_json, "rail": t.rail, "payment_type": t.payment_type, "payment_subtype": t.payment_subtype, "debit_account_id": t.debit_account_id, "payee_id": t.payee_id,
            "amount": amount or t.payload_json.get("amount"), "value_date": value_date.isoformat() if value_date else None, "entry_mode": entry_mode, "template_id": t.id, **overrides}
    body.pop("_pending", None)
    if not body.get("amount"):
        raise AppError("VALIDATION_ERROR", "Enter an amount.")
    if amount and "amount" not in ed:
        raise AppError("FORBIDDEN", "This template does not allow changing the amount.")
    p, warns = await svc.create(s, ctx, body)
    p.template_group_id = group_id
    t.last_used_at = utcnow()
    return p, warns


@router.post("/payment-templates/{tid}/use")
async def use_template(tid: str, body: UseIn, request: Request, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, PaymentTemplate, tid)
    if t.kind == "transfer":
        pass
    p, warns = await draft_from_template(db, ctx, t, body.amount, body.value_date, body.overrides)
    if body.submit:
        p = await svc.submit(db, ctx, p, request)
    return {"id": p.id, "reference": p.reference, "status": p.status, "warnings": warns}


# ---- template groups -------------------------------------------------------------------------------------------------------------
class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = None
    template_ids: list[str] = []


@router.get("/template-groups")
async def list_groups(ctx: Ctx = Depends(require("templates.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(TemplateGroup).where(TemplateGroup.company_id.in_(ctx.company_ids)).order_by(TemplateGroup.name))).all()
    out = []
    for g in rows:
        mem = (await db.scalars(select(PaymentTemplate).join(TemplateGroupMember, TemplateGroupMember.template_id == PaymentTemplate.id).where(TemplateGroupMember.group_id == g.id))).all()
        out.append({**to_dict(g), "templates": [{"id": t.id, "name": t.name, "rail": t.rail, "payment_type": t.payment_type, "status": t.status} for t in mem]})
    return {"items": out}


@router.post("/template-groups")
async def create_group(body: GroupIn, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = TemplateGroup(id=uuid7(), company_id=ctx.company_id, name=body.name, description=body.description, created_by=ctx.user_id)
    db.add(g)
    await db.flush()
    for tid in body.template_ids:
        await get_scoped(db, ctx, PaymentTemplate, tid)
        db.add(TemplateGroupMember(group_id=g.id, template_id=tid))
    return to_dict(g)


@router.put("/template-groups/{gid}")
async def update_group(gid: str, body: GroupIn, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    g.name, g.description = body.name, body.description
    for m in (await db.scalars(select(TemplateGroupMember).where(TemplateGroupMember.group_id == g.id))).all():
        await db.delete(m)
    for tid in body.template_ids:
        db.add(TemplateGroupMember(group_id=g.id, template_id=tid))
    return to_dict(g)


@router.delete("/template-groups/{gid}")
async def delete_group(gid: str, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    for m in (await db.scalars(select(TemplateGroupMember).where(TemplateGroupMember.group_id == g.id))).all():
        await db.delete(m)
    await db.delete(g)
    return {"ok": True}


class RunIn(BaseModel):
    value_date: date | None = None
    amounts: dict[str, str] = {}
    submit: bool = True


@router.post("/template-groups/{gid}/run")
async def run_group(gid: str, body: RunIn, request: Request, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """Run a payroll-like set of templates in one go; the payments travel as ONE batch under one approval."""
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    temps = (await db.scalars(select(PaymentTemplate).join(TemplateGroupMember, TemplateGroupMember.template_id == PaymentTemplate.id).where(TemplateGroupMember.group_id == g.id,
                                                                                                                                         PaymentTemplate.status == "active"))).all()
    if not temps:
        raise AppError("VALIDATION_ERROR", "This group has no active templates.")
    batch = PaymentBatch(id=uuid7(), company_id=ctx.company_id, name=f"{g.name} {clock.now():%d %b}", rail=temps[0].rail, type=temps[0].payment_type, status="DRAFT", created_by=ctx.user_id)
    db.add(batch)
    await db.flush()
    pays = []
    for t in temps:
        p, _w = await draft_from_template(db, ctx, t, body.amounts.get(t.id), body.value_date, {}, "template_group", g.id)
        p.batch_id = batch.id
        pays.append(p)
    batch.count, batch.total = len(pays), sum((p.base_amount or Decimal(0) for p in pays), Decimal(0))
    if body.submit:
        await batches.submit_batch(db, ctx, batch, request)
    return {"batch_id": batch.id, "count": len(pays), "status": batch.status, "payments": [p.reference for p in pays]}


# ---- recurring (PAY-06, XFER-05) ---------------------------------------------------------------------------------------------------
FREQS = ["daily_business", "weekly", "biweekly", "semimonthly", "monthly_day", "monthly_last_business", "quarterly", "annually"]


def occurrences(schedule: dict, end_rule: dict, start_from: date, until: date, cal: str = "USD-FED", already: int = 0) -> list[date]:
    """Dates for a schedule between start_from and until (inclusive), honouring the holiday rule (move before/after)."""
    freq = schedule["frequency"]
    start = date.fromisoformat(schedule["start"])
    day = int(schedule.get("day") or start.day)
    rule = schedule.get("holiday_rule", "after")
    out: list[date] = []

    def adj(d: date) -> date:
        if calendars.is_business_day(cal, d):
            return d
        return calendars.roll_back(cal, d) if rule == "before" else calendars.roll_forward(cal, d)

    def month_add(d: date, n: int) -> tuple[int, int]:
        m = d.month - 1 + n
        return d.year + m // 12, m % 12 + 1

    k = 0
    cur = start
    horizon = until + timedelta(days=45)
    produced = already
    while cur <= horizon and k < 5000:
        if freq == "daily_business":
            d = cur if calendars.is_business_day(cal, cur) else None
            cur += timedelta(days=1)
        elif freq == "weekly":
            d, cur = cur, cur + timedelta(weeks=1)
        elif freq == "biweekly":
            d, cur = cur, cur + timedelta(weeks=2)
        elif freq == "semimonthly":
            y, m = start.year, start.month
            y2, m2 = month_add(date(y, m, 1), k // 2)
            d = date(y2, m2, min(15 if k % 2 == 0 else _cal.monthrange(y2, m2)[1], _cal.monthrange(y2, m2)[1]))
            cur = d + timedelta(days=1)
        elif freq in ("monthly_day", "monthly_last_business", "quarterly", "annually"):
            n = {"monthly_day": 1, "monthly_last_business": 1, "quarterly": 3, "annually": 12}[freq] * k
            y2, m2 = month_add(start, n)
            if freq == "monthly_last_business":
                d = calendars.roll_back(cal, date(y2, m2, _cal.monthrange(y2, m2)[1]))
            else:
                d = date(y2, m2, min(day, _cal.monthrange(y2, m2)[1]))
            cur = d + timedelta(days=1)
        else:
            raise AppError("VALIDATION_ERROR", f"Unknown frequency {freq}")
        k += 1
        if d is None:
            continue
        d = adj(d) if freq != "monthly_last_business" else d
        if end_rule.get("type") == "date" and d > date.fromisoformat(end_rule["date"]):
            break
        if end_rule.get("type") == "count" and (k > int(end_rule["count"])):
            break
        if d >= start_from and d <= until:
            out.append(d)
        if d > until:
            break
    _ = produced
    return out


class SeriesIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    kind: str = Field(default="payment", pattern="^(payment|transfer)$")
    frequency: str
    start: date
    day: int | None = None
    holiday_rule: str = Field(default="after", pattern="^(before|after)$")
    end_type: str = Field(default="never", pattern="^(never|date|count)$")
    end_date: date | None = None
    end_count: int | None = None
    lead_days: int = Field(default=3, ge=0, le=30)
    auto_approve: bool = False
    payment: dict


@router.get("/recurring-series")
async def list_series(status: str | None = None, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(RecurringSeries).where(RecurringSeries.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(RecurringSeries.status == status)
    rows = (await db.scalars(stmt.order_by(RecurringSeries.next_run_date))).all()
    return {"items": [{**to_dict(r, exclude={"template_payload_json"}), "payment": {k: v for k, v in r.template_payload_json.items() if not k.startswith("_")}} for r in rows]}


@router.post("/recurring-series")
async def create_series(body: SeriesIn, request: Request, ctx: Ctx = Depends(require("payments.recurring")), db: AsyncSession = Depends(get_db, scope="function")):
    """A recurring series is approved once (APPR-05); occurrences then flow into the approval queue N days ahead, or are auto-approved."""
    if body.frequency not in FREQS:
        raise AppError("VALIDATION_ERROR", f"Frequency must be one of {', '.join(FREQS)}.")
    await auth.require_step_up(db, request, ctx, "template_change")
    pay = {**body.payment, "entry_mode": "recurring"}
    node = rules.tree_node(pay["rail"], pay["payment_type"], pay.get("payment_subtype"))
    ctx.need(f"{node['permission']}.initiate", pay.get("debit_account_id"))
    pay.setdefault("value_date", None)
    await svc._prepare(db, ctx, {**pay, "value_date": None})  # trial validation
    sched = {"frequency": body.frequency, "start": body.start.isoformat(), "day": body.day, "holiday_rule": body.holiday_rule}
    end = {"type": body.end_type, "date": body.end_date.isoformat() if body.end_date else None, "count": body.end_count}
    pay["_auto_approve"] = body.auto_approve
    first = occurrences(sched, end, max(body.start, clock.today()), max(body.start, clock.today()) + timedelta(days=400))
    r = RecurringSeries(id=uuid7(), company_id=ctx.company_id, kind=body.kind, name=body.name, schedule_json=sched, end_rule_json=end, next_run_date=first[0].isoformat() if first else None,
                        status="pending_approval", template_payload_json=pay, lead_days=body.lead_days, created_by=ctx.user_id)
    db.add(r)
    await db.flush()
    req = await approvals.create_request(db, ctx, "template", r.id, {"object": "series"}, f"New recurring series: {r.name}")
    await audit(db, ctx, "recurring.created", "recurring_series", r.id, after={"name": r.name, "frequency": body.frequency})
    return {"id": r.id, "status": r.status, "next_run_date": r.next_run_date, "approval_request_id": req.id}


@router.post("/recurring-series/{rid}/status")
async def series_status(rid: str, body: dict, ctx: Ctx = Depends(require("payments.recurring")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, RecurringSeries, rid)
    act = body.get("action")
    if act == "pause" and r.status == "active":
        r.status = "paused"
    elif act == "resume" and r.status == "paused":
        r.status = "active"
    elif act == "end":
        r.status = "ended"
    else:
        raise AppError("INVALID_TRANSITION", "That action is not available for this series.")
    await audit(db, ctx, f"recurring.{act}", "recurring_series", r.id)
    return {"status": r.status}


@router.get("/recurring-series/{rid}/preview")
async def series_preview(rid: str, count: int = Query(8, le=24), ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, RecurringSeries, rid)
    dates = occurrences(r.schedule_json, r.end_rule_json, clock.today(), clock.today() + timedelta(days=730))
    return {"dates": [d.isoformat() for d in dates[:count]]}


async def generate_for_series(s: AsyncSession, r: RecurringSeries, ahead_days: int | None = None) -> int:
    """Generate occurrences N days ahead into the approval queue (or auto-approve). Runs from the scheduler and when a series is approved."""
    ahead = r.lead_days if ahead_days is None else ahead_days
    until = clock.today() + timedelta(days=ahead)
    dates = occurrences(r.schedule_json, r.end_rule_json, clock.today(), until)
    if not dates:
        return 0
    ctx = await build_ctx(s, r.created_by, r.company_id)
    n = 0
    for d in dates:
        exists = await s.scalar(select(func.count()).select_from(Payment).where(Payment.recurring_series_id == r.id, Payment.value_date == d.isoformat()))
        if exists:
            continue
        body = {**{k: v for k, v in r.template_payload_json.items() if not k.startswith("_")}, "value_date": d.isoformat(), "entry_mode": "recurring"}
        try:
            async with s.begin_nested():
                p, _w = await svc.create(s, ctx, body)
                p.recurring_series_id = r.id
                p = await svc.submit(s, ctx, p, None)
                if r.auto_approve:
                    req = await s.scalar(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id, ApprovalRequest.status == "pending"))
                    if req:
                        req.status = "approved"
                        await svc._payment_approved(s, req, None)
                n += 1
        except AppError as e:
            from app.domain.alerts import service as alerts

            await alerts.emit(s, "pay.format_rejected", r.company_id, user_ids=[r.created_by], title=f"Recurring payment {r.name} for {d} could not be created", body=e.message)
    r.generated_count += n
    nxt = occurrences(r.schedule_json, r.end_rule_json, until + timedelta(days=1), until + timedelta(days=400))
    r.next_run_date = nxt[0].isoformat() if nxt else None
    if not nxt and r.end_rule_json.get("type") != "never":
        r.status = "ended"
    return n


async def recurring_job() -> int:
    total = 0
    async with write_session() as s:
        for r in (await s.scalars(select(RecurringSeries).where(RecurringSeries.status == "active"))).all():
            total += await generate_for_series(s, r)
    return total


# ---- transfers (XFER-01..09): friendly facade over book payments ---------------------------------------------------------------------
class TransferIn(BaseModel):
    kind: str = Field(default="internal", pattern="^(internal|book|loan_payment|loan_drawdown|card_payment)$")
    debit_account_id: str
    credit_account_id: str | None = None
    payee_id: str | None = None
    amount: str
    currency: str | None = None
    value_date: date | None = None
    remittance_text: str | None = None
    fx_quote_id: str | None = None
    loan_component: str = "split"
    submit: bool = False
    accept_next_day: bool = False


def transfer_body(t: TransferIn, debit_ccy: str, credit_ccy: str | None) -> dict:
    base = {"rail": "book", "debit_account_id": t.debit_account_id, "credit_account_id": t.credit_account_id, "payee_id": t.payee_id, "amount": t.amount, "currency": t.currency, "value_date":
            t.value_date.isoformat() if t.value_date else None, "remittance_text": t.remittance_text, "fx_quote_id": t.fx_quote_id}
    if t.kind == "internal":
        cross = credit_ccy is not None and credit_ccy != debit_ccy
        return {**base, "payment_type": "internal_transfer", "payment_subtype": "cross_currency" if cross else "same_currency", "currency": t.currency or credit_ccy or debit_ccy}
    if t.kind == "book":
        return {**base, "payment_type": "book_transfer", "payment_subtype": "to_demo_bank_client"}
    if t.kind == "loan_payment":
        return {**base, "payment_type": "loan", "payment_subtype": {"principal": "payment_principal", "interest": "payment_interest", "fees": "payment_fees", "split": "payment_split"}[t.loan_component]}
    if t.kind == "loan_drawdown":
        return {**base, "payment_type": "loan", "payment_subtype": "drawdown"}
    return {**base, "payment_type": "card", "payment_subtype": "balance_payment"}


@router.post("/transfers")
async def create_transfer(body: TransferIn, request: Request, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """XFER-01..04, 07..09: internal, book, loan and card transfers; same rules, limits and approvals as payments."""
    from app.models.accounts import Account

    d = await db.get(Account, body.debit_account_id)
    c = await db.get(Account, body.credit_account_id) if body.credit_account_id else None
    if d is None or d.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Debit account not found.")
    p, warns = await svc.create(db, ctx, transfer_body(body, d.currency, c.currency if c else None))
    if body.accept_next_day:
        e = rules.earliest_effective("book", False, p.currency)
        p.value_date = p.effective_date = e["date"]
        p.behaviour_json = {**(p.behaviour_json or {}), "accept_next_day": True}
    if body.submit:
        p = await svc.submit(db, ctx, p, request)
    return {"id": p.id, "reference": p.reference, "status": p.status, "warnings": warns}


class BulkTransferIn(BaseModel):
    debit_account_id: str
    value_date: date | None = None
    rows: list[dict] = Field(min_length=1, max_length=500)
    skip_errors: bool = False
    submit: bool = True
    name: str | None = None


@router.post("/transfers/bulk")
async def bulk_transfers(body: BulkTransferIn, request: Request, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """XFER-03: up to 500 transfers from a grid (pasted from Excel). Rows validated one by one; submitted as one batch."""
    common = {"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": body.debit_account_id,
              "value_date": body.value_date.isoformat() if body.value_date else None}
    entries = [{"credit_account_id": r.get("credit_account_id"), "amount": str(r.get("amount")), "remittance_text": r.get("memo") or r.get("remittance_text")} for r in body.rows]
    batch, errors = await batches.create_batch(db, ctx, body.name or "Multi-transfer", entries, common, body.skip_errors)
    if body.submit:
        await batches.submit_batch(db, ctx, batch, request)
    return {"batch_id": batch.id, "created": batch.count, "errors": errors, "status": batch.status}


_ = (R, Any, conv, or_)
