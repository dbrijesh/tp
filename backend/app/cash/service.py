"""Cash projection service: refresh and snapshots (CP-19/20), the in-memory base for fast reruns (CP-33), the Studio payload (CUI-01), scenarios (SIM-*),
the optimiser (OPT-*), 'what changed' and accuracy (ACC-*). The engine does every calculation; this module only loads, stores and shapes.

Money leaves here as decimal strings (dollars with cents); probabilities as basis points. Nothing here calls a model."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.facts import FactStore
from app.cash import catalog, collectors
from app.cash.engine import accuracy as acc
from app.cash.engine import core, diff, optimise
from app.cash.engine import levers as L
from app.cash.engine.core import REPORTING, Inputs
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.cash import (CashAccuracy, CashActual, CashFlow, CashOpenItem, CashOptRun, CashProjection, CashScenario, CashScenarioVersion, CashSimRun, CashSnapshot,
                             CashStressTemplate)

log = logging.getLogger("etreasury.cash")
SAMPLE_PATHS = 40
DAYS_14 = 20                                  # 14 business days, in calendar days


# ---- base cache -----------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Base:
    company_id: str
    snapshot_id: str | None
    as_of: date
    inp: Inputs
    meta: collectors.Meta
    sd: dict[str, np.ndarray]                         # scope -> weekly spread (cents) for the fast path
    daily: dict[str, dict] = field(default_factory=dict)   # scope -> daily p10/p50/p90 for the 14-day view
    sample: dict[str, list] = field(default_factory=dict)  # scope -> 40 weekly paths (CV-02)
    stored: dict[str, dict] = field(default_factory=dict)  # scope -> metrics from the full Monte Carlo
    actuals: list[dict] = field(default_factory=list)
    built_at: float = 0.0
    paths: int = 0
    seed: int = 0
    ms: int = 0
    tornado: list | None = None


CACHE: dict[str, Base] = {}
_LOCKS: dict[str, asyncio.Lock] = {}


def money(c: float | int | None) -> str | None:
    if c is None:
        return None
    return str((Decimal(int(round(float(c)))) / 100).quantize(Decimal("0.01")))


def compact(c: float | int) -> str:
    """$41.3M style text for labels and hints (amounts in data stay exact)."""
    from app.ai.facts import compact_money
    return compact_money(Decimal(int(round(float(c)))) / 100, "$")


def bps(p: float) -> int:
    return int(round(float(p) * 10000))


def templates_for(extra: list[CashStressTemplate] | None = None) -> dict[str, dict]:
    t = dict(catalog.stress_templates())
    for r in extra or []:
        t[r.code] = {"code": r.code, "name": r.name, "description": r.description, "levers": r.levers_json, "published_by": r.published_by}
    return t


async def stress_rows(s: AsyncSession, company_id: str) -> list[CashStressTemplate]:
    return (await s.scalars(select(CashStressTemplate).where(CashStressTemplate.status == "active", (CashStressTemplate.company_id == company_id) | (CashStressTemplate.company_id.is_(None))))).all()


# ---- scopes -------------------------------------------------------------------------------------------------------------------------------------------
def scopes(inp: Inputs, meta: collectors.Meta) -> list[str]:
    ents = sorted({c.split("|")[0] for c in inp.cells})
    ccys = sorted(set(inp.cells.values()))
    return ["company", *[f"entity:{e}" for e in ents], *[f"currency:{c}" for c in ccys if len(ccys) > 1]]


def scope_cells(inp: Inputs, scope: str) -> tuple[list[str], str]:
    if scope.startswith("entity:"):
        e = scope.split(":", 1)[1]
        return [c for c in inp.cells if c.startswith(f"{e}|")], REPORTING
    if scope.startswith("currency:"):
        ccy = scope.split(":", 1)[1].upper()
        return [c for c, cc in inp.cells.items() if cc == ccy], ccy
    return list(inp.cells), REPORTING


def scope_buffer(inp: Inputs, meta: collectors.Meta, scope: str) -> int:
    if scope == "company":
        return inp.buffer
    if scope.startswith("entity:"):
        e = scope.split(":", 1)[1]
        return next((b["amount"] for b in meta.buffers if b["scope_type"] == "entity" and b["scope_id"] == e and b["kind"] == "buffer"), 0)
    return 0


def scope_series(inp: Inputs, cells: dict[str, np.ndarray], scope: str, fx: dict | None = None) -> np.ndarray:
    keep, ccy = scope_cells(inp, scope)
    tot = None
    for c in keep:
        if c not in cells:
            continue
        if ccy == REPORTING and inp.cells[c] != REPORTING:
            r = fx[inp.cells[c]] if fx is not None else core.fx_expected(inp, inp.cells[c])
            v = cells[c] * r
        else:
            v = cells[c]
        tot = v if tot is None else tot + v
    if tot is None:
        shape = next(iter(cells.values())).shape if cells else (inp.horizon,)
        return np.zeros(shape)
    return tot


def scope_label(meta: collectors.Meta, scope: str) -> str:
    if scope.startswith("entity:"):
        return meta.entities.get(scope.split(":", 1)[1], "Entity")
    if scope.startswith("currency:"):
        return f"{scope.split(':', 1)[1]} accounts"
    return "All entities"


# ---- building and refreshing --------------------------------------------------------------------------------------------------------------------------------
def _simulate_scopes(inp: Inputs, meta: collectors.Meta, paths: int, seed: int) -> tuple[dict, dict, dict, dict]:
    exp_cells = core.expected_cells(inp)
    sim = core.simulate(inp, paths, seed)
    stored, sd, daily, sample = {}, {}, {}, {}
    rng = np.random.default_rng(seed + 1)
    for sc in scopes(inp, meta):
        exp = scope_series(inp, exp_cells, sc)
        tot = scope_series(inp, sim["cells"], sc, sim["fx"])
        buf = scope_buffer(inp, meta, sc)
        m = core.metrics_from_paths(inp, tot, exp, buf)
        stored[sc] = _metrics_json(inp, m, buf)
        sd[sc] = np.maximum(m["sd"], 1.0)
        n = min(DAYS_14, inp.horizon)
        daily[sc] = {"p10": np.percentile(tot[:, :n], 10, axis=0).tolist(), "p50": exp[:n].tolist(), "p90": np.percentile(tot[:, :n], 90, axis=0).tolist(),
                     "breach": (tot[:, :n] < buf).mean(axis=0).tolist() if buf else [0.0] * n}
        pick = rng.choice(tot.shape[0], size=min(SAMPLE_PATHS, tot.shape[0]), replace=False)
        sample[sc] = np.round(core.weekly(inp, tot[pick])).astype(np.int64).tolist()
    return stored, sd, daily, sample


def _metrics_json(inp: Inputs, m: dict, buf: int) -> dict:
    return {"expected": [round(float(x)) for x in m["expected"]], "p10": [round(float(x)) for x in m["p10"]], "p50": [round(float(x)) for x in m["p50"]],
            "p90": [round(float(x)) for x in m["p90"]], "breach_bps": [bps(x) for x in m["breach"]], "shortfall": [round(float(x)) for x in m["shortfall"]],
            "low": round(m["low"]), "low_week": m["low_week"], "peak_bps": bps(m["peak_breach"]), "peak_week": m["peak_week"], "p10_low": round(m["p10_low"]),
            "buffer": buf, "from_paths": m["paths"]}


async def build_inputs(s: AsyncSession, company_id: str, as_of: date | None = None, horizon_weeks: int = 13, persist_fits: bool = False) -> tuple[Inputs, collectors.Meta]:
    as_of = as_of or clock.today()
    H = core.horizon_for(as_of, horizon_weeks)
    if persist_fits:
        return await collectors.load(s, company_id, as_of, H)
    # a read-only session cannot store fitted baselines; fit in memory instead
    inp, meta = await _load_no_store(s, company_id, as_of, H)
    return inp, meta


async def _load_no_store(s: AsyncSession, company_id: str, as_of: date, H: int) -> tuple[Inputs, collectors.Meta]:
    orig = collectors._store_fits

    async def noop(*a, **k):  # noqa: ANN002, ANN003, ANN202
        return None
    collectors._store_fits = noop          # type: ignore[assignment]
    try:
        return await collectors.load(s, company_id, as_of, H)
    finally:
        collectors._store_fits = orig      # type: ignore[assignment]


async def refresh(s: AsyncSession, company_id: str, kind: str = "refresh", as_of: date | None = None, paths: int | None = None, seed: int | None = None) -> CashSnapshot:
    """CP-19/20: build the projection, run the full Monte Carlo, store a snapshot with projections, flows and display paths. Uses the caller's write session."""
    t0 = time.perf_counter()
    as_of = as_of or clock.today()
    st = await collectors.settings_for(s, company_id)
    paths = paths or int(st.get("paths", 2000))
    seed = seed if seed is not None else int(as_of.strftime("%Y%m%d")) % 100000
    H = core.horizon_for(as_of)
    mode = "backtest" if kind == "backtest" else "live"
    inp, meta = await collectors.load(s, company_id, as_of, H, mode=mode, today=clock.today(), baseline_origins=4 if mode == "live" else 2)
    stored, sd, daily, sample = await asyncio.to_thread(_simulate_scopes, inp, meta, paths, seed)
    if kind == "refresh" and st.get("calibrate_buffer"):
        stored, sd, daily, sample = await _calibrate_buffer(s, company_id, inp, meta, stored, paths, seed)
    weeks = core.week_starts(as_of, H)
    snap = CashSnapshot(id=uuid7(), company_id=company_id, as_of=as_of.isoformat(), kind=kind, horizon_days=H, paths=paths, seed=seed, model_versions_json=meta.model_versions,
                        opening_json={c: money(v) for c, v in inp.opening.items()}, metrics_json={"scopes": stored, "sources": meta.sources, "facility": meta.facility},
                        sample_json={"paths": sample, "sd": {k: [round(float(x)) for x in v] for k, v in sd.items()}, "daily": daily,
                                     "patterns_daily": _patterns_daily(inp), "opening_usd": round(float(core.to_reporting(inp, {c: np.array([v]) for c, v in inp.opening.items()})[0]))})
    s.add(snap)
    await s.flush()
    rows = []
    for sc, m in stored.items():
        kind_, sid = (sc.split(":", 1) + [company_id])[:2] if ":" in sc else ("company", company_id)
        ccy = scope_cells(inp, sc)[1]
        for i, w in enumerate(weeks):
            rows.append({"id": uuid7(), "snapshot_id": snap.id, "company_id": company_id, "scope_type": kind_, "scope_id": sid, "currency": ccy, "grain": "week",
                         "period_start": w.isoformat(), "p10": _dec(m["p10"][i]), "p50": _dec(m["p50"][i]), "p90": _dec(m["p90"][i]), "expected": _dec(m["expected"][i]),
                         "breach_bps": m["breach_bps"][i], "expected_shortfall": _dec(m["shortfall"][i]), "inflow": Decimal(0), "outflow": Decimal(0)})
    flows_w = core.flows_by_week(inp, catalog.group_of())
    for i in range(len(weeks)):
        rows_c = next(r for r in rows if r["scope_type"] == "company" and r["period_start"] == weeks[i].isoformat())
        rows_c["inflow"] = _dec(sum(max(v[i], 0) for v in flows_w.values()))
        rows_c["outflow"] = _dec(sum(-min(v[i], 0) for v in flows_w.values()))
    from sqlalchemy import insert

    current = kind == "refresh"
    if current:                                           # reports read the latest refresh only
        from sqlalchemy import update

        await s.execute(update(CashProjection).where(CashProjection.company_id == company_id, CashProjection.is_current.is_(True)).values(is_current=False))
        await s.execute(update(CashFlow).where(CashFlow.company_id == company_id, CashFlow.is_current.is_(True)).values(is_current=False))
    for r in rows:
        r["is_current"] = current
    if rows:
        await s.execute(insert(CashProjection), rows)
    frows = []
    for f in inp.flows:
        frows.append({"id": uuid7(), "snapshot_id": snap.id, "company_id": company_id, "flow_key": f.key[:60], "entity_id": f.entity_id or f.cell.split("|")[0], "account_id": f.account_id,
                      "currency": f.currency, "date": (as_of + timedelta(days=f.expected_day)).isoformat(), "amount": _dec(f.amount), "category": f.category, "layer": f.layer,
                      "source_type": f.source_type, "source_ref": (f.source_ref or "")[:40] or None, "counterparty_ref": f.counterparty, "label": f.label[:160], "certainty": f.certainty,
                      "probability_bps": bps(f.prob), "deferrable": f.deferrable, "earliest_date": None,
                      "latest_date": (as_of + timedelta(days=f.latest)).isoformat() if f.latest is not None else None, "overdue": f.overdue,
                      "dist_json": {"d": [f.day + o for o in f.offsets], "w": [round(w, 5) for w in f.weights]} if f.offsets else None, "is_current": current})
    for i in range(0, len(frows), 1000):
        await s.execute(insert(CashFlow), frows[i:i + 1000])
    snap.ms = int((time.perf_counter() - t0) * 1000)
    if kind == "refresh":
        CACHE[company_id] = Base(company_id, snap.id, as_of, inp, meta, sd, daily, sample, stored, await _actual_weeks(s, company_id, as_of, inp), time.time(), paths, seed, snap.ms)
    return snap


async def _calibrate_buffer(s: AsyncSession, company_id: str, inp: Inputs, meta: collectors.Meta, stored: dict, paths: int, seed: int) -> tuple:
    """Demo seed only (settings.calibrate_buffer): size the company buffer once from the first projection, just under the expected low point,
    so the base case starts with a breach chance a little above the comfort level at any seed scale. The flag is then cleared."""
    from app.models.cash import CashBuffer, CashSettings

    m = stored["company"]
    sd_low = float(np.asarray(m["p50"])[m["low_week"]] - np.asarray(m["p10"])[m["low_week"]]) / core.Z80
    target = int(round((m["low"] - 0.85 * sd_low) / 100 / 1_000_000)) * 1_000_000          # whole millions of dollars
    row = await s.scalar(select(CashBuffer).where(CashBuffer.company_id == company_id, CashBuffer.scope_type == "company", CashBuffer.kind == "buffer"))
    if row is not None and target > 0:
        row.amount = Decimal(target)
        inp.buffer = target * 100
        for b in meta.buffers:
            if b["scope_type"] == "company" and b["kind"] == "buffer":
                b["amount"] = target * 100
    st_row = await s.scalar(select(CashSettings).where(CashSettings.company_id == company_id))
    if st_row is not None:
        st_row.settings_json = {**st_row.settings_json, "calibrate_buffer": False}
        meta.settings = {**meta.settings, "calibrate_buffer": False}
    return await asyncio.to_thread(_simulate_scopes, inp, meta, paths, seed)


def _dec(cents_: float) -> Decimal:
    return (Decimal(int(round(float(cents_)))) / 100).quantize(Decimal("0.01"))


def _patterns_daily(inp: Inputs) -> list[int]:
    tot = np.zeros(inp.horizon)
    for p in inp.patterns:
        ccy = inp.cells.get(p.cell, REPORTING)
        r = core.fx_expected(inp, ccy) if ccy != REPORTING else 1.0
        tot += p.mean[: inp.horizon] * r
    return [round(float(x)) for x in tot]


async def _actual_weeks(s: AsyncSession, company_id: str, as_of: date, inp: Inputs, weeks: int = 4) -> list[dict]:
    """Week-end actual balances for the last few weeks (the dark line left of 'Today'), reconstructed from today's balance and the cash ledger."""
    lo = as_of - timedelta(days=7 * weeks + as_of.weekday())
    rows = (await s.execute(select(CashActual.date, func.sum(CashActual.amount)).where(CashActual.company_id == company_id, CashActual.date >= lo.isoformat(),
                                                                                       CashActual.date < as_of.isoformat()).group_by(CashActual.date))).all()
    by = {d: float(v) * 100 for d, v in rows}
    opening = float(core.to_reporting(inp, {c: np.array([v]) for c, v in inp.opening.items()})[0])
    out = []
    first = as_of - timedelta(days=as_of.weekday())
    for k in range(weeks, 0, -1):
        we = first - timedelta(days=7 * (k - 1) + 1)            # the Sunday ending that past week
        after = sum(v for d, v in by.items() if d > we.isoformat())
        out.append({"week_start": (we - timedelta(days=6)).isoformat(), "balance": money(opening - after)})
    return out


async def latest_snapshot(s: AsyncSession, company_id: str, kind: str = "refresh") -> CashSnapshot | None:
    return await s.scalar(select(CashSnapshot).where(CashSnapshot.company_id == company_id, CashSnapshot.kind == kind).order_by(CashSnapshot.created_at.desc()).limit(1))


async def has_data(s: AsyncSession, company_id: str) -> bool:
    return bool(await s.scalar(select(func.count()).select_from(CashOpenItem).where(CashOpenItem.company_id == company_id)))


async def get_base(s: AsyncSession, company_id: str) -> Base:
    """The base the Studio works from: today's snapshot (rebuilt in memory after a restart), or an unsaved projection if no refresh has run yet today."""
    lock = _LOCKS.setdefault(company_id, asyncio.Lock())
    async with lock:
        snap = await latest_snapshot(s, company_id)
        b = CACHE.get(company_id)
        today = clock.today()
        if b and (snap is None or b.snapshot_id == snap.id) and b.as_of == today:
            return b
        if snap is not None and snap.as_of == today.isoformat():
            inp, meta = await build_inputs(s, company_id, today)
            sm = snap.sample_json or {}
            sd = {k: np.asarray(v, dtype=float) for k, v in (sm.get("sd") or {}).items()}
            b = Base(company_id, snap.id, today, inp, meta, sd, sm.get("daily") or {}, sm.get("paths") or {}, (snap.metrics_json or {}).get("scopes", {}),
                     await _actual_weeks(s, company_id, today, inp), time.time(), snap.paths, snap.seed, snap.ms)
        else:
            inp, meta = await build_inputs(s, company_id, today)
            st = meta.settings
            paths = int(st.get("interactive_paths", 500))
            stored, sd, daily, sample = await asyncio.to_thread(_simulate_scopes, inp, meta, paths, 7)
            b = Base(company_id, None, today, inp, meta, sd, daily, sample, stored, await _actual_weeks(s, company_id, today, inp), time.time(), paths, 7, 0)
        CACHE[company_id] = b
        return b


# ---- scenario evaluation ------------------------------------------------------------------------------------------------------------------------------------
def evaluate(b: Base, scope: str, levers: list[dict], templates: dict[str, dict], paths: int | None = None, seed: int = 11) -> dict:
    """Apply levers and compute metrics: the fast path (CP-33) by default, or a Monte Carlo with `paths`."""
    inp, notes = L.apply(b.inp, levers, templates)
    buf = scope_buffer(inp, b.meta, scope)
    exp_cells = core.expected_cells(inp)
    exp = scope_series(inp, exp_cells, scope)
    if paths:
        sim = core.simulate(inp, paths, seed)
        tot = scope_series(inp, sim["cells"], scope, sim["fx"])
        m = core.metrics_from_paths(inp, tot, exp, buf)
        rng = np.random.default_rng(seed)
        pick = rng.choice(tot.shape[0], size=min(SAMPLE_PATHS, tot.shape[0]), replace=False)
        sample = np.round(core.weekly(inp, tot[pick])).astype(np.int64).tolist()
    else:
        m = core.metrics_fast(inp, exp, b.sd.get(scope, b.sd.get("company")), buf)
        sample = None
    return {"inp": inp, "m": m, "exp_daily": exp, "notes": notes, "buffer": buf, "sample": sample}


def peak_with(b: Base, levers: list[dict], templates: dict, paths: int = 500) -> float:
    r = evaluate(b, "company", levers, templates, paths=paths, seed=23)
    return float(r["m"]["peak_breach"])


# ---- payload for the Studio (CUI-01) -----------------------------------------------------------------------------------------------------------------------------
def payload(b: Base, scope: str, levers: list[dict], templates: dict, simulate: bool = False, horizon: str = "13w") -> dict:
    if scope not in scopes(b.inp, b.meta):
        raise AppError("VALIDATION_ERROR", "Choose a scope from the list: the whole company, one entity or one currency.")
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    base_m = b.stored.get(scope)
    base_fast = evaluate(b, scope, [], templates)
    if base_m is None:
        base_m = _metrics_json(b.inp, base_fast["m"], base_fast["buffer"])
    scen = None
    sc_eval = None
    if levers:
        try:
            sc_eval = evaluate(b, scope, levers, templates, paths=int(b.meta.settings.get("interactive_paths", 500)) if simulate else None)
        except L.LeverError as e:
            raise AppError("VALIDATION_ERROR", str(e)) from e
        scen = _metrics_json(sc_eval["inp"], sc_eval["m"], sc_eval["buffer"])
    show = sc_eval or base_fast
    inp_show = show["inp"]
    ccy = scope_cells(b.inp, scope)[1]
    facility = b.meta.facility
    cash_today = float(scope_series(b.inp, {c: np.array([v]) for c, v in b.inp.opening.items()}, scope)[0])
    cur = scen or base_m
    low = cur["low"]
    undrawn = 0 if inp_show.facility_frozen else inp_show.facility_undrawn
    head = (low + (undrawn if scope == "company" else 0) - (cur["buffer"] or 0))
    doc = core.days_of_cash(inp_show, low)
    out = {
        "as_of": b.as_of.isoformat(), "snapshot_id": b.snapshot_id, "saved": b.snapshot_id is not None, "paths": b.paths, "seed": b.seed, "refresh_ms": b.ms,
        "scope": scope, "scope_label": scope_label(b.meta, scope), "currency": ccy, "horizon": horizon,
        "scopes": [{"id": sc, "label": scope_label(b.meta, sc)} for sc in scopes(b.inp, b.meta)],
        "weeks": [{"n": i + 1, "start": w.isoformat(), "label": f"{w.day} {w.strftime('%b')}"} for i, w in enumerate(weeks)],
        "buffer": money(cur["buffer"]), "comfort_bps": int(b.meta.settings.get("comfort_bps", 1500)),
        "facility": {"undrawn": money(facility.get("undrawn")), "rate_bps": facility.get("rate_bps"), "name": facility.get("name"), "frozen": inp_show.facility_frozen},
        "kpis": {"cash_today": money(cash_today), "low": money(low), "low_week": cur["low_week"] + 1, "low_week_start": weeks[cur["low_week"]].isoformat(),
                 "peak_bps": cur["peak_bps"], "peak_week": cur["peak_week"] + 1, "headroom": money(head), "days_of_cash": round(doc, 1) if doc else None,
                 "p10_low": money(cur["p10_low"])},
        "base": _series_out(base_m), "scenario": _series_out(scen) if scen else None, "scenario_from_paths": bool(scen and scen["from_paths"]),
        "actuals": b.actuals if scope == "company" else [],
        "paths_sample": [[money(v) for v in p] for p in ((sc_eval or {}).get("sample") or b.sample.get(scope) or [])],
        "flows": _flows_out(inp_show),
        "known_items": known_items(inp_show, b.meta, weeks),
        "levers": [{**lv, "label": L.label(lv, b.meta.names, catalog.category_names())} for lv in levers],
        "notes": (sc_eval or {}).get("notes", []),
        "daily": _daily_out(b, scope, sc_eval) if horizon == "14d" else None,
        "sources": b.meta.sources,
    }
    out["narrative"] = narrative(base_m, scen, weeks, out["comfort_bps"])
    return out


def _series_out(m: dict | None) -> dict | None:
    if not m:
        return None
    return {k: [money(x) for x in m[k]] for k in ("expected", "p10", "p50", "p90", "shortfall")} | {"breach_bps": m["breach_bps"], "low": money(m["low"]), "low_week": m["low_week"] + 1,
                                                                                                   "peak_bps": m["peak_bps"], "peak_week": m["peak_week"] + 1, "p10_low": money(m["p10_low"])}


def _daily_out(b: Base, scope: str, sc_eval: dict | None) -> dict:
    d = b.daily.get(scope) or {}
    n = len(d.get("p50", []))
    out = {"days": [(b.as_of + timedelta(days=i)).isoformat() for i in range(n)], "p10": [money(x) for x in d.get("p10", [])], "p50": [money(x) for x in d.get("p50", [])],
           "p90": [money(x) for x in d.get("p90", [])], "breach_bps": [bps(x) for x in d.get("breach", [])]}
    if sc_eval is not None:
        out["scenario"] = [money(x) for x in sc_eval["exp_daily"][:n]]
    return out


def _flows_out(inp: Inputs) -> dict:
    groups = catalog.categories()["groups"]
    fw = core.flows_by_week(inp, catalog.group_of())
    W = len(core.week_starts(inp.as_of, inp.horizon))
    net = np.zeros(W)
    out = []
    for code, g in groups.items():
        v = fw.get(code, np.zeros(W))
        net += v
        side = g["side"]
        vals = np.maximum(v, 0) if side == "in" else np.maximum(-v, 0)
        out.append({"code": code, "label": g["label"], "side": side, "values": [money(x) for x in vals]})
    return {"groups": out, "net": [money(x) for x in net]}


def known_items(inp: Inputs, meta: collectors.Meta, weeks: list[date], top: int = 8) -> list[dict]:
    """CV-09: the largest committed, planned and scenario items, and expected receipts grouped by customer and week."""
    wi = core.week_index(inp.as_of, inp.horizon)
    fxr = {c: core.fx_expected(inp, c) for c in {f.currency for f in inp.flows}}
    rows: dict[tuple, dict] = {}
    for f in inp.flows:
        d = f.expected_day
        if not (0 <= d < inp.horizon):
            continue
        usd = f.amount * f.prob * (fxr[f.currency][d] if f.currency != REPORTING else 1.0)
        w = int(wi[d])
        if f.layer == "L2" and f.counterparty:
            k = ("L2", f.counterparty, w)
            nm = meta.names.get(f.counterparty, f.counterparty)
            lbl = f"{nm} receipt" if f.amount > 0 else f"{nm} payment"
            prof = meta.profiles.get(f.counterparty) if f.amount > 0 else None
            src = (f"Open invoices · pays {prof['mean_days']:+.0f} days from due on average" if prof else "Open invoices") if f.amount > 0 else "Open bills"
            r = rows.setdefault(k, {"week": w + 1, "date": (inp.as_of + timedelta(days=d)).isoformat(), "label": lbl, "source": src, "certainty": "Expected", "usd": 0.0,
                                    "category": f.category, "keys": []})
        else:
            if f.layer == "L2":
                continue
            k = (f.key,)
            src = {"series": "Recurring series", "payment": "Scheduled payment", "loan": "Loan schedule", "fx": "FX deal", "plan": "Plan item"}.get(f.source_type, "Scenario lever" if f.layer == "L5" else f.source_type)
            r = rows.setdefault(k, {"week": w + 1, "date": (inp.as_of + timedelta(days=d)).isoformat(), "label": f.label, "source": src,
                                    "certainty": {"L1": "Committed", "L4": "Planned", "L5": "Scenario"}.get(f.layer, "Committed"), "usd": 0.0, "category": f.category, "keys": []})
        r["usd"] += usd
        r["keys"].append(f.key)
    best, per = [], {}
    for r in sorted(rows.values(), key=lambda r: -abs(r["usd"])):
        if per.get(r["label"], 0) >= 2:          # at most two rows of the same item (payroll every other week would fill the table)
            continue
        per[r["label"]] = per.get(r["label"], 0) + 1
        best.append(r)
        if len(best) >= top:
            break
    best.sort(key=lambda r: (r["week"], -abs(r["usd"])))
    return [{**{k: v for k, v in r.items() if k not in ("usd", "keys")}, "amount": money(r["usd"]), "flow_keys": r["keys"][:20]} for r in best]


def narrative(base: dict, scen: dict | None, weeks: list[date], comfort: int) -> dict:
    """The Simulator card when nobody has asked anything: template words, engine numbers as fact chips (no model call on a slider move)."""
    fs = FactStore()

    def wk(i: int) -> str:
        return f"week {i + 1} (w/c {weeks[i].day} {weeks[i].strftime('%b')})"
    lowf = fs.add(Decimal(base["low"]) / 100, unit="currency", currency="USD", label="Lowest expected cash (base)", source={"tool": "cash_engine", "description": "Expected path, base case"})
    pk = fs.add(Decimal(base["peak_bps"]) / 100, unit="percent", label="Peak chance of going below the buffer (base)", source={"tool": "cash_engine", "description": "Monte Carlo"})
    if scen is None:
        text = (f"Base case: cash bottoms out at {{{{{lowf.id}}}}} in {wk(base['low_week'])}. The chance of dipping below the buffer peaks at {{{{{pk.id}}}}} in {wk(base['peak_week'])}."
                + (" That is above the comfort level, so the smallest fix is worth a look." if base["peak_bps"] > comfort else " That is within the comfort level."))
    else:
        sl = fs.add(Decimal(scen["low"]) / 100, unit="currency", currency="USD", label="Lowest expected cash (scenario)", delta=(Decimal(scen["low"]) - Decimal(base["low"])) / 100,
                    source={"tool": "cash_engine", "description": "Expected path, with your changes"})
        sp = fs.add(Decimal(scen["peak_bps"]) / 100, unit="percent", label="Peak chance of going below the buffer (scenario)", source={"tool": "cash_engine"})
        text = (f"With your changes the low point is {{{{{sl.id}}}}} in {wk(scen['low_week'])}, {{{{{sl.id}|delta}}}} against the base case. "
                f"Breach risk peaks at {{{{{sp.id}}}}} in {wk(scen['peak_week'])}.")
        text += (" That is above the comfort level. Try “Find the smallest fix”." if scen["peak_bps"] > comfort else " Risk stays within the comfort level.")
    return {"text": text, "segments": fs.segments(text), "facts": {f.id: f.public() for f in [fs.get(k) for k in list(fs.facts)] if f}, "by": "template"}


# ---- tornado and controls ----------------------------------------------------------------------------------------------------------------------------------------
def controls(b: Base) -> list[dict]:
    """CV-06: the lever panel, built from the data (largest customer, revolver, biggest deferrable capex, next tax instalment)."""
    inp, meta = b.inp, b.meta
    out = []
    due: dict[str, float] = {}
    for f in inp.flows:
        if f.layer == "L2" and f.amount > 0 and f.counterparty and 0 <= f.expected_day < inp.horizon:
            due[f.counterparty] = due.get(f.counterparty, 0) + f.amount * (core.fx_expected(inp, f.currency)[0] if f.currency != REPORTING else 1)
    if due:
        top = max(due, key=lambda k: due[k])
        out.append({"id": "late", "kind": "slider", "label": f"{meta.names.get(top, top)} pays late", "hint": f"Largest customer · {compact(due[top])} due in the window",
                    "hint_amount": money(due[top]), "min": 0, "max": 6, "step": 1, "unit": "weeks", "zero": "On time", "lever": {"type": "delay_receipts", "counterparty": top, "weeks": "$v"}})
    out.append({"id": "haircut", "kind": "slider", "label": "Customer receipts come in lower", "hint": "Applies to all customer receipts", "min": 0, "max": 10, "step": 1, "unit": "pct_down",
                "zero": "As forecast", "lever": {"type": "receipts_haircut", "pct": "$v"}})
    eur_in = sum(f.amount for f in inp.flows if f.currency == "EUR" and f.amount > 0)
    tot_in = sum(f.amount * (inp.fx_spot.get(f.currency, 1)) for f in inp.flows if f.amount > 0 and f.category == "customer_receipts") or 1
    eur_out = sum(-f.amount for f in inp.flows if f.currency == "EUR" and f.amount < 0)
    tot_out = sum(-f.amount * inp.fx_spot.get(f.currency, 1) for f in inp.flows if f.amount < 0 and f.category == "supplier_payments") or 1
    if eur_in or eur_out:
        out.append({"id": "fx", "kind": "slider", "label": "EUR vs USD", "hint": f"EUR is {round(100 * eur_in * inp.fx_spot['EUR'] / tot_in)}% of customer receipts and "
                    f"{round(100 * eur_out * inp.fx_spot['EUR'] / tot_out)}% of supplier payments", "min": -10, "max": 10, "step": 1, "unit": "pct", "zero": "0%",
                    "lever": {"type": "fx_shock", "currency": "EUR", "pct": "$v"}})
    fac = meta.facility
    if fac.get("undrawn"):
        lw = b.stored.get("company", {}).get("low_week", 4)
        dw = max(0, lw - 1)
        wk = core.week_starts(inp.as_of, inp.horizon)[dw]
        out.append({"id": "revolver", "kind": "slider", "label": f"Draw on the revolver in week {dw + 1}", "hint": f"{compact(fac['undrawn'])} undrawn · about {fac['rate_bps'] / 100:.1f}% a year",
                    "hint_amount": money(fac["undrawn"]), "min": 0, "max": int(fac["undrawn"] // 100_000_000), "step": 1, "unit": "musd", "zero": "None",
                    "lever": {"type": "facility_draw", "amount": "$v000000", "date": max(wk, inp.as_of + timedelta(days=1)).isoformat()}})
    capex = sorted([f for f in inp.flows if f.category == "capex" and f.deferrable and 0 <= f.day < inp.horizon], key=lambda f: f.amount)
    if capex:
        c = capex[0]
        w = int(core.week_index(inp.as_of, inp.horizon)[c.day]) + 1
        lw = int(core.week_index(inp.as_of, inp.horizon)[min(c.latest or inp.horizon - 1, inp.horizon - 1)]) + 1
        out.append({"id": "capex", "kind": "toggle", "label": f"Defer week {w} capex ({compact(-c.amount)}) to week {lw}", "amount": money(-c.amount),
                    "lever": {"type": "defer_payment", "flow_key": c.key, "new_date": (inp.as_of + timedelta(days=c.latest or inp.horizon - 1)).isoformat(), "label": c.label}})
    tax = sorted([f for f in inp.flows if f.category == "corporate_tax" and 14 <= f.day < inp.horizon], key=lambda f: f.day)
    if tax:
        t = tax[0]
        w = int(core.week_index(inp.as_of, inp.horizon)[t.day]) + 1
        out.append({"id": "tax", "kind": "toggle", "label": f"Pay the week {w} tax instalment two weeks early", "amount": money(-t.amount),
                    "lever": {"type": "prepay_payment", "flow_key": t.key, "weeks": 2, "label": t.label}})
    return out


def tornado(b: Base, templates: dict) -> list[dict]:
    """SIM-06 / CV-05: change in the expected low point when each lever is pushed to its limit."""
    if b.tornado is not None:
        return b.tornado
    base_low = evaluate(b, "company", [], templates)["m"]["low"]
    items = []
    for c in controls(b):
        lv = dict(c["lever"])
        if c["kind"] == "slider":
            v = c["max"] if c["unit"] != "pct" else c["min"]
            label = {"late": f"{c['label'].replace(' pays late', '')} {v} weeks late", "haircut": f"Customer receipts −{v}%", "fx": f"EUR {v:+d}%",
                     "revolver": f"Revolver draw {compact(v * 100_000_000)}"}.get(c["id"], c["label"])
            lv = {k: (_sub(x, v) if isinstance(x, str) else x) for k, x in lv.items()}
            items.append((label, lv))
            if c["id"] == "fx":
                items.append((f"EUR {c['max']:+d}%", {**lv, "pct": c["max"]}))
        else:
            items.append((c["label"], lv))
    items.append(("Rates +200 bps", {"type": "rate_shock", "bps": 200}))
    out = []
    for label, lv in items:
        try:
            low = evaluate(b, "company", [lv], templates)["m"]["low"]
        except L.LeverError:
            continue
        out.append({"label": label, "lever": lv, "delta": money(low - base_low)})
    out.sort(key=lambda x: -abs(float(x["delta"])))
    b.tornado = out
    return out


def _sub(x: str, v: int) -> str | int | float:
    if x == "$v":
        return v
    if "$v" in x:
        return x.replace("$v", str(v))
    return x


def levers_from_controls(b: Base, values: dict) -> list[dict]:
    """Turn {control id: value} from the lever panel into typed levers."""
    out = []
    for c in controls(b):
        v = values.get(c["id"])
        if v in (None, 0, False, "0", ""):
            continue
        lv = {k: (_sub(x, v) if isinstance(x, str) else x) for k, x in c["lever"].items()}
        out.append(lv)
    return out


# ---- compare, sensitivity, optimiser ---------------------------------------------------------------------------------------------------------------------------------
def compare(b: Base, scens: list[dict], templates: dict, paths: int = 500) -> dict:
    """SIM-05: up to four scenarios side by side, each verified by simulation."""
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    base = evaluate(b, "company", [], templates, paths=paths, seed=31)["m"]
    out = []
    for sc in scens[:4]:
        r = evaluate(b, "company", sc["levers"], templates, paths=paths, seed=31)
        m = r["m"]
        doc = core.days_of_cash(r["inp"], m["low"])
        out.append({"id": sc.get("id"), "name": sc.get("name"), "expected": [money(x) for x in m["expected"]], "low": money(m["low"]), "low_week": m["low_week"] + 1,
                    "peak_bps": bps(m["peak_breach"]), "peak_week": m["peak_week"] + 1, "p10_low": money(m["p10_low"]), "shortfall": money(float(np.max(m["shortfall"]))),
                    "days_of_cash": round(doc, 1) if doc else None, "diff": [money(x - y) for x, y in zip(m["expected"], base["expected"])]})
    return {"weeks": [w.isoformat() for w in weeks], "base": {"expected": [money(x) for x in base["expected"]], "low": money(base["low"]), "peak_bps": bps(base["peak_breach"])},
            "scenarios": out}


def sensitivity(b: Base, levers: list[dict], candidates: list[dict], templates: dict, metric: str = "low") -> list[dict]:
    base = evaluate(b, "company", levers, templates)["m"]
    out = []
    for c in candidates:
        m = evaluate(b, "company", [*levers, c["lever"]], templates)["m"]
        v = (m["low"] - base["low"]) if metric == "low" else (m["peak_breach"] - base["peak_breach"]) * 10000
        out.append({"label": c.get("label") or L.label(c["lever"], b.meta.names, catalog.category_names()), "lever": c["lever"], "delta": money(v) if metric == "low" else int(round(v))})
    out.sort(key=lambda x: -abs(float(x["delta"])))
    return out


def find_fix(b: Base, levers: list[dict], templates: dict, goal_bps: int | None = None, allowed: set[str] | None = None) -> dict:
    """OPT-01..04 on top of the current scenario. Returns the actions, the levers to set and before/after metrics. Nothing is executed."""
    goal = (goal_bps or int(b.meta.settings.get("comfort_bps", 1500))) / 10000
    acts = catalog.actions()
    allowed = allowed or {k for k, v in acts.items() if isinstance(v, dict) and v.get("allowed")}
    inp, notes = L.apply(b.inp, levers, templates)
    before = evaluate(b, "company", levers, templates, paths=500, seed=41)["m"]
    if before["peak_breach"] <= goal:
        return {"needed": False, "goal_bps": bps(goal), "before": _brief(before), "after": _brief(before), "actions": [], "levers": [], "cost": "0.00", "verified": True,
                "method": "none", "rounds": 0, "notes": notes}
    res = optimise.plan(inp, b.sd.get("company"), goal, allowed, verify=lambda extra: peak_with(b, [*levers, *extra], templates))
    new_levers = [a["lever"] for a in res["actions"]]
    after = evaluate(b, "company", [*levers, *new_levers], templates, paths=500, seed=41)["m"] if res["actions"] else before
    return {"needed": True, "goal_bps": bps(goal), "feasible": res["feasible"], "verified": res["verified"], "method": res["method"], "rounds": res["rounds"],
            "actions": [{"kind": a["kind"], "label": a["label"], "amount": money(a["amount"]), "cost": money(a["cost"]), "lever": a["lever"]} for a in res["actions"]],
            "levers": new_levers, "cost": money(res["cost"]), "before": _brief(before), "after": _brief(after), "notes": notes}


def _brief(m: dict) -> dict:
    return {"low": money(m["low"]), "low_week": m["low_week"] + 1, "peak_bps": bps(m["peak_breach"]), "peak_week": m["peak_week"] + 1, "p10_low": money(m["p10_low"])}


def invest(b: Base, levers: list[dict], templates: dict, goal_bps: int | None = None) -> dict:
    goal = (goal_bps or int(b.meta.settings.get("comfort_bps", 1500))) / 10000
    inp, _ = L.apply(b.inp, levers, templates)
    now_peak = peak_with(b, levers, templates)
    if now_peak > goal:
        return {"goal_bps": bps(goal), "blocked": True, "peak_bps": bps(now_peak), "options": [{"weeks": w, "amount": "0.00", "verified": True} for w in (1, 2, 4, 8, 13)]}
    opts = optimise.invest_capacity(inp, b.sd.get("company"), goal)
    out = []
    for o in opts:
        if o["amount"] <= 0:
            out.append({"weeks": o["weeks"], "amount": "0.00", "verified": True})
            continue
        lv = {"type": "investment", "amount": str(o["amount"] // 100), "date": (b.as_of + timedelta(days=1)).isoformat(), "weeks": o["weeks"]}
        pk = peak_with(b, [*levers, lv], templates)
        out.append({"weeks": o["weeks"], "amount": money(o["amount"]), "verified": pk <= goal + 1e-9, "peak_bps": bps(pk), "lever": lv})
    return {"goal_bps": bps(goal), "blocked": False, "peak_bps": bps(now_peak), "options": out}


# ---- snapshots and 'what changed' ------------------------------------------------------------------------------------------------------------------------------------
async def snapshot_view(s: AsyncSession, snap: CashSnapshot, week_end: date, b_asof: date | None = None) -> dict:
    """Flows of a stored snapshot as contributions to the expected company balance at `week_end` (and before another snapshot's as-of)."""
    from app.simulators.fx import SEED_MID

    a0 = date.fromisoformat(snap.as_of)
    lim = (week_end - a0).days
    lb = (b_asof - a0).days if b_asof else None
    flows = []
    for f in (await s.scalars(select(CashFlow).where(CashFlow.snapshot_id == snap.id))).all():
        usd = float(f.amount) * 100 * f.probability_bps / 10000 * SEED_MID.get(f.currency, 1.0)
        if f.dist_json:
            d, w = np.asarray(f.dist_json["d"]), np.asarray(f.dist_json["w"], dtype=float)
            w = w / w.sum()
            upto = usd * float(w[d <= lim].sum())
            before = usd * float(w[d < lb].sum()) if lb is not None else 0.0
        else:
            dd = (date.fromisoformat(f.date) - a0).days
            upto = usd if dd <= lim else 0.0
            before = usd if (lb is not None and dd < lb) else 0.0
        flows.append({"key": f.flow_key, "label": f.label, "date": f.date, "total": usd, "upto": upto, "before_b": before})
    sm = snap.sample_json or {}
    pat = np.asarray(sm.get("patterns_daily") or [0], dtype=float)
    start = (b_asof - a0).days if b_asof else 0
    window = float(pat[max(0, start):lim + 1].sum())
    before_b = float(pat[:start].sum()) if b_asof else 0.0
    wk = next((r for r in (await s.scalars(select(CashProjection).where(CashProjection.snapshot_id == snap.id, CashProjection.scope_type == "company", CashProjection.grain == "week"))).all()
               if date.fromisoformat(r.period_start) + timedelta(days=6) == week_end), None)
    exp_daily = sm.get("daily", {}).get("company", {}).get("p50")
    balance = float(wk.expected) * 100 if wk else (exp_daily[min(lim, len(exp_daily) - 1)] if exp_daily else 0.0)
    return {"as_of": snap.as_of, "opening": float(sm.get("opening_usd", 0)), "flows": flows, "patterns_window": window, "patterns_before_b": before_b, "balance": balance}


async def what_changed(s: AsyncSession, company_id: str, a_id: str, b_id: str, week: int | None = None) -> dict:
    a = await s.get(CashSnapshot, a_id)
    b = await s.get(CashSnapshot, b_id)
    if a is None or b is None or a.company_id != company_id or b.company_id != company_id:
        raise AppError("NOT_FOUND", "Snapshot not found.")
    if a.as_of > b.as_of:
        a, b = b, a
    b_asof = date.fromisoformat(b.as_of)
    if week is None:
        week = int(((b.metrics_json or {}).get("scopes", {}).get("company", {}) or {}).get("low_week", 0)) + 1
    we = diff.week_end_for(b_asof, week - 1)
    va = await snapshot_view(s, a, we, b_asof)
    vb = await snapshot_view(s, b, we)
    # open items paid between the two as-of dates: their cash is in B's opening balance, so they are 'settled', not 'removed'
    paid = (await s.execute(select(CashOpenItem.kind, CashOpenItem.ref).where(CashOpenItem.company_id == company_id, CashOpenItem.paid_date >= a.as_of,
                                                                              CashOpenItem.paid_date < b.as_of))).all()
    r = diff.explain(va, vb, we, {f"{k}:{ref}" for k, ref in paid})
    return {"from_snapshot": {"id": a.id, "as_of": a.as_of, "kind": a.kind}, "to_snapshot": {"id": b.id, "as_of": b.as_of, "kind": b.kind}, "week": week, "week_end": r["week_end"],
            "from": money(r["from"]), "to": money(r["to"]), "total": money(r["total"]),
            "causes": [{**c, "delta": money(c["delta"])} for c in r["causes"]], "items": [{**i, "delta": money(i["delta"])} for i in r["items"]]}


async def prior_snapshot(s: AsyncSession, company_id: str, before: date) -> CashSnapshot | None:
    """The newest snapshot (refresh or backtest) dated before `before`, e.g. last Friday's view."""
    return await s.scalar(select(CashSnapshot).where(CashSnapshot.company_id == company_id, CashSnapshot.as_of < before.isoformat()).order_by(CashSnapshot.as_of.desc(),
                                                                                                                                                CashSnapshot.created_at.desc()).limit(1))


# ---- backtests and accuracy (ACC-01..03) ------------------------------------------------------------------------------------------------------------------------------
async def backtest(s: AsyncSession, company_id: str, weeks: int = 26, paths: int = 500) -> dict:
    """Snapshots as of each of the last `weeks` Mondays plus last Friday, using only data available then, then score the matured ones."""
    today = clock.today()
    have = {r for r in (await s.scalars(select(CashSnapshot.as_of).where(CashSnapshot.company_id == company_id, CashSnapshot.kind == "backtest"))).all()}
    mon = today - timedelta(days=today.weekday())
    dates = [mon - timedelta(days=7 * k) for k in range(1, weeks + 1)]
    fri = today - timedelta(days=(today.weekday() - 4) % 7 or 7)
    dates.append(fri)
    made = 0
    for d in sorted(set(dates)):
        if d.isoformat() in have or d >= today:
            continue
        await refresh(s, company_id, kind="backtest", as_of=d, paths=paths, seed=int(d.strftime("%Y%m%d")) % 100000)
        made += 1
    scored = await score_accuracy(s, company_id)
    return {"snapshots": made, "scored": scored}


async def score_accuracy(s: AsyncSession, company_id: str) -> int:
    """ACC-01/02 for every snapshot whose 13 weeks have at least partly matured, against the reconstructed actual balances."""
    from app.simulators.fx import SEED_MID

    today = clock.today()
    await s.execute(delete(CashAccuracy).where(CashAccuracy.company_id == company_id))
    snaps = (await s.scalars(select(CashSnapshot).where(CashSnapshot.company_id == company_id, CashSnapshot.kind == "backtest", CashSnapshot.as_of < today.isoformat()))).all()
    if not snaps:
        return 0
    lo = min(sn.as_of for sn in snaps)
    led = (await s.execute(select(CashActual.date, CashActual.amount, CashActual.currency, CashActual.category, CashActual.source_type, CashActual.source_ref).where(
        CashActual.company_id == company_id, CashActual.date >= lo, CashActual.date < today.isoformat()))).all()
    issued = dict((await s.execute(select(CashOpenItem.ref, CashOpenItem.issue_date).where(CashOpenItem.company_id == company_id))).all())
    by_day: dict[str, float] = {}
    for d, a, ccy, *_ in led:
        by_day[d] = by_day.get(d, 0.0) + float(a) * 100 * SEED_MID.get(ccy, 1.0)
    n = 0
    for sn in snaps:
        a0 = date.fromisoformat(sn.as_of)
        days = min((today - a0).days, sn.horizon_days)
        if days < 1:
            continue
        opening = float((sn.sample_json or {}).get("opening_usd", 0))
        actual = np.cumsum([by_day.get((a0 + timedelta(days=i)).isoformat(), 0.0) for i in range(days)]) + opening
        proj = (await s.scalars(select(CashProjection).where(CashProjection.snapshot_id == sn.id, CashProjection.scope_type == "company", CashProjection.grain == "week")
                                .order_by(CashProjection.period_start))).all()
        exp_daily = np.asarray(((sn.sample_json or {}).get("daily", {}).get("company", {}) or {}).get("p50") or [], dtype=float)
        weekly_exp = np.asarray([float(p.expected) * 100 for p in proj])
        p10 = np.asarray([float(p.p10) * 100 for p in proj])
        p90 = np.asarray([float(p.p90) * 100 for p in proj])
        week_ends = [(date.fromisoformat(p.period_start) + timedelta(days=6) - a0).days for p in proj]
        # expected daily path: the stored first days, then a step between week-end values
        fc = np.interp(np.arange(days), [0, *week_ends], [opening, *weekly_exp]) if len(weekly_exp) else np.full(days, opening)
        if len(exp_daily):
            fc[: len(exp_daily)] = exp_daily[:days]
        sc = acc.score(a0, fc, p10, p90, actual, week_ends)
        # attribution on the expected items (open invoices and bills) by week
        fl = (await s.scalars(select(CashFlow).where(CashFlow.snapshot_id == sn.id, CashFlow.layer == "L2"))).all()
        W = len(proj)
        wk = lambda dd: (date.fromisoformat(dd) - (a0 - timedelta(days=a0.weekday()))).days // 7  # noqa: E731
        fitems = [{"key": f.flow_key, "ref": f.source_ref, "category": f.category, "week": wk(f.date), "usd": float(f.amount) * 100 * SEED_MID.get(f.currency, 1.0)} for f in fl]
        horizon_end = (a0 + timedelta(days=days)).isoformat()
        known = {f.source_ref for f in fl}
        arows = [{"ref": r[5], "category": r[3], "week": wk(r[0]), "usd": float(r[1]) * 100 * SEED_MID.get(r[2], 1.0)} for r in led
                 if sn.as_of <= r[0] < horizon_end and r[4] in ("ar", "ap") and (r[5] in known or issued.get(r[5], "") < sn.as_of)]
        matured_weeks = min(W, days // 7)
        att = acc.attribution(fitems, arows, matured_weeks, wk)
        for h, v in sc.items():
            if h == "coverage" or not isinstance(v, dict):
                continue
            if acc.HORIZONS[h] > days:
                continue
            s.add(CashAccuracy(id=uuid7(), company_id=company_id, snapshot_id=sn.id, as_of=sn.as_of, scope="company", horizon=h, wape_bps=int(round(v["flow_wape"] * 10000)),
                               bias=_dec(v["bias"]), coverage_bps=int(round((sc["coverage"] or 0) * 10000)),
                               attribution_json={"categories": att, "balance_wape_bps": int(round(v["wape"] * 10000)), "matured_weeks": matured_weeks} if h == "13w" or h == "4w" else {}))
            n += 1
    return n


async def accuracy_summary(s: AsyncSession, company_id: str) -> dict:
    rows = (await s.scalars(select(CashAccuracy).where(CashAccuracy.company_id == company_id).order_by(CashAccuracy.as_of))).all()
    by_h: dict[str, list[CashAccuracy]] = {}
    for r in rows:
        by_h.setdefault(r.horizon, []).append(r)
    horizons = []
    for h in acc.HORIZONS:
        rs = by_h.get(h, [])
        if not rs:
            continue
        horizons.append({"horizon": h, "n": len(rs), "wape_bps": int(np.mean([r.wape_bps for r in rs])), "bias": money(float(np.mean([float(r.bias) * 100 for r in rs]))),
                         "coverage_bps": int(np.mean([r.coverage_bps for r in rs]))})
    snaps = sorted({r.snapshot_id: r for r in rows}.values(), key=lambda r: r.as_of)
    cov = next(([r.coverage_bps for r in rows if r.horizon == h] for h in ("13w", "8w", "4w", "5d", "1d") if any(r.horizon == h for r in rows)), [])   # the longest horizon that has matured
    cats: dict[str, dict[str, float]] = {}
    recent = [r for r in rows if r.horizon == "4w" and r.attribution_json.get("categories")][-6:]
    for r in recent:
        for c, v in r.attribution_json["categories"].items():
            t = cats.setdefault(c, {"timing": 0.0, "amount": 0.0, "missing": 0.0, "unexpected": 0.0})
            for k in t:
                t[k] += float(v.get(k, 0)) / max(len(recent), 1)
    trend = [{"as_of": r.as_of, "wape_bps": r.wape_bps, "coverage_bps": r.coverage_bps} for r in rows if r.horizon == "4w"]
    return {"horizons": horizons, "coverage_bps": int(np.mean(cov)) if cov else None, "snapshots": len(snaps), "attribution": {k: {kk: money(vv) for kk, vv in v.items()} for k, v in cats.items()},
            "trend": trend}


async def forecast_vs_actual(s: AsyncSession, sn: CashSnapshot) -> dict:
    """CV-13: one snapshot's weekly band and expected line against the actual week-end balances that followed."""
    from app.simulators.fx import SEED_MID

    a0 = date.fromisoformat(sn.as_of)
    today = clock.today()
    proj = (await s.scalars(select(CashProjection).where(CashProjection.snapshot_id == sn.id, CashProjection.scope_type == "company", CashProjection.grain == "week")
                            .order_by(CashProjection.period_start))).all()
    led = (await s.execute(select(CashActual.date, func.sum(CashActual.amount), CashActual.currency).where(CashActual.company_id == sn.company_id, CashActual.date >= sn.as_of,
                                                                                                           CashActual.date < today.isoformat()).group_by(CashActual.date, CashActual.currency))).all()
    by: dict[str, float] = {}
    for d, v, ccy in led:
        by[d] = by.get(d, 0.0) + float(v) * 100 * SEED_MID.get(ccy, 1.0)
    opening = float((sn.sample_json or {}).get("opening_usd", 0))
    weeks = []
    for p in proj:
        we = date.fromisoformat(p.period_start) + timedelta(days=6)
        actual = None
        if we < today:
            actual = opening + sum(v for d, v in by.items() if d <= we.isoformat())
        weeks.append({"week_start": p.period_start, "p10": str(p.p10), "p50": str(p.p50), "p90": str(p.p90), "expected": str(p.expected), "actual": money(actual) if actual is not None else None,
                      "inside": (actual is not None and float(p.p10) * 100 <= actual <= float(p.p90) * 100)})
    rows = (await s.scalars(select(CashAccuracy).where(CashAccuracy.snapshot_id == sn.id))).all()
    return {"snapshot": {"id": sn.id, "as_of": sn.as_of, "kind": sn.kind}, "weeks": weeks,
            "metrics": [{"horizon": r.horizon, "wape_bps": r.wape_bps, "bias": str(r.bias), "coverage_bps": r.coverage_bps} for r in rows],
            "attribution": next((r.attribution_json.get("categories") for r in rows if r.attribution_json.get("categories")), {})}


# ---- scenarios (SIM-01, SIM-08) -------------------------------------------------------------------------------------------------------------------------------------
async def save_scenario(s: AsyncSession, ctx, sid: str | None, name: str, description: str | None, levers: list[dict], note: str = "") -> CashScenario:  # noqa: ANN001
    for lv in levers:
        if lv.get("type") not in catalog.levers():
            raise AppError("VALIDATION_ERROR", f"'{lv.get('type')}' is not a lever. Pick one from the lever catalogue.")
    if sid:
        sc = await s.get(CashScenario, sid)
        if sc is None or sc.company_id != ctx.company_id:
            raise AppError("NOT_FOUND", "Scenario not found.")
        if sc.status in ("approved", "archived"):
            raise AppError("CONFLICT", "This scenario is approved or archived. Save a copy instead.")
        sc.name, sc.description, sc.levers_json = name, description, levers
        sc.version += 1
    else:
        snap = await latest_snapshot(s, ctx.company_id)
        sc = CashScenario(id=uuid7(), company_id=ctx.company_id, name=name, description=description, owner_id=ctx.user_id, base_snapshot_id=snap.id if snap else None,
                          levers_json=levers, status="draft", created_by=ctx.user_id)
        s.add(sc)
        await s.flush()
    s.add(CashScenarioVersion(id=uuid7(), scenario_id=sc.id, company_id=ctx.company_id, version_no=sc.version, levers_json=levers, changed_by=ctx.user_id, change_note=note[:200]))
    return sc


def scenario_dict(sc: CashScenario, names: dict | None = None) -> dict:
    return {"id": sc.id, "name": sc.name, "description": sc.description, "status": sc.status, "version": sc.version, "owner_id": sc.owner_id, "base_snapshot_id": sc.base_snapshot_id,
            "levers": [{**lv, "label": L.label(lv, names or {}, catalog.category_names())} for lv in sc.levers_json], "metrics": sc.metrics_json,
            "updated_at": sc.updated_at.isoformat() if sc.updated_at else None}


async def record_sim(s: AsyncSession, ctx, scenario_id: str | None, b: Base, levers: list[dict], m: dict, paths: int, ms: int) -> None:  # noqa: ANN001
    s.add(CashSimRun(id=uuid7(), company_id=ctx.company_id, scenario_id=scenario_id, snapshot_id=b.snapshot_id, levers_json=levers, paths=paths, seed=11, metrics_json=m, ms=ms,
                     created_by=ctx.user_id))


async def record_opt(s: AsyncSession, ctx, scenario_id: str | None, b: Base, res: dict) -> CashOptRun:  # noqa: ANN001
    r = CashOptRun(id=uuid7(), company_id=ctx.company_id, scenario_id=scenario_id, snapshot_id=b.snapshot_id, goal_json={"peak_bps": res["goal_bps"]}, actions_json=res["actions"],
                   cost=Decimal(res["cost"] or "0"), verified=bool(res.get("verified")), method=res.get("method") or "none", rounds=res.get("rounds") or 0, before_json=res["before"],
                   after_json=res["after"], created_by=ctx.user_id)
    s.add(r)
    await s.flush()
    return r


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


_ = utcnow
