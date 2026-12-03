"""Declarative chart specs (SPEC_ENHANCEMENTS AIR-07, AIR-10, AIR-11). A spec is JSON: a semantic query, a mark type and encodings.
The frontend renders it; no generated code ever runs. This module checks a spec and fills it with data."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx
from app.core.errors import AppError
from app.semantic import engine

# mark type -> encodings it must have (AIR-10)
REQUIRED: dict[str, tuple[str, ...]] = {
    "table": ("columns",), "bar": ("x", "y"), "line": ("x", "y"), "area": ("x", "y"), "kpi": ("value",), "waterfall": ("x", "y"), "sankey": ("source", "target", "value"),
    "calendar_heatmap": ("date", "value"), "treemap": ("group", "value"), "geo_map": ("region", "value"), "bullet": ("label", "value", "target"), "gauge": ("value", "max"),
    "small_multiples": ("facet", "x", "y"), "timeline": ("label", "start", "end"), "pie": ("label", "value"),
}
PIE_MAX_SLICES = 5
LITERAL_OK = {"target", "max"}  # these may be a number instead of a field


def validate(spec: dict) -> list[str]:
    """Returns plain-language problems; empty means the spec can be drawn."""
    bad: list[str] = []
    t = spec.get("type")
    if t not in REQUIRED:
        return [f"'{t}' is not a chart type. Choose one of: {', '.join(sorted(REQUIRED))}."]
    if not (spec.get("title") or "").strip():
        bad.append("Every chart needs a title.")
    if not (spec.get("takeaway") or "").strip():
        bad.append("Every chart needs a one-line takeaway.")  # AIR-11
    if any(k in spec for k in ("3d", "depth", "code", "script", "js")):
        bad.append("3D and custom code are not allowed in a chart.")
    q = spec.get("query") or {}
    m = engine.load().get(q.get("model"))
    if m is None:
        return [*bad, f"There is no data model called '{q.get('model')}'."]
    dims, meas = q.get("dimensions") or [], q.get("measures") or []
    names = {*meas, *dims}
    for d in dims:
        if d not in m["dimensions"]:
            bad.append(f"'{d}' is not a dimension of {m['label']}.")
    for x in meas:
        if x not in m["measures"]:
            bad.append(f"'{x}' is not a measure of {m['label']}.")
    enc = spec.get("encodings") or {}
    for k in REQUIRED[t]:
        v = enc.get(k)
        if v in (None, "", []):
            bad.append(f"A {t.replace('_', ' ')} chart needs '{k}'.")
        elif k in LITERAL_OK and isinstance(v, (int, float)):
            continue
        elif k == "columns":
            bad += [f"Column '{c}' is not in the query." for c in v if c not in names]
        elif v not in names:
            bad.append(f"'{k}' points at '{v}', which is not in the query.")
    for k in ("series", "color"):
        if enc.get(k) and enc[k] not in names:
            bad.append(f"'{k}' points at '{enc[k]}', which is not in the query.")
    if len((spec.get("highlight") or [])) > 1 and isinstance(spec.get("highlight"), list):
        bad.append("Highlight one thing per chart.")  # AIR-11: one highlight colour for the thing that matters
    return bad


async def render(s: AsyncSession, ctx: Ctx, spec: dict, limit: int = 500) -> dict:
    """Validate, run the query under the viewer's own scope and return the spec with its data."""
    bad = validate(spec)
    if bad:
        raise AppError("VALIDATION_ERROR", bad[0], {"problems": bad})
    q = spec["query"]
    res = await engine.query(s, ctx, q["model"], q.get("dimensions"), q.get("measures"), q.get("filters"), q.get("date_from"), q.get("date_to"), q.get("sort"), bool(q.get("desc", True)), limit)
    if spec["type"] == "pie" and len(res["rows"]) > PIE_MAX_SLICES:
        raise AppError("VALIDATION_ERROR", f"A pie chart can have at most {PIE_MAX_SLICES} slices; this has {len(res['rows'])}. Use a bar chart.")
    return {**spec, "data": {"rows": res["rows"], "totals": res["totals"], "truncated": res["truncated"]}}
