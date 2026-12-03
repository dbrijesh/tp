"""Report catalogue and runner (RPT2-01..04, RPT2-09, RPT2-11). Every report is a YAML definition that names a semantic model; running it asks the semantic layer
for rows with the user's data scope added, so a report never returns what the user cannot see on screen."""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.semantic import engine

DIR = Path(__file__).parent / "catalog"
VARIANTS = ("summary", "detail", "exception", "trend")
PRESETS = ("today", "yesterday", "last_7", "last_30", "last_90", "last_180", "mtd", "ytd", "next_30", "custom")


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted(DIR.glob("*.yaml")):
        for r in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("reports", []):
            out[r["id"]] = r
    return out


def validate_catalogue() -> list[str]:
    """Startup check (RPT2-01): sources, dimensions, measures and fields named by every report exist."""
    problems: list[str] = []
    models = engine.load()
    for rid, r in catalog().items():
        if r.get("status") == "no_source":
            if not r.get("note"):
                problems.append(f"{rid}: no_source needs a note")
            continue
        m = models.get(r.get("data_source"))
        if m is None:
            problems.append(f"{rid}: unknown data source {r.get('data_source')}")
            continue
        dims, meas = set(m.get("dimensions", {})), set(m.get("measures", {}))
        flds = dims | set(m.get("fields") or {})
        if "summary" not in r["variants"] or "detail" not in r["variants"]:
            problems.append(f"{rid}: needs Summary and Detail")
        for vn, v in r["variants"].items():
            for g in v.get("group_by", []):
                if g not in dims:
                    problems.append(f"{rid}.{vn}: unknown dimension {g}")
            for x in v.get("measures", []):
                if x not in meas:
                    problems.append(f"{rid}.{vn}: unknown measure {x}")
            for x in v.get("fields", []):
                if x not in flds:
                    problems.append(f"{rid}.{vn}: unknown field {x}")
            for x in (v.get("filters") or {}):
                if x not in flds:
                    problems.append(f"{rid}.{vn}: unknown filter {x}")
        for x in (r.get("fixed_filters") or {}):
            if x not in flds:
                problems.append(f"{rid}: unknown fixed filter {x}")
        if r["audience"] == "client" and m.get("bank_only"):
            problems.append(f"{rid}: client report on a bank-only source")
    return problems


def visible(ctx: Ctx) -> list[dict]:
    return [r for r in catalog().values() if (r["audience"] == "bank") == ctx.is_bank or r["audience"] == "both"]


def resolve_dates(p: dict, default: str) -> tuple[str | None, str | None]:
    dr = p.get("date_range") or {}
    preset = dr.get("preset") or default or "none"
    t = clock.today()
    if preset == "none":
        return None, None
    if preset == "custom":
        a, b = dr.get("from"), dr.get("to")
        if not a or not b:
            raise AppError("VALIDATION_ERROR", "Choose a start and an end date.")
        date.fromisoformat(a), date.fromisoformat(b)
        if a > b:
            raise AppError("VALIDATION_ERROR", "The start date must be before the end date.")
        return a, b
    spans = {"today": (t, t), "yesterday": (t - timedelta(days=1),) * 2, "last_7": (t - timedelta(days=6), t), "last_30": (t - timedelta(days=29), t), "last_90": (t - timedelta(days=89), t), "last_180": (t - timedelta(days=179), t), "mtd": (t.replace(day=1), t),
             "ytd": (t.replace(month=1, day=1), t), "next_30": (t, t + timedelta(days=30))}
    if preset not in spans:
        raise AppError("VALIDATION_ERROR", f"Date range must be one of {', '.join(PRESETS)}.")
    a, b = spans[preset]
    return a.isoformat(), b.isoformat()


_TOKEN = re.compile(r"^\{(today)([+-]\d+)?\}$|^\{(\w+)\}$")


def _sub(v: Any, p: dict, r: dict) -> Any:
    if isinstance(v, dict):
        return {k: _sub(x, p, r) for k, x in v.items()}
    if isinstance(v, list):
        return [_sub(x, p, r) for x in v]
    if isinstance(v, str):
        mt = re.match(r"^\{today(?:([+-])days)?\}$", v)
        if mt:
            return (clock.today() + timedelta(days=int(p.get("days", r.get("days_default", 14))))).isoformat()
        mt = re.match(r"^\{today-(\d+)\}$", v)
        if mt:
            return (clock.today() - timedelta(days=int(mt.group(1)))).isoformat()
        mt = re.match(r"^\{(\w+)\}$", v)
        if mt:
            return str(p.get(mt.group(1), r.get(mt.group(1) + "_default", "0")))
    return v


def _kind(m: dict, name: str, is_measure: bool) -> str:
    if is_measure:
        s = m["measures"][name]
        return "money" if s.get("money") else ("ratio" if s["agg"].startswith("ratio") else "int")
    d = (m.get("fields") or {}).get(name)
    return "money" if d and d.get("money") else "text"


async def run(db: AsyncSession, ctx: Ctx, rid: str, variant: str = "summary", params: dict | None = None, limit: int = 5000) -> dict:
    r = catalog().get(rid)
    if r is None or (r["audience"] == "bank") != ctx.is_bank and r["audience"] != "both":
        raise AppError("NOT_FOUND", "Report not found.")
    if variant not in VARIANTS:
        raise AppError("VALIDATION_ERROR", f"Variant must be one of {', '.join(VARIANTS)}.")
    p = params or {}
    head = {"id": r["id"], "name": r["name"], "category": r["category"], "variant": variant}
    if r.get("status") == "no_source":
        return {"report": head, "status": "no_source", "note": r["note"], "columns": [], "rows": [], "totals": {}, "parameters": p}
    v = r["variants"].get(variant)
    if v is None:
        raise AppError("VALIDATION_ERROR", f"This report has no {variant} variant. Available: {', '.join(r['variants'])}.")
    m = engine.load()[r["data_source"]]
    a, b = resolve_dates(p, r.get("default_date", "none"))
    filters: dict[str, Any] = {**_sub(r.get("fixed_filters") or {}, p, r), **_sub(v.get("filters") or {}, p, r)}
    ids = p.get("account_ids") or []
    if ids:
        key = next((k for k in ("account", "from_account") if k in m["dimensions"]), None)
        if key is None:
            raise AppError("VALIDATION_ERROR", "This report cannot be limited to accounts.")
        filters[key] = ids
    for k, val in (p.get("filters") or {}).items():
        filters[k] = val
    if not m.get("date"):
        a = b = None
    if variant in ("summary", "trend"):
        res = await engine.query(db, ctx, m["id"], v["group_by"], v["measures"], filters, a, b, sort=(v["group_by"][0] if variant == "trend" else p.get("sort") or r.get("default_sort")),
                                 desc=variant != "trend", limit=limit)
        cols = [{"key": d, "label": res["labels"][d], "kind": "text"} for d in v["group_by"]] + [{"key": x, "label": res["labels"][x], "kind": _kind(m, x, True), "help": res["definitions"][x]} for x in v["measures"]]
        totals = res["totals"]
    else:
        res = await engine.rows(db, ctx, m["id"], v["fields"], filters, a, b, sort=p.get("sort"), desc=bool(p.get("desc", True)), limit=limit)
        cols = [{"key": f, "label": res["labels"][f], "kind": "money" if f in res["money"] else "text"} for f in v["fields"]]
        totals = {f: format(sum((Decimal(str(x[f])) for x in res["rows"] if x[f] not in ("", None)), Decimal(0)), "f") for f in res["money"]}
    return {"report": head, "status": "ok", "note": r.get("note"), "columns": cols, "rows": res["rows"], "totals": totals, "truncated": res["truncated"],
            "parameters": {**p, "resolved_from": a, "resolved_to": b}, "drilldown": {"summary_to": "detail"} if variant == "summary" else None}
