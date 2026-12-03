"""Cash engine core (CP-22..38): flows in, projected balance paths out. Pure functions over plain data so they are testable without a database.

Amounts are integer cents. The Monte Carlo works in float64 cents (needed for FX conversion and resampling) and every result is rounded back to whole cents
before it leaves the engine. A run is reproducible from its seed (CP-34).

Shapes: P paths x H days. Day 0 is the as-of date; the opening balance is the start of day 0, and balance[d] is the close of day d."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

import numpy as np

REPORTING = "USD"
Z80 = 1.2815515655446004     # P10/P90 half-width in standard deviations


@dataclass
class Flow:
    """CP-01. `day` is the expected day offset from the as-of date. L2 flows carry a timing distribution: `offsets` (days relative to `day`) with `weights`."""
    key: str
    cell: str                     # "entity|account_currency": the balance this flow moves
    currency: str                 # the flow's own currency (converted into the cell currency on the day)
    day: int
    amount: int                   # signed cents in `currency`
    category: str
    layer: str                    # L0..L5
    certainty: str                # known|committed|expected|statistical|planned|scenario
    prob: float = 1.0             # chance it happens at all (L2 pay/no-pay, L4 plans)
    offsets: tuple[int, ...] = ()
    weights: tuple[float, ...] = ()
    slip_prob: float = 0.0        # L1 pending approval: chance of a one-day slip
    deferrable: bool = False
    earliest: int | None = None
    latest: int | None = None
    counterparty: str | None = None
    segment: str | None = None
    label: str = ""
    source_type: str = ""
    source_ref: str | None = None
    entity_id: str | None = None
    account_id: str | None = None
    overdue: bool = False
    discount_bps: int = 0
    penalty_bps: int = 0
    tags: tuple[str, ...] = ()

    @property
    def expected_day(self) -> int:
        if not self.offsets:
            return self.day
        w = np.asarray(self.weights, dtype=float)
        return self.day + int(round(float(np.dot(np.asarray(self.offsets, dtype=float), w / w.sum()))))


@dataclass
class Pattern:
    """CP-28: an L3 series for one cell and category. `mean` is the expected daily value (cents, cell currency); `blocks` are weekly residual blocks (n x 7) for the bootstrap."""
    cell: str
    category: str
    mean: np.ndarray
    blocks: np.ndarray
    label: str = ""
    source: str = "baseline"       # baseline|runrate
    cv: float = 0.0                # runrate: coefficient of variation of the weekly amount


@dataclass
class Inputs:
    as_of: date
    horizon: int
    cells: dict[str, str]                       # cell -> its currency
    opening: dict[str, int]                     # cell -> cents at start of day 0
    flows: list[Flow]
    patterns: list[Pattern]
    fx_spot: dict[str, float]                   # USD per 1 unit (SEED_MID style)
    fx_vol: dict[str, float]                    # annual volatility per currency
    buffer: int                                 # company buffer, cents, reporting currency
    facility_undrawn: int = 0                   # revolver headroom, cents
    facility_rate_bps: int = 610
    facility_frozen: bool = False
    fx_shock: dict[str, tuple[float, int]] = field(default_factory=dict)   # ccy -> (multiplier, from_day)
    rate_shock_bps: int = 0
    runrate_level_cv: float = 0.05              # the invoicing level itself is uncertain for the whole horizon (growth, seasonality), not just week to week
    cp_shift_sd: float = 2.0                    # days: a counterparty moves all its payments together (payment runs), so timing errors are correlated
    floating_debt: int = 0                      # cents of floating-rate debt (rate shock)
    deposits: int = 0                           # cents earning floating interest
    meta: dict = field(default_factory=dict)


def week_starts(as_of: date, horizon: int) -> list[date]:
    """Monday–Sunday weeks labelled by the Monday (spec 16). Week 1 is the week containing the as-of date."""
    first = as_of - timedelta(days=as_of.weekday())
    out, d = [], first
    while d <= as_of + timedelta(days=horizon - 1):
        out.append(d)
        d += timedelta(days=7)
    return out


def horizon_for(as_of: date, weeks: int = 13) -> int:
    """Days from the as-of date to the Sunday that ends week `weeks`."""
    first = as_of - timedelta(days=as_of.weekday())
    end = first + timedelta(days=7 * weeks - 1)
    return (end - as_of).days + 1


def week_index(as_of: date, horizon: int) -> np.ndarray:
    first = as_of - timedelta(days=as_of.weekday())
    return np.array([((as_of + timedelta(days=d)) - first).days // 7 for d in range(horizon)])


# ---- FX -------------------------------------------------------------------------------------------------------------------------------------
def fx_expected(inp: Inputs, ccy: str) -> np.ndarray:
    """Expected USD-per-unit path: spot with any shock applied from its day (the forward curve is flat in the prototype)."""
    spot = inp.fx_spot.get(ccy, 1.0)
    out = np.full(inp.horizon, spot)
    if ccy in inp.fx_shock:
        mult, frm = inp.fx_shock[ccy]
        out[max(0, frm):] *= mult
    return out


def fx_paths(inp: Inputs, ccy: str, paths: int, rng: np.random.Generator) -> np.ndarray:
    """CP-31: a simple random walk in log space with the configured annual volatility, plus any shock."""
    base = fx_expected(inp, ccy)
    if ccy == REPORTING:
        return np.ones((paths, inp.horizon))
    vol = inp.fx_vol.get(ccy, 0.08) / math.sqrt(252)
    steps = rng.normal(0.0, vol, size=(paths, inp.horizon))
    steps[:, 0] = 0.0
    return base[None, :] * np.exp(np.cumsum(steps, axis=1))


def rate(fx: dict[str, np.ndarray], frm: str, to: str) -> np.ndarray | float:
    if frm == to:
        return 1.0
    return fx[frm] / fx[to]


# ---- expected path (fast path, CP-33) ------------------------------------------------------------------------------------------------------
def expected_cells(inp: Inputs) -> dict[str, np.ndarray]:
    """Daily closing balance per cell with every flow at its expected date and expected amount (amount x probability)."""
    H = inp.horizon
    fx = {c: fx_expected(inp, c) for c in {*inp.cells.values(), *(f.currency for f in inp.flows), REPORTING}}
    delta = {c: np.zeros(H) for c in inp.cells}
    for f in inp.flows:
        if f.cell not in delta:
            continue
        r = rate(fx, f.currency, inp.cells[f.cell])
        if f.offsets:      # spread over the timing distribution: the true expected path, not "everything on its average day"
            w = np.asarray(f.weights, dtype=float)
            w = w / w.sum()
            for off, wk in zip(f.offsets, w):
                d = f.day + off
                if 0 <= d < H:
                    delta[f.cell][d] += f.amount * f.prob * wk * (r[d] if isinstance(r, np.ndarray) else r)
            continue
        d = f.day
        if d < 0 or d >= H:
            continue
        delta[f.cell][d] += f.amount * f.prob * (r[d] if isinstance(r, np.ndarray) else r)
    for p in inp.patterns:
        if p.cell in delta:
            delta[p.cell] += p.mean[:H]
    return {c: inp.opening.get(c, 0) + np.cumsum(delta[c]) for c in inp.cells}


def to_reporting(inp: Inputs, cells: dict[str, np.ndarray], fx: dict[str, np.ndarray] | None = None) -> np.ndarray:
    """Sum of cells in the reporting currency (expected FX unless a path matrix is given)."""
    tot = None
    for c, bal in cells.items():
        ccy = inp.cells[c]
        r = (fx[ccy] if fx is not None else fx_expected(inp, ccy)) if ccy != REPORTING else 1.0
        v = bal * r
        tot = v if tot is None else tot + v
    return tot if tot is not None else np.zeros(inp.horizon)


# ---- Monte Carlo (CP-31, CP-32) -----------------------------------------------------------------------------------------------------------------
def simulate(inp: Inputs, paths: int = 2000, seed: int = 7) -> dict:
    """Returns per-cell and reporting-currency balance matrices (P x H, float cents) plus the FX paths used."""
    rng = np.random.default_rng(seed)
    H, P = inp.horizon, paths
    ccys = {*inp.cells.values(), *(f.currency for f in inp.flows), REPORTING}
    fx = {c: fx_paths(inp, c, P, rng) for c in sorted(ccys)}
    # accumulate deltas per (cell, flow currency) in the flow currency, then convert on each day
    sub: dict[tuple[str, str], np.ndarray] = {}

    def acc(cell: str, ccy: str) -> np.ndarray:
        k = (cell, ccy)
        if k not in sub:
            sub[k] = np.zeros((P, H))
        return sub[k]

    rows = np.arange(P)
    shift: dict[str, np.ndarray] = {}
    for f in inp.flows:
        if f.cell not in inp.cells:
            continue
        a = acc(f.cell, f.currency)
        if f.offsets:
            w = np.asarray(f.weights, dtype=float)
            days = f.day + rng.choice(np.asarray(f.offsets), size=P, p=w / w.sum())
            if f.counterparty and inp.cp_shift_sd > 0:
                if f.counterparty not in shift:
                    shift[f.counterparty] = np.rint(rng.normal(0.0, inp.cp_shift_sd, size=P)).astype(int)
                days = np.maximum(days + shift[f.counterparty], 0)
        else:
            days = np.full(P, f.day)
            if f.slip_prob > 0:
                days = days + (rng.random(P) < f.slip_prob)
        happens = rng.random(P) < f.prob if f.prob < 1.0 else np.ones(P, dtype=bool)
        ok = happens & (days >= 0) & (days < H)
        np.add.at(a, (rows[ok], days[ok]), f.amount)
    for p in inp.patterns:
        if p.cell not in inp.cells:
            continue
        a = acc(p.cell, inp.cells[p.cell])
        weeks = math.ceil(H / 7)
        if len(p.blocks):
            idx = rng.integers(0, len(p.blocks), size=(P, weeks))
            noise = p.blocks[idx].reshape(P, weeks * 7)[:, :H]
        else:
            noise = 0.0
        if p.source == "runrate" and p.cv > 0:
            level = np.clip(rng.normal(1.0, inp.runrate_level_cv, size=(P, 1)), 0.5, 1.5)
            scale = np.clip(rng.normal(1.0, p.cv, size=(P, weeks)), 0.2, 2.0) * level
            scale = np.repeat(scale, 7, axis=1)[:, :H]
            a += p.mean[None, :H] * scale + noise
        else:
            a += p.mean[None, :H] + noise
    cells = {}
    for c, ccy in inp.cells.items():
        d = np.zeros((P, H))
        for (cell, fccy), arr in sub.items():
            if cell == c:
                d += arr * rate(fx, fccy, ccy)
        cells[c] = inp.opening.get(c, 0) + np.cumsum(d, axis=1)
    total = None
    for c, bal in cells.items():
        v = bal * rate(fx, inp.cells[c], REPORTING)
        total = v if total is None else total + v
    return {"cells": cells, "total": total if total is not None else np.zeros((P, H)), "fx": fx, "paths": P, "seed": seed}


# ---- metrics --------------------------------------------------------------------------------------------------------------------------------------
def weekly(inp: Inputs, daily: np.ndarray) -> np.ndarray:
    """Week-end values of a daily series (or of each path): the last day of each Monday–Sunday week inside the horizon."""
    wi = week_index(inp.as_of, inp.horizon)
    ends = [int(np.where(wi == w)[0].max()) for w in range(wi.max() + 1)]
    return daily[..., ends]


def weekly_min(inp: Inputs, daily: np.ndarray) -> np.ndarray:
    wi = week_index(inp.as_of, inp.horizon)
    return np.stack([daily[..., wi == w].min(axis=-1) for w in range(wi.max() + 1)], axis=-1)


def metrics_from_paths(inp: Inputs, total: np.ndarray, expected: np.ndarray, buffer: int) -> dict:
    """CP-32 and SIM-07 from simulated paths: P10/P50/P90 by week, breach chance by week, expected shortfall, low point."""
    wk = weekly(inp, total)
    p10, p50, p90 = (np.percentile(wk, q, axis=0) for q in (10, 50, 90))
    wmin = weekly_min(inp, total)
    breach = (wmin < buffer).mean(axis=0)
    short = np.where(wmin < buffer, buffer - wmin, 0.0)
    es = np.where((wmin < buffer).any(axis=0), short.sum(axis=0) / np.maximum((wmin < buffer).sum(axis=0), 1), 0.0)
    exp_w = weekly(inp, expected)
    low_w = int(np.argmin(exp_w))
    peak_w = int(np.argmax(breach))
    sd = (p90 - p10) / (2 * Z80)
    return {"p10": p10, "p50": p50, "p90": p90, "expected": exp_w, "breach": breach, "shortfall": es, "sd": sd, "low_week": low_w, "low": float(exp_w[low_w]),
            "peak_breach": float(breach[peak_w]), "peak_week": peak_w, "p10_low": float(p10.min()), "paths": True}


def metrics_fast(inp: Inputs, expected: np.ndarray, sd: np.ndarray, buffer: int) -> dict:
    """CP-33: the deterministic expected path with the stored per-week spread; breach chance from a normal approximation on the week's lowest expected day."""
    exp_w = weekly(inp, expected)
    wmin = weekly_min(inp, expected)
    sd = np.maximum(np.asarray(sd[: len(exp_w)], dtype=float), 1.0)
    z = (buffer - wmin) / sd
    breach = 0.5 * (1 + np.vectorize(math.erf)(z / math.sqrt(2)))
    low_w = int(np.argmin(exp_w))
    peak_w = int(np.argmax(breach))
    return {"p10": exp_w - Z80 * sd, "p50": exp_w, "p90": exp_w + Z80 * sd, "expected": exp_w, "breach": breach, "shortfall": np.maximum(buffer - wmin, 0.0), "sd": sd, "low_week": low_w,
            "low": float(exp_w[low_w]), "peak_breach": float(breach[peak_w]), "peak_week": peak_w, "p10_low": float((exp_w - Z80 * sd).min()), "paths": False}


def flows_by_week(inp: Inputs, groups: dict[str, str]) -> dict[str, np.ndarray]:
    """Expected inflows and outflows per week by category group (CV-04), in the reporting currency."""
    W = len(week_starts(inp.as_of, inp.horizon))
    wi = week_index(inp.as_of, inp.horizon)
    out: dict[str, np.ndarray] = {}
    for f in inp.flows:
        d = f.expected_day
        if 0 <= d < inp.horizon:
            g = groups.get(f.category, "other_in" if f.amount > 0 else "suppliers")
            r = fx_expected(inp, f.currency)[d] if f.currency != REPORTING else 1.0
            out.setdefault(g, np.zeros(W))[wi[d]] += f.amount * f.prob * r
    for p in inp.patterns:
        g = groups.get(p.category, "other_in")
        ccy = inp.cells.get(p.cell, REPORTING)
        r = fx_expected(inp, ccy) if ccy != REPORTING else np.ones(inp.horizon)
        v = p.mean[: inp.horizon] * r
        out.setdefault(g, np.zeros(W))
        np.add.at(out[g], wi, v)
    return out


def headroom(inp: Inputs, low: float) -> float:
    """CP-38: projected cash + undrawn committed facilities − buffer, at the low point."""
    return low + (0 if inp.facility_frozen else inp.facility_undrawn) - inp.buffer


def days_of_cash(inp: Inputs, low: float) -> float | None:
    """CP-38: projected cash ÷ average daily outflows over the next 30 days."""
    outs = sum(-f.amount * f.prob for f in inp.flows if f.amount < 0 and 0 <= f.expected_day < 30)
    outs += sum(float(-p.mean[:30][p.mean[:30] < 0].sum()) for p in inp.patterns)
    return None if outs <= 0 else low / (outs / 30)


def cents(v: float) -> int:
    return int(round(float(v)))


def with_flows(inp: Inputs, flows: list[Flow], **kw) -> Inputs:
    return replace(inp, flows=flows, **kw)
