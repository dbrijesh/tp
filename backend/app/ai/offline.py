"""Offline provider (GW-23): lets both agents run with no key and no network. It plays the part of the planner by turning the request into the same tool calls a model would make
(glossary match -> queries -> analyses -> final submit), so the runtime, tools, facts and renderers are exactly the ones used live. Writer and critic calls are declined; the agents then
use their deterministic templates (living captions, narrative templates), which is also what a Recipe uses."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from app.ai import sq
from app.ai.gateway.client import LLMError, LLMResponse
from app.ai.tools import match_period, match_terms
from app.core.clock import clock

REGION_WORDS = {"apac": "APAC", "asia": "APAC", "emea": "EMEA", "europe": "EMEA", "americas": "Americas"}


def _call(name: str, args: dict) -> dict:
    return {"id": f"call_{uuid.uuid4().hex[:8]}", "name": name, "arguments": args, "raw": json.dumps(args)}


def _tool_msgs(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m.get("role") == "tool":
            try:
                out.append(json.loads(m["content"]).get("data", {}))
            except (json.JSONDecodeError, TypeError):
                out.append({})
    return out


def _user_text(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def _filters_from(text: str) -> list[dict]:
    low = text.lower()
    out = []
    for w, reg in REGION_WORDS.items():
        if re.search(rf"\b{w}\b", low):
            out.append({"dimension": "region", "op": "in", "values": [reg]})
            break
    return out


def _range(preset: str | None) -> dict:
    return {"range": {"preset": preset or "last_30_days"}}


# ---- Report Analyst scripts ------------------------------------------------------------------------------------------------------------------------
def analyst_mode(text: str) -> str:
    low = text.lower()
    if re.search(r"\bpack\b|month-end|board pack", low):
        return "pack"
    if re.search(r"\bwhy\b|what drove|what caused|dip|drop|spike|explain|changed|jump", low):
        return "investigation"
    if re.search(r"report|monthly|weekly|for the cfo|for the controller|breakdown", low):
        return "report"
    return "quick"


def analyst_plan(text: str, context: dict) -> dict:
    """Queries and analyses for a request. Keys let the final outline find its results."""
    low = text.lower()
    mode = analyst_mode(text)
    terms = match_terms(text)
    main = next((t for t in terms if t.get("measure") and t.get("model")), None) or {"model": "transactions", "measure": "debits", "term": "outflows"}
    dim_term = next((t for t in terms if t.get("dimension") and t["dimension"] in ("day", "week", "month", "quarter")), None)
    model, measure = main["model"], main["measure"]
    flt = [*(main.get("filters") or []), *_filters_from(text)]
    if model == "balances" and main.get("measure") in ("available", "ledger") and mode == "investigation":
        model, measure, flt = "transactions", "debits", [f for f in flt if f.get("dimension") in ("region",)]
    preset = (context or {}).get("preset") or match_period(text) or "last_30_days"
    sel = (context or {}).get("selected") or {}
    rng: dict = {"preset": preset}
    point = sel.get("point") or None
    if point:
        rng = {"from": point, "to": point}
    m = sq.engine.load().get(model, {})
    dated = bool(m.get("date"))
    by_dims = [d for d in ("entity", "rail", "recipient", "region", "currency", "status") if d in m.get("dimensions", {})]
    base: dict[str, Any] = {"model": model, "measures": [measure], "filters": flt, **({"time": {"range": rng}} if dated else {})}
    plan: dict[str, Any] = {"mode": mode, "model": model, "measure": measure, "preset": preset, "point": point, "queries": [], "analyses": []}
    title = (text.strip().rstrip("?.!")[:90]) or "Analysis"
    plan["title"] = title[0].upper() + title[1:]
    plan["steps"] = []
    if mode == "investigation" and dated:
        plan["steps"] = ["Frame the question", "Compare with the period before", "Break the change down by entity, rail and recipient", "Check the drivers add up", "Write the findings"]
        base_cmp = {**base, "compare": {"to": "previous_period"}}
        if point:
            cmp_to = {"from": _shift(point, -1), "to": _shift(point, -1)}
            plan["queries"].append({"key": "total", "sq": {**base, "compare": None, "time": {"range": {"from": cmp_to["from"], "to": point}, "grain": "day"}, "dimensions": []}})
            plan["compare_range"] = cmp_to
        else:
            plan["queries"].append({"key": "total", "sq": {**base_cmp}})
        plan["queries"].append({"key": "trend", "sq": {**base, "time": {"grain": "day", "range": {"preset": "last_30_days"}}}})
        plan["analyses"].append({"tool": "explain_change", "params": {"sq": {**base, "time": {"range": rng}}, "by": by_dims[:3] or ["currency"], "measure": measure}})
        plan["analyses"].append({"tool": "detect_anomalies", "params": {"result": "trend", "x": "day", "y": measure}})
    elif mode == "report":
        plan["steps"] = ["Frame the report", "Get the totals", "Cut by the main dimensions", "Look at the trend", "Write the sections"]
        plan["queries"].append({"key": "total", "sq": {**base, "compare": {"to": "previous_period"}} if dated else base})
        d = dim_term["dimension"] if dim_term else None
        cuts = [x for x in by_dims if x != "region"][:2] or ["status"]
        for i, c in enumerate(cuts):
            plan["queries"].append({"key": f"by_{c}", "sq": {**base, "dimensions": [c], "sort": [{"by": measure, "dir": "desc"}], "limit": 12}})
        if dated:
            plan["queries"].append({"key": "trend", "sq": {**base, "time": {"grain": d or "day", "range": {"preset": preset}}}})
    else:
        plan["steps"] = ["Understand the question", "Get the numbers", "Write the answer"]
        dim = None
        if re.search(r"\bby (entity|rail|region|currency|recipient|payee|status|sec code|bank)\b", low):
            word = re.search(r"\bby (entity|rail|region|currency|recipient|payee|status|sec code|bank)\b", low).group(1)
            dim = {"payee": "recipient", "sec code": "sec_code"}.get(word, word)
        if main.get("dimension") and not dim:
            dim = main["dimension"] if main["dimension"] in m.get("dimensions", {}) else None
        q = {**base, **({"dimensions": [dim], "sort": [{"by": measure, "dir": "desc"}], "limit": 12} if dim else {})}
        plan["queries"].append({"key": "total", "sq": q})
        if dated and not dim:
            plan["queries"].append({"key": "trend", "sq": {**base, "time": {"grain": "day", "range": {"preset": preset}}}})
    return plan


def _shift(iso: str, days: int) -> str:
    from datetime import date, timedelta
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


def analyst_outline(plan: dict, calls: list[dict], results: list[dict]) -> dict:
    """Final `submit_outline` arguments from what the tools returned. Only fact IDs and result IDs, never numbers."""
    by_key = {}
    for c, r in zip(calls, results):
        if c.get("key"):
            by_key[c["key"]] = r
    facts_of = lambda r: [f["id"] for f in (r.get("facts") or [])]  # noqa: E731
    by_key = {k: v for k, v in by_key.items() if isinstance(v, dict) and v.get("result_id")}
    total = by_key.get("total") or {}
    out: dict[str, Any] = {"mode": plan["mode"] if plan["mode"] != "pack" else "report", "title": plan["title"], "restated_question": plan["title"] + "?", "finding_facts": [], "charts": [], "tables": [], "follow_ups": []}
    tf = facts_of(total)
    out["headline_fact"] = tf[0] if tf else None
    if plan["mode"] == "investigation":
        ex = next((r for c, r in zip(calls, results) if c.get("tool") == "explain_change"), {})
        bds = ex.get("breakdowns") or []
        if bds:
            out["drivers_result"] = bds[0]["result_id"]
            out["headline_fact"] = bds[0]["total_fact"]
            out["finding_facts"].append([bds[0]["total_fact"]])
            for bd in bds:
                rows = bd["table"]["rows"]
                if rows:
                    out["finding_facts"].append([rows[0]["fact"], rows[0].get("share_fact")] if rows[0].get("share_fact") else [rows[0]["fact"]])
            out["tables"].append({"result_id": bds[0]["result_id"], "columns": [], "title": "What moved"})
        an = next((r for c, r in zip(calls, results) if c.get("tool") == "detect_anomalies"), {})
        if an.get("table", {}).get("rows"):
            out["finding_facts"].append([an["table"]["rows"][0]["fact"]])
        tr = by_key.get("trend")
        if tr:
            out["charts"].append({"result_id": tr["result_id"], "title": "Last 30 days"})
        out["follow_ups"] = ["Break it down by recipient", "Compare with last quarter", "Make this a monthly report"]
    elif plan["mode"] == "report":
        for key in [k for k in by_key if k.startswith("by_")]:
            r = by_key[key]
            out["charts"].append({"result_id": r["result_id"], "title": key.replace("by_", "By ").replace("_", " ")})
            out["tables"].append({"result_id": r["result_id"], "columns": [], "title": key.replace("by_", "By ").replace("_", " ").title()})
            ff = facts_of(r)
            if ff:
                out["finding_facts"].append(ff[:2])
        if by_key.get("trend"):
            out["charts"].append({"result_id": by_key["trend"]["result_id"], "title": "Trend"})
        out["finding_facts"].insert(0, tf[:2])
        out["follow_ups"] = ["Why did it change?", "Compare with last quarter", "Send this monthly"]
    else:
        ff = facts_of(total)
        out["finding_facts"] = [ff[:1]] + ([ff[1:3]] if len(ff) > 1 else [])
        out["charts"].append({"result_id": total["result_id"], "title": ""}) if total.get("row_count", 0) > 1 else None
        if by_key.get("trend"):
            out["charts"].append({"result_id": by_key["trend"]["result_id"], "title": "Last 30 days"})
        out["follow_ups"] = ["Why did it change?", "Break it down by entity", "Turn this into a report"]
    out["finding_facts"] = [[f for f in g if f] for g in out["finding_facts"] if g]
    return out


# ---- Dashboard Studio scripts ------------------------------------------------------------------------------------------------------------------------
def _kpi(i: int, title: str, model: str, measure: str, flt: list, rng: dict, compare: bool = True) -> dict:
    return {"id": f"w{i}", "type": "kpi", "title": title, "purpose": title, "query": {"model": model, "measures": [measure], "filters": flt, **({"time": {"range": rng}} if rng else {}), **({"compare": {"to": "previous_period"}} if compare and rng else {})},
            "chart": {"mark": "kpi", "value": measure, "sparkline": True}, "layout": {"x": ((i - 1) % 4) * 3, "y": 0, "w": 3, "h": 2}}


def studio_spec(text: str, context: dict | None = None) -> dict:
    """A DashSpec for a request, built from glossary matches. Mirrors what the planner prompt asks a model to do."""
    low = text.lower()
    flt = _filters_from(text)
    preset = match_period(text) or "last_30_days"
    terms = match_terms(text, 20)
    segs = [s.strip() for s in re.split(r",| and |;|\bplus\b", low) if s.strip()]
    widgets: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, w: dict) -> None:
        if kind not in seen:
            seen.add(kind)
            widgets.append(w)

    def want(*words: str) -> str | None:
        for s in segs + [low]:
            if any(w in s for w in words):
                return s
        return None

    reg_label = next((r for r in REGION_WORDS.values() if any(f["values"] == [r] for f in flt)), None)
    ent_title = f"Cash by entity" + (f" ({reg_label})" if reg_label else "")
    b_flt = [f for f in flt]
    if want("cash by entity", "by entity", "cash position", "liquidity", "entit"):
        add("entity", {"id": "w_entity", "type": "chart", "title": ent_title, "purpose": want("cash by entity", "by entity", "cash position", "liquidity", "entit"),
                       "query": {"model": "balances", "measures": ["available"], "dimensions": ["entity"], "filters": b_flt, "sort": [{"by": "available", "dir": "desc"}], "limit": 12}, "chart": {"mark": "treemap", "x": "entity", "value": "available", "format": "currency"},
                       "layout": {"x": 0, "y": 2, "w": 7, "h": 4}})
    if want("below target", "target", "shortfall"):
        add("target", {"id": "w_target", "type": "chart", "title": "Balances against target", "purpose": want("below target", "target", "shortfall"), "analysis": "target_check",
                       "query": {"model": "balances", "measures": ["available", "target"], "dimensions": ["account_name"], "filters": b_flt, "sort": [{"by": "target", "dir": "desc"}], "limit": 200}, "chart": {"mark": "bullet", "x": "account_name", "y": "available", "target": "target", "format": "currency", "top_n": 8},
                       "layout": {"x": 7, "y": 2, "w": 5, "h": 4}})
    if want("fx", "currenc", "exposure"):
        add("fx", {"id": "w_fx", "type": "chart", "title": "FX exposure by currency", "purpose": want("fx", "currenc", "exposure"), "query": {"model": "balances", "measures": ["available"], "dimensions": ["currency"], "filters": b_flt, "sort": [{"by": "available", "dir": "desc"}], "limit": 12},
                   "chart": {"mark": "horizontal_bar", "x": "currency", "y": "available", "sort": "desc", "format": "currency"}, "layout": {"x": 7, "y": 6, "w": 5, "h": 3}})
    if want("trend", "over time", "history"):
        add("trend", {"id": "w_trend", "type": "chart", "title": "Cash trend", "purpose": want("trend", "over time", "history"), "analysis": "anomalies",
                      "query": {"model": "balance_history", "measures": ["balance"], "filters": [*b_flt, {"dimension": "balance_type", "op": "eq", "value": "015"}], "time": {"grain": "day", "range": {"preset": preset}}}, "chart": {"mark": "line", "x": "day", "y": "balance", "format": "currency"},
                      "layout": {"x": 0, "y": 6, "w": 7, "h": 3}})
    if want("payee", "vendor", "supplier"):
        add("payees", {"id": "w_payees", "type": "chart", "title": "Top payees", "purpose": want("payee", "vendor", "supplier"), "query": {"model": "payments", "measures": ["amount"], "dimensions": ["recipient"], "filters": b_flt, "time": {"range": {"preset": preset}}, "sort": [{"by": "amount", "dir": "desc"}], "limit": 10},
                       "chart": {"mark": "horizontal_bar", "x": "recipient", "y": "amount", "sort": "desc", "format": "currency"}, "layout": {"x": 0, "y": 9, "w": 6, "h": 3}})
    if want("exception", "positive pay"):
        add("exceptions", {"id": "w_exc", "type": "existing", "title": "Exceptions due today", "purpose": want("exception", "positive pay"), "existing": {"widget_type": "pospay_exceptions", "settings": {}}, "layout": {"x": 6, "y": 9, "w": 6, "h": 3}})
    if want("wire", "payment"):
        add("payments", {"id": "w_pay", "type": "chart", "title": "Payments by rail", "purpose": want("wire", "payment"), "query": {"model": "payments", "measures": ["amount"], "dimensions": ["rail"], "filters": b_flt, "time": {"range": {"preset": preset}}, "sort": [{"by": "amount", "dir": "desc"}], "limit": 12},
                         "chart": {"mark": "horizontal_bar", "x": "rail", "y": "amount", "sort": "desc", "format": "currency"}, "layout": {"x": 0, "y": 12, "w": 6, "h": 3}})
    if want("return", "ach"):
        add("returns", {"id": "w_ret", "type": "chart", "title": "Return rate by SEC code", "purpose": want("return", "ach"), "query": {"model": "transactions", "measures": ["return_rate"], "dimensions": ["sec_code"], "filters": b_flt, "time": {"range": {"preset": preset}}, "sort": [{"by": "return_rate", "dir": "desc"}], "limit": 10},
                        "chart": {"mark": "horizontal_bar", "x": "sec_code", "y": "return_rate", "sort": "desc", "format": "percent"}, "layout": {"x": 6, "y": 12, "w": 6, "h": 3}})
    if want("forecast"):
        add("forecast", {"id": "w_fc", "type": "chart", "title": "Cash forecast", "purpose": want("forecast"), "query": {"model": "forecast", "measures": ["amount"], "filters": [], "time": {"grain": "week", "range": {"preset": "next_13_weeks"}}}, "chart": {"mark": "line", "x": "week", "y": "amount", "format": "currency"}, "layout": {"x": 0, "y": 15, "w": 12, "h": 3}})
    if not widgets:   # nothing matched: a general cash view, so the user always gets something to react to
        for t in terms[:3]:
            if t.get("model") and t.get("measure"):
                widgets.append({"id": f"w_{t['measure']}", "type": "chart", "title": t["term"].title(), "purpose": t["term"], "query": {"model": t["model"], "measures": [t["measure"]], "filters": [*(t.get("filters") or []), *flt]},
                                "chart": {"mark": "table"}, "layout": {"x": 0, "y": 2 + 3 * len(widgets), "w": 12, "h": 3}})
        if not widgets:
            widgets.append({"id": "w_entity", "type": "chart", "title": "Cash by entity", "purpose": "cash", "query": {"model": "balances", "measures": ["available"], "dimensions": ["entity"], "filters": b_flt, "sort": [{"by": "available", "dir": "desc"}], "limit": 12},
                            "chart": {"mark": "treemap", "x": "entity", "value": "available", "format": "currency"}, "layout": {"x": 0, "y": 2, "w": 12, "h": 4}})
    k_rng = {"preset": "today"}
    kpis = [_kpi(1, "Available cash", "balances", "available", b_flt, None, False), _kpi(2, "Ledger balance", "balances", "ledger", b_flt, None, False),
            _kpi(3, "Money out", "transactions", "debits", b_flt, {"preset": "last_7_days"}), _kpi(4, "Money in", "transactions", "credits", b_flt, {"preset": "last_7_days"})]
    for k in kpis:
        k["chart"]["sparkline"] = False if k["query"]["model"] == "balances" else True
    title = " ".join(w.capitalize() if w.islower() else w for w in re.sub(r"^(build|make|create|show|give)( me)?( a| an| the)?", "", low).strip().split()[:4]) or "Dashboard"
    title = (reg_label + " Liquidity") if reg_label and want("liquidity", "cash") else ("Treasury Overview" if not reg_label else f"{reg_label} Overview")
    return {"title": title, "subtitle": text.strip()[:140], "theme": "light", "global_filters": [{"dimension": f["dimension"], "op": f["op"], "values": f["values"], "user_editable": True} for f in flt] + [{"time_preset": preset, "user_editable": True}],
            "widgets": kpis + widgets, "story": []}


def studio_modify(spec: dict, text: str, selected: str | None) -> dict:
    """Edit in place from common phrases (DS-11): weekly, monthly, split by entity, top 10, as a table, waterfall, change chart type."""
    low = text.lower()
    spec = json.loads(json.dumps(spec))
    targets = [w for w in spec["widgets"] if w["id"] == selected] if selected else [w for w in spec["widgets"] if w["type"] == "chart"][:1]
    for w in targets:
        q = w.get("query") or {}
        t = q.setdefault("time", {})
        if "weekly" in low or "by week" in low:
            t["grain"] = "week"
        elif "monthly" in low or "by month" in low:
            t["grain"] = "month"
        elif "daily" in low:
            t["grain"] = "day"
        m = re.search(r"split by (\w+)|by (entity|rail|currency|region|recipient|status)", low)
        if m:
            d = (m.group(1) or m.group(2)).replace("legal entity", "entity")
            d = {"entities": "entity", "payee": "recipient", "payees": "recipient"}.get(d, d)
            q["dimensions"] = [x for x in q.get("dimensions", []) if x in ("day", "week", "month")] + [d]
            if (w.get("chart") or {}).get("mark") in ("line", "area"):
                w["chart"]["color"] = d
        m = re.search(r"top (\d+)", low)
        if m:
            q["limit"] = int(m.group(1))
            (w.setdefault("chart", {}))["top_n"] = int(m.group(1))
        if "compare" in low and ("last period" in low or "previous" in low or "last quarter" in low):
            q["compare"] = {"to": "previous_period"}
        if "table" in low:
            w["chart"] = {"mark": "table"}
        if "waterfall" in low:
            w["chart"] = {"mark": "waterfall", "x": "label", "y": "amount"}
            w["analysis"] = "waterfall"
        for mk in ("line", "area", "bar", "treemap", "horizontal bar", "stacked area"):
            if f"as {mk}" in low or f"to {mk}" in low or f"{mk} chart" in low:
                (w.setdefault("chart", {}))["mark"] = mk.replace(" ", "_")
    return spec


# ---- the provider ------------------------------------------------------------------------------------------------------------------------------------
class OfflineProvider:
    """One per run. `agent` is dashboard_studio or report_analyst; `context` carries the current canvas and selection."""

    def __init__(self, agent: str, text: str, context: dict | None = None, hint_labels: list[str] | None = None):
        self.agent, self.text, self.context = agent, text, context or {}
        self.hint_labels = hint_labels
        self.turn = 0
        self.script: list[dict] = []
        self.plan: dict | None = None

    async def complete(self, role: str, messages: list[dict], tools: list[dict] | None, schema: dict | None) -> LLMResponse:
        if role == "planner":
            return self._planner(messages)
        if role == "fast":
            return LLMResponse(text=json.dumps({"mode": analyst_mode(self.text) if self.agent == "report_analyst" else "dashboard", "measures": [], "dimensions": [], "period": match_period(self.text), "catalogue_candidates": []}), model="offline")
        if role == "vision":
            labels = self.hint_labels or ["cash trend", "top payees", "exceptions due today"]
            regions = [{"label": lab, "kind": "line" if "trend" in lab else ("list" if "exception" in lab else "bar"), "x": (i % 3) * 4, "y": (i // 3) * 3, "w": 4, "h": 3} for i, lab in enumerate(labels)]
            return LLMResponse(text=json.dumps({"regions": regions, "filters_text": [], "title": None}), model="offline")
        raise LLMError("offline: no written answer for this role")

    # -- planner turns: 1) read tools 2) analyses 3) submit ---------------------------------------------------------------------------------------------
    def _planner(self, messages: list[dict]) -> LLMResponse:
        results = _tool_msgs(messages)
        self.turn += 1
        if self.agent == "dashboard_studio":
            return self._studio_turn(results)
        return self._analyst_turn(results)

    def _studio_turn(self, results: list[dict]) -> LLMResponse:
        if self.turn == 1:
            cur, sel = (self.context.get("current") or None), (self.context.get("selected") or {}).get("widget")
            spec = studio_modify(cur, self.text, sel) if cur and re.search(r"weekly|monthly|daily|split|top \d+|compare|table|waterfall|chart|show", self.text.lower()) else studio_spec(self.text, self.context)
            self.spec = spec
            qs = [w["query"] for w in spec["widgets"] if w.get("query")][:2]
            calls = [_call("search_catalogue", {"text": self.text}), _call("set_plan", {"steps": [{"id": "1", "label": "Understand the request"}, {"id": "2", "label": "Pick the data for each widget"}, {"id": "3", "label": "Lay out the dashboard"}, {"id": "4", "label": "Check the design"}]})]
            calls += [_call("explain_query", {"sq": q}) for q in qs]
            return LLMResponse(tool_calls=calls, model="offline")
        return LLMResponse(tool_calls=[_call("submit_dashboard", {"spec": self.spec})], model="offline")

    def _analyst_turn(self, results: list[dict]) -> LLMResponse:
        if self.turn == 1:
            self.plan = analyst_plan(self.text, self.context)
            p = self.plan
            self.calls1 = [{"name": "set_plan", "args": {"steps": [{"id": str(i + 1), "label": s} for i, s in enumerate(p["steps"])]}}, {"name": "search_catalogue", "args": {"text": self.text}}] + \
                          [{"name": "run_query", "args": {"sq": q["sq"]}, "key": q["key"]} for q in p["queries"]]
            self.sent1 = [_call(c["name"], c["args"]) for c in self.calls1]
            return LLMResponse(tool_calls=self.sent1, model="offline")
        if self.turn == 2:
            p = self.plan
            self.res1 = results[:len(self.calls1)]
            keyed = {c["key"]: r for c, r in zip(self.calls1, self.res1) if c.get("key")}
            calls = []
            self.calls2 = []
            for a in p["analyses"]:
                params = dict(a["params"])
                if "result" in params:
                    r = keyed.get(params.pop("result"))
                    if not r:
                        continue
                    params["result_id"] = r["result_id"]
                calls.append(_call("analyse", {"tool": a["tool"], "params": params}))
                self.calls2.append({"tool": a["tool"]})
            if not calls:
                self.turn += 1
                return self._analyst_turn(results)
            return LLMResponse(tool_calls=calls, model="offline")
        p = self.plan
        calls = [{"key": c.get("key")} for c in self.calls1] + self.calls2
        res = (self.res1 if hasattr(self, "res1") else []) + results[len(self.calls1):]
        outline = analyst_outline(p, [{"key": c.get("key"), "tool": c.get("tool")} for c in calls], res)
        return LLMResponse(tool_calls=[_call("submit_outline", {"outline": outline})], model="offline")
