"""Accuracy (ACC-01, ACC-02): forecast vs actual for a matured snapshot.

Flows are scored on weekly net cash by category (WAPE and signed bias); balances on range coverage (share of actual week-end balances inside P10–P90).
Error attribution splits each category's error into timing (an expected item paid in another week), amount, missing (cash that no forecast item explained)
and unexpected (forecast items that did not happen)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

import numpy as np

HORIZONS = {"1d": 1, "5d": 5, "10d": 10, "2w": 14, "4w": 28, "8w": 56, "13w": 91}


def score(as_of: date, forecast_daily: np.ndarray, p10_w: np.ndarray, p90_w: np.ndarray, actual_daily: np.ndarray, week_ends: list[int]) -> dict:
    """Balance-level metrics by horizon. forecast/actual: expected and actual closing balance per day (cents)."""
    out = {}
    for h, d in HORIZONS.items():
        n = min(d, len(actual_daily), len(forecast_daily))
        if n <= 0:
            continue
        a, f = actual_daily[:n], forecast_daily[:n]
        net_a = a - a[0] if n > 1 else a * 0
        net_f = f - f[0] if n > 1 else f * 0
        den = float(np.abs(np.diff(np.concatenate([[a[0]], a]))).sum()) or 1.0
        out[h] = {"wape": float(np.abs(a - f).sum()) / max(float(np.abs(a).sum()), 1.0), "flow_wape": float(np.abs(net_a - net_f).sum()) / den, "bias": float((f - a)[-1])}
    inside = [p10_w[i] <= actual_daily[e] <= p90_w[i] for i, e in enumerate(week_ends) if e < len(actual_daily)]
    out["coverage"] = float(np.mean(inside)) if inside else None
    return out


def attribution(forecast_items: list[dict], actual_rows: list[dict], weeks: int, week_of) -> dict:  # noqa: ANN001
    """forecast_items: {key, ref, category, week, usd}; actual_rows: {ref, category, week, usd}. Returns per-category {timing, amount, missing, unexpected} in cents."""
    fc_by_ref = {i["ref"]: i for i in forecast_items if i.get("ref")}
    act_by_ref = {r["ref"]: r for r in actual_rows if r.get("ref")}
    out: dict[str, dict[str, float]] = defaultdict(lambda: {"timing": 0.0, "amount": 0.0, "missing": 0.0, "unexpected": 0.0})
    for ref, f in fc_by_ref.items():
        a = act_by_ref.get(ref)
        if a is None:
            if f["week"] < weeks:
                out[f["category"]]["unexpected"] += abs(f["usd"])
            continue
        if a["week"] != f["week"]:
            out[f["category"]]["timing"] += abs(a["usd"])
        diff = abs(a["usd"]) - abs(f["usd"])
        if abs(diff) > 1:
            out[f["category"]]["amount"] += abs(diff)
    for ref, a in act_by_ref.items():
        if ref not in fc_by_ref and a["week"] < weeks:
            out[a["category"]]["missing"] += abs(a["usd"])
    return {k: {kk: round(vv) for kk, vv in v.items()} for k, v in out.items()}
