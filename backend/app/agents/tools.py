"""Agent tool registry (SPEC_ENHANCEMENTS AGT-P02). Typed functions over the service layer, each tagged `read` or `propose`.
There are no write tools: a `propose` tool only describes a change (it returns a ProposalDraft), and nothing is saved until the owner accepts it."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx
from app.core.errors import AppError
from app.domain.assistant import tools as T
from app.domain.assistant.tools import ToolResult


@dataclass
class ProposalDraft:
    kind: str
    summary: str
    payload: dict
    confidence: int = 60
    evidence: list[dict] = field(default_factory=list)
    diff: dict = field(default_factory=dict)


@dataclass
class AgentTool:
    name: str
    kind: str  # read | propose
    perm: str | None
    description: str
    fn: Callable[[AsyncSession, Ctx, dict], Awaitable[ToolResult]]


TOOLS: dict[str, AgentTool] = {}
BANNED_WORDS = ("submit", "approve", "release", "reject", "cancel", "delete", "send", "write", "update", "grant", "revoke", "execute")


def agent_tool(name: str, kind: str, perm: str | None, description: str):  # noqa: ANN201
    assert kind in ("read", "propose"), kind
    assert not any(w in name for w in BANNED_WORDS), f"{name}: agents have read and propose tools only"

    def deco(fn):  # noqa: ANN001, ANN202
        TOOLS[name] = AgentTool(name, kind, perm, description, fn)
        return fn
    return deco


def _wrap_assistant(name: str) -> None:
    """The AGT-01 read tools already exist (SPEC AI-01..06); expose them here with the same permission."""
    t = T.TOOLS[name]

    async def fn(s: AsyncSession, ctx: Ctx, a: dict, _n: str = name) -> ToolResult:
        return await T.run_tool(s, ctx, _n, a)
    TOOLS[name] = AgentTool(name, "read", t.perm, t.description, fn)


for _n in ("total_balance", "pending_approvals", "payment_status", "positive_pay_waiting", "explain_term", "explain_hold", "unread_alerts", "decline_request"):
    _wrap_assistant(_n)


# ---- semantic layer and catalogue ----------------------------------------------------------------------------------------------------
@agent_tool("semantic_catalog", "read", "reports.run", "List the data models, dimensions and measures the user can query.")
async def semantic_catalog(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.semantic import engine

    models = [m for m in engine.describe() if ctx.is_bank or not m["bank_only"]]
    return ToolResult(f"{len(models)} data models are available.", {"models": [{"id": m["id"], "label": m["label"], "measures": [x["name"] for x in m["measures"]],
                                                                               "dimensions": [x["name"] for x in m["dimensions"]]} for m in models]})


@agent_tool("semantic_query", "read", "reports.run", "Run a query against the semantic layer. Row scope and account access are applied by the engine.")
async def semantic_query(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.semantic import engine

    if not a.get("model"):
        raise AppError("VALIDATION_ERROR", "Say which data model to query.")
    res = await engine.query(s, ctx, a["model"], a.get("dimensions"), a.get("measures"), a.get("filters"), a.get("date_from"), a.get("date_to"), a.get("sort"), bool(a.get("desc", True)),
                             min(int(a.get("limit", 100)), 200))
    n = len(res["rows"])
    return ToolResult(f"{n} row{'s' if n != 1 else ''} from {a['model']}.", {"spec": {k: a.get(k) for k in ("model", "dimensions", "measures", "filters", "date_from", "date_to")}, **res},
                      [{"kind": "semantic", "id": a["model"], "label": f"Data model {a['model']}", "link": f"/reports?model={a['model']}"}])


@agent_tool("report_search", "read", "reports.run", "Find reports in the catalogue by words in their name or purpose.")
async def report_search(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.reports import runner

    words = [w for w in (a.get("q") or "").lower().split() if len(w) > 2]
    hits = []
    for r in runner.visible(ctx):
        blob = f"{r.get('name', '')} {r.get('purpose', '')} {r.get('description', '')}".lower()
        score = sum(w in blob for w in words)
        if score:
            hits.append((score, r))
    hits.sort(key=lambda x: (-x[0], x[1]["id"]))
    top = [{"id": r["id"], "name": r.get("name")} for _s, r in hits[:5]]
    return ToolResult(f"{len(top)} matching report{'s' if len(top) != 1 else ''}.", {"reports": top}, [{"kind": "report", "id": r["id"], "label": r["name"], "link": f"/reports/{r['id']}"} for r in top])


# ---- propose tools ------------------------------------------------------------------------------------------------------------------------
@agent_tool("propose_transfer", "propose", "transfers.internal.initiate", "Describe a draft transfer between the user's own accounts. Nothing is saved until the user accepts.")
async def propose_transfer(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from decimal import Decimal

    frm, to = await T._find_account(s, ctx, a["from_account"]), await T._find_account(s, ctx, a["to_account"])
    if frm is None or to is None:
        miss = a["from_account"] if frm is None else a["to_account"]
        return ToolResult(f"I could not match '{miss}' to one of your accounts. Use the account's nickname, for example 'Operating' or 'Payroll'.", {"proposed": False})
    if frm.id == to.id:
        return ToolResult("The from and to accounts are the same. Tell me two different accounts.", {"proposed": False})
    if frm.currency != to.currency:
        return ToolResult(f"{T._label(frm)} is in {frm.currency} and {T._label(to)} is in {to.currency}. I can only draft same-currency transfers.", {"proposed": False})
    amt = Decimal(str(a["amount"]))
    body = {"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": frm.id, "credit_account_id": to.id, "amount": str(amt),
            "remittance_text": "Drafted by the Treasury Assistant", "entry_mode": "ai_draft", **({"value_date": a["date"]} if a.get("date") else {})}
    d = ProposalDraft("transfer_draft", f"Transfer {amt:,.2f} {frm.currency} from {T._label(frm)} to {T._label(to)}", body, 80,
                      [{"kind": "account", "id": frm.id, "label": T._label(frm), "link": f"/accounts/{frm.id}"}, {"kind": "account", "id": to.id, "label": T._label(to), "link": f"/accounts/{to.id}"}],
                      {"debit": T._label(frm), "credit": T._label(to), "amount": f"{amt:,.2f}", "currency": frm.currency})
    return ToolResult(f"I can draft a transfer of {amt:,.2f} {frm.currency} from {T._label(frm)} to {T._label(to)}. Accept the proposal to create the draft; you still submit it yourself.",
                      {"proposed": True, "amount": f"{amt:,.2f}", "currency": frm.currency}, d.evidence, draft={"proposal": d})


# ---- analytics tools (phase 23). All figures are computed here, from semantic-layer rows, so agents only repeat them ----------------------
def _dec(v) -> "Decimal":  # noqa: ANN001, F821
    from decimal import Decimal

    return Decimal(str(v or 0))


@agent_tool("metric_baseline", "read", "reports.run", "Compare the latest period of a measure with its usual level (rolling median and MAD) and say if it is unusual.")
async def metric_baseline(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    import statistics
    from datetime import timedelta
    from decimal import Decimal

    from app.core.clock import clock
    from app.semantic import engine

    model, measure, grain = a["model"], a["measure"], a.get("grain", "day")
    look, k = int(a.get("lookback", 8)), Decimal(str(a.get("k", 3)))
    days = look * (7 if grain == "week" else 1) + 1
    res = await engine.query(s, ctx, model, [grain], [measure], a.get("filters"), (clock.today() - timedelta(days=days)).isoformat(), clock.today().isoformat(), grain, False, 400)
    vals = [_dec(r[measure]) for r in res["rows"]]
    if len(vals) < 4:
        return ToolResult(f"Not enough history yet to say what is usual for {measure} (found {len(vals)} periods).", {"flagged": False, "periods": len(vals), "enough": False})
    latest, hist = vals[-1], vals[:-1]
    med = Decimal(str(statistics.median(hist)))
    mad = Decimal(str(statistics.median([abs(x - med) for x in hist])))
    dev = latest - med
    pct = (dev / med * 100).quantize(Decimal("1")) if med else Decimal(0)
    thr = k * Decimal("1.4826") * mad if mad else abs(med) * Decimal("0.4")
    flagged = abs(dev) > thr and abs(dev) > 0
    word = "above" if dev > 0 else "below"
    txt = (f"The latest {grain} is {latest:,.2f}, {abs(pct)}% {word} the usual {med:,.2f} (median of the previous {len(hist)})." if flagged
           else f"The latest {grain} is {latest:,.2f}, in line with the usual {med:,.2f}.")
    return ToolResult(txt, {"flagged": bool(flagged), "latest": format(latest, "f"), "median": format(med, "f"), "mad": format(mad, "f"), "deviation_pct": str(pct), "periods": len(vals), "enough": True,
                            "last_period": res["rows"][-1].get(grain)}, [{"kind": "semantic", "id": model, "label": f"Data model {model}", "link": f"/reports?model={model}"}])


@agent_tool("explain_change", "read", "reports.run", "Break the change in a measure between two periods into its top drivers by dimension (AIR-14).")
async def explain_change(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.semantic import engine

    model, measure = a["model"], a["measure"]
    m = engine.load().get(model)
    if m is None or measure not in m["measures"]:
        raise AppError("VALIDATION_ERROR", "Choose a data model and a measure that exist.")
    dims = [d for d in (a.get("dimensions") or []) if d in m["dimensions"]] or [d for d in ("rail", "entity", "account_name", "recipient", "currency", "status") if d in m["dimensions"]][:3]
    pa, pb = a["period_a"], a["period_b"]  # a = earlier, b = later
    out, tot = [], {}
    for p, key in ((pa, "a"), (pb, "b")):
        r = await engine.query(s, ctx, model, [], [measure], a.get("filters"), p["from"], p["to"], None, True, 1)
        tot[key] = _dec(r["rows"][0][measure]) if r["rows"] else _dec(0)
    delta = tot["b"] - tot["a"]
    for d in dims:
        ra = {r[d]: _dec(r[measure]) for r in (await engine.query(s, ctx, model, [d], [measure], a.get("filters"), pa["from"], pa["to"], None, True, 500))["rows"]}
        rb = {r[d]: _dec(r[measure]) for r in (await engine.query(s, ctx, model, [d], [measure], a.get("filters"), pb["from"], pb["to"], None, True, 500))["rows"]}
        drivers = sorted(({"member": mem or "(none)", "before": format(ra.get(mem, _dec(0)), "f"), "after": format(rb.get(mem, _dec(0)), "f"), "change": format(rb.get(mem, _dec(0)) - ra.get(mem, _dec(0)), "f")}
                          for mem in set(ra) | set(rb)), key=lambda x: -abs(_dec(x["change"])))[:3]
        out.append({"dimension": d, "label": m["dimensions"][d]["label"], "drivers": drivers})
    top = out[0]["drivers"][0] if out and out[0]["drivers"] else None
    txt = f"{m['measures'][measure]['label']} went from {tot['a']:,.2f} to {tot['b']:,.2f}, a change of {delta:,.2f}."
    if top:
        txt += f" The biggest driver by {out[0]['label'].lower()} is {top['member']}: {_dec(top['before']):,.2f} to {_dec(top['after']):,.2f}."
    return ToolResult(txt, {"before": format(tot["a"], "f"), "after": format(tot["b"], "f"), "change": format(delta, "f"), "by_dimension": out},
                      [{"kind": "semantic", "id": model, "label": f"Data model {model}", "link": f"/reports?model={model}"}])


@agent_tool("chart_render", "read", "reports.run", "Check a chart spec and fill it with data under the viewer's own access.")
async def chart_render(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.agents import charts

    res = await charts.render(s, ctx, a["spec"])
    return ToolResult(f"Chart '{res['title']}' has {len(res['data']['rows'])} data rows.", {"chart": res})
