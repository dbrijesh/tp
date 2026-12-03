"""Tools both agents share (RT section 7.2). Read-only tools run as the user: every query is scoped by the semantic layer. Results are shaped for the model (trimmed, pseudonymised)
and kept in full on the server for rendering; numbers become Facts."""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.ai import analysis as at
from app.ai import config, sq
from app.ai.runtime import RunState, ToolDef, ask_user
from app.core.clock import clock
from app.core.db import read_session
from app.core.errors import AppError
from app.semantic import engine


# ---- glossary ------------------------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def glossary() -> dict:
    doc = yaml.safe_load((Path(__file__).parent / "config" / "glossary.yaml").read_text(encoding="utf-8"))
    terms = list(doc["terms"])
    seen = {t["term"] for t in terms}
    for mid, m in engine.load().items():                       # every measure and dimension is findable by its own name (SQ-03)
        for n, s in m["measures"].items():
            t = s["label"].lower()
            if t not in seen:
                terms.append({"term": t, "aliases": [n.replace("_", " ")], "model": mid, "measure": n})
                seen.add(t)
        for n, d in m["dimensions"].items():
            t = d["label"].lower()
            if t not in seen:
                terms.append({"term": t, "aliases": [n.replace("_", " ")], "model": mid, "dimension": n})
                seen.add(t)
    return {"terms": terms, "presets": doc.get("presets", {})}


def match_terms(text: str, limit: int = 12) -> list[dict]:
    low = f" {text.lower()} "
    hits = []
    for t in glossary()["terms"]:
        for w in [t["term"], *t.get("aliases", [])]:
            if re.search(rf"(?<![a-z]){re.escape(w.lower())}(?![a-z])", low):
                hits.append((len(w), t))
                break
    hits.sort(key=lambda h: -h[0])
    out, seen = [], set()
    for _, t in hits:
        key = (t["term"], t.get("model"))
        if key not in seen:
            seen.add(key)
            out.append({k: v for k, v in t.items() if k != "aliases"})
    return out[:limit]


def match_period(text: str) -> str | None:
    low = text.lower()
    best = None
    for preset, words in glossary()["presets"].items():
        for w in words:
            if w in low and (best is None or len(w) > best[0]):
                best = (len(w), preset)
    return best[1] if best else None


# ---- shaping results (GW-21) ---------------------------------------------------------------------------------------------------------------------
def _summary(result: dict) -> dict:
    out: dict[str, Any] = {}
    for c in result["columns"]:
        vals = [r.get(c["name"]) for r in result["rows"] if r.get(c["name"]) is not None]
        if c["kind"] != "dimension" and vals:
            try:
                nums = [Decimal(str(v)) for v in vals]
                out[c["name"]] = {"min": str(min(nums)), "max": str(max(nums)), "sum": str(sum(nums, Decimal(0))), "mean": str((sum(nums, Decimal(0)) / len(nums)).quantize(Decimal("0.01")))}
            except Exception:  # noqa: BLE001
                pass
        elif vals:
            top: dict[str, int] = {}
            for v in vals:
                top[str(v)] = top.get(str(v), 0) + 1
            out[c["name"]] = {"distinct": len(top), "top": sorted(top, key=lambda k: -top[k])[:5]}
    return out


def shape_for_model(st: RunState, result: dict, facts: list[Any], max_rows: int | None = None) -> dict:
    cap = max_rows or int(config.limits().get("rows_to_model", 50))
    cols = [c["name"] for c in result["columns"]]
    rows = st.names.table(cols, result["rows"][:cap])
    return {"result_id": result["result_id"], "description": result.get("description"), "columns": cols, "rows": rows, "row_count": result.get("row_count", len(result["rows"])), "summary": _summary({**result, "rows": result["rows"]}),
            "range": result.get("range"), "prev_range": result.get("prev_range"), "facts": [f.for_model() for f in facts], "truncated": result.get("truncated", False) or len(result["rows"]) > cap}


def _ccy(st: RunState, q: dict) -> str:
    for f in q.get("filters") or []:
        if f.get("dimension") == "currency" and f.get("values"):
            return str(f["values"][0])
    return q.get("currency") or (st.ctx.company.base_currency if st.ctx.company and st.ctx.company.base_currency else "USD")


STOCK_MODELS = {"balance_history", "balances"}


def make_result_facts(st: RunState, result: dict, cap: int = 40) -> list[Any]:
    """FG-01: a fact for each measure total, each value in a short result, and the leaders of a longer one. Nothing a user sees is typed by a model."""
    fs, out = st.facts, []
    q = result.get("sq") or {}
    ccy = _ccy(st, q)
    base = {"result_id": result.get("result_id"), "sq_hash": result.get("sq_hash"), "tool": "run_query", "description": result.get("description"), "rows": result.get("row_count")}
    cols = {c["name"]: c for c in result["columns"]}
    dims = [c["name"] for c in result["columns"] if c["kind"] == "dimension"]
    measures = [c for c in result["columns"] if c["kind"] == "measure"]
    totals, prev = result.get("totals") or {}, result.get("totals_prev") or {}

    def add(value: Any, c: dict, label: str, row_key: str | None = None, column: str | None = None, **kw: Any):
        unit = "currency" if c.get("money") else ("percent" if "rate" in c["name"] or c.get("pct") else "count")
        if unit == "count":
            try:
                value = int(Decimal(str(value)))
            except Exception:  # noqa: BLE001
                unit = "number"
        elif unit != "text":
            value = Decimal(str(value))
        return fs.add(value, unit=unit, label=label, currency=ccy if unit == "currency" else None, source={**base, "row_key": row_key, "column": column or c["name"]}, as_of=result.get("as_of"), **kw)

    tdim = next((d for d in dims if d in ("day", "week", "month", "quarter", "year")), None)
    if tdim and q.get("model") in STOCK_MODELS and measures and len(result["rows"]) >= 2:
        # a balance is a level, not a flow: summing it over days means nothing. Give the latest value and the change since the start.
        m0 = measures[0]
        series = sorted(result["rows"], key=lambda r: str(r.get(tdim)))
        first, last = Decimal(str(series[0].get(m0["name"]) or 0)), Decimal(str(series[-1].get(m0["name"]) or 0))
        f = add(last, m0, f"Latest {m0['label'].lower()} ({series[-1].get(tdim)})", row_key=str(series[-1].get(tdim)))
        f.delta = last - first
        f.pct = None if first == 0 else (f.delta / abs(first) * 100).quantize(Decimal("0.01"))
        f.source["since"] = str(series[0].get(tdim))
        out.append(f)
        measures = []                                   # no totals or per-day ranks for a level
    for c in measures:
        n = c["name"]
        tv = totals.get(n)
        if tv is None or (len(result["rows"]) == 1 and not dims):
            tv = (result["rows"][0].get(n) if result["rows"][0].get(n) is not None else 0) if len(result["rows"]) == 1 else tv
        if tv is not None and (c.get("additive") or len(result["rows"]) <= 1 or totals.get(n) is not None):
            f = add(tv, c, f"Total {c['label'].lower()}" if len(result["rows"]) > 1 else c["label"])
            if f"{n}__delta" in cols and prev.get(n) is not None:
                f.delta = Decimal(str(tv)) - Decimal(str(prev[n]))
                f.pct = None if Decimal(str(prev[n])) == 0 else (f.delta / abs(Decimal(str(prev[n]))) * 100).quantize(Decimal("0.01"))
            elif f"{n}__delta" in cols and len(result["rows"]) == 1:
                r0 = result["rows"][0]
                f.delta = Decimal(str(r0.get(f"{n}__delta") or 0))
                f.pct = None if r0.get(f"{n}__delta_pct") is None else Decimal(str(r0[f"{n}__delta_pct"]))
            out.append(f)
    if measures and result["rows"] and dims:
        m0 = measures[0]["name"]
        ranked = sorted(result["rows"], key=lambda r: Decimal(str(r.get(m0) or 0)), reverse=True)
        picks = ranked[: min(6, len(ranked))] + ([ranked[-1]] if len(ranked) > 6 else [])
        for r in picks:
            key = " / ".join(str(r.get(d)) for d in dims)
            rank = ranked.index(r) + 1
            f = add(r.get(m0), measures[0], f"{measures[0]['label']} for {key}", row_key=key, rank=rank, rank_of=len(ranked))
            if f"{m0}__delta" in cols:
                f.delta = Decimal(str(r.get(f"{m0}__delta") or 0))
                f.pct = None if r.get(f"{m0}__delta_pct") is None else Decimal(str(r[f"{m0}__delta_pct"]))
            out.append(f)
            if len(out) >= cap:
                break
    return out[:cap]


# ---- tool implementations ------------------------------------------------------------------------------------------------------------------------
async def t_search_catalogue(st: RunState, a: dict) -> dict:
    text = str(a.get("text") or "")
    terms = match_terms(text)
    per = match_period(text)
    models = []
    for mid, m in engine.load().items():
        if m.get("bank_only") and not st.ctx.is_bank:
            continue
        score = sum(1 for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 3 and (w in mid or w in m["label"].lower()))
        if score:
            models.append((score, mid, m["label"]))
    models.sort(reverse=True)
    return {"_label": "Looking up terms in the catalogue", "glossary_matches": terms, "suggested_period": per, "models": [{"model": m, "label": l} for _, m, l in models[:5]]}


async def t_describe_model(st: RunState, a: dict) -> dict:
    d = sq.describe_model(str(a.get("name") or ""), st.ctx)
    d["_label"] = f"Reading the {d['label']} model"
    return d


async def t_lookup_values(st: RunState, a: dict) -> dict:
    async with read_session() as s:
        ctx = st.ctx
        hits = await sq.lookup_values(s, ctx, str(a.get("model")), str(a.get("dimension")), str(a.get("search") or ""))
    if st.names.strict:
        from app.ai.facts import PII_COLUMNS
        kind = PII_COLUMNS.get(str(a.get("dimension")))
        if kind:
            hits = [{"value": st.names.token(kind, str(h["value"])), "rows": h["rows"]} for h in hits]
    return {"_label": f"Finding '{a.get('search')}' in {a.get('dimension')}", "matches": hits}


def _real(st: RunState, spec: dict) -> dict:
    """The model works with name tokens; turn them back into real values before the query runs."""
    def fix(v: Any) -> Any:
        if isinstance(v, str):
            return st.names.restore(v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    out = dict(spec)
    out["filters"] = [{**f, **({"values": fix(f["values"])} if f.get("values") else {}), **({"value": fix(f["value"])} if f.get("value") is not None else {})} for f in spec.get("filters") or []]
    return out


def parse_sq(st: RunState, raw: dict) -> sq.SQ:
    try:
        return sq.SQ.model_validate(_real(st, raw))
    except ValidationError as e:
        raise AppError("VALIDATION_ERROR", "The query is not in the right shape: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:4]))


async def t_explain_query(st: RunState, a: dict) -> dict:
    q = parse_sq(st, a.get("sq") or a)
    problems = sq.validate(q, st.ctx)
    if problems:
        return {"valid": False, "problems": problems}
    probe = q.model_copy(update={"limit": 5})
    async with read_session() as s:
        res = await sq.run(s, st.ctx, probe, use_cache=False)
    cols = [c["name"] for c in res["columns"]]
    return {"_label": "Checking a query", "valid": True, "description": sq.describe(q), "row_estimate": res["row_count"], "uses_index": True, "sample": st.names.table(cols, res["rows"][:5])}


async def t_run_query(st: RunState, a: dict) -> dict:
    q = parse_sq(st, a.get("sq") or a)
    async with read_session() as s:
        res = await sq.run(s, st.ctx, q)
    res = dict(res)
    rid = await st.save_result(res, "run_query")
    facts = make_result_facts(st, res)
    await st.push_facts()
    out = shape_for_model(st, res, facts)
    out["_label"] = "Querying " + sq.describe(q)[:110]
    return out


def _result(st: RunState, rid: str) -> dict:
    r = st.results.get(rid)
    if r is None:
        raise AppError("NOT_FOUND", f"There is no result '{rid}' in this run. Use a result_id returned by run_query.")
    return r


async def _store_analysis(st: RunState, tool: str, out: dict, base: dict, money_cols: set[str] | None = None) -> dict:
    cols = out["columns"]
    money = money_cols or set()
    res = {"kind": "analysis", "tool": tool, "sq": base.get("sq"), "sq_hash": base.get("sq_hash"), "scope_hash": base.get("scope_hash"), "description": f"{tool.replace('_', ' ').title()} of: {base.get('description') or ''}".strip(),
           "columns": [{"name": c, "label": c.replace("_", " ").title(), "kind": "dimension" if i == 0 else "measure", "money": c in money} for i, c in enumerate(cols)], "rows": out["rows"], "row_count": len(out["rows"]), "totals": {}, "range": base.get("range"), "as_of": base.get("as_of")}
    rid = await st.save_result(res, tool)
    await st.push_facts()
    return {"result_id": rid, "table": {"columns": cols, "rows": st.names.table(cols, out["rows"][:50])}, "facts": [f.for_model() for f in out.get("facts", [])]}


async def t_analyse(st: RunState, a: dict) -> dict:
    tool = str(a.get("tool") or "")
    p = a.get("params") or {k: v for k, v in a.items() if k != "tool"}
    fs = st.facts
    try:
        if tool == "explain_change":
            return await _explain(st, p)
        if tool == "cash_waterfall":
            return await _waterfall(st, p)
        if tool == "rate":
            n, d = fs.get(str(p.get("numerator_fact"))), fs.get(str(p.get("denominator_fact")))
            if not n or not d:
                raise at.AnalysisError("Give numerator_fact and denominator_fact (fact IDs from earlier results).")
            out = at.rate(n.value, d.value, fs, str(p.get("label") or "Rate"))
            return {"_label": "Calculating a rate", **await _store_analysis(st, tool, out, {})}
        res = _result(st, str(p.get("result_id")))
        base = res
        if tool == "compare_periods":
            out = at.compare_periods(res, str(p["measure"]), fs, p.get("by"))
        elif tool == "top_movers":
            out = at.top_movers(res, str(p["measure"]), str(p["by"]), fs, int(p.get("n", 5)))
        elif tool == "detect_anomalies":
            out = at.detect_anomalies(res, str(p["x"]), str(p["y"]), fs)
        elif tool == "trend":
            out = at.trend(res, str(p["x"]), str(p["y"]), fs)
        elif tool == "forecast":
            out = at.forecast(res, str(p["x"]), str(p["y"]), fs, int(p.get("horizon", 13)))
        elif tool == "concentration":
            out = at.concentration(res, str(p["measure"]), str(p["by"]), fs, int(p.get("top_n", 5)))
        elif tool == "target_check":
            out = at.target_check(res, str(p["actual"]), str(p["target"]), str(p["by"]), fs)
        elif tool == "cohort_compare":
            out = at.cohort_compare(res, str(p["measure"]), str(p["by"]), str(st.names.restore(str(p["who"]))), fs)
        else:
            return {"error": f"There is no analysis called '{tool}'. Tools: compare_periods, explain_change, top_movers, detect_anomalies, trend, forecast, concentration, target_check, cash_waterfall, cohort_compare, rate."}
    except KeyError as e:
        return {"error": f"Missing parameter {e}."}
    except at.AnalysisError as e:
        return {"error": str(e)}
    money = {c["name"] for c in res["columns"] if c.get("money")} | ({"change", "now", "before", "value", "actual", "target", "shortfall"} if any(c.get("money") for c in res["columns"]) else set())
    out_t = await _store_analysis(st, tool, out, base, money)
    extra = {k: v for k, v in out.items() if k in ("reconciles", "reconciliation", "total_fact", "label", "significant", "method", "expected_range", "confidence", "count_fact", "summary", "up", "down")}
    return {"_label": {"explain_change": "Breaking the change down", "detect_anomalies": "Looking for unusual values", "target_check": "Checking balances against targets", "trend": "Describing the trend"}.get(tool, f"Running {tool.replace('_', ' ')}"), **out_t, **extra}


async def _explain(st: RunState, p: dict) -> dict:
    """Driver breakdown. Give a base `sq` (a measure with a date range) and `by`: a dimension or a list. The query is run with the comparison added, once per dimension."""
    base = parse_sq(st, p["sq"])
    if not (base.time and base.time.range):
        raise at.AnalysisError("explain_change needs a date range in the query's 'time'.")
    measure = (p.get("measure") or base.measures[0])
    dims = p.get("by") if isinstance(p.get("by"), list) else [p.get("by")]
    out_all = []
    for d in dims[:3]:
        q = base.model_copy(update={"dimensions": [d], "compare": sq.Compare(to="previous_period"), "measures": [measure], "limit": 500, "sort": []})
        async with read_session() as s:
            res = dict(await sq.run(s, st.ctx, q))
        await st.save_result(res, "explain_change")
        out = at.explain_change(res, measure, d, st.facts)
        out["dimension"] = d
        t = await _store_analysis(st, "explain_change", out, res, {"change"})
        st.results[t["result_id"]].update({"reconciles": out["reconciles"], "reconciliation": out["reconciliation"]})
        out_all.append({"dimension": d, "result_id": t["result_id"], "reconciles": out["reconciles"], "reconciliation": out["reconciliation"], "table": t["table"], "total_fact": out["total_fact"], "facts": t["facts"]})
    return {"_label": "Breaking the change down by " + ", ".join(dims[:3]), "breakdowns": out_all, "reconciles": all(o["reconciles"] for o in out_all), "result_id": out_all[0]["result_id"] if out_all else None}


async def _waterfall(st: RunState, p: dict) -> dict:
    """Opening balance, inflows and outflows by category, closing balance for a period. Filters may use region, currency or account."""
    rng = sq.Range.model_validate(p.get("range") or {"preset": "last_30_days"})
    a, b = sq.resolve_range(rng)
    filters = [sq.Filter.model_validate(f) for f in p.get("filters") or []]
    group = str(p.get("group") or "category")
    from datetime import date as _d
    d0 = _d.fromisoformat(a) - timedelta(days=1)
    bf = [f for f in filters if f.dimension in ("region", "currency", "account")]
    async with read_session() as s:
        op = await sq.run(s, st.ctx, sq.SQ(model="balance_history", measures=["balance"], dimensions=["day"], filters=bf + [sq.Filter(dimension="balance_type", op="eq", value="015")], time=sq.TimeSpec(range=sq.Range(**{"from": d0.isoformat(), "to": b})), limit=400))
        flows = await sq.run(s, st.ctx, sq.SQ(model="transactions", measures=["debits", "credits"], dimensions=[group], filters=filters, time=sq.TimeSpec(range=rng), limit=40))
    series = sorted(op["rows"], key=lambda r: r["day"])
    if len(series) < 2:
        raise at.AnalysisError("There is no balance history for that period and scope, so a waterfall cannot be built.")
    opening, closing = series[0]["balance"], series[-1]["balance"]
    steps: list[tuple[str, Any]] = []
    for r in sorted(flows["rows"], key=lambda r: -(Decimal(str(r["credits"])) + Decimal(str(r["debits"])))):
        steps.append((f"{r[group] or 'Other'} in", Decimal(str(r["credits"]))))
        steps.append((f"{r[group] or 'Other'} out", -Decimal(str(r["debits"]))))
    steps = [s for s in steps if s[1] != 0][:12]
    ccy = _ccy(st, {"filters": [f.model_dump() for f in filters]})
    out = at.cash_waterfall(opening, steps, st.facts, ccy, actual_closing=closing, label="Cash")
    base = {"sq": None, "description": f"Cash movement {a} to {b}", "range": {"from": a, "to": b}, "as_of": None}
    t = await _store_analysis(st, "cash_waterfall", out, base, {"amount"})
    return {"_label": "Building the cash waterfall", **t, "sums_exactly": out["sums_exactly"], "closing": out["closing"]}


async def t_get_context(st: RunState, a: dict) -> dict:
    u = st.ctx.user
    return {"_label": "Reading the current screen", "today": clock.today().isoformat(), "user": {"name": st.names.token("USER", u.display_name) if st.names.strict else u.display_name, "type": u.user_type},
            "company_base_currency": (st.ctx.company.base_currency if st.ctx.company else "USD"), "selected": st.context.get("selected"), "filters": st.context.get("filters"), "current": st.context.get("current")}


async def t_ask_user(st: RunState, a: dict) -> dict:
    ans = await ask_user(st, str(a.get("question") or "Which one do you mean?"), [str(o) for o in (a.get("options") or [])][:6])
    return {"_label": "Waiting for your answer", "answer": ans}


async def t_set_plan(st: RunState, a: dict) -> dict:
    steps = [{"id": str(s.get("id") or i + 1), "label": str(s.get("label") or s.get("purpose") or "Step"), "status": "waiting"} for i, s in enumerate(a.get("steps") or [])][:10]
    if steps:
        steps[0]["status"] = "active"
    st.plan = steps
    await st.emit("plan.updated", {"steps": steps})
    return {"_label": "Planning", "ok": True}


async def t_report_progress(st: RunState, a: dict) -> dict:
    sid, status = str(a.get("step_id")), str(a.get("status") or "done")
    for s in st.plan:
        if s["id"] == sid:
            s["status"] = status
            if a.get("note"):
                s["note"] = str(a["note"])[:160]
    if status == "done":
        nxt = next((s for s in st.plan if s["status"] == "waiting"), None)
        if nxt:
            nxt["status"] = "active"
    await st.emit("plan.updated", {"steps": st.plan})
    return {"_label": "Updating the plan", "ok": True}


SQ_SCHEMA = {"type": "object", "description": "A Semantic Query. Example: {model:'transactions', measures:['debits'], dimensions:['entity'], time:{grain:'day', range:{preset:'last_30_days'}}, filters:[{dimension:'region', op:'in', values:['APAC']}], compare:{to:'previous_period'}, sort:[{by:'debits', dir:'desc'}], limit:20}",
             "properties": {"model": {"type": "string"}, "measures": {"type": "array", "items": {"type": "string"}}, "dimensions": {"type": "array", "items": {"type": "string"}}, "time": {"type": "object"}, "filters": {"type": "array", "items": {"type": "object"}},
                            "compare": {"type": "object"}, "sort": {"type": "array", "items": {"type": "object"}}, "limit": {"type": "integer"}}, "required": ["model", "measures"]}


def common_tools() -> list[ToolDef]:
    return [
        ToolDef("search_catalogue", "Find models, measures, dimensions and business terms (with default filters) for words in the request. Call this first.", {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, t_search_catalogue),
        ToolDef("describe_model", "Full detail of one data model: measures, dimensions, whether each measure is additive.", {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}, t_describe_model),
        ToolDef("lookup_values", "Resolve a name the user typed (for example an entity or payee) to real values with row counts.", {"type": "object", "properties": {"model": {"type": "string"}, "dimension": {"type": "string"}, "search": {"type": "string"}}, "required": ["model", "dimension", "search"]}, t_lookup_values),
        ToolDef("explain_query", "Validate a query and see a 5-row sample and row estimate without running it in full.", {"type": "object", "properties": {"sq": SQ_SCHEMA}, "required": ["sq"]}, t_explain_query),
        ToolDef("run_query", "Run a Semantic Query. Returns a result_id, rows (max 50), summary statistics and facts (numbers you may cite as {{F#}} tokens).", {"type": "object", "properties": {"sq": SQ_SCHEMA}, "required": ["sq"]}, t_run_query),
        ToolDef("analyse", "Run a deterministic analysis. tool is one of: explain_change {sq, by:[dims]} (driver breakdown of a change), compare_periods {result_id, measure, by}, top_movers {result_id, measure, by, n}, detect_anomalies {result_id, x, y}, trend {result_id, x, y}, forecast {result_id, x, y, horizon}, concentration {result_id, measure, by}, target_check {result_id, actual, target, by}, cash_waterfall {range, filters}, cohort_compare {result_id, measure, by, who}, rate {numerator_fact, denominator_fact}.",
                {"type": "object", "properties": {"tool": {"type": "string"}, "params": {"type": "object"}}, "required": ["tool", "params"]}, t_analyse),
        ToolDef("get_context", "Today's date, the user's base currency and what is selected on screen.", {"type": "object", "properties": {}}, t_get_context),
        ToolDef("ask_user", "Ask the user ONE question when the request is ambiguous in a way that changes the answer. Give real options.", {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}, "required": ["question"]}, t_ask_user),
        ToolDef("set_plan", "Show the user a short plan: the steps you will take.", {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "label": {"type": "string"}}, "required": ["label"]}}}, "required": ["steps"]}, t_set_plan),
        ToolDef("report_progress", "Tick a step in the plan.", {"type": "object", "properties": {"step_id": {"type": "string"}, "status": {"type": "string"}, "note": {"type": "string"}}, "required": ["step_id", "status"]}, t_report_progress),
    ]
