"""Cash proposals (OPT-04, CFA-04): optimiser plans and Forecast Coach suggestions go to the proposals inbox (AGT-P04). Nothing changes until the owner
accepts; accepting a plan creates drafts that then follow the normal approval flow (a revolver drawdown is a draft payment someone still submits).
Payroll, taxes and debt service are never deferred, even if a payload asks for it."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import kind
from app.cash import catalog
from app.core.audit import audit
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.cash import CashOpenItem, CashOptRun, CashPlanItem, CashScenario, CashSettings, CashTimingProfile
from app.models.enh22 import AgentProposal, AgentRun
from app.models.ops import Loan


async def _run(s: AsyncSession, ctx: Ctx, code: str, text: str, result: dict) -> AgentRun:
    r = AgentRun(id=uuid7(), agent_code=code, prompt_version="cash-1", user_id=ctx.user_id, company_id=ctx.company_id, trigger="button", input_text=text[:2000], answer=text[:2000],
                 outcome="ok", provider="engine", result_json=result, created_by=ctx.user_id)
    s.add(r)
    await s.flush()
    return r


async def propose_plan(s: AsyncSession, ctx: Ctx, o: CashOptRun) -> AgentProposal:
    acts = o.actions_json
    summary = "Keep cash above the buffer: " + "; ".join(a["label"] for a in acts)
    run = await _run(s, ctx, "CFA-02", summary, {"opt_run_id": o.id})
    p = AgentProposal(id=uuid7(), run_id=run.id, agent_code="CFA-02", kind="cash_plan", owner_user_id=ctx.user_id, company_id=ctx.company_id, summary=summary[:300], confidence=80 if o.verified else 55,
                      evidence_json=[{"tool": "optimise", "summary": f"Verified by simulation: {'yes' if o.verified else 'no'}", "data": {"before": o.before_json, "after": o.after_json}}],
                      payload_json={"opt_run_id": o.id, "actions": acts, "cost": str(o.cost)}, diff_json={"before": o.before_json, "after": o.after_json}, created_by=ctx.user_id)
    s.add(p)
    o.proposal_id, o.status = p.id, "proposed"
    if o.scenario_id:
        sc = await s.get(CashScenario, o.scenario_id)
        if sc and sc.company_id == ctx.company_id and sc.status in ("draft", "shared"):
            sc.status = "proposed"
    await audit(s, ctx, "cash.plan.proposed", "agent_proposal", p.id, after={"actions": len(acts), "cost": str(o.cost)})
    return p


@kind("cash_plan", "liquidity.forecast.edit")
async def _accept_plan(s: AsyncSession, ctx: Ctx, p: AgentProposal, payload: dict) -> tuple[str, str]:
    """Each action becomes a draft or a dated change; anything the user may not do is listed as a follow-up instead of being skipped silently."""
    from app.domain.payments import service as pay

    o = await s.get(CashOptRun, payload.get("opt_run_id"))
    if o is None or o.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "The plan behind this proposal is gone. Run 'Find the smallest fix' again.")
    st = await s.scalar(select(CashSettings).where(CashSettings.company_id == ctx.company_id))
    master = (st.settings_json or {}).get("master_account_id") if st else None
    done, follow = [], []
    never = catalog.never_defer()
    for a in payload.get("actions", []):
        lv = a.get("lever") or {}
        if a["kind"] == "revolver_draw":
            loan = await s.scalar(select(Loan).where(Loan.company_id == ctx.company_id, Loan.loan_type == "revolver", Loan.status == "active"))
            if loan is None or not master:
                follow.append(f"{a['label']}: no revolver or receiving account is set up.")
                continue
            if not ctx.has("loans.drawdown"):
                follow.append(f"{a['label']}: ask a colleague with drawdown rights to request it.")
                continue
            pm, _ = await pay.create(s, ctx, {"rail": "book", "payment_type": "loan", "payment_subtype": "drawdown", "debit_account_id": loan.account_id, "credit_account_id": master,
                                             "amount": str(Decimal(str(lv.get("amount", "0")))), "value_date": lv.get("date"), "remittance_text": "Revolver drawdown (cash plan)"})
            done.append({"action": a["label"], "draft_payment": pm.reference})
        elif a["kind"] in ("defer_payment", "delay_capex"):
            key = lv.get("flow_key") or ""
            new = lv.get("new_date")
            if key.startswith("plan:"):
                it = await s.get(CashPlanItem, key.split(":", 1)[1])
                if it is None or it.company_id != ctx.company_id or it.category in never:
                    follow.append(f"{a['label']}: the plan item is no longer there.")
                    continue
                it.date = new
                done.append({"action": a["label"], "plan_item": it.id, "new_date": new})
            elif key.startswith("ap:"):
                it = await s.scalar(select(CashOpenItem).where(CashOpenItem.company_id == ctx.company_id, CashOpenItem.kind == "ap", CashOpenItem.ref == key.split(":", 1)[1]))
                if it is None or it.status != "open" or not it.deferrable:
                    follow.append(f"{a['label']}: the bill is paid or can no longer be deferred.")
                    continue
                it.expected_date, it.expected_note, it.expected_set_at = new, "Deferred by an approved cash plan", utcnow()
                done.append({"action": a["label"], "bill": it.ref, "new_date": new})
            else:
                follow.append(f"{a['label']}: change the payment date in Payments.")
        else:
            follow.append(f"{a['label']}: arrange this with the counterparty or the bank; the plan assumes it happens.")
    o.status = "accepted"
    if o.scenario_id:
        sc = await s.get(CashScenario, o.scenario_id)
        if sc and sc.company_id == ctx.company_id:
            sc.status = "approved"
    p.payload_json = {**payload, "result": {"done": done, "follow_up": follow}}
    from app.cash import service as S

    S.CACHE.pop(ctx.company_id, None)
    return "cash_opt_run", o.id


# ---- Forecast Coach (CFA-04) ------------------------------------------------------------------------------------------------------------------------------------------------
async def set_profile_override(s: AsyncSession, ctx: Ctx, ref: str, mean_days: float | None, note: str) -> dict:
    row = await s.scalar(select(CashTimingProfile).where(CashTimingProfile.company_id == ctx.company_id, CashTimingProfile.kind == "ar", CashTimingProfile.counterparty_ref == ref))
    if row is None:
        if not await s.scalar(select(CashOpenItem.id).where(CashOpenItem.company_id == ctx.company_id, CashOpenItem.counterparty_ref == ref).limit(1)):
            raise AppError("NOT_FOUND", "No customer has that reference.")
        row = CashTimingProfile(id=uuid7(), company_id=ctx.company_id, kind="ar", counterparty_ref=ref, created_by=ctx.user_id)
        s.add(row)
    before = row.override_json
    row.override_json = None if mean_days is None else {"mean_days": round(float(mean_days), 1), "note": note[:200], "by": ctx.user_id, "at": utcnow().isoformat()}
    await audit(s, ctx, "cash.profile.override", "customer_timing_profile", ref, before=before, after=row.override_json)
    from app.cash import service as S

    S.CACHE.pop(ctx.company_id, None)
    return {"ref": ref, "override": row.override_json}


async def propose_assumption(s: AsyncSession, ctx: Ctx, change: dict, summary: str, evidence: list[dict], confidence: int = 70) -> AgentProposal:
    run = await _run(s, ctx, "CFA-04", summary, {"change": change})
    p = AgentProposal(id=uuid7(), run_id=run.id, agent_code="CFA-04", kind="cash_assumption", owner_user_id=ctx.user_id, company_id=ctx.company_id, summary=summary[:300],
                      confidence=confidence, evidence_json=evidence, payload_json=change, created_by=ctx.user_id)
    s.add(p)
    return p


@kind("cash_assumption", "liquidity.forecast.edit", editable=("mean_days",))
async def _accept_assumption(s: AsyncSession, ctx: Ctx, p: AgentProposal, payload: dict) -> tuple[str, str]:
    t = payload.get("type")
    if t == "profile_override":
        await set_profile_override(s, ctx, payload["ref"], float(payload["mean_days"]), "Accepted from the Forecast Coach")
        return "customer_timing_profile", payload["ref"]
    if t == "recurring_item":
        start = date.fromisoformat(payload["next_date"])
        ids = []
        for k in range(int(payload.get("months", 6))):
            m = start.month - 1 + k
            d = date(start.year + m // 12, m % 12 + 1, min(start.day, 28))
            while d.weekday() >= 5:
                d += timedelta(days=1)
            it = CashPlanItem(id=uuid7(), company_id=ctx.company_id, currency=payload.get("currency", "USD"), date=d.isoformat(), amount=Decimal(str(payload["amount"])), direction="out",
                              category=payload.get("category", "rent_leases"), description=payload.get("label", "Recurring payment found in history"), import_batch=f"COACH-{p.id[-6:]}",
                              created_by=ctx.user_id)
            s.add(it)
            ids.append(it.id)
        from app.cash import service as S

        S.CACHE.pop(ctx.company_id, None)
        return "cash_plan_item", ids[0]
    raise AppError("UNSUPPORTED", "This kind of assumption change cannot be applied.")
