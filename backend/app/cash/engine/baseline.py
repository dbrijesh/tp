"""Pattern baseline (CP-28..30): forecast the L3 part of history (what no record explains) with a small ensemble, weighted by rolling backtest error.

Members: seasonal naive (same weekday, average of the last 4 weeks), exponential smoothing with weekly seasonality (statsmodels), and gradient boosting on
calendar features (scikit-learn). Residuals from the backtest become weekly blocks for the Monte Carlo bootstrap (CP-30, CP-31)."""
from __future__ import annotations

import warnings
from datetime import date, timedelta

import numpy as np

MEMBERS = ("naive", "ets", "gbm")
VERSION = "baseline-1.0"


def calendar_features(start: date, n: int) -> np.ndarray:
    rows = []
    for i in range(n):
        d = start + timedelta(days=i)
        nxt = d + timedelta(days=1)
        month_end = nxt.month != d.month
        last_bd = month_end or ((nxt + timedelta(days=(7 - nxt.weekday()) % 7 if nxt.weekday() >= 5 else 0)).month != d.month and d.weekday() == 4)
        first_bd = d.day <= 3 and d.weekday() < 5 and all((d - timedelta(days=k)).weekday() >= 5 for k in range(1, d.day))
        q_end = month_end and d.month in (3, 6, 9, 12)
        rows.append([d.weekday(), d.day, d.month, int(month_end), int(last_bd), int(first_bd), int(q_end), int(d.weekday() >= 5)])
    return np.asarray(rows, dtype=float)


def naive(hist: np.ndarray, start_hist: date, h: int) -> np.ndarray:
    """Same weekday: the mean of the last four observations for that weekday."""
    n = len(hist)
    out = np.zeros(h)
    for i in range(h):
        same = [hist[n - 7 * k + (i % 7)] for k in range(1, 5) if 0 <= n - 7 * k + (i % 7) < n]
        out[i] = float(np.mean(same)) if same else 0.0
    # align weekday: day n is (start_hist + n); the naive index above assumes the forecast starts the day after the history
    return out


def ets(hist: np.ndarray, h: int) -> np.ndarray:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    y = hist[-371:]
    if len(y) < 28 or np.allclose(y, 0):
        return np.zeros(h)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            m = ExponentialSmoothing(y, trend=None, seasonal="add", seasonal_periods=7, initialization_method="estimated").fit(optimized=True)
            return np.asarray(m.forecast(h), dtype=float)
        except Exception:  # noqa: BLE001  (a series the model cannot fit falls back to naive in the ensemble)
            return naive(hist, date.today(), h)


def gbm(hist: np.ndarray, start_hist: date, h: int) -> np.ndarray:
    from sklearn.ensemble import GradientBoostingRegressor

    n = min(len(hist), 540)
    y = hist[-n:]
    if n < 60 or np.allclose(y, 0):
        return np.zeros(h)
    x0 = start_hist + timedelta(days=len(hist) - n)
    X = calendar_features(x0, n)
    m = GradientBoostingRegressor(n_estimators=60, max_depth=3, learning_rate=0.1, random_state=7)
    m.fit(X, y)
    return m.predict(calendar_features(start_hist + timedelta(days=len(hist)), h))


def member_forecasts(hist: np.ndarray, start_hist: date, h: int, members: tuple[str, ...] = MEMBERS) -> dict[str, np.ndarray]:
    out = {"naive": naive(hist, start_hist, h)}
    if len(hist) >= 120:
        if "ets" in members:
            out["ets"] = ets(hist, h)
        if "gbm" in members:
            out["gbm"] = gbm(hist, start_hist, h)
    return out


def wape(actual: np.ndarray, fc: np.ndarray) -> float:
    den = float(np.abs(actual).sum())
    return float(np.abs(actual - fc).sum()) / den if den > 0 else 0.0


def fit(hist: np.ndarray, start_hist: date, h: int, origins: int = 4, step: int = 28) -> dict:
    """CP-29: choose weights by rolling backtest error over recent weeks, then forecast `h` days ahead with every member.
    The same backtest forecasts give the residuals (actual − ensemble) for the block bootstrap. Returns {weights, wape, forecast (h), blocks (n x 7)}."""
    members = MEMBERS if len(hist) >= 120 else ("naive",)
    errs: dict[str, list[float]] = {m: [] for m in members}
    runs: list[tuple[np.ndarray, dict[str, np.ndarray]]] = []
    for k in range(origins, 0, -1):
        cut = len(hist) - k * step
        if cut < (120 if len(members) > 1 else 28):
            continue
        fcs = member_forecasts(hist[:cut], start_hist, step, members)
        act = hist[cut:cut + step]
        runs.append((act, fcs))
        for m, f in fcs.items():
            errs[m].append(wape(act, f[: len(act)]))
    score = {m: float(np.mean(v)) for m, v in errs.items() if v}
    if not score:
        score = {"naive": 1.0}
    inv = {m: 1 / max(s, 0.02) ** 2 for m, s in score.items()}
    tot = sum(inv.values()) or 1.0
    weights = {m: v / tot for m, v in inv.items()}
    fcs = member_forecasts(hist, start_hist, h, tuple(weights))
    fc = sum(weights[m] * fcs[m] for m in weights if m in fcs)
    res = [act - sum(weights.get(m, 0) * f[: len(act)] for m, f in fr.items()) for act, fr in runs]
    if res:
        r = np.concatenate(res)
        n = len(r) // 7
        blocks = r[: n * 7].reshape(n, 7) if n else np.zeros((0, 7))
    else:
        blocks = np.zeros((0, 7))
    return {"weights": weights, "wape": score, "forecast": np.asarray(fc, dtype=float), "blocks": blocks, "members": list(weights), "version": VERSION}
