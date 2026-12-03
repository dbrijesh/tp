"""Liquidity and cash management (LIQ-01..07): cash position, sweeps, intercompany, forecast, notional pooling, investments."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, case, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.liquidity import sweeps
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.identity import LegalEntity
from app.models.ops import CashAdjustment, ForecastEntry, SweepExecution, SweepRule, SweepStructure
from app.models.payments import Payment, RecurringSeries
from app.simulators.fx import rates

router = APIRouter(tags=["liquidity"])
D = Decimal
PENDING_OUT = ("SCHEDULED", "APPROVED", "PENDING_RELEASE", "PENDING_APPROVAL", "AWAITING_TRANSMISSION", "ON_HOLD")


def _d(v) -> D:  # noqa: ANN001
    return D(v or 0)


def _label(a: Account) -> str:
    return a.nickname or f"{a.account_type} ••••{a.account_number_last4}"


# ================================================================ LIQ-01 cash position worksheet
@router.get("/liquidity/cash-position")
async def cash_position(group_by: str = Query("account", pattern="^(account|entity|currency|bank)$"), account_ids: str | None = None, currency: str | None = None, entity_id: str | None = None,
                        ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Opening available + expected receipts - expected disbursements + manual adjustments = projected closing, vs target."""
    today = clock.today().isoformat()
    stmt = select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.is_external.is_(False), Account.account_type.in_(("demand_deposit", "structured", "savings_investment")))
    if account_ids:
        stmt = stmt.where(Account.id.in_(account_ids.split(",")))
    if currency:
        stmt = stmt.where(Account.currency == currency)
    if entity_id:
        stmt = stmt.where(Account.legal_entity_id == entity_id)
    rows = (await db.execute(stmt)).all()
    ids = [a.id for a, _ in rows]
    rec: dict[str, D] = defaultdict(D)
    # expected credits today: pending/expected items and lockbox batches
    q = (await db.execute(select(Transaction.account_id, func.sum(type_coerce(Transaction.amount, BigInteger))).where(Transaction.account_id.in_(ids), Transaction.dc == "C", Transaction.status == "pending",
                                                                                                                       Transaction.expected_post_date <= today).group_by(Transaction.account_id))).all()
    for aid, v in q:
        rec[aid] += D(v or 0) / 10000
    from app.models.ops import LockboxBatch

    q = (await db.execute(select(LockboxBatch.account_id, func.sum(type_coerce(LockboxBatch.total, BigInteger))).where(LockboxBatch.account_id.in_(ids), LockboxBatch.batch_date == today).group_by(LockboxBatch.account_id))).all()
    lock = {aid: D(v or 0) / 10000 for aid, v in q}
    dis: dict[str, D] = defaultdict(D)
    q = (await db.execute(select(Transaction.account_id, func.sum(type_coerce(Transaction.amount, BigInteger))).where(Transaction.account_id.in_(ids), Transaction.dc == "D", Transaction.status == "pending",
                                                                                                                       Transaction.expected_post_date <= today).group_by(Transaction.account_id))).all()
    for aid, v in q:
        dis[aid] += D(v or 0) / 10000
    q = (await db.execute(select(Payment.debit_account_id, func.sum(type_coerce(Payment.debit_amount, BigInteger))).where(Payment.debit_account_id.in_(ids), Payment.status.in_(PENDING_OUT), Payment.value_date == today)
                          .group_by(Payment.debit_account_id))).all()
    sched = {aid: D(v or 0) / 10000 for aid, v in q}
    adj = {}
    for a in (await db.scalars(select(CashAdjustment).where(CashAdjustment.account_id.in_(ids), CashAdjustment.business_date == today))).all():
        adj.setdefault(a.account_id, []).append(a)
    items = []
    for a, b in rows:
        recs = rec[a.id] + lock.get(a.id, D(0))
        cda = b.cda_total_presentment or D(0)
        disb = dis[a.id] + sched.get(a.id, D(0)) + cda
        manual = sum((x.amount for x in adj.get(a.id, [])), D(0))
        proj = b.opening_available + recs - disb + manual
        target = a.target_balance
        items.append({"account_id": a.id, "account": _label(a), "entity_id": a.legal_entity_id, "bank": a.bank_name, "currency": a.currency, "opening_available": b.opening_available, "expected_receipts": recs,
                      "lockbox": lock.get(a.id, D(0)), "cda_presentment": cda, "scheduled_disbursements": sched.get(a.id, D(0)), "pending_debits": dis[a.id], "expected_disbursements": disb, "manual_adjustments": manual,
                      "projected_closing": proj, "target_balance": target, "surplus_deficit": (proj - target) if target is not None else None,
                      "adjustments": [{"id": x.id, "label": x.label, "amount": format(x.amount, "f")} for x in adj.get(a.id, [])]})
    entities = {e.id: e.name for e in (await db.scalars(select(LegalEntity).where(LegalEntity.company_id.in_(ctx.company_ids)))).all()}
    keyf = {"account": lambda i: i["account_id"], "entity": lambda i: i["entity_id"], "currency": lambda i: i["currency"], "bank": lambda i: i["bank"]}[group_by]
    groups: dict[str, dict] = {}
    num = ("opening_available", "expected_receipts", "expected_disbursements", "manual_adjustments", "projected_closing")
    for i in items:
        k = keyf(i)
        g = groups.setdefault(k, {"key": k, "label": entities.get(k, k) if group_by == "entity" else (i["account"] if group_by == "account" else k), "currency": i["currency"] if group_by in ("account", "currency") else "mixed",
                                  **{n: D(0) for n in num}, "target_balance": D(0), "has_target": False, "accounts": []})
        mult = D(1) if group_by in ("account", "currency") else D(str(rates.rate(i["currency"], "USD")))  # entity/bank groups total in USD
        for n in num:
            g[n] += i[n] * mult
        if i["target_balance"] is not None:
            g["target_balance"] += i["target_balance"] * mult
            g["has_target"] = True
        g["accounts"].append(i["account_id"])
        g["_i"] = g.get("_i", []) + [i]
    out = []
    for g in groups.values():
        g["surplus_deficit"] = g["projected_closing"] - g["target_balance"] if g["has_target"] else None
        g["rows"] = g.pop("_i")
        out.append(g)
    tot = {n: sum((g[n] for g in out if g["currency"] in ("USD", "mixed") or group_by == "account" and g["currency"] == "USD"), D(0)) for n in num}
    return _ser({"as_of": today, "group_by": group_by, "groups": out, "total_usd": tot, "note": "Entity and bank groups are totalled in USD at the current rate."})


def _ser(o):  # noqa: ANN001, ANN202
    if isinstance(o, dict):
        return {k: _ser(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_ser(v) for v in o]
    if isinstance(o, D):
        return format(o, "f")
    return o


class AdjIn(BaseModel):
    account_id: str
    label: str = Field(min_length=2, max_length=80)
    amount: str


@router.post("/liquidity/adjustments")
async def add_adjustment(body: AdjIn, ctx: Ctx = Depends(require("liquidity.forecast.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await get_scoped(db, ctx, Account, body.account_id)
    try:
        amt = D(body.amount)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid amount (negative for an outflow).") from None
    if amt == 0:
        raise AppError("VALIDATION_ERROR", "The amount cannot be zero.")
    x = CashAdjustment(id=uuid7(), company_id=a.company_id, account_id=a.id, business_date=clock.today().isoformat(), label=body.label, amount=amt, currency=a.currency, created_by=ctx.user_id)
    db.add(x)
    await audit(db, ctx, "liquidity.adjustment", "cash_adjustment", x.id, after=body.model_dump())
    return {"id": x.id}


@router.delete("/liquidity/adjustments/{xid}")
async def del_adjustment(xid: str, ctx: Ctx = Depends(require("liquidity.forecast.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    x = await get_scoped(db, ctx, CashAdjustment, xid)
    await db.delete(x)
    return {"ok": True}


# ================================================================ LIQ-02/03 sweeps
@router.get("/liquidity/sweeps/structures")
async def structures(ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Tree: master with sub-accounts and the rule on each link (visual editor data)."""
    sts = (await db.scalars(select(SweepStructure).where(SweepStructure.company_id.in_(ctx.company_ids)).order_by(SweepStructure.name))).all()
    rules = (await db.scalars(select(SweepRule).where(SweepRule.company_id.in_(ctx.company_ids)))).all()
    ids = {r.sub_account_id for r in rules} | {r.master_account_id for r in rules} | {s.master_account_id for s in sts}
    accts = {a.id: a for a in (await db.scalars(select(Account).where(Account.id.in_(ids)))).all()}
    bals = {b.account_id: b for b in (await db.scalars(select(AccountBalance).where(AccountBalance.account_id.in_(ids)))).all()}

    def node(aid: str) -> dict:
        a, b = accts[aid], bals.get(aid)
        return {"account_id": aid, "name": _label(a), "currency": a.currency, "subtype": a.account_subtype, "available": format(b.current_available, "f") if b else None, "target": format(a.target_balance, "f") if a.target_balance is not None else None}
    out = []
    for st in sts:
        kids = [r for r in rules if r.structure_id == st.id]
        out.append({"id": st.id, "name": st.name, "type": st.structure_type, "active": st.active, "master": node(st.master_account_id) if st.master_account_id in accts else None,
                    "links": [{"rule_id": r.id, "type": r.type, "direction": r.direction, "target": format(r.target, "f") if r.target is not None else None, "threshold": format(r.threshold, "f") if r.threshold is not None else None,
                               "active": r.active, "schedule": r.schedule, "sub": node(r.sub_account_id)} for r in kids if r.sub_account_id in accts]})
    return {"items": out, "types": sweeps.RULE_TYPES, "directions": sweeps.DIRECTIONS}


class RuleIn(BaseModel):
    master_account_id: str
    sub_account_id: str
    type: str
    target: str | None = None
    threshold: str | None = None
    direction: str = "to_master"
    structure_id: str | None = None
    schedule: str = "daily"


@router.post("/liquidity/sweeps/rules")
async def create_rule(body: RuleIn, ctx: Ctx = Depends(require("liquidity.sweeps.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await sweeps.create_rule(db, ctx, body.model_dump())
    return to_dict(r)


class RulePatch(BaseModel):
    target: str | None = None
    threshold: str | None = None
    direction: str | None = None
    active: bool | None = None


@router.patch("/liquidity/sweeps/rules/{rid}")
async def patch_rule(rid: str, body: RulePatch, ctx: Ctx = Depends(require("liquidity.sweeps.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, SweepRule, rid)
    if body.direction:
        if body.direction not in sweeps.DIRECTIONS:
            raise AppError("VALIDATION_ERROR", "Unknown direction.")
        r.direction = body.direction
    if body.target is not None:
        r.target = D(body.target)
    if body.threshold is not None:
        r.threshold = D(body.threshold)
    if body.active is not None:
        r.active = body.active
    await audit(db, ctx, "sweep.rule_updated", "sweep_rule", r.id, after=body.model_dump(exclude_none=True))
    return to_dict(r)


@router.delete("/liquidity/sweeps/rules/{rid}")
async def delete_rule(rid: str, ctx: Ctx = Depends(require("liquidity.sweeps.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, SweepRule, rid)
    r.active = False
    await audit(db, ctx, "sweep.rule_removed", "sweep_rule", r.id)
    return {"ok": True}


@router.get("/liquidity/sweeps/history")
async def sweep_history(date_from: str | None = None, date_to: str | None = None, account_id: str | None = None, limit: int = Query(200, le=1000),
                        ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(SweepExecution).where(SweepExecution.company_id.in_(ctx.company_ids))
    if date_from:
        stmt = stmt.where(SweepExecution.business_date >= date_from)
    if date_to:
        stmt = stmt.where(SweepExecution.business_date <= date_to)
    if account_id:
        stmt = stmt.where((SweepExecution.from_account_id == account_id) | (SweepExecution.to_account_id == account_id))
    rows = (await db.scalars(stmt.order_by(SweepExecution.business_date.desc(), SweepExecution.at.desc()).limit(limit))).all()
    ids = {r.from_account_id for r in rows} | {r.to_account_id for r in rows}
    accts = {a.id: a for a in (await db.scalars(select(Account).where(Account.id.in_(ids)))).all()} if ids else {}
    return {"items": [{**to_dict(r), "from": _label(accts[r.from_account_id]), "to": _label(accts[r.to_account_id])} for r in rows]}


@router.post("/liquidity/sweeps/run")
async def run_now(ctx: Ctx = Depends(require("liquidity.sweeps.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Run today's sweeps now for this company (normally they run in the end-of-day batch)."""
    res = await sweeps.run_all(db, clock.today(), ctx.company_ids)
    await audit(db, ctx, "sweep.run_now", "sweep_rule", None, after=res)
    return res


@router.get("/liquidity/intercompany")
async def intercompany(ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """LIQ-03: who owes whom after sweeps across legal entities (net of all executions, in USD)."""
    rows = (await db.scalars(select(SweepExecution).where(SweepExecution.company_id.in_(ctx.company_ids)))).all()
    ids = {r.from_account_id for r in rows} | {r.to_account_id for r in rows}
    accts = {a.id: a for a in (await db.scalars(select(Account).where(Account.id.in_(ids)))).all()} if ids else {}
    ents = {e.id: e.name for e in (await db.scalars(select(LegalEntity).where(LegalEntity.company_id.in_(ctx.company_ids)))).all()}
    net: dict[tuple[str, str], D] = defaultdict(D)  # (lender, borrower): lender's cash sits with borrower after sub -> master sweeps
    for r in rows:
        f, t = accts[r.from_account_id], accts[r.to_account_id]
        if f.legal_entity_id == t.legal_entity_id:
            continue
        net[(f.legal_entity_id, t.legal_entity_id)] += r.amount * D(str(rates.rate(r.currency, "USD")))
    pairs: dict[tuple[str, str], D] = {}
    for (a, b), v in net.items():
        back = net.get((b, a), D(0))
        if (b, a) in pairs or v - back == 0:
            continue
        pairs[(a, b)] = v - back
    return {"currency": "USD", "positions": [{"lender": ents.get(a, a), "borrower": ents.get(b, b), "amount": format(abs(v), "f")} if v > 0 else {"lender": ents.get(b, b), "borrower": ents.get(a, a), "amount": format(abs(v), "f")} for (a, b), v in pairs.items()]}


# ================================================================ LIQ-04 forecast
async def _history(db: AsyncSession, ids: list[str], weeks: int) -> dict[date, D]:
    """Weekly net flow (credits - debits), excluding sweeps and internal moves, from posted transactions."""
    since = (clock.today() - timedelta(weeks=weeks)).isoformat()
    signed = case((Transaction.dc == "C", type_coerce(Transaction.amount, BigInteger)), else_=-type_coerce(Transaction.amount, BigInteger))
    rows = (await db.execute(select(Transaction.posted_date, func.sum(signed)).where(Transaction.account_id.in_(ids), Transaction.status == "posted", Transaction.posted_date >= since,
                                                                                     Transaction.rail.notin_(("sweep", "internal", "book", "zba", "interest"))).group_by(Transaction.posted_date))).all()
    wk: dict[date, D] = defaultdict(D)
    for d, v in rows:
        dd = date.fromisoformat(d)
        wk[dd - timedelta(days=dd.weekday())] += D(v or 0) / 10000
    return dict(wk)


def _fit_forecast(series: list[float], horizon: int = 13) -> list[float]:
    import numpy as np
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    if len(series) < 8:
        m = sum(series) / max(len(series), 1)
        return [m] * horizon
    y = np.array(series, dtype=float)
    try:
        seasonal = "add" if len(y) >= 2 * 13 + 4 else None
        mdl = ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal=seasonal, seasonal_periods=13 if seasonal else None, initialization_method="estimated").fit()
        return [float(v) for v in mdl.forecast(horizon)]
    except Exception:  # noqa: BLE001
        return [float(y[-8:].mean())] * horizon


class ForecastQ(BaseModel):
    entity_id: str | None = None
    currency: str = "USD"
    delay_payment_ids: list[str] = []
    delay_days: int = Field(default=14, ge=1, le=90)
    include_manual: bool = True
    scenario: str = "base"


@router.post("/liquidity/forecast")
async def forecast(body: ForecastQ, ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """13-week rolling forecast per entity and currency: statistical baseline + scheduled payments + recurring + manual entries; variance vs actual from a back-test."""
    stmt = select(Account).where(Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.is_external.is_(False), Account.currency == body.currency,
                                 Account.account_type.in_(("demand_deposit", "structured")))
    if body.entity_id:
        stmt = stmt.where(Account.legal_entity_id == body.entity_id)
    accts = (await db.scalars(stmt)).all()
    if not accts:
        raise AppError("NOT_FOUND", "No accounts for that entity and currency.")
    ids = [a.id for a in accts]
    opening = sum((b.current_available for b in (await db.scalars(select(AccountBalance).where(AccountBalance.account_id.in_(ids)))).all()), D(0))
    hist = await _history(db, ids, 80)
    start_week = clock.today() - timedelta(days=clock.today().weekday())
    weeks_hist = sorted(hist)
    series = [float(hist.get(w, 0)) for w in (weeks_hist[0] + timedelta(weeks=i) for i in range((start_week - weeks_hist[0]).days // 7))] if weeks_hist else []
    base = await asyncio.to_thread(_fit_forecast, series[:-1] if len(series) > 8 else series, 13)
    # back-test: fit on everything before the last 13 weeks and compare with what actually happened
    variance = None
    if len(series) >= 30:
        past = await asyncio.to_thread(_fit_forecast, series[:-13], 13)
        act = series[-13:]
        err = [a - p for a, p in zip(act, past, strict=False)]
        variance = {"weeks": [(start_week - timedelta(weeks=13 - i)).isoformat() for i in range(13)], "forecast": [round(p, 2) for p in past], "actual": [round(a, 2) for a in act], "mape_pct": round(100 * sum(abs(e) for e in err) / max(sum(abs(a) for a in act), 1), 1)}
    horizon_end = start_week + timedelta(weeks=13)
    pays = (await db.scalars(select(Payment).where(Payment.debit_account_id.in_(ids), Payment.status.in_(("SCHEDULED", "APPROVED", "PENDING_RELEASE", "PENDING_APPROVAL")), Payment.value_date >= clock.today().isoformat(),
                                                   Payment.value_date < horizon_end.isoformat()))).all()
    series_by_week: list[dict] = [{"week": (start_week + timedelta(weeks=i)).isoformat(), "baseline": round(base[i], 2), "scheduled": D(0), "recurring": D(0), "manual": D(0)} for i in range(13)]
    delayed = set(body.delay_payment_ids)
    shifted = []
    for p in pays:
        vd = date.fromisoformat(p.value_date)
        if p.id in delayed:
            vd += timedelta(days=body.delay_days)
            shifted.append({"id": p.id, "reference": p.reference, "from": p.value_date, "to": vd.isoformat(), "amount": format(p.debit_amount or p.amount, "f")})
        i = (vd - start_week).days // 7
        if 0 <= i < 13:
            series_by_week[i]["scheduled"] -= p.debit_amount or p.amount
    for rs in (await db.scalars(select(RecurringSeries).where(RecurringSeries.company_id.in_(ctx.company_ids), RecurringSeries.status == "active", RecurringSeries.next_run_date.is_not(None)))).all():
        amt = D(str((rs.template_payload_json or {}).get("amount", 0)))
        cur = date.fromisoformat(rs.next_run_date)
        step = {"weekly": 7, "biweekly": 14, "monthly": 30, "quarterly": 91}.get((rs.schedule_json or {}).get("frequency", "monthly"), 30)
        while cur < horizon_end:
            i = (cur - start_week).days // 7
            if 0 <= i < 13 and (rs.template_payload_json or {}).get("debit_account_id") in ids:
                series_by_week[i]["recurring"] -= amt
            cur += timedelta(days=step)
    if body.include_manual:
        ents = (await db.scalars(select(ForecastEntry).where(ForecastEntry.company_id.in_(ctx.company_ids), ForecastEntry.currency == body.currency, ForecastEntry.scenario.in_(("base", body.scenario)),
                                                             ForecastEntry.date >= start_week.isoformat(), ForecastEntry.date < horizon_end.isoformat()))).all()
        for e in ents:
            if body.entity_id and e.entity_id and e.entity_id != body.entity_id:
                continue
            i = (date.fromisoformat(e.date) - start_week).days // 7
            if 0 <= i < 13:
                series_by_week[i]["manual"] += e.amount
    bal = opening
    for w in series_by_week:
        net = D(str(w["baseline"])) + w["scheduled"] + w["recurring"] + w["manual"]
        bal += net
        w["net"], w["closing"] = net, bal
    low = min(series_by_week, key=lambda w: w["closing"])
    return _ser({"currency": body.currency, "opening": opening, "weeks": series_by_week, "lowest": {"week": low["week"], "closing": low["closing"]}, "variance": variance, "shifted": shifted,
                 "model": "Holt-Winters exponential smoothing (damped trend" + (", 13-week seasonality)" if len(series) >= 30 else ")"), "history_weeks": len(series), "scenario": body.scenario})


class EntryIn(BaseModel):
    date: str
    category: str = Field(min_length=2, max_length=40)
    amount: str
    currency: str = "USD"
    entity_id: str | None = None
    description: str | None = None
    scenario: str = "base"


@router.get("/liquidity/forecast/entries")
async def entries(ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ForecastEntry).where(ForecastEntry.company_id.in_(ctx.company_ids)).order_by(ForecastEntry.date))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.post("/liquidity/forecast/entries")
async def add_entry(body: EntryIn, ctx: Ctx = Depends(require("liquidity.forecast.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        d = date.fromisoformat(body.date)
        amt = D(body.amount)
    except (ValueError, ArithmeticError):
        raise AppError("VALIDATION_ERROR", "Enter a valid date (YYYY-MM-DD) and amount.") from None
    if d < clock.today():
        raise AppError("VALIDATION_ERROR", "Manual forecast entries must be dated today or later.")
    e = ForecastEntry(id=uuid7(), company_id=ctx.company_id, entity_id=body.entity_id, currency=body.currency, date=d.isoformat(), category=body.category, amount=amt, source="manual", description=body.description,
                      scenario=body.scenario, created_by=ctx.user_id)
    db.add(e)
    return {"id": e.id}


@router.delete("/liquidity/forecast/entries/{eid}")
async def del_entry(eid: str, ctx: Ctx = Depends(require("liquidity.forecast.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    e = await get_scoped(db, ctx, ForecastEntry, eid)
    await db.delete(e)
    return {"ok": True}


# ================================================================ LIQ-05 notional pooling, LIQ-06 investments
@router.get("/liquidity/notional-pool")
async def notional_pool(ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Read-only multi-currency pool: balances in USD, interest on the net vs on each account, and the optimisation estimate."""
    rows = (await db.execute(select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.is_external.is_(False), Account.account_type == "demand_deposit"))).all()
    ledger = D(0)
    pos = neg = D(0)
    credit_int = debit_int = D(0)
    items = []
    cr, dr = D("0.0225"), D("0.0725")  # pool credit and debit rates (simulated)
    for a, b in rows:
        usd = b.current_ledger * D(str(rates.rate(a.currency, "USD")))
        items.append({"account": _label(a), "currency": a.currency, "ledger": format(b.current_ledger, "f"), "usd": format(usd, "f"), "entity_id": a.legal_entity_id})
        ledger += usd
        if usd >= 0:
            pos += usd
            credit_int += usd * cr / 365
        else:
            neg += usd
            debit_int += -usd * dr / 365
    net_daily = (ledger * cr / 365) if ledger >= 0 else (ledger * dr / 365)
    standalone = credit_int - debit_int
    return {"currency": "USD", "net_position": format(ledger, "f"), "gross_positive": format(pos, "f"), "gross_negative": format(neg, "f"), "interest_standalone_daily": format(standalone, "f"),
            "interest_pooled_daily": format(net_daily, "f"), "optimisation_estimate_annual": format((net_daily - standalone) * 365, "f"), "credit_rate": "2.25%", "debit_rate": "7.25%", "accounts": items,
            "note": "Reporting only. Estimates use simulated pool rates."}


@router.get("/liquidity/investments")
async def investments(ctx: Ctx = Depends(require("liquidity.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """LIQ-06: money market / investment sweep accounts: balance, yield and purchase/redemption history."""
    rows = (await db.execute(select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id.in_(ctx.company_ids), Account.account_subtype.in_(("sweep_investment_mmf", "repo_sweep", "mmda")), Account.status == "open"))).all()
    out = []
    for a, b in rows:
        hist = (await db.scalars(select(Transaction).where(Transaction.account_id == a.id, Transaction.bai_type_code.in_(("551", "201", "233", "501", "475", "233"))).order_by(Transaction.posted_date.desc()).limit(40))).all()
        yld = a.interest_rate or D("0.0412")
        out.append({"account_id": a.id, "name": _label(a), "balance": format(b.current_ledger, "f"), "currency": a.currency, "yield_pct": format(yld * 100 if yld < 1 else yld, ".2f"), "interest_accrued": format(b.interest_accrued, "f"),
                    "history": [{"date": t.posted_date, "type": "purchase" if t.dc == "C" else "redemption", "amount": format(t.amount, "f"), "description": t.description} for t in hist]})
    return {"items": out}
