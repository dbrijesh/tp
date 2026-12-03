"""Product and pricing studio (SPEC_BANK_ADMIN 6.1). Price lists and product lifecycle are config-core versions over YAML seeds. Fees are computed in Decimal; usage counters are rebuilt from source rows by BJ-41."""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import uuid7
from app.models.bank_admin import ConfigObject
from app.models.identity import Company
from app.models.payments import Payment
from app.models.pricing31 import CompanyPlan, PlanChange, UsageCounter
from app.models.sam import ProductEnrollment
from app.models.identity import User
from app.policy import configcore
from app.sam import admin as sam_admin

PLAN, LIFE = "price_plan", "product_lifecycle"
METRICS = ("payments_ach", "payments_wire", "payments_book", "payments_instant", "payments_check", "active_users")
RAIL_METRIC = {"ach_credit": "payments_ach", "ach_debit": "payments_ach", "wire_domestic": "payments_wire", "wire_intl": "payments_wire", "book": "payments_book", "instant": "payments_instant", "check": "payments_check"}
MODELS = ("per_unit", "tiered", "volume")
STATES = ("draft", "pilot", "active", "sunset", "retired")
NEXT = {"draft": ("pilot", "active"), "pilot": ("active", "sunset", "draft"), "active": ("sunset",), "sunset": ("retired", "active"), "retired": ()}
DEFAULT_PLAN = "growth"
configcore.register_schema(PLAN, {"key": str, "name": str, "rank": int, "monthly_fee": str, "currency": str, "products": list, "fees": list})
configcore.register_schema(LIFE, {"code": str, "state": str, "note": str})
CENT = Decimal("0.01")


def D(v) -> Decimal:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise AppError("VALIDATION_ERROR", f"{v!r} is not an amount. Use a number such as 12.50.") from None


def money(v: Decimal) -> str:
    return str(v.quantize(CENT, ROUND_HALF_EVEN))


@lru_cache(maxsize=1)
def seed_plans() -> dict[str, dict]:
    d = yaml.safe_load((Path(__file__).resolve().parent / "plans.yaml").read_text(encoding="utf-8"))
    return {p["key"]: p for p in d["plans"]}


def validate_plan(p: dict) -> dict:
    if not p.get("key") or not p["key"].replace("_", "").isalnum() or p["key"] != p["key"].lower():
        raise AppError("VALIDATION_ERROR", "Give the plan a key in lower case, such as growth.")
    if not p.get("name"):
        raise AppError("VALIDATION_ERROR", "Give the plan a name.")
    if D(p.get("monthly_fee", "0")) < 0:
        raise AppError("VALIDATION_ERROR", "The monthly fee cannot be negative.")
    known = sam_admin.products()
    bad = [c for c in p.get("products", []) if c not in known]
    if bad:
        raise AppError("VALIDATION_ERROR", f"These products do not exist: {', '.join(bad)}.")
    for c in p.get("products", []):  # SAM-266: a bundle must carry what each product needs
        miss = [r for r in known[c].get("requires", []) if r not in p["products"]]
        if miss:
            raise AppError("VALIDATION_ERROR", f"{known[c]['name']} needs {', '.join(miss)} in the same plan.")
    seen = set()
    for f in p.get("fees", []):
        if f.get("metric") not in METRICS:
            raise AppError("VALIDATION_ERROR", f"A fee must be for one of: {', '.join(METRICS)}.")
        if f["metric"] in seen:
            raise AppError("VALIDATION_ERROR", f"{f['metric']} has two fees. Keep one.")
        seen.add(f["metric"])
        if f.get("model") not in MODELS:
            raise AppError("VALIDATION_ERROR", f"A fee model is one of: {', '.join(MODELS)}.")
        if int(f.get("included", 0)) < 0:
            raise AppError("VALIDATION_ERROR", "Included units cannot be negative.")
        if f["model"] == "per_unit":
            if D(f.get("rate", "-1")) < 0:
                raise AppError("VALIDATION_ERROR", "A per-unit fee needs a rate of zero or more.")
        else:
            bands = f.get("bands") or []
            if not bands or bands[-1].get("up_to") is not None:
                raise AppError("VALIDATION_ERROR", "Bands must end with one that has no upper limit (up_to empty).")
            last = 0
            for b in bands[:-1]:
                if b.get("up_to") is None or int(b["up_to"]) <= last:
                    raise AppError("VALIDATION_ERROR", "Band limits must go up.")
                last = int(b["up_to"])
            if any(D(b.get("rate", "-1")) < 0 for b in bands):
                raise AppError("VALIDATION_ERROR", "Every band needs a rate of zero or more.")
    p.setdefault("currency", "USD")
    p.setdefault("rank", 5)
    p.setdefault("fees", [])
    p.setdefault("products", [])
    return p


async def plans(s: AsyncSession) -> dict[str, dict]:
    out = {k: dict(v) for k, v in seed_plans().items()}
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == PLAN))).all():
        body = await configcore.get(s, PLAN, o.key)
        if body:
            out[o.key] = {**body, "key": o.key}
    return out


async def lifecycle(s: AsyncSession) -> dict[str, dict]:
    """Every product with its current state: the catalogue's own state unless a lifecycle version is active."""
    out = {c: {"code": c, "name": p["name"], "category": p["category"], "state": p.get("state", "active"), "note": None} for c, p in sam_admin.products().items()}
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == LIFE))).all():
        body = await configcore.get(s, LIFE, o.key)
        if body and o.key in out:
            out[o.key].update(state=body["state"], note=body.get("note"))
    return out


async def propose_lifecycle(s: AsyncSession, ctx, code: str, state: str, note: str | None):
    cur = (await lifecycle(s)).get(code)
    if cur is None:
        raise AppError("NOT_FOUND", "That product is not in the catalogue.")
    if state not in STATES:
        raise AppError("VALIDATION_ERROR", f"A product state is one of: {', '.join(STATES)}.")
    if state not in NEXT[cur["state"]]:
        raise AppError("INVALID_STATE", f"{cur['name']} is {cur['state']}. From there it can go to: {', '.join(NEXT[cur['state']]) or 'nowhere'}.")
    if state == "retired":
        n = await s.scalar(select(func.count()).select_from(ProductEnrollment).where(ProductEnrollment.product_code == code, ProductEnrollment.status == "active"))
        if n:
            raise AppError("VALIDATION_ERROR", f"{n} companies still use {cur['name']}. Move them off it before you retire it.")
    v = await configcore.propose(s, ctx, LIFE, code, {"code": code, "state": state, "note": note or ""}, note, name=f"{cur['name']} to {state}")
    return {"code": code, "version": v.n, "state": v.state, "to": state}


# ---- pricing -------------------------------------------------------------------------------------------------
def fee_for(rule: dict, qty: int) -> tuple[Decimal, str]:
    units = max(int(qty) - int(rule.get("included", 0)), 0)
    m = rule["model"]
    if m == "per_unit":
        return D(rule["rate"]) * units, f"{units} x {rule['rate']}"
    bands = rule["bands"]
    if m == "volume":
        for b in bands:
            if b["up_to"] is None or units <= int(b["up_to"]):
                return D(b["rate"]) * units, f"{units} x {b['rate']} (all units at the {units} band rate)"
    total, lo, parts = Decimal(0), 0, []
    for b in bands:
        hi = units if b["up_to"] is None else min(units, int(b["up_to"]))
        n = max(hi - lo, 0)
        if n:
            total += D(b["rate"]) * n
            parts.append(f"{n} x {b['rate']}")
        lo = max(lo, hi)
        if b["up_to"] is not None and units <= int(b["up_to"]):
            break
    return total, " + ".join(parts) or "0"


def price(plan: dict, usage: dict[str, int]) -> dict:
    """The month's bill for one plan and one set of counters. Each line shows how it was worked out."""
    lines = [{"item": "Monthly fee", "qty": 1, "how": plan["monthly_fee"], "amount": money(D(plan["monthly_fee"]))}]
    total = D(plan["monthly_fee"])
    for rule in plan.get("fees", []):
        q = int(usage.get(rule["metric"], 0))
        amt, how = fee_for(rule, q)
        total += amt
        lines.append({"item": rule["metric"], "qty": q, "included": int(rule.get("included", 0)), "how": how, "amount": money(amt)})
    return {"plan": plan["key"], "lines": lines, "total": money(total), "currency": plan.get("currency", "USD")}


async def usage_for(s: AsyncSession, company_id: str, period: str) -> dict[str, int]:
    return {r.metric: r.qty for r in (await s.scalars(select(UsageCounter).where(UsageCounter.company_id == company_id, UsageCounter.period == period))).all()}


def month_bounds(period: str) -> tuple[date, date]:
    y, m = int(period[:4]), int(period[5:])
    return date(y, m, 1), date(y, m, _cal.monthrange(y, m)[1])


async def rebuild_usage(s: AsyncSession, period: str) -> dict:
    """BJ-41 (SAM-271): recount a month from payments and users. Deleting and rewriting the month's rows makes a rerun harmless."""
    from datetime import datetime, timezone

    a, b = month_bounds(period)
    start = datetime(a.year, a.month, a.day, tzinfo=timezone.utc)
    end = datetime(b.year, b.month, b.day, tzinfo=timezone.utc) + timedelta(days=1)
    rows = (await s.execute(select(Payment.company_id, Payment.rail, func.count()).where(Payment.created_at >= start, Payment.created_at < end, Payment.status.notin_(("draft", "rejected", "cancelled", "deleted"))).group_by(Payment.company_id, Payment.rail))).all()
    users = (await s.execute(select(User.company_id, func.count()).where(User.user_type == "client", User.status == "active").group_by(User.company_id))).all()
    acc: dict[tuple[str, str], int] = {}
    for cid, rail, n in rows:
        if rail in RAIL_METRIC:
            k = (cid, RAIL_METRIC[rail])
            acc[k] = acc.get(k, 0) + n
    for cid, n in users:
        if cid:
            acc[(cid, "active_users")] = n
    await s.execute(delete(UsageCounter).where(UsageCounter.period == period))
    for (cid, metric), q in acc.items():
        s.add(UsageCounter(id=uuid7(), company_id=cid, period=period, metric=metric, qty=q))
    return {"period": period, "companies": len({c for c, _ in acc}), "counters": len(acc)}


async def plan_of(s: AsyncSession, company_id: str) -> str:
    cp = await s.scalar(select(CompanyPlan).where(CompanyPlan.company_id == company_id))
    return cp.plan_key if cp else DEFAULT_PLAN


async def simulate(s: AsyncSession, proposed: dict, period: str, plan_key: str | None = None) -> dict:
    """SAM-270: what a changed price list would charge every company on that plan for a month, against what it charges now."""
    proposed = validate_plan(dict(proposed))
    cur = (await plans(s)).get(proposed["key"])
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    cps = {c.company_id: c.plan_key for c in (await s.scalars(select(CompanyPlan))).all()}
    cos = (await s.scalars(select(UsageCounter.company_id).where(UsageCounter.period == period).distinct())).all()
    out, before_t, after_t = [], Decimal(0), Decimal(0)
    for cid in cos:
        if cps.get(cid, DEFAULT_PLAN) != proposed["key"]:
            continue
        u = await usage_for(s, cid, period)
        now_ = D(price(cur, u)["total"]) if cur else Decimal(0)
        new = D(price(proposed, u)["total"])
        before_t += now_
        after_t += new
        out.append({"company": names.get(cid, cid), "company_id": cid, "now": money(now_), "proposed": money(new), "change": money(new - now_)})
    out.sort(key=lambda r: -abs(D(r["change"])))
    return {"period": period, "plan": proposed["key"], "companies": len(out), "now_total": money(before_t), "proposed_total": money(after_t), "change_total": money(after_t - before_t), "items": out[:50],
            "pct": str(((after_t - before_t) / before_t * 100).quantize(Decimal("0.1"))) if before_t else "0.0"}


# ---- plan changes --------------------------------------------------------------------------------------------
def proration(old: dict, new: dict, today: date) -> dict:
    days = _cal.monthrange(today.year, today.month)[1]
    left = days - today.day + 1
    o, n = D(old["monthly_fee"]), D(new["monthly_fee"])
    credit, charge = o * left / days, n * left / days
    return {"days_in_month": days, "days_left": left, "credit": money(credit), "charge": money(charge), "net": money(charge - credit)}


async def change_plan(s: AsyncSession, ctx, company_id: str, to_key: str, today: date | None = None, via: str = "self_service") -> dict:
    today = today or date.today()
    pl = await plans(s)
    if to_key not in pl:
        raise AppError("NOT_FOUND", "That plan does not exist.")
    cur_key = await plan_of(s, company_id)
    if cur_key == to_key:
        raise AppError("VALIDATION_ERROR", "You are already on that plan.")
    old, new = pl[cur_key], pl[to_key]
    pending = await s.scalar(select(PlanChange).where(PlanChange.company_id == company_id, PlanChange.status == "scheduled"))
    if pending:
        raise AppError("INVALID_STATE", f"A move to {pending.to_plan} is already scheduled for {pending.effective_date}. Cancel it first.")
    if int(new.get("rank", 5)) > int(old.get("rank", 5)):
        pr = proration(old, new, today)
        pc = PlanChange(id=uuid7(), company_id=company_id, from_plan=cur_key, to_plan=to_key, requested_by=ctx.user_id, effective_date=today.isoformat(), proration_json=pr, status="applied")
        s.add(pc)
        await _apply(s, company_id, new)
        await audit(s, ctx, "pricing.plan_upgraded", "company_plan", company_id, before={"plan": cur_key}, after={"plan": to_key, "proration": pr, "via": via}, reason="Plan upgrade", company_id=company_id)
        return {"status": "applied", "effective_date": today.isoformat(), "proration": pr, "from": cur_key, "to": to_key}
    first = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    dropped = sorted(set(old.get("products", [])) - set(new.get("products", [])))
    pc = PlanChange(id=uuid7(), company_id=company_id, from_plan=cur_key, to_plan=to_key, requested_by=ctx.user_id, effective_date=first.isoformat(), proration_json={"products_lost": dropped}, status="scheduled")
    s.add(pc)
    await audit(s, ctx, "pricing.plan_downgrade_scheduled", "plan_change", pc.id, after={"from": cur_key, "to": to_key, "effective": first.isoformat(), "products_lost": dropped}, reason="Plan downgrade", company_id=company_id)
    return {"status": "scheduled", "effective_date": first.isoformat(), "products_lost": dropped, "from": cur_key, "to": to_key}


async def _apply(s: AsyncSession, company_id: str, plan: dict) -> None:
    cp = await s.scalar(select(CompanyPlan).where(CompanyPlan.company_id == company_id))
    if cp is None:
        s.add(CompanyPlan(id=uuid7(), company_id=company_id, plan_key=plan["key"], since=date.today().isoformat()))
    else:
        cp.plan_key, cp.since = plan["key"], date.today().isoformat()


async def cancel_change(s: AsyncSession, ctx, company_id: str) -> dict:
    pc = await s.scalar(select(PlanChange).where(PlanChange.company_id == company_id, PlanChange.status == "scheduled"))
    if pc is None:
        raise AppError("NOT_FOUND", "There is no scheduled plan change to cancel.")
    pc.status = "cancelled"
    await audit(s, ctx, "pricing.plan_change_cancelled", "plan_change", pc.id, reason="Cancelled by the company", company_id=company_id)
    return {"status": "cancelled"}


async def apply_due(s: AsyncSession, today: date | None = None) -> int:
    today = (today or date.today()).isoformat()
    pl = await plans(s)
    n = 0
    for pc in (await s.scalars(select(PlanChange).where(PlanChange.status == "scheduled", PlanChange.effective_date <= today))).all():
        if pc.to_plan in pl:
            await _apply(s, pc.company_id, pl[pc.to_plan])
            pc.status = "applied"
            n += 1
    return n


async def statement(s: AsyncSession, company_id: str, period: str) -> dict:
    pl = await plans(s)
    key = await plan_of(s, company_id)
    u = await usage_for(s, company_id, period)
    return {"period": period, "plan": key, "plan_name": pl[key]["name"], "usage": u, **price(pl[key], u)}
