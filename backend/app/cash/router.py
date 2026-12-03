"""Cash projection API (SPEC_CASH_PROJECTION section 11).

Reads need liquidity.view; anything that changes plans, scenarios or assumptions needs liquidity.forecast.edit. Requests that only compute (the slider
fast path, compare, sensitivity) use a read session so they never hold the writer lock. Refresh and backtests start their own write session, so they run
as background tasks (CLAUDE.md: a POST holds the writer lock for the whole request)."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cash import catalog, proposals as _proposals, service as S  # noqa: F401  (proposals registers the cash_plan and cash_assumption kinds)
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_read, read_session, write_session
from app.core.deps import Ctx, get_scoped, require, require_bo
from app.core.errors import AppError
from app.core.types import uuid7
from app.models.cash import (CashBuffer, CashFlow, CashOpenItem, CashOptRun, CashPlanItem, CashScenario, CashScenarioVersion, CashSettings, CashSnapshot, CashStressTemplate,
                             CashTimingProfile)
from app.models.identity import Company

router = APIRouter(tags=["cash"])
log = logging.getLogger("etreasury.cash")
VIEW, EDIT = "liquidity.view", "liquidity.forecast.edit"
TASKS: set[asyncio.Task] = set()
RUNNING: dict[str, str] = {}          # company_id -> what is running in the background


def _spawn(key: str, what: str, coro) -> bool:  # noqa: ANN001
    if key in RUNNING:
        return False
    RUNNING[key] = what

    async def wrap() -> None:
        try:
            await coro
        except Exception:  # noqa: BLE001
            log.exception("cash background task failed: %s", what)
        finally:
            RUNNING.pop(key, None)
    t = asyncio.create_task(wrap())
    TASKS.add(t)
    t.add_done_callback(TASKS.discard)
    return True


async def _refresh_bg(company_id: str, backtest: bool = False) -> None:
    async with write_session() as s:
        await S.refresh(s, company_id)
    if backtest:
        async with write_session() as s:
            await S.backtest(s, company_id)


def _company(ctx: Ctx) -> str:
    if not ctx.company_id:
        raise AppError("FORBIDDEN", "Cash projection works on one company at a time. Bank staff use the SAM liquidity view.")
    return ctx.company_id


async def _base(db: AsyncSession, ctx: Ctx) -> S.Base:
    cid = _company(ctx)
    if not await S.has_data(db, cid):
        raise AppError("NOT_FOUND", "There is no cash data for this company yet. Upload open invoices and bills on the Data inputs page, then refresh.")
    b = await S.get_base(db, cid)
    if b.snapshot_id is None:
        _spawn(cid, "refresh", _refresh_bg(cid))
    return b


async def _templates(db: AsyncSession, ctx: Ctx) -> dict:
    return S.templates_for(await S.stress_rows(db, _company(ctx)))


# ---- projection and the Studio ---------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/status")
async def status(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    cid = _company(ctx)
    snap = await S.latest_snapshot(db, cid)
    n_bt = await db.scalar(select(func.count()).select_from(CashSnapshot).where(CashSnapshot.company_id == cid, CashSnapshot.kind == "backtest")) or 0
    return {"has_data": await S.has_data(db, cid), "snapshot": {"id": snap.id, "as_of": snap.as_of, "created_at": snap.created_at.isoformat(), "ms": snap.ms, "paths": snap.paths} if snap else None,
            "fresh": bool(snap and snap.as_of == clock.today().isoformat()), "backtests": n_bt, "running": RUNNING.get(cid), "can_edit": ctx.has(EDIT)}


@router.get("/cash/projection")
async def projection(scope: str = "company", horizon: str = Query("13w", pattern="^(14d|13w)$"), ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """CUI-01: the base projection with P10/P50/P90, breach chance, low point and headroom."""
    b = await _base(db, ctx)
    return S.payload(b, scope, [], await _templates(db, ctx), horizon=horizon)


class RunIn(BaseModel):
    scope: str = "company"
    horizon: str = Field(default="13w", pattern="^(14d|13w)$")
    levers: list[dict] = Field(default_factory=list, max_length=30)
    controls: dict[str, Any] = Field(default_factory=dict)
    simulate: bool = False


@router.post("/cash/run")
async def run(body: RunIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """SIM-04: rerun with levers. Fast path by default (under 300 ms); simulate=true runs the Monte Carlo (interactive path count)."""
    b = await _base(db, ctx)
    lv = [*body.levers, *S.levers_from_controls(b, body.controls)]
    t0 = time.perf_counter()
    out = S.payload(b, body.scope, lv, await _templates(db, ctx), simulate=body.simulate, horizon=body.horizon)
    out["ms"] = int((time.perf_counter() - t0) * 1000)
    return out


@router.get("/cash/controls")
async def controls(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """CV-06 and CV-05: the lever panel built from the data, the tornado, the lever catalogue and the stress templates."""
    b = await _base(db, ctx)
    tpl = await _templates(db, ctx)
    return {"controls": S.controls(b), "tornado": S.tornado(b, tpl), "levers": catalog.levers(), "stress_templates": [{k: v for k, v in t.items() if k != "levers"} | {"levers": t["levers"]}
                                                                                                                       for t in tpl.values()]}


@router.post("/cash/refresh")
async def refresh(ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """CP-19: an on-demand refresh. It runs in the background; poll /cash/status."""
    cid = _company(ctx)
    started = _spawn(cid, "refresh", _refresh_bg(cid))
    await audit(db, ctx, "cash.refresh", "company", cid)
    return {"started": started, "running": RUNNING.get(cid)}


@router.post("/cash/backtest")
async def run_backtest(ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """ACC-03: rebuild the 26-week backtest and score accuracy, in the background."""
    cid = _company(ctx)

    async def go() -> None:
        async with write_session() as s:
            await S.backtest(s, cid)
    started = _spawn(cid, "backtest", go())
    await audit(db, ctx, "cash.backtest", "company", cid)
    return {"started": started, "running": RUNNING.get(cid)}


# ---- flows and plan items (CUI-02) --------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/flows")
async def flows(scope: str = "company", layer: str | None = None, category: str | None = None, certainty: str | None = None, deferrable: bool | None = None,
                q: str | None = Query(None, max_length=80), week: int | None = Query(None, ge=1, le=60), page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
                ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """Every flow in the horizon with filters; amounts in the flow's own currency plus the expected amount in USD."""
    b = await _base(db, ctx)
    from app.cash.engine import core

    keep, _ = S.scope_cells(b.inp, scope)
    wi = core.week_index(b.as_of, b.inp.horizon)
    names = catalog.category_names()
    rows = []
    for f in b.inp.flows:
        d = f.expected_day
        if f.cell not in keep or not (0 <= d < b.inp.horizon):
            continue
        if (layer and f.layer != layer) or (category and f.category != category) or (certainty and f.certainty != certainty) or (deferrable is not None and f.deferrable != deferrable):
            continue
        w = int(wi[d]) + 1
        if week and w != week:
            continue
        cp = b.meta.names.get(f.counterparty or "", "")
        if q and q.lower() not in f"{f.label} {cp} {names.get(f.category, '')}".lower():
            continue
        usd = f.amount * f.prob * (b.inp.fx_spot.get(f.currency, 1.0) if f.currency != "USD" else 1.0)
        rows.append({"key": f.key, "date": (b.as_of + timedelta(days=d)).isoformat(), "week": w, "label": f.label, "counterparty": cp or None, "category": f.category,
                     "category_label": names.get(f.category, f.category), "layer": f.layer, "certainty": f.certainty, "probability_bps": S.bps(f.prob), "currency": f.currency,
                     "amount": S.money(f.amount), "expected_usd": S.money(usd), "deferrable": f.deferrable, "overdue": f.overdue, "source_type": f.source_type, "source_ref": f.source_ref,
                     "entity": b.meta.entities.get(f.cell.split("|")[0]), "spread_days": (max(f.offsets) - min(f.offsets)) if f.offsets else 0})
    rows.sort(key=lambda r: (r["date"], -abs(float(r["expected_usd"]))))
    patterns = [{"category": p.category, "label": p.label, "source": p.source, "expected_usd": S.money(float(p.mean.sum()))} for p in b.inp.patterns if p.cell in keep]
    return {"total": len(rows), "items": rows[(page - 1) * size: page * size], "patterns": patterns, "page": page, "size": size,
            "categories": [{"code": k, "name": v} for k, v in names.items()]}


class PlanIn(BaseModel):
    date: date
    amount: str
    direction: str = Field(pattern="^(in|out)$")
    category: str
    description: str = Field(min_length=2, max_length=160)
    entity_id: str | None = None
    account_id: str | None = None
    currency: str = Field(default="USD", min_length=3, max_length=3)
    probability_bps: int = Field(default=10000, ge=0, le=10000)
    deferrable: bool = False
    latest_date: date | None = None
    defer_penalty_bps: int = Field(default=0, ge=0, le=5000)


def _amount(v: str) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        raise AppError("VALIDATION_ERROR", "Enter the amount as a number, for example 1250000.00.") from None
    if d <= 0:
        raise AppError("VALIDATION_ERROR", "The amount must be more than zero. Use the direction to say whether it comes in or goes out.")
    return d.quantize(Decimal("0.01"))


def _check_plan(body: PlanIn) -> None:
    if body.category not in catalog.categories()["categories"]:
        raise AppError("VALIDATION_ERROR", "Pick a category from the list.")
    if body.deferrable and body.category in catalog.never_defer():
        raise AppError("VALIDATION_ERROR", "Payroll, taxes and debt service cannot be marked deferrable.")
    if body.latest_date and body.latest_date < body.date:
        raise AppError("VALIDATION_ERROR", "The latest date must be on or after the date.")


def _invalidate(cid: str) -> None:
    S.CACHE.pop(cid, None)


@router.get("/cash/plan-items")
async def plan_items(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(CashPlanItem).where(CashPlanItem.company_id == _company(ctx), CashPlanItem.status == "active").order_by(CashPlanItem.date))).all()
    return {"items": [_plan_dict(p) for p in rows]}


def _plan_dict(p: CashPlanItem) -> dict:
    return {"id": p.id, "date": p.date, "amount": str(p.amount), "direction": p.direction, "category": p.category, "description": p.description, "currency": p.currency,
            "entity_id": p.entity_id, "account_id": p.account_id, "probability_bps": p.probability_bps, "deferrable": p.deferrable, "latest_date": p.latest_date,
            "defer_penalty_bps": p.defer_penalty_bps, "import_batch": p.import_batch, "version": p.version}


@router.post("/cash/plan-items")
async def add_plan(body: PlanIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    _check_plan(body)
    p = CashPlanItem(id=uuid7(), company_id=_company(ctx), entity_id=body.entity_id, account_id=body.account_id, currency=body.currency.upper(), date=body.date.isoformat(),
                     amount=_amount(body.amount), direction=body.direction, category=body.category, description=body.description, probability_bps=body.probability_bps,
                     deferrable=body.deferrable, latest_date=body.latest_date.isoformat() if body.latest_date else None, defer_penalty_bps=body.defer_penalty_bps, created_by=ctx.user_id)
    db.add(p)
    await audit(db, ctx, "cash.plan.created", "cash_plan_item", p.id, after=_plan_dict(p))
    _invalidate(ctx.company_id)
    return _plan_dict(p)


@router.patch("/cash/plan-items/{pid}")
async def edit_plan(pid: str, body: PlanIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    _check_plan(body)
    p = await get_scoped(db, ctx, CashPlanItem, pid)
    before = _plan_dict(p)
    p.date, p.amount, p.direction, p.category, p.description = body.date.isoformat(), _amount(body.amount), body.direction, body.category, body.description
    p.currency, p.entity_id, p.account_id, p.probability_bps = body.currency.upper(), body.entity_id, body.account_id, body.probability_bps
    p.deferrable, p.latest_date, p.defer_penalty_bps = body.deferrable, body.latest_date.isoformat() if body.latest_date else None, body.defer_penalty_bps
    p.version += 1
    await audit(db, ctx, "cash.plan.changed", "cash_plan_item", p.id, before=before, after=_plan_dict(p))
    _invalidate(ctx.company_id)
    return _plan_dict(p)


@router.delete("/cash/plan-items/{pid}")
async def delete_plan(pid: str, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, CashPlanItem, pid)
    p.status = "deleted"
    await audit(db, ctx, "cash.plan.deleted", "cash_plan_item", p.id)
    _invalidate(ctx.company_id)
    return {"ok": True}


PLAN_COLUMNS = ("date", "amount", "direction", "category", "description")


@router.post("/cash/plan-items/import")
async def import_plan(file: UploadFile = File(...), ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """CP-15 / FI-145: a budget CSV with columns date, amount, direction, category, description (optional: currency, probability_pct, deferrable, latest_date)."""
    raw = await file.read()
    if len(raw) > 2_000_000:
        raise AppError("VALIDATION_ERROR", "The file is larger than 2 MB. Split it and try again.")
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    except UnicodeDecodeError:
        raise AppError("VALIDATION_ERROR", "Save the file as CSV (UTF-8) and try again.") from None
    missing = [c for c in PLAN_COLUMNS if not rows or c not in rows[0]]
    if missing:
        raise AppError("VALIDATION_ERROR", f"The file needs these columns: {', '.join(PLAN_COLUMNS)}. Missing: {', '.join(missing)}.")
    batch = f"BUDGET-{clock.today().isoformat()}-{uuid7()[-6:]}"
    ok, errors = 0, []
    for i, r in enumerate(rows, start=2):
        try:
            body = PlanIn(date=r["date"], amount=r["amount"], direction=(r["direction"] or "").strip().lower(), category=(r["category"] or "").strip(), description=r["description"],
                          currency=(r.get("currency") or "USD").strip() or "USD", probability_bps=int(float(r.get("probability_pct") or 100) * 100),
                          deferrable=(r.get("deferrable") or "").strip().lower() in ("yes", "y", "true", "1"), latest_date=r.get("latest_date") or None)
            _check_plan(body)
            db.add(CashPlanItem(id=uuid7(), company_id=_company(ctx), currency=body.currency.upper(), date=body.date.isoformat(), amount=_amount(body.amount), direction=body.direction,
                                category=body.category, description=body.description, probability_bps=body.probability_bps, deferrable=body.deferrable,
                                latest_date=body.latest_date.isoformat() if body.latest_date else None, import_batch=batch, created_by=ctx.user_id))
            ok += 1
        except AppError as e:
            errors.append({"row": i, "error": e.message})
        except Exception as e:  # noqa: BLE001  (pydantic validation and parsing errors become a row message)
            errors.append({"row": i, "error": str(e).splitlines()[0][:160]})
    await audit(db, ctx, "cash.plan.imported", "cash_plan_item", batch, after={"rows": ok, "errors": len(errors)})
    _invalidate(ctx.company_id)
    return {"batch": batch, "loaded": ok, "errors": errors[:50]}


class OpenItemIn(BaseModel):
    expected_date: date | None = None
    expected_note: str | None = Field(default=None, max_length=200)
    deferrable: bool | None = None
    latest_date: date | None = None


@router.patch("/cash/open-items/{oid}")
async def edit_open_item(oid: str, body: OpenItemIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """CUI-02: set a promised date on an invoice, or mark a bill deferrable with its latest date."""
    it = await get_scoped(db, ctx, CashOpenItem, oid)
    if it.status != "open":
        raise AppError("CONFLICT", "This item is already paid or written off.")
    before = {"expected_date": it.expected_date, "deferrable": it.deferrable, "latest_date": it.latest_date}
    if body.expected_date is not None:
        it.expected_date, it.expected_note, it.expected_set_at = body.expected_date.isoformat(), body.expected_note, __import__("app.core.types", fromlist=["utcnow"]).utcnow()
    if body.deferrable is not None:
        if it.kind != "ap":
            raise AppError("VALIDATION_ERROR", "Only supplier bills can be deferred.")
        it.deferrable = body.deferrable
    if body.latest_date is not None:
        it.latest_date = body.latest_date.isoformat()
    await audit(db, ctx, "cash.open_item.changed", "cash_open_item", it.id, before=before, after={"expected_date": it.expected_date, "deferrable": it.deferrable, "latest_date": it.latest_date})
    _invalidate(ctx.company_id)
    return {"id": it.id, "expected_date": it.expected_date, "deferrable": it.deferrable, "latest_date": it.latest_date}


@router.get("/cash/open-items")
async def open_items(kind: str = Query("ar", pattern="^(ar|ap)$"), q: str | None = Query(None, max_length=80), page: int = Query(1, ge=1), ctx: Ctx = Depends(require(VIEW)),
                     db: AsyncSession = Depends(get_db_read)):
    query = select(CashOpenItem).where(CashOpenItem.company_id == _company(ctx), CashOpenItem.kind == kind, CashOpenItem.status == "open")
    if q:
        query = query.where((CashOpenItem.counterparty_name.ilike(f"%{q}%")) | (CashOpenItem.ref.ilike(f"%{q}%")))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await db.scalars(query.order_by(CashOpenItem.due_date).offset((page - 1) * 50).limit(50))).all()
    return {"total": total, "items": [{"id": i.id, "ref": i.ref, "counterparty": i.counterparty_name, "segment": i.segment, "currency": i.currency, "amount": str(i.amount),
                                       "issue_date": i.issue_date, "due_date": i.due_date, "expected_date": i.expected_date, "expected_note": i.expected_note, "deferrable": i.deferrable,
                                       "latest_date": i.latest_date, "discount_bps": i.discount_bps} for i in rows]}


# ---- snapshots and 'what changed' --------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/snapshots")
async def snapshots(kind: str | None = Query(None, pattern="^(refresh|backtest|intraday)$"), ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    q = select(CashSnapshot).where(CashSnapshot.company_id == _company(ctx)).order_by(CashSnapshot.as_of.desc(), CashSnapshot.created_at.desc()).limit(80)
    if kind:
        q = q.where(CashSnapshot.kind == kind)
    out = []
    for sn in (await db.scalars(q)).all():
        m = ((sn.metrics_json or {}).get("scopes") or {}).get("company") or {}
        out.append({"id": sn.id, "as_of": sn.as_of, "kind": sn.kind, "created_at": sn.created_at.isoformat(), "ms": sn.ms, "paths": sn.paths, "seed": sn.seed,
                    "low": S.money(m.get("low")), "low_week": (m.get("low_week") or 0) + 1, "peak_bps": m.get("peak_bps"), "model_versions": sn.model_versions_json})
    return {"items": out}


@router.get("/cash/snapshots/{a}/diff/{b}")
async def snapshot_diff(a: str, b: str, week: int | None = Query(None, ge=1, le=13), ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """CFA-01 / CV-07: why the expected balance at a week changed between two snapshots."""
    return await S.what_changed(db, _company(ctx), a, b, week)


@router.get("/cash/what-changed")
async def what_changed(since: date | None = None, week: int | None = Query(None, ge=1, le=13), ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """Today's snapshot against the last one before `since` (default: the most recent earlier snapshot, e.g. Friday's)."""
    cid = _company(ctx)
    cur = await S.latest_snapshot(db, cid)
    if cur is None:
        raise AppError("NOT_FOUND", "There is no projection yet. Refresh first.")
    prev = await S.prior_snapshot(db, cid, since or date.fromisoformat(cur.as_of))
    if prev is None:
        raise AppError("NOT_FOUND", "There is no earlier projection to compare with yet. Run the backtest on the Accuracy page.")
    return await S.what_changed(db, cid, prev.id, cur.id, week)


# ---- scenarios (CUI-03) -----------------------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/levers")
async def lever_catalogue(ctx: Ctx = Depends(require(VIEW))):
    return {"levers": catalog.levers(), "actions": {k: v for k, v in catalog.actions().items() if k != "never_defer"}, "never_defer": sorted(catalog.never_defer())}


@router.get("/cash/stress-templates")
async def stress_templates(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    return {"items": [{"code": k, **{x: v.get(x) for x in ("name", "description", "levers", "published_by")}} for k, v in (await _templates(db, ctx)).items()]}


class ScenarioIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    levers: list[dict] = Field(default_factory=list, max_length=30)
    note: str = Field(default="", max_length=200)


@router.get("/cash/scenarios")
async def scenarios(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(CashScenario).where(CashScenario.company_id == _company(ctx), CashScenario.status != "archived").order_by(CashScenario.updated_at.desc()))).all()
    names = S.CACHE[ctx.company_id].meta.names if ctx.company_id in S.CACHE else {}
    return {"items": [S.scenario_dict(r, names) for r in rows]}


@router.post("/cash/scenarios")
async def create_scenario(body: ScenarioIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    sc = await S.save_scenario(db, ctx, None, body.name, body.description, body.levers, body.note or "Created")
    await audit(db, ctx, "cash.scenario.created", "cash_scenario", sc.id, after={"name": sc.name, "levers": len(body.levers)})
    return S.scenario_dict(sc)


@router.get("/cash/scenarios/{sid}")
async def get_scenario(sid: str, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    sc = await get_scoped(db, ctx, CashScenario, sid)
    vers = (await db.scalars(select(CashScenarioVersion).where(CashScenarioVersion.scenario_id == sid).order_by(CashScenarioVersion.version_no))).all()
    opts = (await db.scalars(select(CashOptRun).where(CashOptRun.scenario_id == sid).order_by(CashOptRun.created_at.desc()).limit(10))).all()
    return {**S.scenario_dict(sc), "versions": [{"version": v.version_no, "levers": v.levers_json, "note": v.change_note, "by": v.changed_by, "at": v.created_at.isoformat()} for v in vers],
            "opt_runs": [_opt_dict(o) for o in opts]}


@router.put("/cash/scenarios/{sid}")
async def update_scenario(sid: str, body: ScenarioIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    sc = await S.save_scenario(db, ctx, sid, body.name, body.description, body.levers, body.note or "Levers changed")
    await audit(db, ctx, "cash.scenario.changed", "cash_scenario", sc.id, after={"version": sc.version})
    return S.scenario_dict(sc)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(draft|shared|archived)$")


@router.post("/cash/scenarios/{sid}/status")
async def scenario_status(sid: str, body: StatusIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    sc = await get_scoped(db, ctx, CashScenario, sid)
    if sc.status == "approved" and body.status != "archived":
        raise AppError("CONFLICT", "An approved scenario can only be archived.")
    sc.status = body.status
    await audit(db, ctx, "cash.scenario.status", "cash_scenario", sc.id, after={"status": sc.status})
    return S.scenario_dict(sc)


class ScopeIn(BaseModel):
    scope: str = "company"
    horizon: str = Field(default="13w", pattern="^(14d|13w)$")


@router.post("/cash/scenarios/{sid}/run")
async def run_scenario(sid: str, body: ScopeIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    sc = await get_scoped(db, ctx, CashScenario, sid)
    b = await _base(db, ctx)
    return S.payload(b, body.scope, sc.levers_json, await _templates(db, ctx), horizon=body.horizon)


@router.post("/cash/scenarios/{sid}/simulate")
async def simulate_scenario(sid: str, body: ScopeIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db, scope="function")):
    """Monte Carlo for a saved scenario; the run and its metrics are recorded (SIM-08)."""
    sc = await get_scoped(db, ctx, CashScenario, sid)
    b = await _base(db, ctx)
    t0 = time.perf_counter()
    out = S.payload(b, body.scope, sc.levers_json, await _templates(db, ctx), simulate=True, horizon=body.horizon)
    ms = int((time.perf_counter() - t0) * 1000)
    sc.metrics_json = {"low": out["kpis"]["low"], "low_week": out["kpis"]["low_week"], "peak_bps": out["kpis"]["peak_bps"], "peak_week": out["kpis"]["peak_week"],
                       "headroom": out["kpis"]["headroom"], "as_of": b.as_of.isoformat()}
    await S.record_sim(db, ctx, sid, b, sc.levers_json, sc.metrics_json, int(b.meta.settings.get("interactive_paths", 500)), ms)
    return out


class CompareIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=4)
    scenarios: list[dict] = Field(default_factory=list, max_length=4)


@router.post("/cash/scenarios/compare")
async def compare(body: CompareIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """SIM-05: up to four scenarios side by side, each simulated."""
    b = await _base(db, ctx)
    items = [*body.scenarios]
    for sid in body.ids:
        sc = await get_scoped(db, ctx, CashScenario, sid)
        items.append({"id": sc.id, "name": sc.name, "levers": sc.levers_json})
    if not items:
        raise AppError("VALIDATION_ERROR", "Pick at least one scenario to compare.")
    return S.compare(b, items[:4], await _templates(db, ctx))


class SensIn(BaseModel):
    levers: list[dict] = Field(default_factory=list, max_length=30)
    candidates: list[dict] = Field(default_factory=list, max_length=12)
    metric: str = Field(default="low", pattern="^(low|breach)$")


@router.post("/cash/sensitivity")
async def sensitivity(body: SensIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """SIM-06: how far each candidate lever moves the low point (or peak breach chance) on top of the given levers."""
    b = await _base(db, ctx)
    tpl = await _templates(db, ctx)
    cands = body.candidates or [{"label": t["label"], "lever": t["lever"]} for t in S.tornado(b, tpl)]
    return {"items": S.sensitivity(b, body.levers, cands, tpl, body.metric)}


class OptIn(BaseModel):
    levers: list[dict] = Field(default_factory=list, max_length=30)
    controls: dict[str, Any] = Field(default_factory=dict)
    goal_bps: int | None = Field(default=None, ge=100, le=5000)
    allowed: list[str] = Field(default_factory=list)
    scenario_id: str | None = None


def _opt_dict(o: CashOptRun) -> dict:
    return {"id": o.id, "scenario_id": o.scenario_id, "goal": o.goal_json, "actions": o.actions_json, "cost": str(o.cost), "verified": o.verified, "method": o.method, "rounds": o.rounds,
            "before": o.before_json, "after": o.after_json, "status": o.status, "proposal_id": o.proposal_id, "created_at": o.created_at.isoformat()}


@router.post("/cash/optimise")
async def optimise_(body: OptIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db, scope="function")):
    """OPT-01..04: 'Find the smallest fix'. The answer is a proposal; nothing is executed."""
    b = await _base(db, ctx)
    levers = list(body.levers)
    if body.scenario_id:
        sc = await get_scoped(db, ctx, CashScenario, body.scenario_id)
        levers = list(sc.levers_json) + levers
    levers += S.levers_from_controls(b, body.controls)
    allowed = set(body.allowed) & set(k for k in catalog.actions() if k != "never_defer") if body.allowed else None
    res = S.find_fix(b, levers, await _templates(db, ctx), body.goal_bps, allowed)
    run_ = await S.record_opt(db, ctx, body.scenario_id, b, res)
    return {**res, "opt_run_id": run_.id}


@router.post("/cash/scenarios/{sid}/optimise")
async def optimise_scenario(sid: str, body: OptIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db, scope="function")):
    body.scenario_id = sid
    return await optimise_(body, ctx, db)


class InvestIn(BaseModel):
    levers: list[dict] = Field(default_factory=list, max_length=30)
    goal_bps: int | None = Field(default=None, ge=100, le=5000)


@router.post("/cash/invest")
async def invest(body: InvestIn, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """OPT-05: 'How much can I invest?' for each term, verified by simulation."""
    b = await _base(db, ctx)
    return S.invest(b, body.levers, await _templates(db, ctx), body.goal_bps)


@router.post("/cash/opt-runs/{oid}/propose")
async def propose(oid: str, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """OPT-04: send an optimiser result for approval. It goes to the proposals inbox; accepting it creates drafts that follow the normal approval flow."""
    from app.cash.proposals import propose_plan

    o = await get_scoped(db, ctx, CashOptRun, oid)
    if not o.actions_json:
        raise AppError("VALIDATION_ERROR", "This result has no actions to send.")
    if o.proposal_id:
        raise AppError("CONFLICT", "This result has already been sent for approval.")
    p = await propose_plan(db, ctx, o)
    return {"proposal_id": p.id, "status": p.status}


# ---- accuracy (CUI-04) -------------------------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/accuracy")
async def accuracy(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    cid = _company(ctx)
    out = await S.accuracy_summary(db, cid)
    out["running"] = RUNNING.get(cid)
    out["names"] = catalog.category_names()
    return out


@router.get("/cash/accuracy/{snapshot_id}")
async def accuracy_detail(snapshot_id: str, ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """CV-13: forecast vs actual for one backtested snapshot: the old band, the expected line and what actually happened."""
    sn = await get_scoped(db, ctx, CashSnapshot, snapshot_id)
    return await S.forecast_vs_actual(db, sn)


# ---- assumptions (CUI-05) ----------------------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/assumptions")
async def assumptions(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    cid = _company(ctx)
    from app.cash import collectors

    st = await collectors.settings_for(db, cid)
    bufs = (await db.scalars(select(CashBuffer).where(CashBuffer.company_id == cid))).all()
    b = S.CACHE.get(cid)
    profiles = (b.meta.profiles if b else {}) or {}
    overrides = {p.counterparty_ref: p.override_json for p in (await db.scalars(select(CashTimingProfile).where(CashTimingProfile.company_id == cid))).all() if p.override_json}
    names = b.meta.names if b else {}
    prof = sorted([{"ref": k, "name": names.get(k, k), **v, "override": overrides.get(k)} for k, v in profiles.items()], key=lambda x: -x["n"])[:120]
    return {"settings": {k: v for k, v in st.items() if k not in ("master_account_id", "cash_types", "exclude_subtypes")},
            "buffers": [{"id": x.id, "scope_type": x.scope_type, "scope_id": x.scope_id, "kind": x.kind, "amount": str(x.amount), "currency": x.currency, "label": x.label, "source": x.source}
                        for x in bufs], "profiles": prof, "categories": list(catalog.categories()["categories"].values())}


class SettingsIn(BaseModel):
    comfort_bps: int | None = Field(default=None, ge=100, le=5000)
    paths: int | None = Field(default=None, ge=200, le=5000)
    interactive_paths: int | None = Field(default=None, ge=100, le=2000)
    range_pct: int | None = Field(default=None, pattern=None, ge=80, le=90)
    balance_basis: str | None = Field(default=None, pattern="^(available|ledger|collected)$")
    fx_vol: dict[str, float] | None = None
    bank_view_opt_in: bool | None = None


@router.put("/cash/assumptions/settings")
async def put_settings(body: SettingsIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    cid = _company(ctx)
    row = await db.scalar(select(CashSettings).where(CashSettings.company_id == cid))
    if row is None:
        row = CashSettings(id=uuid7(), company_id=cid, settings_json={})
        db.add(row)
    before = dict(row.settings_json or {})
    new = {k: v for k, v in body.model_dump().items() if v is not None}
    if "fx_vol" in new and any(not (0 < float(v) < 1) for v in new["fx_vol"].values()):
        raise AppError("VALIDATION_ERROR", "FX volatility is a yearly fraction between 0 and 1, for example 0.08 for 8%.")
    row.settings_json = {**before, **new}
    await audit(db, ctx, "cash.settings.changed", "cash_settings", row.id, before=before, after=row.settings_json)
    _invalidate(cid)
    return {"settings": row.settings_json}


class BufferIn(BaseModel):
    scope_type: str = Field(default="company", pattern="^(company|entity|currency)$")
    scope_id: str | None = None
    kind: str = Field(default="buffer", pattern="^(buffer|covenant|ceiling)$")
    amount: str
    currency: str = Field(default="USD", min_length=3, max_length=3)
    label: str = Field(default="", max_length=80)


@router.post("/cash/assumptions/buffers")
async def add_buffer(body: BufferIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    cid = _company(ctx)
    row = await db.scalar(select(CashBuffer).where(CashBuffer.company_id == cid, CashBuffer.scope_type == body.scope_type, CashBuffer.scope_id == (body.scope_id or cid),
                                                   CashBuffer.kind == body.kind))
    if row is None:
        row = CashBuffer(id=uuid7(), company_id=cid, scope_type=body.scope_type, scope_id=body.scope_id or cid, kind=body.kind, amount=Decimal(0), currency=body.currency.upper())
        db.add(row)
    if row.source == "bank" and Decimal(body.amount or "0") < row.amount:
        raise AppError("FORBIDDEN", "The bank set a floor for this buffer. You can raise it but not lower it.")
    before = str(row.amount)
    row.amount, row.label, row.currency = _amount(body.amount), body.label or row.label, body.currency.upper()
    await audit(db, ctx, "cash.buffer.changed", "cash_buffer", row.id, before={"amount": before}, after={"amount": str(row.amount), "kind": row.kind})
    _invalidate(cid)
    return {"id": row.id, "amount": str(row.amount)}


class ProfileIn(BaseModel):
    mean_days: float | None = Field(default=None, ge=-30, le=120)
    note: str = Field(default="", max_length=200)
    clear: bool = False


@router.put("/cash/assumptions/profiles/{ref}")
async def override_profile(ref: str, body: ProfileIn, ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """Override a counterparty's timing: 'assume they pay N days after the due date'. Learned history stays; the override wins until cleared."""
    from app.cash.proposals import set_profile_override

    return await set_profile_override(db, ctx, ref, None if body.clear else body.mean_days, body.note)


# ---- data inputs (CUI-06) -----------------------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/inputs")
async def inputs(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    cid = _company(ctx)
    snap = await S.latest_snapshot(db, cid)
    counts = dict((await db.execute(select(CashOpenItem.kind, func.count()).where(CashOpenItem.company_id == cid, CashOpenItem.status == "open").group_by(CashOpenItem.kind))).all())
    latest = dict((await db.execute(select(CashOpenItem.kind, func.max(CashOpenItem.created_at)).where(CashOpenItem.company_id == cid).group_by(CashOpenItem.kind))).all())
    plans = await db.scalar(select(func.count()).select_from(CashPlanItem).where(CashPlanItem.company_id == cid, CashPlanItem.status == "active")) or 0
    return {"snapshot": {"as_of": snap.as_of, "created_at": snap.created_at.isoformat(), "sources": (snap.metrics_json or {}).get("sources")} if snap else None,
            "ar": {"open": counts.get("ar", 0), "last_load": latest.get("ar").isoformat() if latest.get("ar") else None, "interface": "FI-143"},
            "ap": {"open": counts.get("ap", 0), "last_load": latest.get("ap").isoformat() if latest.get("ap") else None, "interface": "FI-144"},
            "plan": {"active": plans, "interface": "FI-145"},
            "erp": {"connected": False, "note": "ERP connectors come later (INT-04). Upload CSV files for now."}}


OPEN_COLUMNS = ("ref", "counterparty", "currency", "amount", "issue_date", "due_date")


@router.post("/cash/inputs/{kind}")
async def upload_open_items(kind: str, file: UploadFile = File(...), ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """FI-143 / FI-144: open customer invoices (ar) or supplier bills (ap) from an ERP export. Rows with a ref already loaded are updated, so a reload is safe."""
    if kind not in ("ar", "ap"):
        raise AppError("NOT_FOUND", "Upload customer invoices (ar) or supplier bills (ap).")
    cid = _company(ctx)
    raw = await file.read()
    if len(raw) > 5_000_000:
        raise AppError("VALIDATION_ERROR", "The file is larger than 5 MB. Split it and try again.")
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    except UnicodeDecodeError:
        raise AppError("VALIDATION_ERROR", "Save the file as CSV (UTF-8) and try again.") from None
    missing = [c for c in OPEN_COLUMNS if not rows or c not in rows[0]]
    if missing:
        raise AppError("VALIDATION_ERROR", f"The file needs these columns: {', '.join(OPEN_COLUMNS)}. Missing: {', '.join(missing)}.")
    existing = {i.ref: i for i in (await db.scalars(select(CashOpenItem).where(CashOpenItem.company_id == cid, CashOpenItem.kind == kind))).all()}
    by_name = {i.counterparty_name.lower(): i.counterparty_ref for i in existing.values()}
    ok, errors, new_refs = 0, [], 0
    for n, r in enumerate(rows, start=2):
        try:
            amt = _amount(r["amount"])
            iss, due = date.fromisoformat(r["issue_date"].strip()), date.fromisoformat(r["due_date"].strip())
            nm = r["counterparty"].strip()[:120]
            if not nm:
                raise AppError("VALIDATION_ERROR", "The counterparty is empty.")
            cref = by_name.get(nm.lower())
            if cref is None:
                new_refs += 1
                cref = f"{'CP' if kind == 'ar' else 'SP'}_N{len(by_name) + 1:03d}"
                by_name[nm.lower()] = cref
            it = existing.get(r["ref"].strip())
            if it is None:
                it = CashOpenItem(id=uuid7(), company_id=cid, kind=kind, ref=r["ref"].strip()[:40], counterparty_ref=cref, counterparty_name=nm, segment=(r.get("segment") or None),
                                  category="customer_receipts" if kind == "ar" else "supplier_payments", source="upload", created_by=ctx.user_id)
                db.add(it)
                existing[it.ref] = it
            it.currency, it.amount, it.issue_date, it.due_date = (r["currency"] or "USD").strip().upper()[:3], amt, iss.isoformat(), due.isoformat()
            paid = (r.get("paid_date") or "").strip()
            it.paid_date, it.status = (paid or None), ("paid" if paid else "open")
            ok += 1
        except AppError as e:
            errors.append({"row": n, "error": e.message})
        except Exception as e:  # noqa: BLE001
            errors.append({"row": n, "error": f"Could not read this row: {str(e).splitlines()[0][:120]}"})
    await audit(db, ctx, f"cash.inputs.{kind}", "cash_open_item", kind, after={"rows": ok, "errors": len(errors), "new_counterparties": new_refs})
    _invalidate(cid)
    return {"loaded": ok, "errors": errors[:50], "new_counterparties": new_refs, "interface": "FI-143" if kind == "ar" else "FI-144"}


# ---- SAM: bank view (CUI-08) ---------------------------------------------------------------------------------------------------------------------------------------------------------
@router.get("/sam/cash/overview")
async def sam_overview(ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db_read)):
    """Liquidity risk across clients that opted in: aggregates from their latest snapshot only, never their flows or counterparties."""
    out = []
    rows = (await db.execute(select(CashSettings.company_id, CashSettings.settings_json, Company.name).join(Company, Company.id == CashSettings.company_id))).all()
    for cid, st, name in rows:
        if not (st or {}).get("bank_view_opt_in"):
            continue
        snap = await S.latest_snapshot(db, cid)
        m = (((snap.metrics_json or {}).get("scopes") or {}).get("company") or {}) if snap else {}
        out.append({"company": name, "as_of": snap.as_of if snap else None, "low": S.money(m.get("low")), "low_week": (m.get("low_week") or 0) + 1 if m else None,
                    "peak_bps": m.get("peak_bps"), "buffer": S.money(m.get("buffer"))})
    out.sort(key=lambda r: -(r["peak_bps"] or 0))
    return {"items": out, "opted_in": len(out), "templates": [{"code": t.code, "name": t.name, "published_by": t.published_by} for t in (await db.scalars(
        select(CashStressTemplate).where(CashStressTemplate.company_id.is_(None), CashStressTemplate.status == "active"))).all()]}


class TemplateIn(BaseModel):
    code: str = Field(pattern="^[a-z0-9_]{3,40}$")
    name: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=300)
    levers: list[dict] = Field(min_length=1, max_length=10)


@router.post("/sam/cash/stress-templates")
async def publish_template(body: TemplateIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """SIM-03: a stress template the bank publishes for every client."""
    for lv in body.levers:
        if lv.get("type") not in catalog.levers() or lv.get("type") == "stress_template":
            raise AppError("VALIDATION_ERROR", f"'{lv.get('type')}' is not a lever a template can use.")
    if await db.scalar(select(CashStressTemplate.id).where(CashStressTemplate.code == body.code, CashStressTemplate.company_id.is_(None))):
        raise AppError("CONFLICT", "A template with that code already exists.")
    t = CashStressTemplate(id=uuid7(), company_id=None, code=body.code, name=body.name, description=body.description, levers_json=body.levers, published_by="bank", created_by=ctx.user_id)
    db.add(t)
    await audit(db, ctx, "cash.stress_template.published", "stress_template", t.id, after={"code": t.code})
    for k in list(S.CACHE):
        S.CACHE[k].tornado = None
    return {"id": t.id, "code": t.code}


# ---- Forecast Coach (CFA-04) ---------------------------------------------------------------------------------------------------------------------------------------
@router.get("/cash/coach")
async def coach_notes(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """What the Coach sees right now; nothing is proposed."""
    from app.cash import agents as A

    if not await S.has_data(db, _company(ctx)):
        return {"notes": [], "proposals": [], "facts": {}}
    return await A.coach(db, ctx, make_proposals=False)


@router.post("/cash/coach")
async def coach_propose(ctx: Ctx = Depends(require(EDIT)), db: AsyncSession = Depends(get_db, scope="function")):
    """Send the Coach's suggestions to the proposals inbox. Nothing changes until the owner accepts one."""
    from app.cash import agents as A

    out = await A.coach(db, ctx, make_proposals=True)
    await audit(db, ctx, "cash.coach.proposed", "company", ctx.company_id, after={"proposals": len(out["proposals"])})
    return out


@router.get("/cash/guardian")
async def guardian_preview(ctx: Ctx = Depends(require(VIEW)), db: AsyncSession = Depends(get_db_read)):
    """CFA-03 preview: what the Liquidity Guardian would say today (no alert is sent from here)."""
    from app.cash import agents as A

    if not await S.has_data(db, _company(ctx)):
        return {"findings": []}
    return await A.guardian(db, ctx.company_id, send=False)
