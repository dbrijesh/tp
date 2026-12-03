"""Prebuilt bank dashboards (SAM-231, SAM-238). Every tile is a semantic query under the viewer's own scope, or a computed tile from the pricing service. No tile calls a model."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import sq as sqmod
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.identity import Company
from app.models.pricing31 import UsageCounter
from app.pricing import service as pr


@lru_cache(maxsize=1)
def catalogue() -> dict[str, dict]:
    d = yaml.safe_load((Path(__file__).resolve().parent / "dashboards.yaml").read_text(encoding="utf-8"))
    return {x["id"]: x for x in d["dashboards"]}


async def _bills(s: AsyncSession, ctx: Ctx) -> list[dict]:
    """The latest month's bill for each company in the viewer's scope."""
    from app.domain.sam.foundations import staff_scope

    period = await s.scalar(select(UsageCounter.period).order_by(UsageCounter.period.desc()).limit(1))
    if not period:
        return []
    scope = staff_scope(ctx)
    cos = (await s.scalars(select(Company).where(Company.id.in_(scope) if scope is not None else Company.id.is_not(None)))).all()
    out = []
    for c in cos:
        st = await pr.statement(s, c.id, period)
        out.append({"company": c.name, "plan": st["plan_name"], "total": Decimal(st["total"]), "period": period})
    return out


async def _custom(s: AsyncSession, ctx: Ctx, name: str) -> dict:
    bills = await _bills(s, ctx)
    if name == "pricing_revenue_by_plan":
        by: dict[str, Decimal] = {}
        for b in bills:
            by[b["plan"]] = by.get(b["plan"], Decimal(0)) + b["total"]
        return {"columns": [{"name": "plan", "label": "Plan", "kind": "dimension"}, {"name": "revenue", "label": "Monthly fees", "kind": "measure", "money": True}],
                "rows": [{"plan": k, "revenue": pr.money(v)} for k, v in sorted(by.items(), key=lambda kv: -kv[1])], "description": f"Plan and usage fees for {bills[0]['period'] if bills else 'the latest month'}, from each client's plan and counted usage."}
    top = sorted(bills, key=lambda b: -b["total"])[:10]
    return {"columns": [{"name": "company", "label": "Client", "kind": "dimension"}, {"name": "plan", "label": "Plan", "kind": "dimension"}, {"name": "total", "label": "Monthly bill", "kind": "measure", "money": True}],
            "rows": [{"company": b["company"], "plan": b["plan"], "total": pr.money(b["total"])} for b in top], "description": "The ten largest monthly bills."}


async def run(s: AsyncSession, ctx: Ctx, dash_id: str) -> dict:
    d = catalogue().get(dash_id)
    if d is None:
        raise AppError("NOT_FOUND", "That dashboard does not exist.")
    tiles = []
    for t in d["tiles"]:
        try:
            if t.get("custom"):
                res = await _custom(s, ctx, t["custom"])
                src = "pricing"
            else:
                r = await sqmod.run(s, ctx, sqmod.SQ(**t["sq"]))
                res = {"columns": r["columns"], "rows": r["rows"], "description": r.get("description"), "totals": r.get("totals")}
                src = t["sq"]["model"]
            tiles.append({"id": t["id"], "title": t["title"], "chart": t.get("chart", "table"), "source": src, **res})
        except AppError as e:  # one tile that cannot run does not take the dashboard down
            tiles.append({"id": t["id"], "title": t["title"], "chart": "table", "source": t.get("sq", {}).get("model"), "columns": [], "rows": [], "error": e.message})
    return {"id": d["id"], "name": d["name"], "description": d["description"], "as_of": utcnow().isoformat(timespec="seconds"), "sources": sorted({t["source"] for t in tiles if t.get("source")}), "tiles": tiles}
