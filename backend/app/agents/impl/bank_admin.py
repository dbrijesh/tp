"""Bank admin agents (SPEC_BANK_ADMIN section 8): AGT-28 Admin Copilot, AGT-29 Access Explainer, and the later phases' agents. Read tools find and trace; propose tools only draft.
Nothing here applies a change. Every number in an answer comes from a tool result, and every answer names its evidence."""
from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow
from app.domain.sam.foundations import staff_scope
from app.events import search as sidx
from app.models.bank_admin import BizEvent
from app.models.identity import Company, User
from app.models.onboarding import ClientHealth, OnboardingCase
from app.models.payments import Payment
from app.models.support import CopilotRecommendation
from app.support import service as support


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


# ---- AGT-29 Access Explainer ---------------------------------------------------------------------------------------------------------------
@agent_tool("access_trace", "read", "bo.support.explain", "Trace why a client user can or cannot do something: status, layers, grants, limits, approval rules, session decisions and recent changes.")
async def access_trace(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    scope = staff_scope(ctx)
    q = support.parse_question(a.get("question", ""))
    cid = a.get("company_id")
    if not cid and a.get("company"):
        cid = await s.scalar(select(Company.id).where(func.lower(Company.short_code) == str(a["company"]).lower()))
    if not cid:  # a company named in the question
        low = a.get("question", "").lower()
        cid = next((c.id for c in (await s.scalars(select(Company))).all() if support._in_scope(scope, c.id) and (c.name.lower() in low or c.short_code.lower() in low)), None)
    user = await support.find_user(s, scope, a.get("question", ""), cid, a.get("user_id"))
    tr = await support.trace(s, scope, user, a.get("permission") or q["permission"], q["rail"], a.get("amount") or q["amount"])
    return ToolResult(tr["summary"], tr, [_c("user", user.id, user.display_name, f"/backoffice/clients/{user.company_id}")])


@handler("AGT-29")
async def access_explainer(rc: RunContext, text: str, context: dict) -> Output:
    try:
        r = await rc.call("access_trace", {"question": text, **{k: v for k, v in context.items() if k in ("user_id", "company_id", "company", "permission", "amount")}})
    except AppError as e:
        await support.log_question(rc.s, rc.ctx, text, False, "AGT-29", context.get("company_id"))
        return Output(e.message, [], {"tools": ["access_trace"], "answered": False}, [])
    if r.data.get("denied") or "checks" not in r.data:  # the tool refused or could not find the user: say so in the tool's words
        await support.log_question(rc.s, rc.ctx, text, False, "AGT-29", context.get("company_id"))
        return Output(r.summary, [], {"tools": ["access_trace"], "answered": False, "error": r.data.get("error")}, [])
    tr = r.data
    lines = [f"{'Passed' if c['result'] == 'passed' else 'Failed' if c['result'] == 'failed' else 'Not checked'}: {c['name']}. {c['detail']}" for c in tr["checks"]]
    fix = tr.get("fix")
    tail = ""
    if fix:
        tail = f" Smallest change: {fix['smallest_change']} Who can make it: {fix['who_can_change']}"
        if fix["kind"] == "entitlement_change":
            await rc.propose("entitlement_change", f"Draft: {fix['smallest_change']}", {"user_id": tr["user"]["id"], "item": fix["item"]}, 70, [], {"user": tr["user"]["name"], "permission": tr["permission"]})
            tail += " I drafted that change for the client's administrators. It only applies if they approve it."
    await support.log_question(rc.s, rc.ctx, text, True, "AGT-29", tr["user"]["company_id"])
    src = [_c("user", tr["user"]["id"], tr["user"]["name"], f"/backoffice/clients/{tr['user']['company_id']}")]
    return Output(tr["summary"] + " " + " ".join(lines) + tail, src, {"tools": ["access_trace"], "trace": tr, "answered": True}, ["Review the drafted change"] if rc.proposals else [])


@kind("entitlement_change", "bo.support.explain")
async def _accept_entitlement_change(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    u = await support.find_user(s, staff_scope(ctx), "", None, payload["user_id"])
    ch = await support.draft_fix(s, ctx, u, payload["item"], p.summary)
    p.diff_json = {**p.diff_json, "draft_change_id": ch.id, "status": ch.status}
    return "entitlement_change", ch.id


# ---- AGT-28 Admin Copilot: search, explain, summarise ----------------------------------------------------------------------------------------
@agent_tool("copilot_search", "read", "bo.search.use", "Search clients, users, payments and cases the staff member may see.")
async def copilot_search(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    q = re.sub(r"^(please\s+)?(find|show me|show|list|search for|search)\s+", "", a.get("text", "").strip(), flags=re.I)
    res = await sidx.search(s, q, scope_company_ids=staff_scope(ctx), limit=int(a.get("limit", 8)))
    cites = [_c(i.get("type", "item"), str(i.get("id", "")), str(i.get("title") or i.get("label") or i.get("name") or i.get("id")), i.get("link") or "/backoffice") for i in res[:8]]
    return ToolResult(f"{len(res)} match{'es' if len(res) != 1 else ''} for \"{q}\".", {"query": q, "items": res}, cites)


@agent_tool("company_brief", "read", "bo.clients.view", "Brief on one company: health score, open work, recent events and onboarding status.")
async def company_brief(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    scope = staff_scope(ctx)
    name = (a.get("name") or "").strip()
    co = await s.get(Company, a["company_id"]) if a.get("company_id") else None
    if co is None and name:
        for c in (await s.scalars(select(Company).where(Company.status.in_(["active", "onboarding"])))).all():
            if c.name.lower() in a.get("text", "").lower() or c.short_code.lower() in a.get("text", "").lower() or (name and c.name.lower().startswith(name.lower())):
                co = c
                break
    if co is None or not support._in_scope(scope, co.id):
        raise AppError("NOT_FOUND", "I could not find that company. Give its name, for example Northwind.")
    h = await s.scalar(select(ClientHealth).where(ClientHealth.company_id == co.id).order_by(ClientHealth.as_of.desc()).limit(1))
    fam = func.substr(BizEvent.type, 1, func.instr(BizEvent.type, ".") - 1)
    ev = (await s.execute(select(fam, func.count()).where(BizEvent.company_id == co.id, BizEvent.occurred_at >= utcnow() - timedelta(days=7)).group_by(fam))).all()
    users = await s.scalar(select(func.count()).select_from(User).where(User.company_id == co.id, User.user_type == "client", User.status == "active")) or 0
    data = {"company": {"id": co.id, "name": co.name, "segment": co.segment, "tier": co.tier, "status": co.status}, "active_users": users, "health": ({"overall": h.overall, "adoption": h.adoption, "usage": h.usage, "fraud_risk": h.fraud_risk, "attrition_risk": h.attrition_risk, "as_of": h.as_of} if h else None),
            "events_7d": {k: n for k, n in ev}}
    return ToolResult(f"{co.name}: {co.segment}, {users} active users" + (f", health {h.overall} of 100 as of {h.as_of}." if h else ", no health score yet.") + f" {sum(n for _k, n in ev)} events in the last 7 days.", data, [_c("company", co.id, co.name, f"/backoffice/clients/{co.id}")])


@agent_tool("entitlement_changes", "read", "bo.events.view", "List access changes on a company in a number of days, from the event store.")
async def entitlement_changes(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    scope = staff_scope(ctx)
    co = await s.get(Company, a["company_id"]) if a.get("company_id") else None
    if co is None or not support._in_scope(scope, co.id):
        raise AppError("NOT_FOUND", "I could not find that company.")
    days = int(a.get("days", 7))
    evs = (await s.scalars(select(BizEvent).where(BizEvent.company_id == co.id, BizEvent.type.like("entitlement.%"), BizEvent.occurred_at >= utcnow() - timedelta(days=days)).order_by(BizEvent.occurred_at.desc()).limit(25))).all()
    items = [{"id": e.id, "type": e.type, "at": e.occurred_at.isoformat(), "payload": e.payload_json} for e in evs]
    return ToolResult(f"{len(items)} access change{'s' if len(items) != 1 else ''} on {co.name} in the last {days} days.", {"company": co.name, "days": days, "items": items}, [_c("event", i["id"], i["type"], f"/backoffice/sam/events?id={i['id']}") for i in items[:5]])


@agent_tool("payment_story", "read", "bo.ops.view", "What happened to one payment: status, hold, and its events in order.")
async def payment_story(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    scope = staff_scope(ctx)
    ref = a.get("reference") or ""
    p = await s.scalar(select(Payment).where(Payment.reference == ref)) if ref else None
    if p is None or not support._in_scope(scope, p.company_id):
        raise AppError("NOT_FOUND", "I could not find that payment. Give its reference.")
    evs = (await s.scalars(select(BizEvent).where(BizEvent.subject_id == p.id).order_by(BizEvent.occurred_at))).all()
    story = [{"type": e.type, "at": e.occurred_at.isoformat(), "risk": e.risk_score} for e in evs]
    hold = f" It was held for {p.hold_type} review." if p.hold_type else ""
    return ToolResult(f"Payment {p.reference} is {p.status} on {p.rail}.{hold} {len(story)} events recorded.", {"payment": {"id": p.id, "reference": p.reference, "status": p.status, "rail": p.rail, "hold_type": p.hold_type, "company_id": p.company_id}, "events": story}, [_c("payment", p.id, p.reference, "/backoffice/ops")])


@agent_tool("ops_today", "read", "bo.ops.view", "Payment counts by status for a rail today.")
async def ops_today(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    rail = a.get("rail", "ach_credit")
    q = select(Payment.status, func.count()).where(Payment.rail.like(f"{rail}%"), Payment.created_at >= utcnow().replace(hour=0, minute=0, second=0, microsecond=0)).group_by(Payment.status)
    sc = staff_scope(ctx)
    if sc is not None:
        q = q.where(Payment.company_id.in_(sc))
    rows = (await s.execute(q)).all()
    total = sum(n for _s, n in rows)
    return ToolResult(f"{total} {rail.replace('_', ' ')} payment{'s' if total != 1 else ''} today: " + (", ".join(f"{n} {st}" for st, n in rows) or "none") + ".", {"rail": rail, "by_status": {st: n for st, n in rows}, "total": total})


def classify(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(set up|move|extend|raise|upgrade|downgrade|change the|create a|enrol|enroll)\b", low) and not low.startswith("why"):
        return "act"
    if re.search(r"\bwhy\b.*\b(can'?t|cannot|can not|unable|not able)\b", low):
        return "access"
    if re.search(r"\b(what changed|changed on|entitlements? (changed|this week))\b", low):
        return "changes"
    if re.search(r"\bwhy\b.*\b(held|hold|rejected|returned|failed)\b", low) or re.search(r"\bpayment\b.*\b(held|rejected)\b", low):
        return "payment"
    if re.search(r"\bsummari[sz]e|what happened|brief me|for my call\b", low):
        return "summarise"
    return "search"


@handler("AGT-28")
async def admin_copilot(rc: RunContext, text: str, context: dict) -> Output:
    intent = classify(text)
    ctx = rc.ctx
    scr = context.get("screen") or {}
    evidence: list[dict] = []
    not_checked: list[str] = []
    answer, used, conf, route = "", [], 70, intent
    try:
        if intent == "access":
            sub = await rc.call("access_trace", {"question": text, **{k: v for k, v in (scr.get("selected") or {}).items() if k in ("user_id", "company_id")}, **({"company": context["company"]} if context.get("company") else {})})
            tr = sub.data
            fails = [c for c in tr.get("checks", []) if c["result"] == "failed"]
            answer = tr.get("summary", sub.summary) + (f" {len(fails)} check{'s' if len(fails) != 1 else ''} failed." if fails else "")
            if tr.get("fix"):
                answer += f" Smallest change: {tr['fix']['smallest_change']}"
            used, route = ["access_trace"], "AGT-29"
            evidence = [_c("user", tr["user"]["id"], tr["user"]["name"], f"/backoffice/clients/{tr['user']['company_id']}")] if tr.get("user") else []
            not_checked = [c["name"] for c in tr.get("checks", []) if c["result"] == "not_checked"]
        elif intent == "changes":
            co = await _company_from(rc, text, scr)
            r = await rc.call("entitlement_changes", {"company_id": co.id, "days": 7})
            answer, used = r.summary, ["entitlement_changes"]
            evidence = [_c("event", i["id"], i["type"], f"/backoffice/sam/events?id={i['id']}") for i in r.data["items"][:5]]
        elif intent == "payment":
            m = re.search(r"\b([A-Z]{2,5}-?\d{4,}|P\d{5,}|[A-Z0-9]{8,})\b", text)
            r = await rc.call("payment_story", {"reference": (scr.get("selected") or {}).get("reference") or (m.group(1) if m else "")})
            answer, used = r.summary, ["payment_story"]
            evidence = [_c("payment", r.data["payment"]["id"], r.data["payment"]["reference"], "/backoffice/ops")]
        elif intent == "summarise" and re.search(r"\b(ach|wire|rtp|instant)\b.*\btoday\b|\btoday\b.*\b(ach|wire|rtp|instant)\b", text.lower()):
            rail = "ach_credit" if "ach" in text.lower() else "wire_domestic" if "wire" in text.lower() else "instant"
            r = await rc.call("ops_today", {"rail": rail})
            answer, used = r.summary, ["ops_today"]
        elif intent == "summarise":
            co = await _company_from(rc, text, scr)
            r = await rc.call("company_brief", {"company_id": co.id})
            answer, used = r.summary, ["company_brief"]
            evidence = [_c("company", co.id, co.name, f"/backoffice/clients/{co.id}")]
            if not r.data.get("health"):
                not_checked.append("health score")
        elif intent == "act":
            answer, used, conf = "I can search, explain and summarise. Changes are built as plans in act mode, which is not enabled for this request yet.", [], 40
            not_checked.append("act mode")
        else:
            r = await rc.call("copilot_search", {"text": text})
            answer, used = r.summary, ["copilot_search"]
            evidence = [_c(i.get("type", "item"), str(i.get("id", "")), str(i.get("title") or i.get("label") or i.get("name") or i.get("id")), i.get("link") or "/backoffice") for i in r.data["items"][:8]]
            if not r.data["items"]:
                conf = 30
    except AppError as e:
        await support.log_question(rc.s, ctx, text, False, "AGT-28", None)
        return Output(e.message, [], {"tools": used, "answered": False, "route": route}, [])
    rec = CopilotRecommendation(staff_id=ctx.user_id, agent_code="AGT-28", kind={"access": "explain", "changes": "explain", "payment": "explain"}.get(intent, intent), request=text[:400], summary=answer[:400], evidence_json=evidence, confidence=conf, not_checked_json=not_checked)
    rc.s.add(rec)
    await rc.s.flush()
    return Output(answer, evidence, {"tools": used, "route": route, "intent": intent, "confidence": conf, "not_checked": not_checked, "recommendation_id": rec.id, "reasoning": [f"Read the request as: {intent}.", f"Routed to {route}.", f"Used {', '.join(used) or 'no tools'}."]}, [])


async def _company_from(rc: RunContext, text: str, scr: dict) -> Company:
    sel = (scr.get("selected") or {}).get("company_id")
    scope = staff_scope(rc.ctx)
    if sel:
        co = await rc.s.get(Company, sel)
        if co and support._in_scope(scope, co.id):
            return co
    low = text.lower()
    for c in (await rc.s.scalars(select(Company))).all():
        if support._in_scope(scope, c.id) and (c.name.lower() in low or c.short_code.lower() in low or c.name.split()[0].lower() in re.findall(r"[a-z']+", low)):
            return c
    raise AppError("NOT_FOUND", "I could not find that company. Give its name, for example Northwind.")


_ = OnboardingCase
