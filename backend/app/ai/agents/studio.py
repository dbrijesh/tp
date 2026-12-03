"""Dashboard Studio (spec 6, 7, 9): from words, a sketch or an existing dashboard to a DashSpec; widgets run through the same semantic layer; captions come from facts."""
from __future__ import annotations

import asyncio
import base64
import json
import re
from typing import Any

from pydantic import ValidationError

from app.ai import config, sq
from app.ai.agents import common
from app.ai.gateway import BudgetExceeded, LLMError
from app.ai.offline import OfflineProvider, studio_spec
from app.ai.prompts import load, system_for
from app.ai.runtime import RunState, ToolDef, agent_loop, make_gateway
from app.ai.schemas import CriticVerdict, DashSpec, LayoutReading
from app.ai.tools import common_tools, parse_sq

AGENT = "dashboard_studio"


def _fix_names(st: RunState, raw: dict) -> dict:
    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return st.names.restore(v) if isinstance(v, str) else v
    return walk(raw)


def check_spec(st: RunState, spec: DashSpec) -> list[str]:
    """Problems the planner must fix before the canvas is drawn (DS-03, DS-04)."""
    bad: list[str] = []
    ids = [w.id for w in spec.widgets]
    if len(set(ids)) != len(ids):
        bad.append("Widget ids must be unique.")
    if len(spec.widgets) > 12:
        bad.append("Too many widgets; keep to 8 unless the user asked for more.")
    for w in spec.widgets:
        if w.type in ("kpi", "chart", "table") and not w.query:
            bad.append(f"{w.id}: needs a query.")
        if w.query:
            bad += [f"{w.id}: {p}" for p in sq.validate(w.query, st.ctx)]
        if w.layout.x + w.layout.w > 12:
            bad.append(f"{w.id}: layout runs past 12 columns.")
    return bad


def _tools(st: RunState, holder: dict) -> list[ToolDef]:
    async def submit(st_: RunState, a: dict) -> dict:
        raw = a.get("spec") or a
        if isinstance(raw, str):
            raw = json.loads(raw)
        try:
            spec = DashSpec.model_validate(_fix_names(st_, raw))
        except ValidationError as e:
            return {"accepted": False, "problems": [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:6]]}
        bad = check_spec(st_, spec)
        if bad:
            return {"accepted": False, "problems": bad[:8]}
        holder["spec"] = spec
        return {"accepted": True, "_label": "Designing the layout"}

    return common_tools() + [ToolDef("submit_dashboard", "Submit the finished DashSpec. If it returns problems, fix them and submit again.", {"type": "object", "properties": {"spec": {"type": "object", "description": "A DashSpec: title, subtitle, global_filters, widgets (id, type, title, purpose, query, chart, analysis, layout{x,y,w,h}), story."}}, "required": ["spec"]}, submit, final=True)]


async def materialise(st: RunState, spec: DashSpec, announce: bool = True) -> list[dict]:
    """Run every widget. Placeholders first so the canvas shows its shape at once, then each widget as its data arrives (spec 9.1)."""
    if announce:
        await st.emit("canvas.placeholders", {"title": spec.title, "subtitle": spec.subtitle, "widgets": [{"id": w.id, "type": w.type, "title": w.title, "layout": w.layout.model_dump()} for w in spec.widgets]})
    sem = asyncio.Semaphore(3)
    payloads: dict[str, dict] = {}

    async def one(w):  # noqa: ANN001
        async with sem:
            p = await common.run_widget(st, w)
            payloads[w.id] = p
            if announce:
                await st.emit("widget.ready", p)

    await asyncio.gather(*(one(w) for w in spec.widgets))
    return [payloads[w.id] for w in spec.widgets]


async def write_captions(st: RunState, spec: DashSpec, payloads: list[dict]) -> None:
    """One writer call for all captions (DS-09). Anything that fails lint keeps its template caption."""
    if not common.writer_available(st) or st.gateway is None:
        return
    items = [{"id": p["id"], "title": p["title"], "facts": [st.facts.get(i).for_model() for i in p.get("fact_ids", [])[:6] if st.facts.get(i)]} for p in payloads if p.get("fact_ids")]
    if not items:
        return
    body, _ = load(f"{AGENT}/writer")
    data = await common.write_json(st, body, {"widgets": items}, lambda d: list((d.get("captions") or {}).values()))
    if not data:
        return
    caps = data.get("captions") or {}
    for p in payloads:
        t = caps.get(p["id"])
        if t:
            p["caption"] = {"text": t, "segments": st.facts.segments(t, st.names), "by": "model"}
            await st.emit("caption.updated", {"id": p["id"], "caption": p["caption"]})


async def critique(st: RunState, spec: DashSpec, text: str) -> list[dict]:
    if not common.writer_available(st) or st.gateway is None:
        return []
    body, _ = load(f"{AGENT}/critic")
    brief = {"request": text, "widgets": [{"id": w.id, "title": w.title, "purpose": w.purpose, "mark": (w.chart.mark if w.chart else w.type)} for w in spec.widgets]}
    try:
        v, _ = await st.gateway.structured("critic", [{"role": "system", "content": body}, {"role": "user", "content": json.dumps(brief)}], CriticVerdict, "verdict")
    except LLMError:
        return []
    return [i.model_dump() for i in v.issues] if v else []


async def _read_sketch(st: RunState, image: bytes, mime: str) -> LayoutReading | None:
    """DS-14: a vision model reads regions only. Offline it returns the demo regions."""
    body, _ = load(f"{AGENT}/vision")
    b64 = base64.b64encode(image).decode()
    msgs = [{"role": "system", "content": body}, {"role": "user", "content": [{"type": "text", "text": "Read this sketch."}, {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]}]
    r, _ = await st.gateway.structured("vision", msgs, LayoutReading, "layout")
    return r


def spec_from_layout(reading: LayoutReading, hint: str = "") -> dict:
    """Map each region label to the glossary (DS-14): the words the user wrote on the sketch drive the widgets; positions are kept."""
    words = ", ".join(r.label for r in reading.regions)
    spec = studio_spec(words + (" " + hint if hint else ""))
    spec["title"] = reading.title or spec["title"]
    return spec


async def run(st: RunState, text: str, kind: str = "message", image: tuple[bytes, str] | None = None) -> dict:
    """Entry point for a Studio run. Returns the outcome summary. Emits events as it goes."""
    await st.emit("run.started", {"agent": AGENT, "kind": kind})
    offline = OfflineProvider(AGENT, text, st.context)
    gw = make_gateway(st, offline, cassette="studio")
    versions: dict = {}
    spec: DashSpec | None = None
    reading_note = None
    if image is not None:
        await st.emit("plan.updated", {"steps": [{"id": "1", "label": "Read the sketch", "status": "active"}, {"id": "2", "label": "Match each region to your data", "status": "waiting"}, {"id": "3", "label": "Build the dashboard", "status": "waiting"}]})
        try:
            reading = await _read_sketch(st, image[0], image[1])
        except LLMError:
            reading = None
        if reading:
            reading_note = [r.model_dump() for r in reading.regions]
            await st.emit("sketch.read", {"regions": reading_note})
            text = f"{text} {', '.join(r.label for r in reading.regions)}".strip()
            offline = OfflineProvider(AGENT, text, st.context)
            gw.offline = offline
    holder: dict = {}
    try:
        system = system_for("dashboard_studio", "planner", sq.catalogue_summary(st.ctx), versions)
        cur = st.context.get("current")
        user = f"Request: {text}" + (f"\n\nCurrent dashboard (modify it): {json.dumps(cur)[:6000]}\nSelected widget: {(st.context.get('selected') or {}).get('widget')}" if cur else "")
        await agent_loop(st, system, user, _tools(st, holder))
        spec = holder.get("spec")
    except BudgetExceeded as e:
        st.basic_mode = True
        await st.emit("notice", {"kind": "budget", "text": e.message})
    except LLMError as e:
        st.basic_mode = True
        await st.emit("notice", {"kind": "model_unavailable", "text": "The assistant model is not answering, so I built this from the catalogue instead. " + (getattr(e, "message", "") or "")})
    if spec is None:                                                                                                         # RT-13: still deliver something useful
        st.basic_mode = True
        try:
            spec = DashSpec.model_validate(studio_spec(text, st.context))
        except ValidationError as e:
            await st.emit("notice", {"kind": "failed", "text": "I could not build a dashboard from that. Try naming what you want to see, for example cash by entity."})
            return {"summary": "No dashboard built.", "error": str(e)[:200]}
    payloads = await materialise(st, spec)
    await write_captions(st, spec, payloads)
    issues = await critique(st, spec, text)
    final = spec.model_dump(exclude_none=True)
    for w, p in zip(final["widgets"], payloads):
        w["caption"] = (p.get("caption") or {}).get("text")
        w["caption_template"] = p.get("caption_template_kind")
        if p.get("chart"):
            w["chart"] = p["chart"]
    if not final.get("story"):
        final["story"] = default_story(final, payloads, st)
    done = sum(1 for p in payloads if not p.get("error"))
    await st.emit("dashboard.ready", {"spec": final, "issues": issues, "sketch": reading_note, "prompt_versions": versions, "failed": [p["id"] for p in payloads if p.get("error")]})
    return {"summary": f"Built '{spec.title}' with {done} of {len(payloads)} widgets.", "spec": final, "versions": versions}


def default_story(spec: dict, payloads: list[dict], st: RunState) -> list[dict]:
    """Story mode (spec 8): KPIs together, then each chart with its caption; the last step is what to look at next. Numbers stay as fact tokens."""
    steps = []
    kp = [p for p in payloads if p["type"] == "kpi" and p.get("fact_ids")]
    if kp:
        steps.append({"widget": kp[0]["id"], "note": "Where cash stands today. " + " ".join(f"{p['title']} {{{{{p['fact_ids'][0]}}}}}." for p in kp[:3]), "highlight": None})
    for p in payloads:
        if p["type"] == "kpi" or p.get("error") or not p.get("caption"):
            continue
        steps.append({"widget": p["id"], "note": p["caption"]["text"], "highlight": (p.get("anomalies") or [{}])[0].get("fact") if p.get("anomalies") else None})
    return steps[:8]


async def refresh(st: RunState, spec_dict: dict) -> dict:
    """DS-13: re-run every widget's query and rewrite the captions from templates. No model call."""
    spec = DashSpec.model_validate(spec_dict)
    payloads = await materialise(st, spec, announce=False)
    return {"widgets": payloads, "story": [{**s, "segments": st.facts.segments(s["note"], st.names)} for s in spec_dict.get("story", [])], "as_of": max((p.get("as_of") or "" for p in payloads), default="")}
