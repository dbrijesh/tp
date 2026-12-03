"""What both agents share: turning a query result into something the browser draws, deterministic captions that refresh without a model, and the writer's lint-and-repair loop."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from app.ai import analysis as at
from app.ai import chart_rules, config, sq
from app.ai.facts import Fact, check_claims, lint_numbers
from app.ai.gateway import LLMError
from app.ai.runtime import RunState
from app.ai.schemas import ChartSpec, WidgetSpec
from app.ai.tools import make_result_facts, parse_sq, _waterfall
from app.core.db import read_session

ROW_CAP = 300


def display_rows(result: dict, cap: int = ROW_CAP) -> list[dict]:
    """Rows for the browser: the user's own data, real names, strings for money."""
    cols = [c["name"] for c in result["columns"]]
    return [{k: r.get(k) for k in cols if k in r} | ({"fact": r["fact"]} if r.get("fact") else {}) for r in result["rows"][:cap]]


def result_payload(result: dict, cap: int = ROW_CAP) -> dict:
    return {"result_id": result.get("result_id"), "columns": result["columns"], "rows": display_rows(result, cap), "row_count": result.get("row_count", len(result["rows"])), "truncated": len(result["rows"]) > cap,
            "description": result.get("description"), "range": result.get("range"), "prev_range": result.get("prev_range"), "as_of": result.get("as_of"), "totals": result.get("totals")}


# ---- deterministic captions (DS-09, DS-13) -------------------------------------------------------------------------------------------------------
def tok(f: Fact, mod: str | None = None) -> str:
    return "{{" + f.id + (f"|{mod}" if mod else "") + "}}"


def caption_for(w: dict, result: dict, facts: list[Fact]) -> str:
    """Same words every time from the same kind of facts, so a refresh can rewrite them with new numbers and no model."""
    if not facts:
        return ""
    totals = [f for f in facts if f.source.get("row_key") is None]
    ranked = sorted([f for f in facts if f.rank], key=lambda f: f.rank)
    lead = totals[0] if totals else None
    parts: list[str] = []
    latest = next((f for f in facts if f.label.startswith("Latest ")), None)
    if latest is not None and w.get("type") != "kpi":
        return f"Latest {tok(latest)}, {tok(latest, 'delta')} ({tok(latest, 'pct')}) since {latest.source.get('since')}." if latest.pct is not None else f"Latest {tok(latest)}."
    if w.get("type") == "kpi" and lead is not None:
        if lead.delta is not None and lead.pct is not None:
            return f"{tok(lead, 'delta')} ({tok(lead, 'pct')}) against the period before."
        return f"As at {str(lead.as_of or 'today')[:10]}."
    if w.get("analysis") == "target_check":
        n = next((f for f in facts if "below target" in f.label), None)
        if n:
            return f"{tok(n)} accounts are below their target."
    if lead is not None:
        parts.append(f"Total {tok(lead)}")
        if lead.delta is not None and lead.pct is not None:
            parts[-1] += f", {tok(lead, 'delta')} ({tok(lead, 'pct')}) on the period before"
    if ranked:
        top = ranked[0]
        key = top.source.get("row_key") or ""
        parts.append(f"{key} leads at {tok(top)}")
        if len(ranked) > 1 and top.source.get("row_key"):
            low = ranked[-1]
            if low.rank_of and low.rank == low.rank_of and low is not top:
                parts.append(f"{low.source.get('row_key')} is lowest at {tok(low)}")
    return (". ".join(parts) + ".") if parts else ""


# ---- running one widget --------------------------------------------------------------------------------------------------------------------------
async def run_widget(st: RunState, w: WidgetSpec) -> dict:
    """Execute a widget's query, make its facts, fit its chart, write its caption from a template. Returns the payload the canvas draws."""
    out: dict[str, Any] = {"id": w.id, "type": w.type, "title": w.title, "layout": w.layout.model_dump(), "purpose": w.purpose, "caption": None, "notes": [], "error": None, "existing": w.existing}
    if w.type in ("text", "existing") or not w.query:
        out["text"] = st.facts.segments(w.text or "", st.names) if w.text else None
        return out
    try:
        async with read_session() as s:
            res = dict(await sq.run(s, st.ctx, w.query))
        res["sq"] = w.query.model_dump()
        before = len(st.facts.facts)
        result_for_chart = res
        if w.analysis == "waterfall":
            wf = await _waterfall(st, {"range": (w.query.time.range.model_dump() if w.query.time and w.query.time.range else {"preset": "last_30_days"}), "filters": [f.model_dump() for f in w.query.filters], "group": "category"})
            result_for_chart = st.results[wf["result_id"]]
            facts = [f for f in st.facts.facts.values() if f.source.get("tool") == "cash_waterfall"][-8:]
        else:
            await st.save_result(res, "widget")
            facts = make_result_facts(st, res)
            if w.analysis == "target_check" and len(w.query.measures) >= 2 and w.query.dimensions:
                tc = at.target_check(res, w.query.measures[0], w.query.measures[1], w.query.dimensions[0], st.facts)
                facts = [*tc["facts"], *facts]
                out["insight_rows"] = tc["rows"][:12]
            if w.analysis == "anomalies" and w.query.time and w.query.dimensions:
                try:
                    an = at.detect_anomalies(res, w.query.dimensions[0], w.query.measures[0], st.facts)
                    facts = [*an["facts"][:3], *facts]
                    out["anomalies"] = an["rows"][:5]
                except at.AnalysisError:
                    pass
        await st.push_facts()
        del before
        spec = w.chart or chart_rules.infer(result_for_chart)
        spec, changes = chart_rules.fit(spec, result_for_chart)
        if out.get("anomalies") and spec.mark == "line":
            spec = spec.model_copy(update={"annotations": [{"x": a[w.query.dimensions[0]], "text": f"Unusual: {a['direction']} the expected range", "fact": a["fact"]} for a in out["anomalies"][:3]]})
        out.update(chart=spec.model_dump(exclude_none=True), notes=changes, result=result_payload(result_for_chart), result_id=result_for_chart.get("result_id"), description=res.get("description"), as_of=res.get("as_of"), fact_ids=[f.id for f in facts])
        out["caption_template_kind"] = w.analysis or w.type
        tmpl = caption_for({"type": w.type, "analysis": w.analysis}, res, facts)
        out["caption"] = {"text": tmpl, "segments": st.facts.segments(tmpl, st.names), "by": "template"}
    except Exception as e:  # noqa: BLE001 - one broken widget must not stop the canvas (DS-12)
        out["error"] = getattr(e, "message", None) or str(e)
    return out


# ---- writer with repair (FG-04, FG-05, RT-13) ----------------------------------------------------------------------------------------------------
def problems_in(texts: list[str], st: RunState) -> list[str]:
    bad: list[str] = []
    for t in texts:
        bad += [f"A number was typed instead of a fact token: '{n}'" for n in lint_numbers(t)]
        bad += check_claims(t, st.facts)
        import re
        for m in re.finditer(r"\{\{(F\d+)", t):
            if not st.facts.get(m.group(1)):
                bad.append(f"{m.group(1)} is not a fact from this session.")
    return bad


async def write_json(st: RunState, system: str, payload: dict, texts_of, tries: int = 2) -> dict | None:
    """Ask the writer for JSON; reject it if it has typed numbers or contradicts a fact; give it one repair turn; otherwise None and the caller uses its templates."""
    if st.gateway is None:
        return None
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": json.dumps(payload, default=str)}]
    for _ in range(tries):
        try:
            resp = await st.gateway.call("writer", msgs)
        except LLMError:
            return None
        try:
            txt = resp.text.strip()
            if txt.startswith("```"):
                txt = txt.strip("`").removeprefix("json").strip()
            data = json.loads(txt)
        except (json.JSONDecodeError, ValueError):
            msgs += [{"role": "assistant", "content": resp.text}, {"role": "user", "content": "That was not valid JSON. Return only the JSON object."}]
            continue
        bad = problems_in(texts_of(data), st)
        if not bad:
            return data
        msgs += [{"role": "assistant", "content": resp.text}, {"role": "user", "content": "Fix these problems and return the JSON again: " + "; ".join(bad[:6])}]
    return None


def writer_available(st: RunState | None = None) -> bool:
    return config.mode() != "offline" and not (st is not None and st.template_only)


def money(v: Any) -> Decimal:
    return Decimal(str(v))
