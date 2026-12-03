"""Optimiser (OPT-01..05): the cheapest set of actions that keeps breach risk under the goal.

A mixed-integer programme on the expected daily path (scipy's HiGHS solver) with a safety margin per week taken from the simulated spread (P50−P10),
then verified by Monte Carlo; if verification fails the margin grows and it solves again (at most 3 rounds). A greedy search runs if the solver is missing.
The result is a proposal: nothing here executes anything. Payroll, taxes and debt service are never candidates for deferral."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from app.cash.engine import core
from app.cash.engine.core import Flow, Inputs
from app.cash.engine.levers import NEVER_DEFER

Z = {0.05: 1.645, 0.10: 1.2816, 0.15: 1.0364, 0.20: 0.8416, 0.25: 0.6745}


def z_for(p: float) -> float:
    return Z.get(round(p, 2)) or float(-np.sqrt(2) * _erfinv(2 * p - 1))


def _erfinv(y: float) -> float:
    a = 0.147
    ln = math.log(1 - y * y)
    t = 2 / (math.pi * a) + ln / 2
    return math.copysign(math.sqrt(math.sqrt(t * t - ln / a) - t), y)


@dataclass
class Action:
    kind: str                 # revolver_draw|defer_payment|accelerate_receipts|delay_capex
    label: str
    effect: np.ndarray        # change in the expected reporting-currency balance on each day, per unit of the variable
    cost: float               # cents per unit
    lo: float
    hi: float
    integer: bool
    lever: dict               # how to set this as a scenario lever (amount filled in after solving)
    flow_key: str | None = None
    amount: int = 0
    day: int = 0


def candidates(inp: Inputs, allowed: set[str], weeks_draw: list[int] | None = None) -> list[Action]:
    H = inp.horizon
    acts: list[Action] = []
    fx = {c: core.fx_expected(inp, c) for c in {f.currency for f in inp.flows} | {"USD"}}
    if "revolver_draw" in allowed and not inp.facility_frozen and inp.facility_undrawn > 0:
        starts = core.week_starts(inp.as_of, H)
        for w in (weeks_draw or range(len(starts))):
            d = max(1, (starts[w] - inp.as_of).days)
            if d >= H:
                continue
            eff = np.zeros(H)
            eff[d:] = 1.0                                  # cash in from day d; repaid after the horizon
            cost = inp.facility_rate_bps / 10000 * (H - d) / 365
            acts.append(Action("revolver_draw", f"Draw on the revolver in week {w + 1}", eff, cost, 0.0, float(inp.facility_undrawn), False,
                               {"type": "facility_draw", "date": (inp.as_of + _td(d)).isoformat()}, day=d))
    for f in inp.flows:
        amt_usd = -f.amount * f.prob * (fx[f.currency][max(0, min(f.expected_day, H - 1))] if f.currency != "USD" else 1.0)
        if f.amount >= 0 or f.category in NEVER_DEFER or not f.deferrable or amt_usd < 50_000_00:
            continue
        kind = "delay_capex" if f.category == "capex" else "defer_payment"
        if kind not in allowed:
            continue
        a, b = f.expected_day, (f.latest if f.latest is not None else f.expected_day + 21)
        if a < 0 or b <= a:
            continue
        eff = np.zeros(H)
        eff[max(a, 0):min(b, H)] = amt_usd                # cash stays until the new date
        bps = (f.penalty_bps or 25) + (f.discount_bps or 0)
        acts.append(Action(kind, f"Defer {f.label}", eff, amt_usd * bps / 10000, 0, 1, True, {"type": "defer_payment", "flow_key": f.key, "new_date": (inp.as_of + _td(b)).isoformat(),
                                                                                                "label": f.label}, flow_key=f.key, amount=int(amt_usd), day=a))
    if "accelerate_receipts" in allowed:
        big = sorted([f for f in inp.flows if f.layer == "L2" and f.amount > 0 and f.expected_day > 7], key=lambda f: -f.amount)[:25]
        for f in big:
            amt_usd = f.amount * f.prob * (fx[f.currency][min(f.expected_day, H - 1)] if f.currency != "USD" else 1.0)
            a, b = 3, f.expected_day
            eff = np.zeros(H)
            eff[a:min(b, H)] = amt_usd
            acts.append(Action("accelerate_receipts", f"Collect {f.label} early (factoring)", eff, amt_usd * 0.015, 0, 1, True,
                               {"type": "accelerate_receipts", "flow_key": f.key, "label": f.label}, flow_key=f.key, amount=int(amt_usd), day=b))
    return acts


def _td(d: int):  # noqa: ANN202
    from datetime import timedelta
    return timedelta(days=d)


def solve(expected: np.ndarray, floor: np.ndarray, acts: list[Action]) -> tuple[np.ndarray | None, str]:
    """min cost·x  s.t.  expected + Σ effect·x ≥ floor (every day), bounds and integrality. Returns (x, method)."""
    need = floor - expected
    if (need <= 0).all():
        return np.zeros(len(acts)), "none"
    if not acts:
        return None, "none"
    try:
        from scipy.optimize import Bounds, LinearConstraint, milp

        A = np.stack([a.effect for a in acts], axis=1)
        rows = need > -1e12
        cons = LinearConstraint(A[rows], lb=need[rows], ub=np.inf)
        c = np.array([max(a.cost, 1e-9) for a in acts])
        integ = np.array([1 if a.integer else 0 for a in acts])
        res = milp(c, constraints=[cons], integrality=integ, bounds=Bounds([a.lo for a in acts], [a.hi for a in acts]), options={"time_limit": 5})
        if res.status == 0 and res.x is not None:
            return np.where(np.abs(res.x) < 1e-6, 0, res.x), "milp"
        if res.status == 2:
            return None, "milp"
    except ImportError:
        pass
    return greedy(expected, floor, acts), "greedy"


def greedy(expected: np.ndarray, floor: np.ndarray, acts: list[Action]) -> np.ndarray | None:
    x = np.zeros(len(acts))
    bal = expected.copy()
    for _ in range(200):
        gap = floor - bal
        if (gap <= 0).all():
            return x
        d = int(np.argmax(gap))
        best, best_ratio = None, math.inf
        for i, a in enumerate(acts):
            if x[i] >= a.hi or a.effect[d] <= 0:
                continue
            step = min(a.hi - x[i], gap[d] / a.effect[d]) if not a.integer else 1
            ratio = a.cost * step / max(a.effect[d] * step, 1)
            if ratio < best_ratio:
                best, best_ratio = (i, step), ratio
        if best is None:
            return None
        i, step = best
        x[i] += step
        bal += acts[i].effect * step
    return None


def plan(inp: Inputs, sd_weekly: np.ndarray, goal_p: float, allowed: set[str], verify, rounds: int = 3) -> dict:  # noqa: ANN001
    """Solve, set the levers, verify by simulation, widen the margin if needed. `verify(levers)` returns the simulated peak breach probability."""
    exp = core.to_reporting(inp, core.expected_cells(inp))
    wi = core.week_index(inp.as_of, inp.horizon)
    acts = candidates(inp, allowed)
    z = z_for(goal_p)
    out = {"method": None, "rounds": 0, "verified": False, "actions": [], "cost": 0.0, "feasible": True}
    for r in range(rounds):
        margin = (z + 0.25 * r) * np.asarray(sd_weekly, dtype=float)[np.minimum(wi, len(sd_weekly) - 1)]
        floor = inp.buffer + margin
        x, method = solve(exp, floor, acts)
        out["method"], out["rounds"] = method, r + 1
        if x is None:
            out["feasible"] = False
            break
        chosen = []
        for a, v in zip(acts, x):
            if v <= 1e-6:
                continue
            lv = dict(a.lever)
            if a.kind == "revolver_draw":
                amt = math.ceil(v / 100 / 1_000_000) * 1_000_000          # whole millions, in dollars
                lv["amount"] = str(amt)
                chosen.append({"kind": a.kind, "label": a.label, "amount": amt * 100, "cost": a.cost * amt * 100, "lever": lv})
            else:
                chosen.append({"kind": a.kind, "label": a.label, "amount": a.amount, "cost": a.cost, "lever": lv, "flow_key": a.flow_key})
        draws = [c for c in chosen if c["kind"] == "revolver_draw"]
        if len(draws) > 1:                                                     # one draw at the earliest week, for the total
            first = min(draws, key=lambda c: c["lever"]["date"])
            tot = sum(c["amount"] for c in draws)
            first = {**first, "amount": tot, "cost": sum(c["cost"] for c in draws), "lever": {**first["lever"], "amount": str(tot // 100)}}
            chosen = [c for c in chosen if c["kind"] != "revolver_draw"] + [first]
        out["actions"] = chosen
        out["cost"] = float(sum(c["cost"] for c in chosen))
        peak = verify([c["lever"] for c in chosen])
        out["verified_peak"] = peak
        if peak <= goal_p + 1e-9:
            out["verified"] = True
            break
    return out


def invest_capacity(inp: Inputs, sd_weekly: np.ndarray, goal_p: float, terms_weeks=(1, 2, 4, 8, 13), start_day: int = 1) -> list[dict]:  # noqa: ANN001
    """OPT-05: the largest deposit for each term that still keeps the goal; the cash leaves on `start_day` and returns at maturity."""
    exp = core.to_reporting(inp, core.expected_cells(inp))
    wi = core.week_index(inp.as_of, inp.horizon)
    margin = z_for(goal_p) * np.asarray(sd_weekly, dtype=float)[np.minimum(wi, len(sd_weekly) - 1)]
    room = exp - inp.buffer - margin
    out = []
    for t in terms_weeks:
        a, b = start_day, min(start_day + 7 * t, inp.horizon)
        cap = float(room[a:b].min()) if b > a else 0.0
        out.append({"weeks": t, "amount": max(0, int(cap // 100_000_000) * 100_000_000)})          # whole millions of cents
    return out


def flows_with(inp: Inputs, flows: list[Flow]) -> Inputs:
    return core.with_flows(inp, flows)
