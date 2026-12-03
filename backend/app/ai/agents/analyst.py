"""Report Analyst (spec 10): a question or a report request in, a Brief out. The planner picks facts and results; the writer (or a template) writes the words; every sentence is checked against facts."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.ai import chart_rules, config, sq
from app.ai.agents import common
from app.ai.facts import Fact
from app.ai.gateway import BudgetExceeded, LLMError
from app.ai.offline import OfflineProvider
from app.ai.prompts import load, system_for
from app.ai.runtime import RunState, ToolDef, agent_loop, make_gateway
from app.ai.schemas import Block, Brief, BriefOutline, ChartSpec, CriticVerdict, Finding, Section
from app.ai.tools import common_tools
from app.core.clock import clock
from app.models.ai import AiBrief
from app.core.db import write_session
from app.core.types import uuid7

AGENT = "report_analyst"


def _tools(holder: dict) -> list[ToolDef]:
    async def submit(st: RunState, a: dict) -> dict:
        raw = a.get("outline") or a
        if isinstance(raw, str):
            raw = json.loads(raw)
        try:
            o = BriefOutline.model_validate(raw)
        except ValidationError as e:
            return {"accepted": False, "problems": [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:6]]}
        bad = []
        for fid in ([o.headline_fact] if o.headline_fact else []) + [f for g in o.finding_facts for f in g]:
            if not st.facts.get(fid):
                bad.append(f"{fid} is not a fact returned by a tool.")
        for rid in [c.get("result_id") for c in o.charts] + [t.get("result_id") for t in o.tables] + [o.drivers_result, o.waterfall_result]:
            if rid and rid not in st.results:
                bad.append(f"Result {rid} does not exist in this run.")
        if not o.headline_fact and not o.finding_facts:
            bad.append("An outline needs a headline_fact or finding_facts.")
        if bad:
            return {"accepted": False, "problems": bad[:8]}
        holder["outline"] = o
        return {"accepted": True, "_label": "Choosing what goes in the Brief"}

    return common_tools() + [ToolDef("submit_outline", "Submit the Brief outline: fact ids and result ids only, no numbers.", {"type": "object", "properties": {"outline": {"type": "object", "description": "mode, title, restated_question, headline_fact, finding_facts [[fact ids]], charts [{result_id, chart, title}], tables [{result_id, columns, title}], drivers_result, waterfall_result, follow_ups"}}, "required": ["outline"]}, submit, final=True)]


def _clause(f: Fact) -> str:
    if f.delta is not None and f.pct is not None:
        word = "up" if f.delta > 0 else ("down" if f.delta < 0 else "flat")
        return f", {word} {common.tok(f, 'delta')} ({common.tok(f, 'pct')}) on the period before" if word != "flat" else ", unchanged on the period before"
    return ""


def template_text(st: RunState, o: BriefOutline) -> dict:
    """Words with no model (Recipes, offline, writer failure). Plain and short; every number is a token."""
    fs = st.facts
    hf = fs.get(o.headline_fact) if o.headline_fact else None
    if o.mode == "investigation" and hf is not None:
        word = "rose" if hf.sign() > 0 else ("fell" if hf.sign() < 0 else "did not change")
        headline = f"{hf.label.replace('Total change in ', '').capitalize()} {word} by {common.tok(hf)}." if hf.sign() else f"{hf.label} {word}."
    elif hf is not None:
        headline = f"{hf.label} is {common.tok(hf)}{_clause(hf)}."
    else:
        headline = o.title
    findings: list[str] = []
    for grp in o.finding_facts:
        fl = [fs.get(i) for i in grp if fs.get(i)]
        if not fl or (hf is not None and [f.id for f in fl] == [hf.id]):
            continue
        a = fl[0]
        key = a.source.get("row_key")
        if a.label.startswith("Share of the total change"):
            findings.append(f"{a.label.replace('Share of the total change from ', '')} accounts for {common.tok(a)} of the change.")
        elif len(fl) > 1 and fl[1].unit == "percent" and key:
            findings.append(f"{key} moved {common.tok(a, 'delta') if a.delta is not None else common.tok(a)}, {common.tok(fl[1])} of the total change.")
        elif " on " in a.label and a.rank is None and a.delta is None and key:
            findings.append(f"{a.label}: {common.tok(a)}, outside the usual range.")
        elif "below target" in a.label:
            findings.append(f"{common.tok(a)} accounts are below target.")
        else:
            findings.append(f"{a.label}: {common.tok(a)}{_clause(a)}.")
    return {"headline": headline, "findings": findings, "intro": None, "callout": None, "next_questions": o.follow_ups[:3]}


async def words(st: RunState, o: BriefOutline) -> tuple[dict, str]:
    base = template_text(st, o)
    if not common.writer_available(st) or st.gateway is None:
        return base, "template"
    ids = {o.headline_fact, *[f for g in o.finding_facts for f in g]} - {None}
    payload = {"question": o.restated_question, "mode": o.mode, "facts": [st.facts.get(i).for_model() for i in sorted(ids) if st.facts.get(i)], "finding_groups": o.finding_facts, "headline_fact": o.headline_fact}
    body, _ = load(f"{AGENT}/writer")
    data = await common.write_json(st, body, payload, lambda d: [d.get("headline") or "", *(d.get("findings") or []), d.get("intro") or "", d.get("callout") or "", *(d.get("next_questions") or [])])
    if not data:
        return base, "template"
    data["findings"] = [f for f in (data.get("findings") or []) if isinstance(f, str)][: max(len(o.finding_facts), 1) + 1] or base["findings"]
    return {**base, **{k: v for k, v in data.items() if v}}, "model"


def confidence(st: RunState, o: BriefOutline, reconciles: bool | None) -> tuple[str, str]:
    """RA-12: High needs a reconciled breakdown or a single clean query; otherwise say why it is lower."""
    rows = [r.get("row_count", 0) for r in st.results.values() if r.get("kind") != "analysis"]
    reasons = []
    if reconciles is False:
        return "low", "The drivers do not add up to the total change, so treat the breakdown as indicative."
    if rows and min(rows) == 0:
        reasons.append("one of the queries returned no rows")
    if rows and max(rows) <= 2 and o.mode == "investigation":
        reasons.append("very few data points")
    if reasons:
        return "medium", "Lower confidence because " + " and ".join(reasons) + "."
    return "high", "The numbers come straight from your data and the breakdown adds up." if reconciles else "The numbers come straight from your data."


def freshness(st: RunState) -> list[str]:
    today = clock.today()
    notes, seen = [], set()
    for r in st.results.values():
        a = r.get("as_of")
        if a and a not in seen:
            seen.add(a)
            try:
                d = date.fromisoformat(str(a)[:10])
            except ValueError:
                continue
            if (today - d).days >= 2:
                notes.append(f"Data is as of {d.isoformat()}, {(today - d).days} days ago.")
    rg = next((r.get("range") for r in st.results.values() if r.get("range")), None)
    if rg and rg.get("to") and rg["to"] >= today.isoformat():
        notes.append("The period includes today, so figures may still change.")
    return notes[:3]


def scope_text(st: RunState) -> str:
    c = st.ctx.company
    return (c.name if c else "All your companies")


def blocks_for(st: RunState, o: BriefOutline) -> list[Section]:
    secs: list[Section] = []
    r = st.results.get(o.drivers_result) if o.drivers_result else None
    if r and r.get("rows") and all("change" in x for x in r["rows"]):        # a model may point at a plain query; only an explain result has drivers
        rows = [{"label": str(x.get(r["columns"][0]["name"])), "change": x["change"], "share_pct": x.get("share_pct"), "fact": x.get("fact"), "share_fact": x.get("share_fact")} for x in r["rows"]]
        secs.append(Section(heading="What drove it", blocks=[Block(id="b_drivers", type="driver_bars", title="What drove the change", data={"rows": rows, "dimension": r["columns"][0]["name"], "result_id": o.drivers_result, "total_fact": o.headline_fact, "reconciles": r.get("reconciles"), "reconciliation": r.get("reconciliation")}, result_id=o.drivers_result)]))
    if o.waterfall_result and o.waterfall_result in st.results:
        r = st.results[o.waterfall_result]
        secs.append(Section(heading="Where the cash went", blocks=[Block(id="b_wf", type="waterfall", title="Cash movement", result_id=o.waterfall_result, data={"rows": r["rows"]})]))
    ev: list[Block] = []
    for i, c in enumerate(o.charts[:3]):
        r = st.results.get(c.get("result_id"))
        if not r:
            continue
        try:
            spec = ChartSpec.model_validate(c["chart"]) if c.get("chart") else chart_rules.infer(r)
        except ValidationError:
            spec = chart_rules.infer(r)
        spec, _ = chart_rules.fit(spec, r)
        ev.append(Block(id=f"b_chart{i}", type="chart", title=c.get("title") or r.get("description"), result_id=c["result_id"], chart=spec))
    for i, t in enumerate(o.tables[:3]):
        r = st.results.get(t.get("result_id"))
        if not r or (o.drivers_result and t.get("result_id") == o.drivers_result):
            continue
        cols = t.get("columns") or [c["name"] for c in r["columns"] if not c["name"].endswith("__prev")][:6]
        ev.append(Block(id=f"b_table{i}", type="table", title=t.get("title") or r.get("description"), result_id=t["result_id"], columns=[c for c in cols if c in {x['name'] for x in r['columns']}]))
    if ev:
        secs.append(Section(heading="The evidence" if o.mode == "investigation" else "Details", blocks=ev))
    return secs


def results_payload(st: RunState, brief: Brief) -> dict:
    ids = {b.result_id for s in brief.sections for b in s.blocks if b.result_id}
    return {rid: common.result_payload(st.results[rid], 200) for rid in ids if rid in st.results}


async def run(st: RunState, text: str, kind: str = "message", emit: bool = True) -> dict:
    if emit:
        await st.emit("run.started", {"agent": AGENT, "kind": kind})
    offline = OfflineProvider(AGENT, text, st.context)
    if st.gateway is None:
        make_gateway(st, offline, cassette="analyst")
    else:
        st.gateway.offline = offline
    versions: dict = {}
    holder: dict = {}
    await _catalogue_match(st, text)
    try:
        if st.template_only:
            raise LLMError("template only")
        system = system_for(AGENT, "planner", sq.catalogue_summary(st.ctx), versions)
        sel = st.context.get("selected")
        user = f"Question: {text}" + (f"\n\nOn screen the user selected: {json.dumps(sel)[:600]}" if sel else "") + (f"\nRestrict to: {json.dumps(st.context.get('filters'))[:400]}" if st.context.get("filters") else "")
        await agent_loop(st, system, user, _tools(holder), history=st.context.get("history"))
    except BudgetExceeded as e:
        st.basic_mode = True
        await st.emit("notice", {"kind": "budget", "text": e.message})
    except LLMError as e:
        st.basic_mode = not st.template_only
        if not st.template_only:
            await st.emit("notice", {"kind": "model_unavailable", "text": "The assistant model is not answering, so I used the standard analysis. " + (getattr(e, "message", "") or "")})
    o: BriefOutline | None = holder.get("outline")
    if o is None:
        st.basic_mode = True
        o = await _basic_outline(st, text)
    if o is None:
        await st.emit("notice", {"kind": "failed", "text": "I could not find data to answer that. Try naming a measure, such as payments, balances or returns, and a period."})
        return {"summary": "No answer."}
    txt, by = await words(st, o)
    recon = next((r.get("reconciliation") for r in st.results.values() if r.get("reconciliation")), None)
    reconciles = None
    if o.drivers_result and o.drivers_result in st.results:
        reconciles = st.results[o.drivers_result].get("reconciles")
    conf, why = confidence(st, o, reconciles)
    await st.push_facts()
    fid = o.headline_fact
    sections = blocks_for(st, o)
    findings = [Finding(text=t, confidence=conf, confidence_reason=None) for t in txt["findings"]]
    brief = Brief(title=o.title, question=o.restated_question, mode=o.mode, scope=scope_text(st), as_of=(next((r.get("as_of") for r in st.results.values() if r.get("as_of")), None) or clock.today().isoformat()), headline=txt["headline"], headline_fact=fid,
                  key_findings=findings, sections=sections, next_questions=txt.get("next_questions") or o.follow_ups, method=[r.get("description") for r in st.results.values() if r.get("kind") != "analysis" and r.get("description")][:6],
                  freshness_notes=freshness(st), reconciliation=recon)
    if txt.get("intro"):
        sections.insert(0, Section(heading="", blocks=[Block(id="b_intro", type="text", text=txt["intro"])]))
    if txt.get("callout"):
        sections.insert(0, Section(heading="", blocks=[Block(id="b_callout", type="callout", tone="warning", text=txt["callout"])]))
    issues: list[dict] = []
    if common.writer_available(st) and st.gateway is not None:
        body, _ = load(f"{AGENT}/critic")
        try:
            v, _ = await st.gateway.structured("critic", [{"role": "system", "content": body}, {"role": "user", "content": json.dumps({"question": o.restated_question, "headline": brief.headline, "findings": [f.text for f in findings]})}], CriticVerdict, "verdict")
            issues = [i.model_dump() for i in v.issues] if v else []
        except LLMError:
            pass
    bid = uuid7()
    payload = brief.model_dump(exclude_none=True)
    async with write_session() as s:
        s.add(AiBrief(id=bid, session_id=st.session_id, owner_id=st.user_id, company_id=st.company_id, run_id=st.run_id, title=brief.title[:200], brief_json=payload, facts_snapshot_json={k: f.public() for k, f in st.facts.facts.items()}))
    if not emit:
        return {"summary": st.facts.render(brief.headline, st.names), "brief_id": bid, "confidence": conf, "brief": payload, "confidence_reason": why}
    await st.emit("brief.ready", {"brief_id": bid, "brief": payload, "confidence": {"level": conf, "reason": why}, "text_by": by, "results": results_payload(st, brief), "issues": issues, "prompt_versions": versions})
    return {"summary": st.facts.render(brief.headline, st.names), "brief_id": bid, "confidence": conf}


async def _basic_outline(st: RunState, text: str) -> BriefOutline | None:
    """RT-13: no model reply. Run the same scripted plan the offline provider uses, directly, so the user still gets numbers."""
    from app.ai.offline import analyst_outline, analyst_plan
    from app.ai.tools import t_analyse, t_run_query
    plan = analyst_plan(text, st.context)
    calls, results = [], []
    try:
        for q in plan["queries"]:
            results.append(await t_run_query(st, {"sq": q["sq"]}))
            calls.append({"key": q["key"]})
        for a in plan["analyses"]:
            p = dict(a["params"])
            if "result" in p:
                keyed = {c["key"]: r for c, r in zip(calls, results) if c.get("key")}
                r = keyed.get(p.pop("result"))
                if not r:
                    continue
                p["result_id"] = r["result_id"]
            results.append(await t_analyse(st, {"tool": a["tool"], "params": p}))
            calls.append({"tool": a["tool"]})
        return BriefOutline.model_validate({k: v for k, v in analyst_outline(plan, calls, results).items() if k in BriefOutline.model_fields})
    except Exception:  # noqa: BLE001
        return None


async def _catalogue_match(st: RunState, text: str) -> None:
    """RA-02: if the user named a standard report, offer it first. It does not replace the answer."""
    try:
        from app.reports import runner
        low = text.lower()
        best = None
        for r in runner.visible(st.ctx):
            name = r["name"].lower()
            words_ = [w for w in re.findall(r"[a-z]+", name) if len(w) > 3]
            if name in low or (len(words_) >= 2 and all(w in low for w in words_[:3])):
                best = r
                break
        if best:
            await st.emit("catalogue.match", {"report_id": best["id"], "name": best["name"], "text": f"There is a standard report for this: {best['name']}."})
    except Exception:  # noqa: BLE001
        return


# ---- packs (spec 10.6) ------------------------------------------------------------------------------------------------------------------------------
def packs() -> dict[str, dict]:
    import yaml
    from pathlib import Path
    out = {}
    for f in sorted((Path(__file__).parent.parent / "packs").glob("*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        out[d["id"]] = d
    return out


async def run_pack(st: RunState, pack_id: str, period: str | None = None) -> dict:
    """Each section is its own small analysis in the same session (facts keep counting up); the Brief is their sections joined under the pack headings."""
    pk = packs().get(pack_id)
    if pk is None:
        raise ValueError("There is no pack with that id.")
    await st.emit("run.started", {"agent": AGENT, "kind": "pack", "pack": pk["name"]})
    st.context = {**st.context, "preset": period or pk.get("default_period")}
    plan = [{"id": str(i + 1), "label": s["heading"], "status": "waiting"} for i, s in enumerate(pk["sections"])]
    st.plan = plan
    await st.emit("plan.updated", {"steps": plan})
    secs: list[Section] = []
    findings: list[Finding] = []
    methods: list[str] = []
    fresh: list[str] = []
    head = None
    for i, s in enumerate(pk["sections"]):
        plan[i]["status"] = "active"
        await st.emit("plan.updated", {"steps": plan})
        out = await run(st, s["question"], kind="pack", emit=False)
        st.plan = plan                      # each section sets its own small plan; the pack plan is the one the user sees
        if not out.get("brief"):
            plan[i]["status"] = "failed"
            continue
        b = Brief.model_validate(out["brief"])
        head = head or b.headline
        secs.append(Section(heading=s["heading"], blocks=[Block(id=f"p{i}_h", type="text", text=b.headline), *[blk for sec in b.sections for blk in sec.blocks]]))
        findings += b.key_findings[:2]
        methods += b.method
        fresh += b.freshness_notes
        plan[i]["status"] = "done"
    await st.emit("plan.updated", {"steps": plan})
    brief = Brief(title=pk["name"], question=pk["description"], mode="pack", scope=scope_text(st), as_of=clock.today().isoformat(), headline=head or pk["name"], key_findings=findings[:6], sections=secs,
                  next_questions=["Why did outflows change?", "Which accounts are below target?"], method=list(dict.fromkeys(methods))[:8], freshness_notes=list(dict.fromkeys(fresh))[:3])
    bid = uuid7()
    payload = brief.model_dump(exclude_none=True)
    async with write_session() as s_:
        s_.add(AiBrief(id=bid, session_id=st.session_id, owner_id=st.user_id, company_id=st.company_id, run_id=st.run_id, title=brief.title[:200], brief_json=payload, facts_snapshot_json={k: f.public() for k, f in st.facts.facts.items()}))
    await st.emit("brief.ready", {"brief_id": bid, "brief": payload, "confidence": {"level": "high", "reason": "Each section comes straight from your data."}, "text_by": "model" if common.writer_available(st) else "template", "results": results_payload(st, brief), "issues": []})
    return {"summary": brief.title + " is ready.", "brief_id": bid}
