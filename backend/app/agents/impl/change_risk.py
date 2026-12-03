"""AGT-36 Change Risk Tuner (SPEC_BANK_ADMIN 7.2, SAM-325). It reads how the risk bands and sequence rules performed and proposes a change to the band thresholds.
The proposal is a draft config version. Someone else approves it; the agent never changes a threshold."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.changerisk import service as cr
from app.core.deps import Ctx
from app.policy import configcore

MIN_CALLS = 5  # fewer calls than this is too little to judge a rule on


@agent_tool("change_risk_tuning", "read", "bo.fraud.view", "How each change risk rule performed in the last 30 days: holds, callbacks, confirmed fraud and false alarms, with the current bands.")
async def change_risk_tuning(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    items = await cr.tuning(s, 30)
    bands = await cr.bands(s)
    calls = sum(i["callbacks"] for i in items)
    fp = sum(i["false_positives"] for i in items)
    fraud = sum(i["confirmed_fraud"] for i in items)
    rate = round(fp / calls * 100) if calls else None
    return ToolResult(f"{calls} callbacks in 30 days: {fraud} fraud, {fp} false alarms.", {"items": items, "bands": bands, "callbacks": calls, "false_positives": fp, "confirmed_fraud": fraud, "false_alarm_rate": rate}, [])


@handler("AGT-36")
async def tuner(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("change_risk_tuning", {})
    d = r.data
    if d.get("error") or d.get("denied"):
        return Output(r.summary, [], {"tools": ["change_risk_tuning"], "answered": False}, [])
    if d["callbacks"] < MIN_CALLS:
        return Output(f"{r.summary} That is too few calls to judge the bands. I will not suggest a change yet.", r.citations, {"tools": ["change_risk_tuning"], "answered": True}, [])
    b = dict(d["bands"])
    if d["false_alarm_rate"] >= 70 and d["confirmed_fraud"] == 0:
        new = {**b, "critical": b["critical"] + 5}
        why = f"{d['false_alarm_rate']}% of calls were false alarms and none found fraud, so I suggest raising the critical band from {b['critical']} to {new['critical']}."
    elif d["confirmed_fraud"] and d["false_alarm_rate"] <= 30:
        new = {**b, "high": max(b["high"] - 5, b["medium"] + 5)}
        why = f"Fraud was found and only {d['false_alarm_rate']}% of calls were false alarms, so I suggest lowering the high band from {b['high']} to {new['high']}."
    else:
        return Output(f"{r.summary} The bands look about right. I suggest no change.", r.citations, {"tools": ["change_risk_tuning"], "answered": True}, [])
    await rc.propose("risk_bands", "Change the change risk band thresholds", {"bands": new}, 70, [], {"false_alarm_rate": d["false_alarm_rate"], "confirmed_fraud": d["confirmed_fraud"]})
    return Output(f"{r.summary} {why} A second person must approve the new bands before they apply.", r.citations, {"tools": ["change_risk_tuning"], "answered": True}, ["Review the false alarms before you accept"])


@kind("risk_bands", "bo.configcore.edit")
async def _accept_bands(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    v = await configcore.propose(s, ctx, cr.KIND_BANDS, "admin_change", payload["bands"], "Drafted by the Change Risk Tuner", name="Admin change risk bands")
    return "config_version", v.id
