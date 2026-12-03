"""Report extras (RPT2-03, 05..07, 10, 13): favourites, parameter presets, subscriptions with delivery and bursting, and the designer with a safe calculation language."""
from __future__ import annotations

import ast
import calendar as _cal
from datetime import date, datetime, timedelta
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, build_ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.models.enh18 import ReportFavourite, ReportPreset, ReportSubscription, UserReport
from app.models.platform import ReportRun
from app.reports import runner
from app.semantic import engine

router = APIRouter(tags=["report-extras"])
FREQS = ("daily", "business_days", "weekly", "monthly_nth", "monthly_last_bd", "on_event")
BURST = ("none", "account", "entity")
DELIVERY = ("inbox", "email", "file_exchange")


# ---- favourites and presets ----------------------------------------------------------------------------------------------------------
@router.get("/report-favourites")
async def favs(ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ReportFavourite).where(ReportFavourite.user_id == ctx.user_id))).all()
    return {"items": [r.report_id for r in rows]}


@router.post("/report-favourites/{rid}")
async def fav_add(rid: str, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if rid not in runner.catalog():
        raise AppError("NOT_FOUND", "Report not found.")
    if await db.scalar(select(ReportFavourite.id).where(ReportFavourite.user_id == ctx.user_id, ReportFavourite.report_id == rid)) is None:
        db.add(ReportFavourite(id=uuid7(), user_id=ctx.user_id, report_id=rid, created_by=ctx.user_id))
    return {"ok": True}


@router.delete("/report-favourites/{rid}")
async def fav_del(rid: str, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    for r in (await db.scalars(select(ReportFavourite).where(ReportFavourite.user_id == ctx.user_id, ReportFavourite.report_id == rid))).all():
        await db.delete(r)
    return {"ok": True}


class PresetIn(BaseModel):
    report_id: str
    name: str = Field(min_length=1, max_length=80)
    params: dict = Field(default_factory=dict)
    shared: bool = False


@router.get("/report-param-presets")
async def presets(report_id: str | None = None, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(ReportPreset).where(ReportPreset.company_id == ctx.company_id, or_(ReportPreset.owner_id == ctx.user_id, ReportPreset.shared.is_(True)))
    if report_id:
        q = q.where(ReportPreset.report_id == report_id)
    return {"items": [to_dict(r) for r in (await db.scalars(q.order_by(ReportPreset.name))).all()]}


@router.post("/report-param-presets")
async def preset_add(body: PresetIn, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.report_id not in runner.catalog():
        raise AppError("NOT_FOUND", "Report not found.")
    p = ReportPreset(id=uuid7(), company_id=ctx.company_id, owner_id=ctx.user_id, report_id=body.report_id, name=body.name, params_json=body.params, shared=body.shared, created_by=ctx.user_id)
    db.add(p)
    return to_dict(p)


@router.delete("/report-param-presets/{pid}")
async def preset_del(pid: str, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, ReportPreset, pid)
    if p.owner_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Only the owner can delete this preset.")
    await db.delete(p)
    return {"ok": True}


# ---- subscriptions ---------------------------------------------------------------------------------------------------------------------
class SubIn(BaseModel):
    report_id: str
    variant: str = "summary"
    params: dict = Field(default_factory=dict)
    frequency: str
    day: int | None = Field(default=None, ge=1, le=31)
    time_of_day: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    event: str | None = Field(default=None, max_length=24)
    format: str = Field(default="pdf", pattern="^(pdf|xlsx|csv|json)$")
    delivery: list[str] = Field(default_factory=lambda: ["inbox"])
    burst_by: str = "none"


def next_run(frequency: str, tod: str, day: int | None, after: datetime) -> datetime | None:
    """Time-zone aware (bank time) and on the bank calendar for business-day schedules (RPT2-05). Event schedules have no clock time."""
    if frequency == "on_event":
        return None
    h, m = (int(x) for x in tod.split(":"))
    local = after.astimezone(clock.tz)
    d = local.date()
    cal = "US"

    def at(x: date) -> datetime:
        return datetime(x.year, x.month, x.day, h, m, tzinfo=clock.tz)

    for _ in range(400):
        ok = False
        if frequency == "daily":
            ok = True
        elif frequency == "business_days":
            ok = calendars.is_business_day(cal, d)
        elif frequency == "weekly":
            ok = d.isoweekday() == (day or 1)
        elif frequency == "monthly_nth":
            first = d.replace(day=1)
            ok = calendars.is_business_day(cal, d) and calendars.business_days_between(cal, first, d) + (1 if calendars.is_business_day(cal, first) else 0) == (day or 1)
        elif frequency == "monthly_last_bd":
            last = d.replace(day=_cal.monthrange(d.year, d.month)[1])
            ok = d == calendars.roll_back(cal, last)
        if ok and at(d) > local:
            return at(d).astimezone(utcnow().tzinfo)
        d += timedelta(days=1)
    return None


def _check_sub(b: SubIn, ctx: Ctx) -> None:
    r = runner.catalog().get(b.report_id)
    if r is None or r["audience"] != "client":
        raise AppError("NOT_FOUND", "Report not found.")
    if r.get("status") == "no_source":
        raise AppError("VALIDATION_ERROR", "This report has no data in this demo, so it cannot be scheduled.")
    if b.variant not in r["variants"]:
        raise AppError("VALIDATION_ERROR", f"This report has no {b.variant} variant.")
    if b.frequency not in FREQS:
        raise AppError("VALIDATION_ERROR", f"Frequency must be one of {', '.join(FREQS)}.")
    if b.frequency == "on_event" and not b.event:
        raise AppError("VALIDATION_ERROR", "Name the event, for example file_loaded:FI-001.")
    if b.frequency in ("weekly", "monthly_nth") and not b.day:
        raise AppError("VALIDATION_ERROR", "Choose the day.")
    if b.burst_by not in BURST:
        raise AppError("VALIDATION_ERROR", f"Burst by must be one of {', '.join(BURST)}.")
    bad = [x for x in b.delivery if x not in DELIVERY]
    if bad or not b.delivery:
        raise AppError("VALIDATION_ERROR", f"Delivery must use: {', '.join(DELIVERY)}.")


@router.post("/report-subscriptions")
async def sub_add(body: SubIn, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    _check_sub(body, ctx)
    s = ReportSubscription(id=uuid7(), company_id=ctx.company_id, owner_id=ctx.user_id, report_id=body.report_id, variant=body.variant, params_json=body.params, frequency=body.frequency, day=body.day,
                           time_of_day=body.time_of_day, event=body.event, format=body.format, delivery_json={k: True for k in body.delivery}, burst_by=body.burst_by,
                           next_run_at=next_run(body.frequency, body.time_of_day, body.day, utcnow()), created_by=ctx.user_id)
    db.add(s)
    await audit(db, ctx, "report.scheduled", "report", body.report_id, after={"frequency": body.frequency, "burst_by": body.burst_by})
    return to_dict(s)


@router.get("/report-subscriptions")
async def sub_list(ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ReportSubscription).where(ReportSubscription.owner_id == ctx.user_id).order_by(ReportSubscription.created_at.desc()))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.post("/report-subscriptions/{sid}/active")
async def sub_toggle(sid: str, active: bool = True, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    s = await get_scoped(db, ctx, ReportSubscription, sid)
    if s.owner_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    s.active = active
    s.next_run_at = next_run(s.frequency, s.time_of_day, s.day, utcnow()) if active else None
    return to_dict(s)


@router.delete("/report-subscriptions/{sid}")
async def sub_del(sid: str, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    s = await get_scoped(db, ctx, ReportSubscription, sid)
    if s.owner_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(s)
    return {"ok": True}


async def _burst_values(db: AsyncSession, ctx: Ctx, report: dict, by: str) -> list[tuple[str, dict]]:
    """RPT2-07: one part per account or entity, each built under the owner's own scope. Returns [(label, filters)]."""
    m = engine.load()[report["data_source"]]
    key = {"account": next((k for k in ("account", "from_account") if k in m["dimensions"]), None), "entity": "entity" if "entity" in m["dimensions"] else None}[by]
    if key is None:
        raise AppError("VALIDATION_ERROR", f"This report cannot be split by {by}.")
    res = await engine.query(db, ctx, m["id"], [key], [next(iter(m["measures"]))], limit=500)
    return [(str(r[key]), {key: r[key]}) for r in res["rows"] if r[key] != ""]


async def run_subscription(db: AsyncSession, sub: ReportSubscription, now: datetime) -> int:
    """Runs one subscription under its owner's current entitlements, so a part is never built from rows the owner can no longer see."""
    ctx = await build_ctx(db, sub.owner_id, sub.company_id)
    rep = runner.catalog()[sub.report_id]
    parts: list[tuple[str, dict]] = [("", {})] if sub.burst_by == "none" else await _burst_values(db, ctx, rep, sub.burst_by)
    n = 0
    for label, flt in parts:
        params = {**sub.params_json, "filters": {**(sub.params_json.get("filters") or {}), **flt}}
        res = await runner.run(db, ctx, sub.report_id, sub.variant, params)
        db.add(ReportRun(id=uuid7(), company_id=sub.company_id, report_key=sub.report_id, variant=sub.variant, status="done", params_json={**params, "burst": label} if label else params,
                         generated_by=sub.owner_id, schedule_id=sub.id, result_json={"columns": res["columns"], "rows": res["rows"][:2000], "totals": res["totals"], "row_count": len(res["rows"]),
                                                                                      "delivery": list((sub.delivery_json or {}).keys()), "format": sub.format}, created_by=sub.owner_id))
        n += 1
    sub.last_run_at = now
    sub.next_run_at = next_run(sub.frequency, sub.time_of_day, sub.day, now)
    return n


async def tick(db: AsyncSession) -> int:
    """Scheduler entry: runs every active subscription that is due. One failing subscription does not stop the rest."""
    now = utcnow()
    due = (await db.scalars(select(ReportSubscription).where(ReportSubscription.active.is_(True), ReportSubscription.next_run_at.is_not(None), ReportSubscription.next_run_at <= now))).all()
    done = 0
    for s in due:
        try:
            async with db.begin_nested():
                done += await run_subscription(db, s, now)
        except AppError:
            s.next_run_at = next_run(s.frequency, s.time_of_day, s.day, now)  # skip this occurrence, try the next
    return done


async def on_event(db: AsyncSession, event: str) -> int:
    """Event schedules (for example after a file load) run when the event is raised."""
    now = utcnow()
    n = 0
    for s in (await db.scalars(select(ReportSubscription).where(ReportSubscription.active.is_(True), ReportSubscription.frequency == "on_event", ReportSubscription.event == event))).all():
        try:
            async with db.begin_nested():
                n += await run_subscription(db, s, now)
        except AppError:
            continue
    return n


# ---- designer (RPT2-13) ----------------------------------------------------------------------------------------------------------------
_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}
_CMP = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}
FUNCS = {"IF", "RATIO", "PREV", "ABS", "ROUND", "PCT_CHANGE"}


def compile_expr(src: str, names: set[str]) -> ast.Expression:
    """Parses a calculation. Only arithmetic, comparisons, the functions IF, RATIO, PREV, PCT_CHANGE, ABS and ROUND, numbers and measure names are allowed."""
    if len(src) > 200:
        raise AppError("VALIDATION_ERROR", "A calculation can be at most 200 characters.")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as e:
        raise AppError("VALIDATION_ERROR", "The calculation could not be read. Check brackets and operators.") from e
    for n in ast.walk(tree):
        if isinstance(n, (ast.Expression, ast.Load, ast.BinOp, ast.UnaryOp, ast.USub, ast.UAdd, ast.Compare, ast.Constant, *_OPS, *_CMP)):
            if isinstance(n, ast.Constant) and not isinstance(n.value, (int, float)):
                raise AppError("VALIDATION_ERROR", "Calculations only use numbers and field names.")
            continue
        if isinstance(n, ast.Name):
            if n.id not in names and n.id not in FUNCS:
                raise AppError("VALIDATION_ERROR", f"'{n.id}' is not a measure in this report.")
            continue
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or n.func.id not in FUNCS or n.keywords:
                raise AppError("VALIDATION_ERROR", "Use only IF, RATIO, PREV, PCT_CHANGE, ABS or ROUND.")
            continue
        raise AppError("VALIDATION_ERROR", "That calculation uses something that is not allowed.")
    return tree


def _num(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def eval_expr(node: ast.AST, row: dict, prev: dict | None) -> Any:
    if isinstance(node, ast.Expression):
        return eval_expr(node.body, row, prev)
    if isinstance(node, ast.Constant):
        return Decimal(str(node.value))
    if isinstance(node, ast.Name):
        return _num(row.get(node.id))
    if isinstance(node, ast.UnaryOp):
        v = eval_expr(node.operand, row, prev)
        return None if v is None else (-v if isinstance(node.op, ast.USub) else v)
    if isinstance(node, ast.BinOp):
        a, b = eval_expr(node.left, row, prev), eval_expr(node.right, row, prev)
        if a is None or b is None:
            return None
        try:
            return _OPS[type(node.op)](a, b)
        except (DivisionByZero, InvalidOperation, ZeroDivisionError):
            return None
    if isinstance(node, ast.Compare):
        a, b = eval_expr(node.left, row, prev), eval_expr(node.comparators[0], row, prev)
        return None if a is None or b is None else _CMP[type(node.ops[0])](a, b)
    f, args = node.func.id, node.args  # type: ignore[attr-defined]
    if f == "IF":
        if len(args) != 3:
            raise AppError("VALIDATION_ERROR", "IF needs a condition and two values.")
        c = eval_expr(args[0], row, prev)
        return eval_expr(args[1] if c else args[2], row, prev)
    if f == "RATIO":
        return eval_expr(ast.BinOp(left=args[0], op=ast.Div(), right=args[1]), row, prev)
    if f in ("PREV", "PCT_CHANGE"):
        if len(args) != 1 or not isinstance(args[0], ast.Name):
            raise AppError("VALIDATION_ERROR", f"{f} takes one measure name.")
        before = _num(prev.get(args[0].id)) if prev else None
        if f == "PREV":
            return before
        now = _num(row.get(args[0].id))
        return None if before in (None, Decimal(0)) or now is None else (now - before) / before
    v = eval_expr(args[0], row, prev)
    if f == "ABS":
        return None if v is None else abs(v)
    return None if v is None else round(v, int(eval_expr(args[1], row, prev)) if len(args) > 1 else 0)


def apply_calcs(rows: list[dict], calcs: list[dict], names: set[str]) -> list[dict]:
    trees = []
    for c in calcs:
        trees.append((c["name"], compile_expr(c["expr"], names | {x["name"] for x in calcs})))
    prev = None
    for r in rows:
        for name, t in trees:
            v = eval_expr(t, r, prev)
            r[name] = None if v is None else format(v.quantize(Decimal("0.0001")) if isinstance(v, Decimal) else v, "f")
        prev = r
    return rows


class Calc(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,23}$")
    label: str = Field(max_length=60)
    expr: str


class Spec(BaseModel):
    dimensions: list[str] = Field(default_factory=list, max_length=4)
    measures: list[str] = Field(min_length=1, max_length=8)
    filters: dict = Field(default_factory=dict)
    date_from: str | None = None
    date_to: str | None = None
    calcs: list[Calc] = Field(default_factory=list, max_length=6)
    pivot: dict | None = None            # {"rows": dim, "columns": dim, "measure": name}
    chart: str = Field(default="none", pattern="^(none|bar|line|pie|stacked)$")
    cond_format: list[dict] = Field(default_factory=list, max_length=10)   # {"field","op","value","style"}
    sort: str | None = None
    desc: bool = True


class UserReportIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    model: str
    spec: Spec
    shared: bool = False


async def _run_spec(db: AsyncSession, ctx: Ctx, model: str, spec: Spec) -> dict:
    m = engine.load().get(model)
    if m is None or (m.get("bank_only") and not ctx.is_bank):
        raise AppError("NOT_FOUND", "Data model not found.")
    res = await engine.query(db, ctx, model, spec.dimensions, spec.measures, spec.filters, spec.date_from, spec.date_to, spec.sort, spec.desc, 5000)
    rows = apply_calcs(res["rows"], [c.model_dump() for c in spec.calcs], set(spec.measures))
    cols = [{"key": d, "label": res["labels"][d], "kind": "text"} for d in spec.dimensions] + [{"key": x, "label": res["labels"][x], "kind": "number", "help": res["definitions"][x]} for x in spec.measures] \
        + [{"key": c.name, "label": c.label, "kind": "number", "help": f"Calculated: {c.expr}"} for c in spec.calcs]
    out: dict[str, Any] = {"columns": cols, "rows": rows, "totals": res["totals"], "chart": spec.chart}
    if spec.pivot:
        pv = spec.pivot
        if pv.get("rows") not in spec.dimensions or pv.get("columns") not in spec.dimensions or pv.get("measure") not in spec.measures + [c.name for c in spec.calcs]:
            raise AppError("VALIDATION_ERROR", "A pivot needs a row field and a column field from the chosen fields, and one measure.")
        heads = sorted({str(r[pv["columns"]]) for r in rows})
        table: dict[str, dict] = {}
        for r in rows:
            table.setdefault(str(r[pv["rows"]]), {})[str(r[pv["columns"]])] = r.get(pv["measure"])
        out["pivot"] = {"columns": heads, "rows": [{"key": k, **{h: v.get(h) for h in heads}} for k, v in sorted(table.items())]}
    styles: list[dict] = []
    for i, r in enumerate(rows):
        for rule in spec.cond_format:
            a, b = _num(r.get(rule.get("field"))), _num(rule.get("value"))
            if a is not None and b is not None and rule.get("op") in ("<", "<=", ">", ">=", "==") and {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b}[rule["op"]]:
                styles.append({"row": i, "field": rule["field"], "style": rule.get("style", "warn")})
    out["styles"] = styles
    return out


@router.post("/user-reports/preview")
async def ur_preview(body: UserReportIn, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _run_spec(db, ctx, body.model, body.spec)


@router.post("/user-reports")
async def ur_add(body: UserReportIn, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    await _run_spec(db, ctx, body.model, body.spec)  # reject a broken definition at save time
    u = UserReport(id=uuid7(), company_id=ctx.company_id, owner_id=ctx.user_id, name=body.name, model=body.model, spec_json=body.spec.model_dump(), shared=body.shared, created_by=ctx.user_id)
    db.add(u)
    await audit(db, ctx, "user_report.saved", "user_report", u.id, after={"name": u.name, "model": u.model})
    return to_dict(u)


@router.get("/user-reports")
async def ur_list(ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(UserReport).where(UserReport.company_id == ctx.company_id, or_(UserReport.owner_id == ctx.user_id, UserReport.shared.is_(True))).order_by(UserReport.name))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.post("/user-reports/{uid}/run")
async def ur_run(uid: str, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await get_scoped(db, ctx, UserReport, uid)
    if u.owner_id != ctx.user_id and not u.shared:
        raise AppError("NOT_FOUND")
    await audit(db, ctx, "report.run", "user_report", u.id, after={"name": u.name})
    return await _run_spec(db, ctx, u.model, Spec(**u.spec_json))


@router.delete("/user-reports/{uid}")
async def ur_del(uid: str, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await get_scoped(db, ctx, UserReport, uid)
    if u.owner_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Only the owner can delete this report.")
    await db.delete(u)
    return {"ok": True}


_ = (Query, date)
