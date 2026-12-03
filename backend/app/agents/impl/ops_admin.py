"""Phase 30 agents (SPEC_BANK_ADMIN 8): AGT-32 Calendar Impact Assistant and AGT-33 AIOps Assistant. Read tools only, plus one proposal that drafts a calendar change for maker-checker.
Every figure in an answer is in a tool result."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.aiops import service as aiops
from app.calendar_admin import service as cal
from app.core.calendars import calendars
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.ops30 import AiopsAlert, OpsIncident


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
RAILS = {"same-day ach": "ach_same_day", "same day ach": "ach_same_day", "ach": "ach", "wire": "wire_domestic", "international": "wire_intl", "positive pay": "positive_pay_decision", "book": "book", "check": "check"}


# ---- AGT-32 ----------------------------------------------------------------------------------------------------------------------------
@agent_tool("calendar_impact", "read", "bo.calendar.view", "Simulate a closure or a cut-off change and list what moves, the clients affected and a drafted notice.")
async def calendar_impact(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    if not calendars.calendars:
        await calendars.load(s)
    body = a["change"]
    imp = await cal.simulate(s, body)
    notice = cal.draft_notice(imp["change"], imp)
    c = imp["counts"]
    if body["change_type"] == "cutoff":
        what = f"Moving the {body['rail']} cut-off to {body['time']} touches {c['payments']} open payments for {imp['client_count']} clients."
    else:
        what = f"Closing {', '.join(body['calendar_codes'])} on {', '.join(body['dates'])} moves {c['payments']} payments, {c['recurring']} recurring schedules and {c['jobs']} batch jobs, and affects {imp['client_count']} clients."
    return ToolResult(what, {**imp, "notice": notice}, [_c("calendar", "impact", "Impact report", "/backoffice/sam/calendar")])


def _parse_change(text: str, ctx_in: dict) -> dict | None:
    low = text.lower()
    dates = DATE.findall(text)
    rail = next((v for k, v in sorted(RAILS.items(), key=lambda kv: -len(kv[0])) if k in low), None)
    t = TIME.search(text)
    if ctx_in.get("change"):
        return ctx_in["change"]
    if t and rail and ("cut-off" in low or "cutoff" in low or "cut off" in low):
        return {"change_type": "cutoff", "rail": rail if rail != "ach_same_day" else "ach_same_day", "time": f"{int(t.group(1)):02d}:{t.group(2)}"}
    if dates:
        code = "USD-ACH" if rail in ("ach", "ach_same_day") and "fed" not in low else "USD-FED"
        codes = ["USD-FED", "USD-ACH"] if ("close" in low or "closure" in low or "closed" in low) and rail is None else [code]
        return {"change_type": "closure", "calendar_codes": codes, "dates": sorted(set(dates)), "name": "Bank closure"}
    return None


@handler("AGT-32")
async def calendar_assistant(rc: RunContext, text: str, context: dict) -> Output:
    body = _parse_change(text, context)
    if body is None:
        return Output("Tell me the change. For example: what if we close on 2026-12-15, or move the ACH cut-off to 16:00.", [], {"tools": [], "answered": False}, [])
    try:
        r = await rc.call("calendar_impact", {"change": body})
    except AppError as e:
        return Output(e.message, [], {"tools": ["calendar_impact"], "answered": False}, [])
    d = r.data
    n = d["notice"]
    lines = [r.summary]
    for k, label in (("payments", "Payments"), ("recurring", "Recurring schedules"), ("jobs", "Batch jobs"), ("positive_pay", "Positive pay windows")):
        for it in d["items"][k][:3]:
            lines.append(f"{label}: {it.get('reference') or it.get('name') or it.get('code') or it.get('window')} moves from {it['before']} to {it['after']}.")
    lines.append(f"Draft client notice: {n['title']}. {n['text']}")
    await rc.propose("calendar_change", f"Draft this {'cut-off' if body['change_type'] == 'cutoff' else 'closure'} for maker-checker", {"change": d["change"]}, 75, [], {"clients": d["client_count"]})
    return Output(" ".join(lines), r.citations if hasattr(r, "citations") else [], {"tools": ["calendar_impact"], "impact": {k: v for k, v in d.items() if k in ("counts", "client_count")}, "notice": n, "answered": True}, ["Review the drafted change"])


@kind("calendar_change", "bo.calendar.edit")
async def _accept_calendar_change(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    res = await cal.propose(s, ctx, payload["change"], "Drafted by the Calendar Impact Assistant")
    p.diff_json = {**p.diff_json, "config_key": res["key"], "state": res["state"]}
    return "calendar_change", res["key"]


# ---- AGT-33 ----------------------------------------------------------------------------------------------------------------------------
@agent_tool("flow_status", "read", "bo.aiops.view", "Open alerts, candidate incidents, partner health and cut-off risk right now.")
async def flow_status(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    if not calendars.calendars:
        await calendars.load(s)
    alerts = (await s.scalars(select(AiopsAlert).where(AiopsAlert.status.in_(("open", "acknowledged"))).order_by(AiopsAlert.created_at.desc()).limit(20))).all()
    incs = (await s.scalars(select(OpsIncident).where(OpsIncident.status.in_(("candidate", "open"))).order_by(OpsIncident.created_at.desc()).limit(10))).all()
    parts = [p for p in await aiops.partners(s) if p["status"] != "up"]
    risk = [p for p in await aiops.predict_sla(s) if p["breach_predicted"]]
    data = {"alerts": [{"id": x.id, "kind": x.kind, "message": x.message, "severity": x.severity, "incident_id": x.incident_id} for x in alerts],
            "incidents": [{"id": i.id, "title": i.title, "status": i.status, "probable_cause": i.probable_cause, "component": i.component, "alerts": len(i.alert_ids_json)} for i in incs], "partners": parts, "sla_risk": risk}
    return ToolResult(f"{len(alerts)} open alerts, {len(incs)} incidents to review, {len(parts)} partners not fully up, {len(risk)} cut-offs at risk.", data,
                      [_c("incident", i.id, i.title, "/backoffice/sam/flow") for i in incs[:3]] + [_c("alert", x.id, x.message[:60], "/backoffice/sam/flow") for x in alerts[:3]])


@agent_tool("incident_report", "read", "bo.aiops.view", "The timeline, alerts and runbook steps of one incident, for a post-incident report.")
async def incident_report(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    inc = await s.get(OpsIncident, a["incident_id"]) if a.get("incident_id") else await s.scalar(select(OpsIncident).order_by(OpsIncident.created_at.desc()).limit(1))
    if inc is None:
        raise AppError("NOT_FOUND", "There is no incident to report on yet.")
    rep = inc.report_json or await aiops.incident_report(s, inc)
    return ToolResult(f"{rep['title']}: {rep['counts']['alerts']} alerts, {rep['counts']['steps_run']} runbook steps run.", {"report": rep, "status": inc.status}, [_c("incident", inc.id, inc.title, "/backoffice/sam/flow")])


@handler("AGT-33")
async def aiops_assistant(rc: RunContext, text: str, context: dict) -> Output:
    low = text.lower()
    if "report" in low or "post-incident" in low or "what happened" in low:
        try:
            r = await rc.call("incident_report", {"incident_id": context.get("incident_id")})
        except AppError as e:
            return Output(e.message, [], {"tools": ["incident_report"], "answered": False}, [])
        rep = r.data["report"]
        steps = "; ".join(f"{x['step'].replace('_', ' ')} ({x['status']})" for x in rep["steps"][:6]) or "no runbook steps were run"
        body = f"{r.summary} Probable cause: {rep['probable_cause']} Steps: {steps}. " + " ".join(f"{t['what']}" for t in rep["timeline"][:5])
        return Output(body, r.citations, {"tools": ["incident_report"], "report": rep, "answered": True}, ["Review the report before sharing it"])
    r = await rc.call("flow_status", {})
    d = r.data
    parts = [r.summary]
    for i in d["incidents"][:3]:
        parts.append(f"Candidate incident: {i['title']}. Probable cause: {i['probable_cause']}")
    for p in d["partners"][:3]:
        parts.append(f"{p['partner']} is {p['status']}.")
    for x in d["sla_risk"][:3]:
        parts.append(x["message"])
    return Output(" ".join(parts), r.citations, {"tools": ["flow_status"], "status": d, "answered": True}, ["Open the flow monitor"] if d["alerts"] else [])
