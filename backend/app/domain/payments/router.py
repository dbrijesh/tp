"""Payments endpoints (SPEC 9.1 PAYMENTS): launcher, create, submit/approve/reject/release/cancel/recall/reverse/repair/copy, search, events, advice, gpi."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import idempotency
from app.core import registries as R
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.filestore import store
from app.core.http import conv, to_dict
from app.domain.approvals import service as approvals
from app.domain.approvals.router import ACT_CHECKS
from app.domain.payments import rules, search, service as svc
from app.entitlements import service as ents
from app.formats.pdf import Doc
from app.models.accounts import Account
from app.models.identity import User
from app.models.ops import ApprovalAction, ApprovalRequest
from app.models.payments import GpiEvent, Payment, PaymentAddenda, PaymentEvent

router = APIRouter(tags=["payments"])
ACT_CHECKS["payment"] = svc._approval_act_check


class PaymentIn(BaseModel):
    rail: str
    payment_type: str
    payment_subtype: str | None = None
    debit_account_id: str | None = None
    credit_account_id: str | None = None
    payee_id: str | None = None
    payee_account_id: str | None = None
    one_time_payee: dict | None = None
    amount: str
    currency: str | None = None
    value_date: date | None = None
    purpose_code: str | None = None
    remittance_text: str | None = None
    charges: str | None = None
    customer_reference: str | None = None
    same_day_ach: bool = False
    fx_quote_id: str | None = None
    fx_deal_id: str | None = None
    addenda: dict | None = None
    entry_mode: str = "single"
    template_id: str | None = None
    is_prenote: bool = False
    attachments: list[dict] = []
    behaviour: dict | None = None
    ach_entry_desc: str | None = None
    payee_name: str | None = None
    intermediary: dict | None = None


class PaymentPatch(BaseModel):
    debit_account_id: str | None = None
    credit_account_id: str | None = None
    payee_id: str | None = None
    payee_account_id: str | None = None
    one_time_payee: dict | None = None
    amount: str | None = None
    currency: str | None = None
    value_date: date | None = None
    purpose_code: str | None = None
    remittance_text: str | None = None
    charges: str | None = None
    customer_reference: str | None = None
    same_day_ach: bool | None = None
    fx_quote_id: str | None = None
    fx_deal_id: str | None = None
    addenda: dict | None = None
    attachments: list[dict] | None = None
    intermediary: dict | None = None


async def _load(db: AsyncSession, ctx: Ctx, pid: str) -> Payment:
    p = await db.get(Payment, pid)
    if p is None or p.company_id not in ctx.company_ids or p.status == "DELETED":
        raise AppError("NOT_FOUND", "Payment not found.")
    return p


async def _names(db: AsyncSession, ctx: Ctx) -> dict[str, str]:
    return {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}


# ------------------------------------------------ launcher & helpers (PAY-26, PAY-01) ------------------------------------------------
@router.get("/payments/launcher")
async def launcher(q: str | None = None, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """New-payment launcher: the type tree filtered by entitlements, searchable ("tax", "child support", "CCD"), recent and favourite types pinned."""
    rails: dict[str, dict] = {}
    for n in R.PAYMENT_TREE:
        if n.get("view_only") or not ctx.has(f"{n['permission']}.initiate"):
            continue
        hay = f"{n['rail']} {n['type_label']} {n['subtype_label']} {n.get('sec', '')} {n.get('addenda', '')}".lower()
        if q and q.lower() not in hay:
            continue
        r = rails.setdefault(n["rail"], {"rail": n["rail"], "label": dict(R.RAILS)[n["rail"]], "types": {}})
        t = r["types"].setdefault(n["payment_type"], {"payment_type": n["payment_type"], "label": n["type_label"], "subtypes": []})
        t["subtypes"].append({"payment_subtype": n["payment_subtype"], "label": n["subtype_label"], "sec_code": n.get("sec"), "addenda": n.get("addenda"), "b2c": n.get("b2c", False),
                              "international": n.get("international", False), "fx": n.get("fx", False), "prenote": n.get("prenote", False), "network": n.get("network")})
    recent = (await db.execute(select(Payment.rail, Payment.payment_type, Payment.payment_subtype, func.max(Payment.created_at)).where(Payment.created_by == ctx.user_id)
                               .group_by(Payment.rail, Payment.payment_type, Payment.payment_subtype).order_by(func.max(Payment.created_at).desc()).limit(6))).all()
    favs = (ctx.user.prefs_json or {}).get("fav_payment_types", [])
    return {"rails": [{**r, "types": list(r["types"].values())} for r in rails.values()], "recent": [{"rail": a, "payment_type": b, "payment_subtype": c} for a, b, c, _ in recent],
            "favourites": favs}


class FavIn(BaseModel):
    key: str


@router.post("/payments/favourites")
async def toggle_favourite(body: FavIn, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await db.get(User, ctx.user_id)
    prefs = dict(u.prefs_json or {})
    favs = list(prefs.get("fav_payment_types", []))
    favs.remove(body.key) if body.key in favs else favs.append(body.key)
    prefs["fav_payment_types"] = favs
    u.prefs_json = prefs
    return {"favourites": favs}


@router.get("/payments/earliest-date")
async def earliest(rail: str, same_day: bool = False, currency: str = "USD", ctx: Ctx = Depends(require("payments.view"))):
    return rules.earliest_effective(rail, same_day, currency)


@router.get("/payments/limits")
async def my_limits(rail: str, sec_code: str | None = None, account_id: str | None = None, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Remaining limit shown in the payment form (6.3)."""
    return {"items": await ents.limit_status(db, ctx.company_id, ctx.user_id, rail, sec_code, "USD", account_id)}


@router.get("/payments/fee")
async def fee(rail: str, payment_subtype: str | None = None, same_day: bool = False, fx: bool = False, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await rules.fee_for(db, ctx, rail, payment_subtype, same_day, fx)


@router.get("/payments/tab-counts")
async def tab_counts(ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await search.tab_counts(db, ctx)


class PaySearch(BaseModel):
    filters: dict = {}
    tab: str | None = None
    sort: list[dict] | None = None
    limit: int = 100
    cursor: str | None = None
    with_total: bool = False
    group_by: str | None = None
    granularity: str = "day"


@router.post("/payments/search")
async def search_payments(body: PaySearch, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Payment Centre work queue and advanced search (PAY-07/08/24): server-side, keyset pagination."""
    return await search.search(db, ctx, body.model_dump())


@router.post("/payments/totals")
async def payment_totals(body: PaySearch, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await search.totals(db, ctx, body.model_dump())


@router.get("/payments/calendar")
async def payment_calendar(month: str | None = None, rail: str = "ach_credit", ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAY-12: payment calendar showing holidays per rail/currency, cut-offs and the user's scheduled payments by date."""
    from calendar import monthrange

    from app.models.platform import Holiday

    y, m = (int(x) for x in (month or clock.today().strftime("%Y-%m")).split("-"))
    first, last = date(y, m, 1), date(y, m, monthrange(y, m)[1])
    cal = calendars.calendar_for(rail)
    hol = {h.date: h.name for h in (await db.scalars(select(Holiday).where(Holiday.calendar_code == cal, Holiday.date >= first.isoformat(), Holiday.date <= last.isoformat()))).all()}
    pays = (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.value_date >= first.isoformat(), Payment.value_date <= last.isoformat(),
                                                   Payment.status.notin_(("DELETED", "CANCELLED"))))).all()
    by_day: dict[str, list] = {}
    for p in pays:
        by_day.setdefault(p.value_date, []).append({"id": p.id, "reference": p.reference, "amount": format(p.amount, "f"), "currency": p.currency, "status": p.status, "payee": p.payee_name, "rail": p.rail})
    days = []
    d = first
    from datetime import timedelta

    while d <= last:
        days.append({"date": d.isoformat(), "weekday": d.weekday(), "business_day": calendars.is_business_day(cal, d), "holiday": hol.get(d.isoformat()), "payments": by_day.get(d.isoformat(), [])})
        d += timedelta(days=1)
    return {"month": f"{y}-{m:02d}", "calendar": cal, "days": days, "cutoffs": [{"rail": r, **calendars.cutoff_status(r)} for r in ("book", "ach_same_day", "ach", "wire_domestic", "wire_intl", "instant")]}


# ------------------------------------------------------- create / edit ---------------------------------------------------------------
@router.post("/payments")
async def create_payment(body: PaymentIn, request: Request, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Creates a DRAFT after validating everything (PAY-01). Idempotent with the Idempotency-Key header."""
    payload = body.model_dump(mode="json")
    key, replay = await idempotency.begin(db, ctx.company_id, request, payload)
    if replay:
        return replay["body"]
    p, warns = await svc.create(db, ctx, {**payload, "value_date": payload.get("value_date")})
    res = {**await _detail(db, ctx, p), "warnings": warns}
    return await idempotency.finish(db, ctx.company_id, key, payload, res)


@router.get("/payments/{pid}")
async def get_payment(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _detail(db, ctx, await _load(db, ctx, pid))


async def _detail(db: AsyncSession, ctx: Ctx, p: Payment) -> dict:
    names = await _names(db, ctx)
    mine = await search._mine_ids(db, ctx) if p.status == "PENDING_APPROVAL" else set()
    d = search.payment_dict(p, names, {p.id: search.available_actions(p, ctx, mine)})
    d["beneficiary"] = rules.mask_snapshot(p.one_time_payee_json)
    ad = (await db.scalars(select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))).all()
    d["addenda"] = [{"type": a.type, "fields": {k: ("•••••" + str(v)[-4:] if k == "ssn" else v) for k, v in a.fields_json.items()}} for a in ad]
    debit = await db.get(Account, p.debit_account_id) if p.debit_account_id else None
    d["debit_account"] = {"id": debit.id, "label": debit.nickname or f"••••{debit.account_number_last4}", "currency": debit.currency, "last4": debit.account_number_last4} if debit else None
    if p.credit_account_id:
        ca = await db.get(Account, p.credit_account_id)
        d["credit_account"] = {"id": ca.id, "label": ca.nickname or f"••••{ca.account_number_last4}", "currency": ca.currency} if ca else None
    d["fees"] = p.fees_json
    d["format_errors"] = (p.format_error_json or {}).get("errors", [])
    d["risk"] = {"score": p.risk_score, "band": p.risk_band, "summary": _risk_summary(p), "flagged": p.flagged}
    d["hold"] = {"type": p.hold_type, "reason": p.status_reason if p.status == "ON_HOLD" else None}
    d["recall"] = (p.behaviour_json or {}).get("recall")
    d["message_available"] = bool((p.behaviour_json or {}).get("message_key"))
    d["message_kind"] = (p.behaviour_json or {}).get("message_kind")
    d["approval_rule"] = (p.behaviour_json or {}).get("approval_rule")
    d["separate_release"] = (p.behaviour_json or {}).get("separate_release")
    req = await db.scalar(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id).order_by(ApprovalRequest.created_at.desc()))
    if req:
        acts = (await db.scalars(select(ApprovalAction).where(ApprovalAction.request_id == req.id).order_by(ApprovalAction.at))).all()
        d["approval"] = {"id": req.id, "status": req.status, "current_level": req.current_level, "levels": [
            {"name": lv["name"], "k": lv["k"], "done": lv["done"], "approved_by": [names.get(u, u) for u in lv["approvals"]], "eligible": [names.get(u, u) for u in lv["eligible"]]} for lv in req.levels_json],
            "actions": [{"user": names.get(a.user_id, a.user_id), "action": a.action, "reason": a.reason, "at": a.at.isoformat()} for a in acts]}
    pe = (await db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == p.id).order_by(PaymentEvent.at))).all()
    d["events"] = [{"at": e.at.isoformat(), "from": e.from_status, "to": e.to_status, "actor": e.actor, "reason": e.reason, "payload": e.payload_json} for e in pe]
    payee_info = None
    if p.payee_id:
        from app.models.payments import Payee

        payee = await db.get(Payee, p.payee_id)
        if payee:
            payee_info = {"id": payee.id, "name": payee.name, "verification": (payee.verification_json or {}).get("result"), "in_cool_off": bool(payee.cool_off_until and payee.cool_off_until > clock.now()),
                          "cool_off_until": payee.cool_off_until.isoformat() if payee.cool_off_until else None, "new_payee": payee.last_paid_at is None}
    d["payee"] = payee_info
    return conv(d)


def _risk_summary(p: Payment) -> str | None:
    """FRD-03: client approvers see a one-sentence plain-English summary, analysts see the full factor list."""
    f = p.risk_factors_json or []
    if not f:
        return None
    top = sorted(f, key=lambda x: -x.get("points", 0))[:2]
    return " ".join(x.get("reason", "") for x in top if x.get("client_visible", True)) or None


@router.patch("/payments/{pid}")
async def edit_payment(pid: str, body: PaymentPatch, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    ctx.need(f"{node['permission']}.edit")
    p, warns = await svc.update_draft(db, ctx, p, body.model_dump(exclude_unset=True, mode="json"))
    return {**await _detail(db, ctx, p), "warnings": warns}


@router.delete("/payments/{pid}")
async def delete_payment(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    await svc.delete_draft(db, ctx, await _load(db, ctx, pid))
    return {"ok": True}


class SubmitIn(BaseModel):
    duplicate_override_reason: str | None = None
    accept_next_day: bool = False


@router.post("/payments/{pid}/submit")
async def submit_payment(pid: str, request: Request, body: SubmitIn | None = None, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    body = body or SubmitIn()
    payload = {"id": pid, **body.model_dump()}
    key, replay = await idempotency.begin(db, ctx.company_id, request, payload)
    if replay:
        return replay["body"]
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    ctx.need(f"{node['permission']}.initiate", p.debit_account_id)
    if body.accept_next_day:  # XFER-09: after cut-off, offer next business day
        e = rules.earliest_effective(p.rail, p.same_day_ach, p.currency)
        p.value_date = p.effective_date = e["date"]
        p.behaviour_json = {**(p.behaviour_json or {}), "accept_next_day": True}
    p = await svc.submit(db, ctx, p, request, body.duplicate_override_reason)
    return await idempotency.finish(db, ctx.company_id, key, payload, await _detail(db, ctx, p))


async def _my_request(db: AsyncSession, ctx: Ctx, p: Payment) -> ApprovalRequest:
    req = await db.scalar(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id, ApprovalRequest.status == "pending"))
    if req is None:
        raise AppError("INVALID_TRANSITION", "This payment is not waiting for approval.")
    return req


class ActIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


@router.post("/payments/{pid}/approve")
async def approve_payment(pid: str, body: ActIn, request: Request, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    req = await _my_request(db, ctx, p)
    await svc._approval_act_check(db, ctx, req)
    thr = float(ctx.setting("step_up_threshold", 10000))
    if float(req.amount or 0) >= thr:
        await auth.require_step_up(db, request, ctx, "approve_payments", {"count": 1, "total": str(p.amount), "currency": p.currency, "reference": p.reference})
    await approvals.act(db, ctx, req, "approve", body.reason)
    await db.flush()
    return await _detail(db, ctx, p)


@router.post("/payments/{pid}/reject")
async def reject_payment(pid: str, body: ActIn, ctx: Ctx = Depends(require("approvals.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    req = await _my_request(db, ctx, p)
    await svc._approval_act_check(db, ctx, req)
    await approvals.act(db, ctx, req, "reject", body.reason)
    await db.flush()
    return await _detail(db, ctx, p)


@router.post("/payments/{pid}/release")
async def release_payment(pid: str, request: Request, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    key, replay = await idempotency.begin(db, ctx.company_id, request, {"id": pid})
    if replay:
        return replay["body"]
    p = await svc.release(db, ctx, p, request)
    return await idempotency.finish(db, ctx.company_id, key, {"id": pid}, await _detail(db, ctx, p))


@router.post("/payments/{pid}/cancel")
async def cancel_payment(pid: str, body: ActIn, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await svc.cancel(db, ctx, await _load(db, ctx, pid), body.reason)
    return await _detail(db, ctx, p)


@router.post("/payments/{pid}/recall")
async def recall_payment(pid: str, body: ActIn, request: Request, ctx: Ctx = Depends(require("payments.recall")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "recall_payment")
    p = await svc.recall(db, ctx, await _load(db, ctx, pid), body.reason or "Customer request")
    return await _detail(db, ctx, p)


@router.post("/payments/{pid}/reverse")
async def reverse_payment(pid: str, body: ActIn, request: Request, ctx: Ctx = Depends(require("payments.reverse.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "reverse_payment")
    p = await svc.reverse_ach(db, ctx, await _load(db, ctx, pid), body.reason or "")
    return await _detail(db, ctx, p)


class RepairIn(BaseModel):
    changes: dict[str, Any]


@router.post("/payments/{pid}/repair")
async def repair_payment(pid: str, body: RepairIn, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await svc.repair(db, ctx, await _load(db, ctx, pid), body.changes)
    return await _detail(db, ctx, p)


@router.post("/payments/{pid}/copy")
async def copy_payment(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p, warns = await svc.copy(db, ctx, await _load(db, ctx, pid))
    return {**await _detail(db, ctx, p), "warnings": warns}


class RedateIn(BaseModel):
    value_date: date


@router.post("/payments/{pid}/redate")
async def redate_payment(pid: str, body: RedateIn, request: Request, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """APPR-06: an expired item can be re-dated and sent for approval again."""
    from app.domain.payments import statemachine as sm

    p = await _load(db, ctx, pid)
    if p.status != "EXPIRED":
        raise AppError("INVALID_TRANSITION", "Only expired payments can be re-dated.")
    p.value_date = p.effective_date = body.value_date.isoformat()
    await sm.transition(db, p, "DRAFT", ctx.user.display_name, f"Re-dated to {body.value_date.isoformat()}", ctx=ctx)
    p = await svc.submit(db, ctx, p, request)
    return await _detail(db, ctx, p)


@router.get("/payments/{pid}/noc")
async def noc_suggestion(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAY-11: NOC handling with suggested payee updates."""
    p = await _load(db, ctx, pid)
    noc = (p.behaviour_json or {}).get("noc")
    if not noc:
        raise AppError("NOT_FOUND", "No notification of change for this payment.")
    from app.seed.ref_data import NOC_CODES

    return {"code": noc["code"], "description": NOC_CODES.get(noc["code"], noc["code"]), "corrected": noc["corrected"], "applied": noc["applied"], "payee_id": p.payee_id,
            "payee_name": p.payee_name}


@router.post("/payments/{pid}/noc/apply")
async def apply_noc(pid: str, request: Request, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Applies the corrected details to the payee through the normal payee-change approval (and cool-off)."""
    from app.domain.payees import service as payee_svc
    from app.models.payments import Payee, PayeeAccount

    p = await _load(db, ctx, pid)
    noc = (p.behaviour_json or {}).get("noc")
    if not noc or noc["applied"] or not p.payee_id:
        raise AppError("INVALID_TRANSITION", "There is no unapplied notification of change for a saved payee on this payment.")
    await auth.require_step_up(db, request, ctx, "payee_edit")
    payee = await db.get(Payee, p.payee_id)
    acct = await db.get(PayeeAccount, p.payee_account_id) if p.payee_account_id else None
    changes: dict = {}
    corr = dict(noc["corrected"])
    name = corr.pop("name", None)
    if name:
        changes["name"] = name
    if corr and acct:
        changes["accounts"] = [{"id": acct.id, **corr}]
    res = await payee_svc.request_edit(db, ctx, payee, changes)
    p.behaviour_json = {**(p.behaviour_json or {}), "noc": {**noc, "applied": True}}
    return res


@router.get("/payments/{pid}/events")
async def payment_events(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Full lifecycle timeline (principle 5: explain status)."""
    p = await _load(db, ctx, pid)
    rows = (await db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == p.id).order_by(PaymentEvent.at))).all()
    return {"items": [{"at": e.at.isoformat(), "from": e.from_status, "to": e.to_status, "actor": e.actor, "reason": e.reason, "payload": e.payload_json} for e in rows]}


@router.get("/payments/{pid}/gpi")
async def gpi(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """SWIFT gpi tracker: each bank hop, fees deducted and credit confirmation (PAY-11)."""
    p = await _load(db, ctx, pid)
    rows = (await db.scalars(select(GpiEvent).where(GpiEvent.payment_id == p.id).order_by(GpiEvent.at))).all()
    fees = sum((r.fee_deducted or Decimal(0) for r in rows), Decimal(0))
    done = any(r.status == "ACCC" for r in rows)
    return conv({"uetr": p.uetr, "status": "ACCC" if done else ("ACSP" if rows else "PENDING"), "events": [
        {"at": r.at, "hop": r.hop, "bank": r.bank_name, "bic": r.bic, "status": r.status, "fee_deducted": r.fee_deducted, "currency": r.currency, "note": r.note} for r in rows],
        "fees_deducted": fees, "net_credited": (p.amount - fees) if done else None, "currency": p.currency})


@router.get("/payments/{pid}/message")
async def payment_message(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await _load(db, ctx, pid)
    key = (p.behaviour_json or {}).get("message_key")
    if not key:
        raise AppError("NOT_FOUND", "No outbound message was generated for this payment.")
    return Response(store.get(key), media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'inline; filename="{p.reference}.txt"'})


@router.get("/payments/{pid}/advice")
async def payment_advice(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAY-19: PDF payment advice."""
    p = await _load(db, ctx, pid)
    doc = Doc("Payment advice", subtitle=f"Reference {p.reference}")
    doc.kv([("Status", p.status.replace("_", " ").title()), ("Payment type", f"{p.rail.replace('_', ' ')} / {p.payment_type} / {p.payment_subtype or '-'}"), ("Beneficiary", p.payee_name or "-"),
            ("Amount", f"{p.amount:,.2f} {p.currency}"), ("Value date", p.value_date), ("Effective date", p.effective_date or p.value_date), ("Charges", p.charges or "-"),
            ("Customer reference", p.customer_reference or "-"), ("Remittance", p.remittance_text or "-")])
    doc.h2("Network references")
    doc.kv([("UETR", p.uetr or "-"), ("IMAD / OMAD", f"{p.imad or '-'} / {p.omad or '-'}"), ("ACH trace number", p.trace_number or "-"), ("ISO message ID", p.iso_message_id or "-")])
    if p.fx_rate:
        doc.h2("Foreign exchange")
        doc.kv([("Rate", format(p.fx_rate, "f")), ("Debit amount", f"{p.debit_amount:,.2f} {p.debit_currency}")])
    evs = (await db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == p.id).order_by(PaymentEvent.at))).all()
    doc.h2("Timeline")
    doc.table(["When (UTC)", "Status", "By", "Detail"], [[e.at.strftime("%Y-%m-%d %H:%M"), e.to_status.replace("_", " ").title(), e.actor, e.reason or ""] for e in evs], [1.4, 1.6, 1.4, 4])
    return Response(doc.output_bytes(), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="advice-{p.reference}.pdf"'})


_ = (Query, audit)
