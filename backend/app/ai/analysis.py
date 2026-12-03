"""Analysis toolkit (AT-01..14). Pure functions of query results: the model picks which analysis to run, Python does the maths, and every number comes back as a Fact.
Money stays Decimal; floats are used only inside statistics (z-scores, slopes) and never shown as an amount."""
from __future__ import annotations

import statistics
from datetime import date
from decimal import Decimal
from typing import Any

from app.ai.facts import FactStore


class AnalysisError(Exception):
    """A tool refuses with a reason the model can act on (AT-13)."""


def D(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return Decimal(0)


def _unit(col: dict | None) -> str:
    if not col:
        return "number"
    return "currency" if col.get("money") else ("percent" if col.get("pct") else "count")


def _col(result: dict, name: str) -> dict:
    c = next((c for c in result["columns"] if c["name"] == name), None)
    if c is None:
        raise AnalysisError(f"'{name}' is not a column of that result. Columns are: {', '.join(c['name'] for c in result['columns'])}.")
    return c


def _ccy(result: dict) -> str | None:
    f = (result.get("sq") or {}).get("filters") or []
    for x in f:
        if x.get("dimension") == "currency" and x.get("values"):
            return x["values"][0]
    return (result.get("sq") or {}).get("currency") or "USD"


def _need_additive(col: dict, what: str) -> None:
    if col.get("kind") == "measure" and col.get("additive") is False:
        raise AnalysisError(f"'{col['name']}' is not additive, so it cannot be {what}. Use a count or amount measure, or ask for the parts of the ratio.")


def _fact(fs: FactStore, value: Any, col: dict | None, label: str, result: dict, row_key: str | None = None, column: str | None = None, ccy: str | None = None, tool: str = "analyse", **kw: Any):
    unit = _unit(col)
    f = fs.add(value if unit != "count" else int(D(value)), unit=unit, label=label, currency=(ccy or _ccy(result)) if unit == "currency" else None,
               source={"result_id": result.get("result_id"), "sq_hash": result.get("sq_hash"), "tool": tool, "row_key": row_key, "column": column or (col or {}).get("name"), "description": result.get("description"), "rows": result.get("row_count")},
               as_of=result.get("as_of"), **kw)
    return f


# ---- AT-01, AT-03: compare and movers ------------------------------------------------------------------------------------------------
def compare_periods(result: dict, measure: str, fs: FactStore, by: str | None = None) -> dict:
    """Measure for the period and the one before, overall and per value of `by` (a dimension in the result)."""
    col = _col(result, measure)
    if f"{measure}__delta" not in {c["name"] for c in result["columns"]}:
        raise AnalysisError("That result has no comparison. Run the query again with 'compare' set.")
    _need_additive(col, "compared across groups")
    tot = result.get("totals") or {}
    totp = result.get("totals_prev") or {}
    cur_t, prev_t = D(tot.get(measure, sum(D(r.get(measure)) for r in result["rows"]))), D(totp.get(measure, sum(D(r.get(f"{measure}__prev")) for r in result["rows"])))
    delta = cur_t - prev_t
    pct = None if prev_t == 0 else (delta / abs(prev_t) * 100).quantize(Decimal("0.01"))
    unit_col = col
    f_cur = _fact(fs, cur_t, unit_col, f"{col['label']}, this period", result, column=measure)
    f_cur.delta, f_cur.pct = delta, pct
    f_prev = _fact(fs, prev_t, unit_col, f"{col['label']}, earlier period", result, column=f"{measure}__prev")
    rows = []
    if by:
        _col(result, by)
        for r in result["rows"]:
            d = D(r.get(f"{measure}__delta"))
            rows.append({by: r.get(by), "now": r.get(measure), "before": r.get(f"{measure}__prev"), "change": r.get(f"{measure}__delta"), "change_pct": r.get(f"{measure}__delta_pct"), "_d": d})
        rows.sort(key=lambda x: abs(x["_d"]), reverse=True)
        for i, r in enumerate(rows, 1):
            r.pop("_d")
    return {"columns": [by or "period", "now", "before", "change", "change_pct"], "rows": rows, "facts": [f_cur, f_prev], "summary": {"now": str(cur_t), "before": str(prev_t), "delta": str(delta), "pct": None if pct is None else str(pct)}}


def top_movers(result: dict, measure: str, by: str, fs: FactStore, n: int = 5) -> dict:
    col = _col(result, measure)
    _need_additive(col, "ranked as movers")
    if f"{measure}__delta" not in {c["name"] for c in result["columns"]}:
        raise AnalysisError("That result has no comparison. Run the query again with 'compare' set.")
    rows = [{by: r.get(by), "change": D(r.get(f"{measure}__delta")), "now": r.get(measure), "before": r.get(f"{measure}__prev")} for r in result["rows"]]
    ups = sorted([r for r in rows if r["change"] > 0], key=lambda r: -r["change"])[:n]
    downs = sorted([r for r in rows if r["change"] < 0], key=lambda r: r["change"])[:n]
    facts = []
    for grp in (ups, downs):
        for i, r in enumerate(grp, 1):
            f = _fact(fs, r["change"], col, f"{col['label']} change for {r[by]}", result, row_key=str(r[by]), column=f"{measure}__delta", rank=i, rank_of=len(grp))
            f.delta = r["change"]
            facts.append(f)
            r["fact"] = f.id
    return {"columns": [by, "change", "now", "before", "fact"], "rows": [{**r, "change": str(r["change"])} for r in ups + downs], "facts": facts, "up": len(ups), "down": len(downs)}


# ---- AT-02: drivers ------------------------------------------------------------------------------------------------------------------------
def explain_change(result: dict, measure: str, by: str, fs: FactStore, n: int = 6) -> dict:
    """Splits the change in `measure` across the values of `by` and ranks the contributors. Contributions add up to the total change exactly; the check is reported."""
    col = _col(result, measure)
    _need_additive(col, "split into drivers")
    if f"{measure}__delta" not in {c["name"] for c in result["columns"]}:
        raise AnalysisError("That result has no comparison. Run the query again with 'compare' set.")
    contrib = [(r.get(by), D(r.get(f"{measure}__delta")), D(r.get(measure)), D(r.get(f"{measure}__prev"))) for r in result["rows"]]
    total = sum((c[1] for c in contrib), Decimal(0))
    contrib.sort(key=lambda c: abs(c[1]), reverse=True)
    top, rest = contrib[:n], contrib[n:]
    facts = []
    rows = []
    f_total = _fact(fs, total, col, f"Total change in {col['label'].lower()}", result, column=f"{measure}__delta")
    f_total.delta = total
    facts.append(f_total)
    for i, (k, d, cur, prev) in enumerate(top, 1):
        f = _fact(fs, d, col, f"{col['label']} change for {k}", result, row_key=str(k), column=f"{measure}__delta", rank=i, rank_of=len(contrib))
        f.delta = d
        share = None if total == 0 else (d / total * 100).quantize(Decimal("0.1"))
        fs_share = fs.add(share, unit="percent", label=f"Share of the total change from {k}", source=f.source, as_of=f.as_of) if share is not None else None
        facts += [f] + ([fs_share] if fs_share else [])
        rows.append({by: k, "change": str(d), "share_pct": None if share is None else str(share), "fact": f.id, "share_fact": fs_share.id if fs_share else None})
    if rest:
        d = sum((c[1] for c in rest), Decimal(0))
        f = _fact(fs, d, col, f"{col['label']} change for all other {by} values", result, column=f"{measure}__delta")
        f.delta = d
        facts.append(f)
        rows.append({by: f"{len(rest)} others", "change": str(d), "share_pct": None if total == 0 else str((d / total * 100).quantize(Decimal("0.1"))), "fact": f.id, "share_fact": None})
    check = sum((D(r["change"]) for r in rows), Decimal(0))
    ok = check == total
    return {"columns": [by, "change", "share_pct", "fact"], "rows": rows, "facts": facts, "total_fact": f_total.id, "reconciles": ok, "reconciliation": {"sum_of_drivers": str(check), "total_change": str(total), "ok": ok},
            "summary": {"total_change": str(total), "dimension": by, "drivers": len(contrib)}}


# ---- AT-04, AT-05: anomalies and trend ------------------------------------------------------------------------------------------------------
def _series(result: dict, x: str, y: str) -> list[tuple[str, Decimal]]:
    _col(result, x)
    _col(result, y)
    s = sorted(((str(r[x]), D(r[y])) for r in result["rows"] if r.get(x) not in (None, "")), key=lambda p: p[0])
    return s


def detect_anomalies(result: dict, x: str, y: str, fs: FactStore, threshold: float = 3.5) -> dict:
    """Robust z-score (median and MAD) over the series, with weekday seasonality removed when there are four or more weeks."""
    col = _col(result, y)
    s = _series(result, x, y)
    if len(s) < 8:
        raise AnalysisError(f"There are only {len(s)} points. At least 8 are needed to find unusual values.")
    vals = [float(v) for _, v in s]
    adj = list(vals)
    note = "no seasonality removed"
    if len(s) >= 28:
        try:
            wd = [date.fromisoformat(k[:10]).weekday() for k, _ in s]
            med = {d: statistics.median([v for v, w in zip(vals, wd) if w == d]) for d in set(wd)}
            base = statistics.median(vals)
            adj = [v - med[w] + base for v, w in zip(vals, wd)]
            note = "weekday pattern removed"
        except ValueError:
            pass
    med = statistics.median(adj)
    mad = statistics.median([abs(v - med) for v in adj]) or 1e-9
    out, facts = [], []
    lo, hi = med - threshold * mad / 0.6745, med + threshold * mad / 0.6745
    for (k, v), a in zip(s, adj):
        z = 0.6745 * (a - med) / mad
        if abs(z) >= threshold:
            f = _fact(fs, v, col, f"{col['label']} on {k}", result, row_key=k, column=y)
            sev = "high" if abs(z) >= threshold * 1.6 else "medium"
            out.append({x: k, "value": str(v), "z": round(z, 1), "direction": "above" if z > 0 else "below", "severity": sev, "fact": f.id, "expected_low": f"{Decimal(str(lo)).quantize(Decimal('1'))}", "expected_high": f"{Decimal(str(hi)).quantize(Decimal('1'))}"})
            facts.append(f)
    return {"columns": [x, "value", "direction", "severity", "fact"], "rows": out, "facts": facts, "method": f"Median and MAD, {note}", "points": len(s), "expected_range": [str(Decimal(str(lo)).quantize(Decimal('1'))), str(Decimal(str(hi)).quantize(Decimal('1')))]}


def trend(result: dict, x: str, y: str, fs: FactStore) -> dict:
    col = _col(result, y)
    s = _series(result, x, y)
    if len(s) < 5:
        raise AnalysisError(f"There are only {len(s)} points. At least 5 are needed to describe a trend.")
    ys = [float(v) for _, v in s]
    n = len(ys)
    xs = list(range(n))
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((a - mx) ** 2 for a in xs)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sxx if sxx else 0.0
    resid = [b - (my + slope * (a - mx)) for a, b in zip(xs, ys)]
    se = (sum(r * r for r in resid) / max(n - 2, 1) / sxx) ** 0.5 if sxx else 0.0
    t = abs(slope / se) if se else 0.0
    rel = slope * (n - 1) / abs(my) if my else 0.0
    label = "flat" if abs(rel) < 0.03 or t < 2 else ("rising" if slope > 0 else "falling")
    first, last = s[0][1], s[-1][1]
    change = last - first
    f_first = _fact(fs, first, col, f"{col['label']} at the start ({s[0][0]})", result, row_key=s[0][0], column=y)
    f_last = _fact(fs, last, col, f"{col['label']} at the end ({s[-1][0]})", result, row_key=s[-1][0], column=y)
    f_last.delta = change
    f_last.pct = None if first == 0 else (change / abs(first) * 100).quantize(Decimal("0.01"))
    return {"columns": ["label", "significant"], "rows": [{"label": label, "significant": t >= 2}], "facts": [f_first, f_last], "label": label, "significant": t >= 2, "points": n}


# ---- AT-06: forecast -------------------------------------------------------------------------------------------------------------------------
def forecast(result: dict, x: str, y: str, fs: FactStore, horizon: int = 13) -> dict:
    col = _col(result, y)
    s = _series(result, x, y)
    if len(s) < 14:
        raise AnalysisError(f"There are only {len(s)} points of history. At least 14 are needed to forecast.")
    import warnings

    import numpy as np
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    vals = np.array([float(v) for _, v in s])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = ExponentialSmoothing(vals, trend="add", damped_trend=True, seasonal=None, initialization_method="estimated").fit()
        pred = fit.forecast(horizon)
        sd = float(np.std(vals - fit.fittedvalues, ddof=1)) or 1.0
    rows = []
    for i, p in enumerate(pred, 1):
        w = sd * (i ** 0.5) * 1.28
        rows.append({"step": i, "forecast": str(Decimal(str(float(p))).quantize(Decimal("1"))), "low": str(Decimal(str(float(p) - w)).quantize(Decimal("1"))), "high": str(Decimal(str(float(p) + w)).quantize(Decimal("1")))})
    last = rows[-1]
    f = _fact(fs, D(last["forecast"]), col, f"Forecast {col['label'].lower()} after {horizon} periods", result, column=y, tool="forecast")
    return {"columns": ["step", "forecast", "low", "high"], "rows": rows, "facts": [f], "method": "Damped-trend exponential smoothing, 80% interval", "confidence": "low"}


# ---- AT-07, AT-08: concentration and distribution ------------------------------------------------------------------------------------------
def concentration(result: dict, measure: str, by: str, fs: FactStore, top_n: int = 5) -> dict:
    col = _col(result, measure)
    _need_additive(col, "used for concentration")
    rows = sorted(((r.get(by), D(r.get(measure))) for r in result["rows"] if D(r.get(measure)) > 0), key=lambda p: -p[1])
    total = sum((v for _, v in rows), Decimal(0))
    if total == 0 or len(rows) < 2:
        raise AnalysisError("There is not enough positive data to measure concentration.")
    top = rows[:top_n]
    share = (sum((v for _, v in top), Decimal(0)) / total * 100).quantize(Decimal("0.1"))
    hhi = sum(((v / total) ** 2 for _, v in rows), Decimal(0)) * 10000
    f_share = fs.add(share, unit="percent", label=f"Share of {col['label'].lower()} from the top {len(top)} {by} values", source={"result_id": result.get("result_id"), "sq_hash": result.get("sq_hash"), "tool": "concentration", "column": measure, "description": result.get("description"), "rows": result.get("row_count")}, as_of=result.get("as_of"))
    f_hhi = fs.add(int(hhi.quantize(Decimal("1"))), unit="count", label=f"Concentration index (Herfindahl) for {by}", source=f_share.source, as_of=result.get("as_of"))
    label = "highly concentrated" if hhi > 2500 else ("moderately concentrated" if hhi > 1500 else "spread out")
    return {"columns": [by, measure, "share_pct"], "rows": [{by: k, measure: str(v), "share_pct": str((v / total * 100).quantize(Decimal("0.1")))} for k, v in top], "facts": [f_share, f_hhi], "label": label}


def distribution(values: list[Any], fs: FactStore, label: str = "Amounts", currency: str | None = "USD") -> dict:
    vs = sorted(D(v) for v in values)
    if len(vs) < 5:
        raise AnalysisError("At least 5 values are needed for a distribution.")

    def pct(p: float) -> Decimal:
        i = min(len(vs) - 1, max(0, round(p * (len(vs) - 1))))
        return vs[i]
    qs = {"p10": pct(0.1), "p50": pct(0.5), "p90": pct(0.9), "p99": pct(0.99)}
    facts = [fs.add(v, unit="currency" if currency else "number", currency=currency, label=f"{label}, {k}", source={"tool": "distribution"}) for k, v in qs.items()]
    return {"columns": ["percentile", "value"], "rows": [{"percentile": k, "value": str(v)} for k, v in qs.items()], "facts": facts}


# ---- AT-09: targets --------------------------------------------------------------------------------------------------------------------------
def target_check(result: dict, actual: str, target: str, by: str, fs: FactStore) -> dict:
    ca = _col(result, actual)
    _col(result, target)
    breaches, facts = [], []
    for r in result["rows"]:
        a, t = D(r.get(actual)), D(r.get(target))
        if t <= 0:
            continue
        if a < t:
            gap = t - a
            f = _fact(fs, gap, ca, f"Shortfall against target for {r.get(by)}", result, row_key=str(r.get(by)), column=actual)
            f.delta = -gap
            breaches.append({by: r.get(by), "actual": str(a), "target": str(t), "shortfall": str(gap), "fact": f.id})
            facts.append(f)
    breaches.sort(key=lambda b: -D(b["shortfall"]))
    cnt = fs.add(len(breaches), unit="count", label=f"{by.title()} values below target", source={"result_id": result.get("result_id"), "tool": "target_check", "description": result.get("description")}, as_of=result.get("as_of"))
    return {"columns": [by, "actual", "target", "shortfall", "fact"], "rows": breaches, "facts": [cnt, *facts], "count_fact": cnt.id, "checked": sum(1 for r in result["rows"] if D(r.get(target)) > 0)}


# ---- AT-10: waterfall ------------------------------------------------------------------------------------------------------------------------
def cash_waterfall(opening: Any, steps: list[tuple[str, Any]], fs: FactStore, ccy: str = "USD", actual_closing: Any | None = None, label: str = "Cash") -> dict:
    """Opening, then each movement, then closing. Steps sum exactly; a gap to the reported closing balance is shown as its own step."""
    op = D(opening)
    items = [{"label": "Opening", "amount": op, "kind": "total"}]
    run = op
    for name, amt in steps:
        a = D(amt)
        items.append({"label": name, "amount": a, "kind": "delta"})
        run += a
    if actual_closing is not None and D(actual_closing) != run:
        gap = D(actual_closing) - run
        items.append({"label": "Other and timing", "amount": gap, "kind": "delta"})
        run += gap
    items.append({"label": "Closing", "amount": run, "kind": "total"})
    facts = []
    for it in items:
        f = fs.add(it["amount"], unit="currency", currency=ccy, label=f"{label}: {it['label']}", source={"tool": "cash_waterfall"})
        if it["kind"] == "delta":
            f.delta = it["amount"]
        it["fact"] = f.id
        facts.append(f)
    return {"columns": ["label", "amount", "kind", "fact"], "rows": [{**i, "amount": str(i["amount"])} for i in items], "facts": facts, "closing": str(run), "sums_exactly": run == (D(actual_closing) if actual_closing is not None else run)}


# ---- AT-11, AT-12: cohort and rate -----------------------------------------------------------------------------------------------------------
def cohort_compare(result: dict, measure: str, by: str, who: str, fs: FactStore) -> dict:
    col = _col(result, measure)
    vals = {str(r.get(by)): D(r.get(measure)) for r in result["rows"]}
    if who not in vals or len(vals) < 3:
        raise AnalysisError(f"'{who}' needs at least two peers in the result to compare against.")
    others = [v for k, v in vals.items() if k != who]
    avg = sum(others, Decimal(0)) / len(others)
    f_me = _fact(fs, vals[who], col, f"{col['label']} for {who}", result, row_key=who, column=measure)
    f_avg = _fact(fs, avg.quantize(Decimal("0.0001")), col, f"{col['label']}, average of peers", result, column=measure)
    ordered = sorted(vals.values(), reverse=True)
    f_me.rank, f_me.rank_of = ordered.index(vals[who]) + 1, len(ordered)
    f_me.delta = vals[who] - avg
    return {"columns": ["who", "value", "peer_average"], "rows": [{"who": who, "value": str(vals[who]), "peer_average": str(avg.quantize(Decimal('0.0001')))}], "facts": [f_me, f_avg]}


def rate(numerator: Any, denominator: Any, fs: FactStore, label: str = "Rate") -> dict:
    n, d = D(numerator), D(denominator)
    if d == 0:
        raise AnalysisError("The denominator is zero, so the rate is undefined.")
    r = (n / d * 100).quantize(Decimal("0.01"))
    fn = fs.add(int(n) if n == n.to_integral() else n, unit="count", label=f"{label}: part", source={"tool": "rate"})
    fd = fs.add(int(d) if d == d.to_integral() else d, unit="count", label=f"{label}: whole", source={"tool": "rate"})
    fr = fs.add(r, unit="percent", label=label, source={"tool": "rate", "numerator": fn.id, "denominator": fd.id})
    return {"columns": ["rate"], "rows": [{"rate": str(r)}], "facts": [fr, fn, fd]}


TOOLS = {"compare_periods": compare_periods, "explain_change": explain_change, "top_movers": top_movers, "detect_anomalies": detect_anomalies, "trend": trend, "forecast": forecast,
         "concentration": concentration, "target_check": target_check, "cohort_compare": cohort_compare}
