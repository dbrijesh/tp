"""Semantic layer compiler (RPT2-15..17). Reports, the designer, dashboards and agents ask for dimensions and measures by name; this module turns that into SQL
with the user's data scope added. Nothing outside the YAML models can be queried, and no caller writes SQL."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Integer, String, and_, case, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import models as M
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import Money

DIR = Path(__file__).parent
GRAINS = ("week", "quarter", "year")
APAC = ("JPY", "SGD", "AUD", "NZD", "HKD", "CNY", "INR", "KRW", "THB", "MYR", "IDR", "PHP", "TWD")
EMEA = ("EUR", "GBP", "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "AED", "SAR", "ZAR", "TRY", "ILS")
AGGS = {"count", "sum", "avg", "min", "max", "count_where", "sum_where", "ratio", "ratio_complement"}


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    out: dict[str, dict] = {}
    extra: dict[str, dict] = {}
    for f in sorted(DIR.glob("*.yaml")):
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        for m in doc.get("models", []):
            out[m["id"]] = m
        extra.update(doc.get("fields", {}))
    for mid, fl in extra.items():
        if mid in out:
            out[mid]["fields"] = fl
    return out


def validate_catalogue() -> list[str]:
    """Startup check: every model's table, columns and measure references exist. Returns a list of problems (empty when fine)."""
    problems: list[str] = []
    for mid, m in load().items():
        cls = getattr(M, m["table"], None)
        if cls is None:
            problems.append(f"{mid}: no table {m['table']}")
            continue
        joins = {k: getattr(M, j["table"], None) for k, j in (m.get("joins") or {}).items()}
        cols = set(cls.__table__.columns.keys())
        for dn, d in m.get("dimensions", {}).items():
            c = d["column"]
            if "." in c:
                j, cn = c.split(".", 1)
                if joins.get(j) is None or cn not in joins[j].__table__.columns:
                    problems.append(f"{mid}.{dn}: bad column {c}")
            elif c not in cols:
                problems.append(f"{mid}.{dn}: bad column {c}")
        for mn, ms in m.get("measures", {}).items():
            if ms["agg"] not in AGGS:
                problems.append(f"{mid}.{mn}: unknown aggregate {ms['agg']}")
            mc = ms.get("column")
            if mc and "." in mc:
                j, cn = mc.split(".", 1)
                if joins.get(j) is None or cn not in joins[j].__table__.columns:
                    problems.append(f"{mid}.{mn}: bad column {mc}")
            elif mc and mc not in cols:
                problems.append(f"{mid}.{mn}: bad column {mc}")
            for ref in (ms.get("numerator"), ms.get("denominator")):
                if ref and ref not in m["measures"]:
                    problems.append(f"{mid}.{mn}: unknown measure {ref}")
            if not ms.get("definition"):
                problems.append(f"{mid}.{mn}: missing definition")
        for fn, fd in (m.get("fields") or {}).items():
            c = fd["column"]
            if "." in c:
                j, cn = c.split(".", 1)
                if joins.get(j) is None or cn not in joins[j].__table__.columns:
                    problems.append(f"{mid}.field {fn}: bad column {c}")
            elif c not in cols:
                problems.append(f"{mid}.field {fn}: bad column {c}")
        if m.get("date") and m["date"] not in cols:
            problems.append(f"{mid}: bad date column {m['date']}")
    return problems


def describe() -> list[dict]:
    return [{"id": mid, "label": m["label"], "date": m.get("date"), "bank_only": bool(m.get("bank_only")),
             "dimensions": [{"name": n, "label": d["label"], "grain": d.get("grain")} for n, d in m.get("dimensions", {}).items()],
             "fields": [{"name": n, "label": d["label"], "money": bool(d.get("money"))} for n, d in {**{k: {"label": v["label"]} for k, v in m.get("dimensions", {}).items()}, **(m.get("fields") or {})}.items()],
             "measures": [{"name": n, "label": s["label"], "definition": s["definition"], "money": bool(s.get("money")), "ratio": s["agg"].startswith("ratio")} for n, s in m.get("measures", {}).items()]}
            for mid, m in load().items()]


class _Compiled:
    def __init__(self, m: dict):
        self.m = m
        self.cls = getattr(M, m["table"])
        self.aliases = {k: aliased(getattr(M, j["table"])) for k, j in (m.get("joins") or {}).items()}

    def col(self, spec: str):  # noqa: ANN201
        if "." in spec:
            j, cn = spec.split(".", 1)
            return getattr(self.aliases[j], cn)
        return getattr(self.cls, spec)

    def dim(self, name: str):  # noqa: ANN201
        d = self.m["dimensions"].get(name)
        if d is None and name in GRAINS and self.m.get("date"):  # SQ-02: any dated model can be cut by week, quarter or year
            c = getattr(self.cls, self.m["date"])
            if name == "week":
                return func.strftime("%Y-W%W", func.substr(c, 1, 10))
            if name == "quarter":
                return func.substr(c, 1, 4) + "-Q" + func.cast((func.cast(func.substr(c, 6, 2), Integer) + 2) / 3, String)
            return func.substr(c, 1, 4)
        if d is None:
            raise AppError("VALIDATION_ERROR", f"'{name}' is not a field of {self.m['label']}.")
        c = self.col(d["column"])
        if d.get("derive") == "region":  # AI-agents spec: APAC / EMEA / Americas from the account currency
            return case((c.in_(APAC), "APAC"), (c.in_(EMEA), "EMEA"), else_="Americas")
        g = d.get("grain")
        if g == "week":   # the Monday of the week (cash projection weeks run Monday to Sunday)
            return func.date(func.substr(c, 1, 10), "weekday 0", "-6 days")
        return func.substr(c, 1, 7 if g == "month" else 10) if g in ("month", "day") else c

    def measure_expr(self, name: str):  # noqa: ANN201
        s = self.m["measures"].get(name)
        if s is None:
            raise AppError("VALIDATION_ERROR", f"'{name}' is not a measure of {self.m['label']}.")
        a = s["agg"]
        if a == "count":
            return func.count()
        c = self.col(s["column"]) if s.get("column") else None
        if a in ("sum", "min", "max"):
            return getattr(func, a)(c)
        if a == "avg":
            return func.sum(c)  # divided by the row count after the query, so Money keeps its exact type
        if a == "count_where":
            vals = s.get("in")
            cond = c.in_(vals) if vals is not None else (c < s["lt"] if "lt" in s else c > s["gt"])
            if vals == [False]:
                cond = c.is_(False)
            return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
        if a == "sum_where":
            cond = and_(*[self.col(k) == v for k, v in s["where"].items()]) if all("." not in k for k in s["where"]) else None
            return type_coerce(func.sum(case((cond, c), else_=0)), Money) if s.get("money") else func.sum(case((cond, c), else_=0))
        return None  # ratios are computed from other measures


async def query(db: AsyncSession, ctx: Ctx, model: str, dimensions: list[str] | None = None, measures: list[str] | None = None, filters: dict[str, Any] | None = None,
                date_from: str | None = None, date_to: str | None = None, sort: str | None = None, desc: bool = True, limit: int = 1000) -> dict:
    m = load().get(model)
    if m is None:
        raise AppError("NOT_FOUND", f"There is no data model called '{model}'.")
    if m.get("bank_only") and not ctx.is_bank:
        raise AppError("FORBIDDEN", "This data is only available to bank staff.")
    dimensions, measures = dimensions or [], measures or []
    if not measures:
        raise AppError("VALIDATION_ERROR", "Choose at least one measure.")
    if limit < 1 or limit > 50000:
        raise AppError("VALIDATION_ERROR", "Limit must be between 1 and 50,000.")
    c = _Compiled(m)
    # measures that are ratios need their parts as well
    need: list[str] = []
    for n in measures:
        s = m["measures"].get(n)
        if s is None:
            raise AppError("VALIDATION_ERROR", f"'{n}' is not a measure of {m['label']}.")
        for part in ([s["numerator"], s["denominator"]] if s["agg"].startswith("ratio") else [n]):
            if part not in need:
                need.append(part)
    for n in need:
        if m["measures"][n]["agg"] == "avg" and "count" in m["measures"] and "count" not in need:
            need.append("count")
    dim_cols = [c.dim(d).label(f"d_{i}") for i, d in enumerate(dimensions)]
    meas_cols = [c.measure_expr(n).label(f"m_{i}") for i, n in enumerate(need)]
    st = select(*dim_cols, *meas_cols).select_from(c.cls)
    for k, j in (m.get("joins") or {}).items():
        st = st.outerjoin(c.aliases[k], c.aliases[k].id == getattr(c.cls, j["local"]))
    where = _where(ctx, m, c, filters, date_from, date_to)
    if where:
        st = st.where(*where)
    if dim_cols:
        st = st.group_by(*[c.dim(d) for d in dimensions])
    raw = (await db.execute(st)).all()
    nd = len(dimensions)
    rows: list[dict] = []
    for r in raw:
        vals = {n: r[nd + i] for i, n in enumerate(need)}
        row: dict[str, Any] = {d: ("" if r[i] is None else r[i]) for i, d in enumerate(dimensions)}
        for n in measures:
            row[n] = _final(m, n, vals)
        rows.append(row)
    if sort and sort not in dimensions + measures:
        raise AppError("VALIDATION_ERROR", f"Cannot sort by '{sort}'.")
    key = sort or (dimensions[0] if dimensions else None)
    if key:
        rows.sort(key=lambda x: (x[key] is None, _sortable(x[key])), reverse=bool(sort) and desc)
    truncated = len(rows) > limit
    rows = rows[:limit]
    await _entity_names(db, dimensions, rows)
    totals = _totals(m, measures, raw, need, nd)
    return {"model": model, "dimensions": dimensions, "measures": measures, "rows": [_out(r) for r in rows], "totals": {k: _fmt(v) for k, v in totals.items()}, "truncated": truncated,
            "labels": {**{d: (m["dimensions"][d]["label"] if d in m["dimensions"] else d.title()) for d in dimensions}, **{n: m["measures"][n]["label"] for n in measures}},
            "definitions": {n: m["measures"][n]["definition"] for n in measures}}


def _where(ctx: Ctx, m: dict, c: "_Compiled", filters: dict | None, date_from: str | None, date_to: str | None) -> list:
    where: list = []
    sc = m.get("scope") or {}
    if sc.get("company"):
        where.append(ctx.scope(getattr(c.cls, sc["company"])))
    if m.get("bank_scope") and ctx.is_bank:  # SAM-231: a bank model is limited to the staff member's own portfolio, from `staff_scope`
        from app.domain.sam.foundations import staff_scope

        ids = staff_scope(ctx)
        if ids is not None:
            where.append(getattr(c.cls, m["bank_scope"]).in_(list(ids) or ["-"]))
    if sc.get("account"):
        from app.entitlements import service as ents
        allowed = ents.allowed_accounts(ctx.ent, "accounts.view")
        if allowed is not None:
            where.append(getattr(c.cls, sc["account"]).in_(allowed))
    for k, v in (m.get("fixed") or {}).items():
        where.append(getattr(c.cls, k) == v)
    dcol = getattr(c.cls, m["date"]) if m.get("date") else None
    if (date_from or date_to) and dcol is None:
        raise AppError("VALIDATION_ERROR", f"{m['label']} has no date to filter on.")
    if date_from:
        where.append(func.substr(dcol, 1, 10) >= date_from)
    if date_to:
        where.append(func.substr(dcol, 1, 10) <= date_to)
    for name, val in (filters or {}).items():
        d = m["dimensions"].get(name) or (m.get("fields") or {}).get(name)
        if d is None:
            raise AppError("VALIDATION_ERROR", f"'{name}' is not a field of {m['label']}.")
        col = c.dim(name) if d.get("derive") else c.col(d["column"])
        if isinstance(val, dict):
            if "gte" in val:
                where.append(col >= val["gte"])
            if "lte" in val:
                where.append(col <= val["lte"])
            if "like" in val:
                where.append(col.ilike(f"%{val['like']}%"))
            if "gt" in val:
                where.append(col > val["gt"])
            if "lt" in val:
                where.append(col < val["lt"])
            if "ne" in val:
                where.append(col != val["ne"])
            if "not_in" in val:
                where.append(col.not_in(val["not_in"]))
            if val.get("is_null") is not None:
                where.append(col.is_(None) if val["is_null"] else col.is_not(None))
        elif isinstance(val, list):
            where.append(col.in_(val))
        else:
            where.append(col == val)
    return where


def _final(m: dict, name: str, vals: dict) -> Any:
    s = m["measures"][name]
    a = s["agg"]
    if a == "avg":
        n = vals.get("count") or 0
        return (vals[name] or Decimal(0)) / n if n else None
    if a in ("ratio", "ratio_complement"):
        num, den = vals.get(s["numerator"]) or 0, vals.get(s["denominator"]) or 0
        if not den:
            return None
        r = (Decimal(num) / Decimal(den))
        return (1 - r) if a == "ratio_complement" else r
    return vals[name]


def _totals(m: dict, measures: list[str], raw: list, need: list[str], nd: int) -> dict:
    sums = {n: sum((r[nd + i] or 0 for r in raw), 0) for i, n in enumerate(need)}
    out = {}
    for n in measures:
        a = m["measures"][n]["agg"]
        if a == "max":
            out[n] = max((r[nd + need.index(n)] or 0 for r in raw), default=0)
        elif a == "min":
            out[n] = min((r[nd + need.index(n)] for r in raw if r[nd + need.index(n)] is not None), default=0)
        else:
            out[n] = _final(m, n, sums)
    return out


def _sortable(v: Any) -> Any:
    return v if isinstance(v, (int, float, Decimal, str)) else str(v)


def _fmt(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v.quantize(Decimal("0.0001")) if abs(v) < 1 and v != 0 else v.quantize(Decimal("0.01")), "f")
    return v


def _out(r: dict) -> dict:
    return {k: _fmt(v) for k, v in r.items()}


async def rows(db: AsyncSession, ctx: Ctx, model: str, fields: list[str], filters: dict[str, Any] | None = None, date_from: str | None = None, date_to: str | None = None,
               sort: str | None = None, desc: bool = True, limit: int = 1000) -> dict:
    """Row-level read for Detail variants. Same scope and filters as `query`; only fields the model lists can be read."""
    m = load().get(model)
    if m is None:
        raise AppError("NOT_FOUND", f"There is no data model called '{model}'.")
    if m.get("bank_only") and not ctx.is_bank:
        raise AppError("FORBIDDEN", "This data is only available to bank staff.")
    if not fields:
        raise AppError("VALIDATION_ERROR", "Choose at least one field.")
    if limit < 1 or limit > 50000:
        raise AppError("VALIDATION_ERROR", "Limit must be between 1 and 50,000.")
    c = _Compiled(m)
    avail = {**{k: {"column": v["column"], "label": v["label"]} for k, v in m.get("dimensions", {}).items()}, **(m.get("fields") or {})}
    flds = m.get("fields") or {}

    def expr(name: str):  # noqa: ANN202
        return c.col(avail[name]["column"]) if name in flds else c.dim(name)
    for f in fields:
        if f not in avail:
            raise AppError("VALIDATION_ERROR", f"'{f}' is not a field of {m['label']}.")
    st = select(*[expr(f).label(f"f_{i}") for i, f in enumerate(fields)]).select_from(c.cls)
    for k, j in (m.get("joins") or {}).items():
        st = st.outerjoin(c.aliases[k], c.aliases[k].id == getattr(c.cls, j["local"]))
    where = _where(ctx, m, c, filters, date_from, date_to)
    if where:
        st = st.where(*where)
    if sort:
        if sort not in fields:
            raise AppError("VALIDATION_ERROR", f"Cannot sort by '{sort}'.")
        col = expr(sort)
        st = st.order_by(col.desc() if desc else col.asc())
    raw = (await db.execute(st.limit(limit + 1))).all()
    out = [{f: _cell(r[i]) for i, f in enumerate(fields)} for r in raw[:limit]]
    return {"model": model, "fields": fields, "rows": out, "truncated": len(raw) > limit, "labels": {f: avail[f]["label"] for f in fields},
            "money": [f for f in fields if avail[f].get("money")]}


def _cell(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (list, dict)):
        return v
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return "" if v is None else v


async def _entity_names(db: AsyncSession, dimensions: list[str], rows: list[dict]) -> None:
    """The entity dimension holds an id; people read names. Only entities already in the (scoped) result are looked up."""
    if "entity" not in dimensions or not rows:
        return
    from sqlalchemy import select as _select

    from app.models.identity import LegalEntity
    ids = {r["entity"] for r in rows if r.get("entity")}
    if not ids:
        return
    names = dict((await db.execute(_select(LegalEntity.id, LegalEntity.name).where(LegalEntity.id.in_(ids)))).all())
    for r in rows:
        if r.get("entity"):
            r["entity"] = names.get(r["entity"], r["entity"])
