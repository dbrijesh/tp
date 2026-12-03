"""'What changed' (CFA-01, CV-07): compare two snapshots and explain the change in the expected balance at a chosen week as a waterfall by cause.

expected balance(week end) = opening + Σ flows' expected contribution up to the week end + pattern layer over the same days. So the change splits exactly into:
- actuals: cash that really moved between the two as-of dates, minus what snapshot A expected for those days
- new / removed / timing / amount: flow by flow, matched on a stable key (a flow's contribution counts only the share of its timing distribution inside the window)
- pattern: the change in the pattern layer and run rates over B's window (a model update), plus any FX or rounding left over, so nothing is hidden.

Each flow arrives as {key, label, date, total, upto, before_b}: total expected amount, the part expected on or before the week end, and (A only) the part
expected before B's as-of date. All in reporting-currency cents."""
from __future__ import annotations

from datetime import date, timedelta

CAUSES = ("actuals", "settled", "new", "removed", "timing", "amount", "pattern")
LABELS = {"actuals": "Actual cash since then, against what was expected", "settled": "Paid earlier than expected (now in actual cash)", "new": "New items", "removed": "Items no longer expected", "timing": "Timing changes",
          "amount": "Amount changes", "pattern": "Model update (patterns and run rates)"}


def explain(a: dict, b: dict, week_end: date, settled: set[str] | None = None) -> dict:
    fa = {f["key"]: f for f in a["flows"]}
    fb = {f["key"]: f for f in b["flows"]}
    c = {k: 0.0 for k in CAUSES}
    items: list[dict] = []
    c["actuals"] = float(b["opening"]) - float(a["opening"]) - sum(f["before_b"] for f in fa.values()) - float(a["patterns_before_b"])
    for k in fa.keys() | fb.keys():
        x, y = fa.get(k), fb.get(k)
        a_in = (x["upto"] - x["before_b"]) if x else 0.0
        b_in = y["upto"] if y else 0.0
        d = b_in - a_in
        if abs(d) < 100:          # under a dollar
            continue
        if x is None:
            cause = "new"
        elif y is None:
            cause = "settled" if settled and k in settled else "removed"
        elif abs(x["total"] - y["total"]) <= max(100.0, abs(x["total"]) * 0.01):
            cause = "timing"
        else:
            cause = "amount"
        c[cause] += d
        ref = y or x
        items.append({"cause": cause, "key": k, "label": ref["label"], "delta": d, "from": x["date"] if x else None, "to": y["date"] if y else None})
    c["pattern"] = float(b["patterns_window"]) - float(a["patterns_window"])
    total = float(b["balance"]) - float(a["balance"])
    c["pattern"] += total - sum(c.values())
    items.sort(key=lambda i: -abs(i["delta"]))
    return {"week_end": week_end.isoformat(), "from": float(a["balance"]), "to": float(b["balance"]), "total": total,
            "causes": [{"cause": k, "label": LABELS[k], "delta": c[k]} for k in CAUSES], "items": items[:12]}


def week_end_for(as_of: date, week_no: int) -> date:
    first = as_of - timedelta(days=as_of.weekday())
    return first + timedelta(days=7 * week_no + 6)
