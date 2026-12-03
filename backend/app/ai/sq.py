"""Semantic Query (SQ-05..13): the only way the agents read data. A JSON spec is validated, compiled by app.semantic.engine (which adds the user's entitlement scope),
compared with an earlier period when asked, and returned with a plain-English description built without any model call."""
from __future__ import annotations

import difflib
import hashlib
import json
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.semantic import engine

GRAIN = Literal["day", "week", "month", "quarter", "year"]
OPS = ("eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "between", "contains", "is_null", "not_null")
PRESETS = ("today", "yesterday", "last_7_days", "last_14_days", "last_30_days", "last_90_days", "this_week", "last_week", "this_month", "last_month", "this_quarter", "last_quarter",
           "ytd", "last_year", "next_7_days", "next_30_days", "next_13_weeks")
MAX_YEARS = 7
ROW_CAP = 5000
CACHE_SECONDS = 60


class Range(BaseModel):
    preset: str | None = None
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    model_config = {"populate_by_name": True}


class TimeSpec(BaseModel):
    dimension: str | None = None
    grain: GRAIN | None = None
    range: Range | None = None


class Filter(BaseModel):
    dimension: str
    op: str = "eq"
    values: list[Any] | None = None
    value: Any = None


class Compare(BaseModel):
    to: Literal["previous_period", "same_period_last_year"] = "previous_period"


class SortSpec(BaseModel):
    by: str
    dir: Literal["asc", "desc"] = "desc"


class SQ(BaseModel):
    model: str
    measures: list[str]
    dimensions: list[str] = Field(default_factory=list)
    time: TimeSpec | None = None
    filters: list[Filter] = Field(default_factory=list)
    compare: Compare | None = None
    sort: list[SortSpec] = Field(default_factory=list)
    limit: int = 50
    currency: str | None = None


# ---- dates ---------------------------------------------------------------------------------------------------------------------------------
def resolve_range(r: Range | None, today: date | None = None) -> tuple[str | None, str | None]:
    """A preset or explicit dates to (from, to) ISO strings. Presets follow SPEC 5.5."""
    if r is None:
        return None, None
    t = today or clock.today()
    p = r.preset
    if not p:
        return r.from_, r.to
    if p == "today":
        a = b = t
    elif p == "yesterday":
        a = b = t - timedelta(days=1)
    elif p.startswith("last_") and p.endswith("_days"):
        n = int(p.split("_")[1])
        a, b = t - timedelta(days=n - 1), t
    elif p.startswith("next_") and p.endswith("_days"):
        n = int(p.split("_")[1])
        a, b = t, t + timedelta(days=n)
    elif p == "next_13_weeks":
        a, b = t, t + timedelta(weeks=13)
    elif p == "this_week":
        a = t - timedelta(days=t.weekday())
        b = a + timedelta(days=6)
    elif p == "last_week":
        a = t - timedelta(days=t.weekday() + 7)
        b = a + timedelta(days=6)
    elif p == "this_month":
        a = t.replace(day=1)
        b = (a + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    elif p == "last_month":
        b = t.replace(day=1) - timedelta(days=1)
        a = b.replace(day=1)
    elif p in ("this_quarter", "last_quarter"):
        q = (t.month - 1) // 3 - (1 if p == "last_quarter" else 0)
        y = t.year + q // 4
        q %= 4
        a = date(y, q * 3 + 1, 1)
        nxt = date(y + (q + 1) // 4, (q + 1) % 4 * 3 + 1, 1)
        b = nxt - timedelta(days=1)
    elif p == "ytd":
        a, b = date(t.year, 1, 1), t
    elif p == "last_year":
        a, b = date(t.year - 1, 1, 1), date(t.year - 1, 12, 31)
    else:
        raise AppError("VALIDATION_ERROR", f"'{p}' is not a date range I know. Use one of: {', '.join(PRESETS)}, or give from and to dates.")
    return a.isoformat(), b.isoformat()


def previous_range(a: str, b: str, kind: str = "previous_period") -> tuple[str, str]:
    d0, d1 = date.fromisoformat(a), date.fromisoformat(b)
    if kind == "same_period_last_year":
        return d0.replace(year=d0.year - 1, day=min(d0.day, 28) if d0.month == 2 else d0.day).isoformat(), d1.replace(year=d1.year - 1, day=min(d1.day, 28) if d1.month == 2 else d1.day).isoformat()
    n = (d1 - d0).days + 1
    return (d0 - timedelta(days=n)).isoformat(), (d0 - timedelta(days=1)).isoformat()


# ---- validation ----------------------------------------------------------------------------------------------------------------------------
def _closest(name: str, options: list[str]) -> str:
    near = difflib.get_close_matches(name, options, n=3, cutoff=0.5)
    return f" Did you mean {', '.join(repr(n) for n in near)}?" if near else f" Choose from: {', '.join(options[:12])}."


def validate(sq: SQ, ctx: Ctx | None = None) -> list[str]:
    """SQ-08: problems in words the agent can act on. Empty means the query can run."""
    m = engine.load().get(sq.model)
    if m is None:
        return [f"There is no data model called '{sq.model}'.{_closest(sq.model, list(engine.load()))}"]
    out: list[str] = []
    if m.get("bank_only") and ctx is not None and not ctx.is_bank:
        out.append(f"'{sq.model}' is only available to bank staff.")
    meas, dims = list(m["measures"]), list(m["dimensions"]) + list(engine.GRAINS if m.get("date") else [])
    if not sq.measures:
        out.append("Choose at least one measure.")
    for n in sq.measures:
        if n not in meas:
            out.append(f"'{n}' is not a measure of {sq.model}.{_closest(n, meas)}")
    for n in sq.dimensions:
        if n not in dims:
            out.append(f"'{n}' is not a dimension of {sq.model}.{_closest(n, dims)}")
    for f in sq.filters:
        if f.dimension not in dims and f.dimension not in (m.get("fields") or {}):
            out.append(f"Cannot filter on '{f.dimension}' in {sq.model}.{_closest(f.dimension, dims)}")
        if f.op not in OPS:
            out.append(f"Operator '{f.op}' is not supported. Use one of: {', '.join(OPS)}.")
    if sq.time:
        if not m.get("date"):
            out.append(f"{sq.model} has no date, so it cannot be cut or limited by time. Remove 'time'.")
        elif sq.time.range:
            try:
                a, b = resolve_range(sq.time.range)
                if a and b and (date.fromisoformat(b) - date.fromisoformat(a)).days > 365 * MAX_YEARS:
                    out.append(f"The date range is longer than {MAX_YEARS} years.")
            except AppError as e:
                out.append(e.message)
    if sq.compare and not (sq.time and sq.time.range):
        out.append("To compare periods, give a date range in 'time'.")
    for s in sq.sort:
        if s.by not in [*sq.measures, *sq.dimensions, *[x for x in ("grain",)]]:
            out.append(f"Cannot sort by '{s.by}'. Sort by one of the measures or dimensions in the query.")
    if sq.limit < 1 or sq.limit > ROW_CAP:
        out.append(f"The limit must be between 1 and {ROW_CAP}.")
    return out


# ---- plain English (FG-07) -----------------------------------------------------------------------------------------------------------------
def _label_of(m: dict, name: str) -> str:
    return (m["measures"].get(name) or m["dimensions"].get(name) or {}).get("label") or name.replace("_", " ").title()


def describe(sq: SQ) -> str:
    """Deterministic provenance text, so it is always accurate."""
    m = engine.load().get(sq.model) or {"measures": {}, "dimensions": {}, "label": sq.model}
    parts = [", ".join(_label_of(m, x) for x in sq.measures) or "Nothing"]
    parts[0] = parts[0][0].upper() + parts[0][1:]
    if sq.dimensions:
        parts.append("by " + ", ".join(_label_of(m, d).lower() for d in sq.dimensions))
    if sq.time and sq.time.grain:
        parts.append(f"per {sq.time.grain}")
    for f in sq.filters:
        vals = f.values if f.values is not None else [f.value]
        words = {"eq": "is", "ne": "is not", "in": "is", "not_in": "is not", "gt": "is above", "gte": "is at least", "lt": "is below", "lte": "is at most", "between": "is between", "contains": "contains", "is_null": "is empty", "not_null": "is filled"}[f.op] if f.op in OPS else f.op
        parts.append(f"where {_label_of(m, f.dimension).lower()} {words} " + (" or ".join(str(v) for v in vals if v is not None) if f.op not in ("is_null", "not_null") else "").strip())
    if sq.time and sq.time.range:
        a, b = resolve_range(sq.time.range)
        parts.append(f"{a} to {b}" if a and b and a != b else (a or "today"))
    text = ", ".join(parts[:1]) + " " + ", ".join(parts[1:]) if len(parts) > 1 else parts[0]
    if sq.compare:
        text += f", compared with the {'same period last year' if sq.compare.to == 'same_period_last_year' else 'previous period'}"
    return text.replace(" ,", ",") + f" ({m['label']})"


# ---- running -------------------------------------------------------------------------------------------------------------------------------
def sq_hash(sq: SQ) -> str:
    return hashlib.sha256(json.dumps(sq.model_dump(by_alias=True, exclude_none=True), sort_keys=True, default=str).encode()).hexdigest()[:16]


def scope_hash(ctx: Ctx) -> str:
    return hashlib.sha256(f"{ctx.user_id}|{','.join(sorted(ctx.company_ids))}|{ctx.company_id}".encode()).hexdigest()[:12]


_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}


def invalidate() -> None:
    _CACHE.clear()


def _engine_filters(sq: SQ) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in sq.filters:
        vals = f.values if f.values is not None else ([f.value] if f.value is not None else [])
        if f.op == "eq":
            out[f.dimension] = vals[0] if vals else None
        elif f.op == "in":
            out[f.dimension] = list(vals)
        elif f.op in ("ne", "gt", "lt"):
            out[f.dimension] = {f.op: vals[0]}
        elif f.op == "not_in":
            out[f.dimension] = {"not_in": list(vals)}
        elif f.op == "gte":
            out[f.dimension] = {"gte": vals[0]}
        elif f.op == "lte":
            out[f.dimension] = {"lte": vals[0]}
        elif f.op == "between":
            out[f.dimension] = {"gte": vals[0], "lte": vals[1]}
        elif f.op == "contains":
            out[f.dimension] = {"like": vals[0]}
        elif f.op in ("is_null", "not_null"):
            out[f.dimension] = {"is_null": f.op == "is_null"}
    return out


def _money_cols(m: dict, names: list[str]) -> set[str]:
    return {n for n in names if (m["measures"].get(n) or {}).get("money")}


async def _resolve_entities(db: AsyncSession, ctx: Ctx, flt: dict[str, Any]) -> dict[str, Any]:
    """The entity dimension is an ID in the database but people say names. Names are matched inside the user's own companies only."""
    if "entity" not in flt:
        return flt
    from sqlalchemy import select

    from app.models.identity import LegalEntity

    async def conv(vals: list[Any]) -> list[str]:
        out: list[str] = []
        for v in vals:
            s = str(v)
            if len(s) == 36 and s.count("-") == 4:
                out.append(s)
                continue
            q = select(LegalEntity.id).where(LegalEntity.name.ilike(f"%{s}%"))
            if ctx.company_ids:
                q = q.where(LegalEntity.company_id.in_(ctx.company_ids))
            out += list((await db.scalars(q)).all()) or ["none"]
        return out

    v = flt["entity"]
    if isinstance(v, dict):
        flt["entity"] = {k: (await conv(x if isinstance(x, list) else [x]) if k in ("not_in", "ne") else x) for k, x in v.items()}
        if "ne" in flt["entity"]:
            flt["entity"] = {"not_in": flt["entity"]["ne"]}
    else:
        flt["entity"] = await conv(v if isinstance(v, list) else [v])
    return flt


async def _one(db: AsyncSession, ctx: Ctx, sq: SQ, a: str | None, b: str | None) -> dict:
    m = engine.load()[sq.model]
    dims = list(sq.dimensions)
    grain_dim = None
    if sq.time and sq.time.grain and m.get("date"):
        grain_dim = {"day": "day", "month": "month"}.get(sq.time.grain, sq.time.grain)
        if grain_dim not in dims:
            dims = [grain_dim, *dims]
    sort = sq.sort[0].by if sq.sort else None
    flt = await _resolve_entities(db, ctx, _engine_filters(sq))
    res = await engine.query(db, ctx, sq.model, dims, sq.measures, flt, a, b, sort, bool(sq.sort) and sq.sort[0].dir == "desc", min(ROW_CAP, max(sq.limit, 1)) if sort else ROW_CAP)
    return res


async def run(db: AsyncSession, ctx: Ctx, sq: SQ, use_cache: bool = True) -> dict:
    """Validate, run under the user's scope and return a result table. `compare` adds <measure>__prev, __delta and __delta_pct columns."""
    problems = validate(sq, ctx)
    if problems:
        raise AppError("VALIDATION_ERROR", problems[0], {"problems": problems})
    key = (sq_hash(sq), scope_hash(ctx))
    hit = _CACHE.get(key)
    if use_cache and hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    m = engine.load()[sq.model]
    a, b = resolve_range(sq.time.range) if sq.time and sq.time.range else (None, None)
    res = await _one(db, ctx, sq, a, b)
    rows = [dict(r) for r in res["rows"]]
    dims = [c for c in res["dimensions"]]
    prev_range = None
    if sq.compare and a and b:
        pa, pb = previous_range(a, b, sq.compare.to)
        prev_range = {"from": pa, "to": pb}
        prev = await _one(db, ctx, sq, pa, pb)
        pmap = {tuple(r.get(d) for d in dims): r for r in prev["rows"]}
        for r in rows:
            p = pmap.get(tuple(r.get(d) for d in dims)) or {}
            for n in sq.measures:
                cur, old = _num(r.get(n)), _num(p.get(n))
                r[f"{n}__prev"] = _fmt_like(r.get(n), old)
                r[f"{n}__delta"] = _fmt_like(r.get(n), cur - old)
                r[f"{n}__delta_pct"] = None if old == 0 else format(((cur - old) / abs(old) * 100).quantize(Decimal("0.01")), "f")
        res["totals_prev"] = prev["totals"]
    money = _money_cols(m, sq.measures)
    cols = [{"name": d, "label": _label_of(m, d), "kind": "dimension"} for d in dims]
    for n in sq.measures:
        cols.append({"name": n, "label": _label_of(m, n), "kind": "measure", "money": n in money, "additive": (m["measures"][n]["agg"] in ("sum", "count", "sum_where", "count_where"))})
        if sq.compare:
            cols += [{"name": f"{n}__prev", "label": f"{_label_of(m, n)} (earlier)", "kind": "compare", "money": n in money}, {"name": f"{n}__delta", "label": f"{_label_of(m, n)} change", "kind": "compare", "money": n in money},
                     {"name": f"{n}__delta_pct", "label": f"{_label_of(m, n)} change %", "kind": "compare", "pct": True}]
    limited = rows[: sq.limit]
    out = {"model": sq.model, "sq": sq.model_dump(by_alias=True, exclude_none=True), "sq_hash": key[0], "scope_hash": key[1], "columns": cols, "rows": limited, "row_count": len(rows), "truncated": len(rows) > len(limited) or res["truncated"],
           "totals": res["totals"], "totals_prev": res.get("totals_prev"), "range": {"from": a, "to": b} if a else None, "prev_range": prev_range, "description": describe(sq),
           "as_of": clock.now().isoformat() if hasattr(clock, "now") else None}
    _CACHE[key] = (time.time(), out)
    return out


def _num(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return Decimal(0)


def _fmt_like(sample: Any, v: Decimal) -> Any:
    if isinstance(sample, int) and not isinstance(sample, bool):
        return int(v)
    return format(v.quantize(Decimal("0.01")), "f") if v != v.to_integral() or isinstance(sample, str) else format(v.quantize(Decimal("0.01")), "f")


# ---- catalogue for prompts and lookups (SQ-12, SQ-13) --------------------------------------------------------------------------------------------
def catalogue_summary(ctx: Ctx | None = None) -> str:
    """Compact text for the stable part of a prompt: models, their main measures and dimensions, one line each."""
    lines = []
    for mid, m in engine.load().items():
        if m.get("bank_only") and ctx is not None and not ctx.is_bank:
            continue
        ms = ", ".join(f"{n} ({s['label']})" for n, s in list(m["measures"].items())[:8])
        ds = ", ".join(m["dimensions"])
        lines.append(f"- {mid}: {m['label']}. Date: {m.get('date') or 'none'}. Measures: {ms}. Dimensions: {ds}.")
    return "\n".join(lines)


def describe_model(name: str, ctx: Ctx | None = None) -> dict:
    m = engine.load().get(name)
    if m is None:
        raise AppError("NOT_FOUND", f"There is no data model called '{name}'.{_closest(name, list(engine.load()))}")
    return {"model": name, "label": m["label"], "date": m.get("date"), "measures": [{"name": n, "label": s["label"], "definition": s["definition"], "money": bool(s.get("money")), "additive": s["agg"] in ("sum", "count", "sum_where", "count_where")} for n, s in m["measures"].items()],
            "dimensions": [{"name": n, "label": d["label"], "grain": d.get("grain")} for n, d in m["dimensions"].items()] + ([{"name": g, "label": g.title() + " (time grain)"} for g in engine.GRAINS] if m.get("date") else [])}


async def lookup_values(db: AsyncSession, ctx: Ctx, model: str, dimension: str, search: str, limit: int = 12) -> list[dict]:
    """Resolve a name the user typed to real values, with row counts."""
    m = engine.load().get(model)
    if m is None or dimension not in m["dimensions"]:
        raise AppError("VALIDATION_ERROR", f"'{dimension}' is not a dimension of {model}.")
    cm = next((k for k in ("count",) if k in m["measures"]), None) or next(iter(m["measures"]))
    res = await engine.query(db, ctx, model, [dimension], [cm], None, None, None, cm, True, 500)
    s = search.lower().strip()
    hits = [{"value": r[dimension], "rows": r[cm]} for r in res["rows"] if r[dimension] not in (None, "") and (not s or s in str(r[dimension]).lower())]
    return hits[:limit]
