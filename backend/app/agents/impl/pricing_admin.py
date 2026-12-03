"""AGT-34 Pricing Advisor (SPEC_BANK_ADMIN 8). Read tools: which plan fits a company's usage, and what a fee change would do to revenue. One proposal: a draft price list for maker and checker.
Every figure is in a tool result; the model never invents a price."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.identity import Company
from app.models.pricing31 import UsageCounter
from app.pricing import service as pr

NUM = re.compile(r"(\d+(?:\.\d+)?)")


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


async def _period(s: AsyncSession) -> str:
    p = await s.scalar(select(func.max(UsageCounter.period)))
    if not p:
        raise AppError("NOT_FOUND", "No usage has been counted yet. Run the usage job first.")
    return p


@agent_tool("plan_fit", "read", "bo.pricing.view", "What each plan would charge a company for its latest month of usage, and which is cheapest.")
async def plan_fit(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    period = await _period(s)
    cid, text = a.get("company_id"), (a.get("text") or "").lower()
    if not cid:
        for c in (await s.scalars(select(Company))).all():
            if c.name.lower() in text or (c.short_code and c.short_code.lower() in text):
                cid = c.id
                break
    if not cid:
        raise AppError("VALIDATION_ERROR", "Say which company, for example: which plan fits Northwind?")
    co = await s.get(Company, cid)
    pl = await pr.plans(s)
    u = await pr.usage_for(s, cid, period)
    quotes = sorted(({"plan": k, "name": p["name"], **{"total": pr.price(p, u)["total"]}} for k, p in pl.items()), key=lambda r: float(r["total"]))
    cur = await pr.plan_of(s, cid)
    cheapest = quotes[0]
    cur_total = next(q["total"] for q in quotes if q["plan"] == cur)
    msg = f"{co.name} used {sum(u.values())} counted units in {period}. On {pl[cur]['name']} it pays {cur_total} USD; {cheapest['name']} would cost {cheapest['total']} USD."
    return ToolResult(msg, {"company": co.name, "company_id": cid, "period": period, "usage": u, "current": cur, "quotes": quotes, "cheapest": cheapest["plan"], "current_total": cur_total},
                      [_c("company", cid, co.name, f"/backoffice/clients/{cid}"), _c("usage", period, f"Usage {period}", "/backoffice/sam/pricing")])


@agent_tool("fee_impact", "read", "bo.pricing.view", "What changing one fee on a plan would do to monthly revenue across the companies on it.")
async def fee_impact(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    period = await _period(s)
    pl = await pr.plans(s)
    plan = dict(pl.get(a["plan"]) or {})
    if not plan:
        raise AppError("NOT_FOUND", "That plan does not exist.")
    fees = [dict(f) for f in plan["fees"]]
    rule = next((f for f in fees if f["metric"] == a["metric"]), None)
    if rule is None:
        raise AppError("NOT_FOUND", f"{plan['name']} has no fee for {a['metric']}.")
    if rule["model"] == "per_unit":
        rule["rate"] = a["rate"]
    else:
        rule["bands"] = [{**b, "rate": a["rate"]} if i == 0 else b for i, b in enumerate(rule["bands"])]
    plan["fees"] = fees
    sim = await pr.simulate(s, plan, period)
    msg = f"Setting {a['metric']} to {a['rate']} on {plan['name']} moves monthly revenue from {sim['now_total']} to {sim['proposed_total']} USD ({sim['change_total']}, {sim['pct']}%) across {sim['companies']} companies."
    return ToolResult(msg, {"simulation": sim, "plan": plan}, [_c("plan", plan["key"], plan["name"], "/backoffice/sam/pricing")])


@handler("AGT-34")
async def pricing_advisor(rc: RunContext, text: str, context: dict) -> Output:
    low = text.lower()
    try:
        if "what if" in low or "raise" in low or "lower" in low or "change the" in low or "set " in low:
            metric = next((m for k, m in (("ach", "payments_ach"), ("wire", "payments_wire"), ("instant", "payments_instant"), ("user", "active_users"), ("book", "payments_book")) if k in low), None)
            plan = next((k for k in ("essentials", "growth", "premium") if k in low), None)
            nums = NUM.findall(text)
            if not (metric and plan and nums):
                return Output("Tell me the plan, the fee and the new rate. For example: what if the Growth ACH fee is 0.20?", [], {"tools": [], "answered": False}, [])
            r = await rc.call("fee_impact", {"plan": plan, "metric": metric, "rate": nums[-1]})
            await rc.propose("price_plan", f"Draft the {plan} price list with {metric} at {nums[-1]}", {"plan": r.data["plan"]}, 70, [], {"change_total": r.data["simulation"]["change_total"]})
            return Output(r.summary, r.citations, {"tools": ["fee_impact"], "simulation": r.data["simulation"], "answered": True}, ["Review the draft before it goes to a second person"])
        r = await rc.call("plan_fit", {"company_id": context.get("company_id"), "text": text})
    except AppError as e:
        return Output(e.message, [], {"tools": [], "answered": False}, [])
    return Output(r.summary, r.citations, {"tools": ["plan_fit"], "quotes": r.data["quotes"], "answered": True}, [])


@kind("price_plan", "bo.pricing.edit")
async def _accept_price_plan(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.policy import configcore

    plan = pr.validate_plan(dict(payload["plan"]))
    v = await configcore.propose(s, ctx, pr.PLAN, plan["key"], plan, "Drafted by the Pricing Advisor", name=plan["name"])
    p.diff_json = {**p.diff_json, "config_key": plan["key"], "version": v.n}
    return "price_plan", plan["key"]
