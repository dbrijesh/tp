"""Phase 23 agents: AGT-02 Report Analyst, AGT-03 Dashboard Designer, AGT-04 Daily Treasury Brief, AGT-05 Insight Monitor (SPEC_ENHANCEMENTS section 4)."""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import charts, nlq
from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ProposalDraft  # noqa: F401
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import uuid7
from app.models.agents_link import make_dashboard
from app.semantic import engine


def _fmt(v) -> str:  # noqa: ANN001
    """Show a figure the way the tool returned it, with thousands separators. Digits stay identical so the grounding check holds."""
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001
        return str(v)
    return f"{d:,.2f}" if d != d.to_integral() or "." in str(v) else f"{d:,}"


def _takeaway(spec: dict, res: dict) -> str:
    q, meas = spec["query"], spec["query"]["measures"][0]
    m = engine.load()[q["model"]]
    label = m["measures"][meas]["label"]
    rows = res["rows"]
    if not rows:
        return f"No {m['label'].lower()} match this question."
    dims = q["dimensions"]
    if not dims:
        return f"{label} is {_fmt(rows[0][meas])}."
    if dims[0] in ("day", "month"):
        top = max(rows, key=lambda r: Decimal(str(r[meas] or 0)))
        return f"{label} peaked at {_fmt(top[meas])} on {top[dims[0]]}."
    top = max(rows, key=lambda r: Decimal(str(r[meas] or 0)))
    return f"{top[dims[0]] or '(none)'} is highest on {label.lower()} at {_fmt(top[meas])}."


# ---- AGT-02 Report Analyst ----------------------------------------------------------------------------------------------------------
@handler("AGT-02")
async def report_analyst(rc: RunContext, text: str, context: dict) -> Output:
    if (why := context.get("why")):  # AIR-14: "Why did this change?"
        r = await rc.call("explain_change", why)
        return Output(r.summary, r.citations, {"why": r.data}, ["Break down further", "Add to dashboard"])
    try:
        parsed = {"spec": context["spec"], "readable": context.get("readable") or {"measure": "edited by you", "filters": [], "grouped_by": [], "source": ""}} if context.get("spec") else nlq.parse(text)
    except nlq.Unanswerable as e:  # AIR-05: say what is missing and point at the closest catalogue report
        hit = await rc.call("report_search", {"q": text})
        near = hit.data.get("reports", [])
        msg = e.message + (" The closest reports are: " + "; ".join(f"{x['name']} ({x['id']})" for x in near[:3]) + "." if near else "")
        return Output(msg, hit.citations, {"missing": e.missing, "closest_reports": near}, ["Rephrase the question", "Open the report catalogue"])
    spec = parsed["spec"]
    res = await rc.call("semantic_query", spec["query"])
    if res.data.get("error") or res.data.get("denied") or "rows" not in res.data:
        return Output(res.summary, res.citations, {"spec": spec})
    spec["takeaway"] = _takeaway(spec, res.data)
    meas = spec["query"]["measures"][0]
    rows = res.data["rows"]
    lines = [spec["takeaway"]]
    if spec["query"]["dimensions"] and len(rows) > 1:
        tot = res.data["totals"].get(meas)
        if tot is not None:
            lines.append(f"Total across all {len(rows)} rows: {_fmt(tot)}.")
        lines += [f"{r[spec['query']['dimensions'][0]] or '(none)'}: {_fmt(r[meas])}" for r in rows[:3]]
    chart = await rc.call("chart_render", {"spec": spec})
    return Output(" ".join(lines[:2]) + ("\n" + "\n".join(lines[2:]) if len(lines) > 2 else ""), res.citations,
                  {"spec": spec, "readable": parsed["readable"], "description": nlq.describe(parsed), "rows": rows, "totals": res.data["totals"], "chart": chart.data.get("chart"), "tools": ["semantic_query"]},
                  ["Save as report", "Schedule", "Add to dashboard", "Export", "Explain this", "Break down further"])


# ---- AGT-03 Dashboard Designer ------------------------------------------------------------------------------------------------------
def _w(kind_: str, title: str, model: str, measures: list[str], dims: list[str], enc: dict, filters: dict | None = None, **extra) -> dict:  # noqa: ANN003
    return {"type": kind_, "title": title, "takeaway": extra.pop("takeaway", title + "."), "encodings": enc,
            "query": {"model": model, "dimensions": dims, "measures": measures, "filters": filters or {}, "date_from": extra.pop("date_from", None), "date_to": None, "limit": 200, **extra}}


def library() -> dict[str, list[dict]]:
    t = clock.today()
    d30 = (t - timedelta(days=30)).isoformat()
    return {
        "liquidity": [_w("kpi", "Total available balance", "balances", ["available"], [], {"value": "available"}), _w("bar", "Available balance by entity", "balances", ["available"], ["entity"], {"x": "entity", "y": "available"}, sort="available"),
                      _w("treemap", "Where the cash sits", "balances", ["available"], ["entity", "subtype"], {"group": "entity", "value": "available"}), _w("waterfall", "Cash in and out, last 30 days", "transactions", ["amount"], ["direction"], {"x": "direction", "y": "amount"}, date_from=d30)],
        "fx": [_w("bar", "Balances by currency", "balances", ["available"], ["currency"], {"x": "currency", "y": "available"}, sort="available")],
        "payments": [_w("bar", "Payments by rail, last 30 days", "payments", ["amount"], ["rail"], {"x": "rail", "y": "amount"}, date_from=d30, sort="amount"),
                     _w("line", "Payments per day", "payments", ["count"], ["day"], {"x": "day", "y": "count"}, date_from=d30),
                     _w("calendar_heatmap", "Payment activity calendar", "payments", ["count"], ["day"], {"date": "day", "value": "count"}, date_from=d30)],
        "positive_pay": [_w("gauge", "Positive pay decisions still open", "positive_pay", ["open", "count"], [], {"value": "open", "max": "count"}), _w("bar", "Exceptions by kind", "positive_pay", ["count"], ["kind"], {"x": "kind", "y": "count"})],
        "fraud": [_w("bar", "Payments by risk band", "payments", ["count"], ["risk_band"], {"x": "risk_band", "y": "count"}), _w("bar", "Returned exceptions by kind", "positive_pay", ["returned"], ["kind"], {"x": "kind", "y": "returned"})],
        "receivables": [_w("line", "Lockbox items per day", "lockbox", ["count"], ["day"], {"x": "day", "y": "count"}, date_from=d30)],
        "bank_fileops": [_w("bar", "Jobs by status", "jobs", ["count"], ["status"], {"x": "status", "y": "count"})],
        "bank_portfolio": [_w("bar", "Companies by status", "companies", ["count"], ["status"], {"x": "status", "y": "count"})],
    }


ROLE_PROMPTS = {"cfo overview": ["liquidity", "payments", "fraud"], "treasury ops morning view": ["liquidity", "positive_pay", "payments"], "payments ops": ["payments", "positive_pay"],
                "fraud center": ["fraud", "positive_pay"], "receivables": ["receivables"], "bank fileops": ["bank_fileops"], "bank client portfolio": ["bank_portfolio"]}
TOPIC_WORDS = {"liquidity": r"liquidity|cash position|balances?|cash", "fx": r"\bfx\b|foreign exchange|currenc", "payments": r"payments?|wires?|\bach\b|payment ops", "positive_pay": r"positive pay|exceptions?|countdown|2 ?pm",
               "fraud": r"fraud|risk", "receivables": r"receivables?|lockbox|collections", "bank_fileops": r"file ?ops|interfaces?|jobs", "bank_portfolio": r"portfolio|clients?"}


@handler("AGT-03")
async def dashboard_designer(rc: RunContext, text: str, context: dict) -> Output:
    low = text.lower()
    topics = next((v for k, v in ROLE_PROMPTS.items() if k in low), None) or [t for t, w in TOPIC_WORDS.items() if re.search(w, low)] or ["liquidity"]
    lib = library()
    picks = [w for t in dict.fromkeys(topics) for w in lib.get(t, [])]
    notes = ["Regions are not stored on entities yet, so the dashboard shows all entities."] if re.search(r"apac|emea|latam|region", low) else []
    if re.search(r"weekly", low):
        notes.append("Weekly grouping is not available yet; the charts use daily and monthly grains.")
    widgets, x, y, row_h = [], 0, 0, 0
    for spec in picks[:8]:
        r = await rc.call("chart_render", {"spec": spec})
        chart = r.data.get("chart")
        if not chart:
            notes.append(f"Left out '{spec['title']}': {r.summary}")
            continue
        w, h = (3, 2) if spec["type"] in ("kpi", "gauge") else (6, 4)
        if x + w > 12:
            x, y, row_h = 0, y + row_h, 0
        widgets.append({"spec": {k: v for k, v in chart.items() if k != "data"}, "position": {"x": x, "y": y, "w": w, "h": h}, "preview": chart["data"]})
        x, row_h = x + w, max(row_h, h)
    if not widgets:
        return Output("I could not build any chart from that request. Try naming what you want to see, such as balances, payments or positive pay.", [], {"notes": notes})
    name = (re.sub(r"^(build|make|create|show)( me)?( a| an)?\s*", "", text.strip(), flags=re.I)[:60] or "New dashboard").strip().capitalize()
    await rc.propose("dashboard_spec", f"Dashboard '{name}' with {len(widgets)} widgets", {"name": name, "widgets": [{"spec": w["spec"], "position": w["position"]} for w in widgets]}, 75,
                     [{"kind": "semantic", "id": w["spec"]["query"]["model"], "label": w["spec"]["title"], "link": "/reports"} for w in widgets[:6]], {"widgets": [w["spec"]["title"] for w in widgets]})
    return Output(f"I put together a dashboard '{name}' with {len(widgets)} widgets. Preview them below, tell me what to change, then accept to save it." + (" " + " ".join(notes) if notes else ""),
                  [], {"name": name, "widgets": widgets, "notes": notes, "tools": ["chart_render"]}, ["Make it weekly", "Swap a chart type", "Accept to save"])


@kind("dashboard_spec", "dashboard.manage")
async def _accept_dashboard(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    for w in payload["widgets"]:
        bad = charts.validate(w["spec"])
        if bad:
            raise AppError("VALIDATION_ERROR", bad[0])
    d = await make_dashboard(s, ctx, payload["name"], [(w["spec"], w["position"]) for w in payload["widgets"]])
    return "dashboard", d.id


# ---- AGT-04 Daily Treasury Brief --------------------------------------------------------------------------------------------------------
@handler("AGT-04")
async def daily_brief(rc: RunContext, text: str, context: dict) -> Output:
    t = clock.today()
    y = (t - timedelta(days=1)).isoformat()
    sections = []
    pay = await rc.call("semantic_query", {"model": "payments", "dimensions": ["rail"], "measures": ["count", "amount"], "date_from": y, "date_to": y, "sort": "amount"})
    if pay.data.get("rows"):
        sections.append({"title": "What moved yesterday", "lines": [f"{r['rail']}: {_fmt(r['count'])} payments, {_fmt(r['amount'])}" for r in pay.data["rows"][:4]], "link": "/payments"})
    bal = await rc.call("semantic_query", {"model": "balances", "dimensions": ["currency"], "measures": ["available", "negative_accounts"], "sort": "available"})
    if bal.data.get("rows"):
        sections.append({"title": "Cash today", "lines": [f"{r['currency']}: {_fmt(r['available'])} available" for r in bal.data["rows"][:4]], "link": "/accounts"})
        neg = sum(int(r["negative_accounts"] or 0) for r in bal.data["rows"])
        risks = [f"{neg} account{'s are' if neg != 1 else ' is'} overdrawn."] if neg else []
    else:
        risks = []
    due = []
    for tool_name in ("pending_approvals", "positive_pay_waiting"):
        r = await rc.call(tool_name, {})
        if not r.data.get("denied") and r.summary:
            due.append(r.summary.split("\n")[0])
    if due:
        sections.append({"title": "Due today", "lines": due, "link": "/approvals"})
    if risks:
        sections.append({"title": "Risks", "lines": risks, "link": "/accounts"})
    if not sections:
        return Output("Nothing to report yet: there were no payments yesterday and no balances are visible to you.", [], {"sections": []})
    answer = "\n\n".join(f"{s['title']}\n" + "\n".join(f"- {line}" for line in s["lines"]) for s in sections)
    return Output(answer, [c for r in (pay, bal) for c in r.citations][:6], {"sections": sections, "date": t.isoformat(), "tools": ["semantic_query"]}, ["Open the payments screen", "Open approvals"])


# ---- AGT-05 Insight Monitor ---------------------------------------------------------------------------------------------------------------
DEFAULT_WATCHES = [{"model": "payments", "measure": "amount", "label": "Payment value", "grain": "day"}, {"model": "payments", "measure": "count", "label": "Payment count", "grain": "day"},
                   {"model": "transactions", "measure": "credits", "label": "Inflows", "grain": "day"}]


@handler("AGT-05")
async def insight_monitor(rc: RunContext, text: str, context: dict) -> Output:
    insights, checked = [], 0
    for w in (context.get("watches") or DEFAULT_WATCHES)[:10]:
        r = await rc.call("metric_baseline", {k: w[k] for k in ("model", "measure", "grain", "filters", "lookback", "k") if k in w})
        checked += 1
        if r.data.get("flagged"):
            insights.append({"watch": w.get("label") or w["measure"], "text": f"{w.get('label') or w['measure']}: {r.summary}", **{k: r.data[k] for k in ("latest", "median", "deviation_pct")}})
    if not insights:
        return Output(f"Nothing unusual. I checked {checked} measure{'s' if checked != 1 else ''} against their usual level.", [], {"insights": [], "checked": checked, "tools": ["metric_baseline"]})
    return Output("\n".join(i["text"] for i in insights), [], {"insights": insights, "checked": checked, "tools": ["metric_baseline"]}, ["Why did this change?", "Add a threshold"])


_ = (uuid7, AppError)
