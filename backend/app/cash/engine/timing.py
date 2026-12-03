"""Timing models (CP-24..27): when a customer pays, when the company pays its suppliers, when issued checks clear.
Empirical distributions with light smoothing; counterparties with too little history fall back to their segment, then to the company."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

MIN_ITEMS = 8
SUPPORT = (-20, 120)          # business days relative to the due date the distribution may cover
PRIOR_ITEMS = 10              # pay-within-90-days rate borrows this many items' worth of the company rate (small customers are not penalised)


def bd_diff(a: date, b: date) -> int:
    """Signed number of business days from a to b (weekends skipped): the weekdays in (a, b] when b is later, minus those in [b, a) when earlier.
    Lateness is learned in business days so a weekend is never counted twice."""
    if b >= a:
        return int(np.busday_count(a + timedelta(days=1), b + timedelta(days=1)))
    return -int(np.busday_count(b, a))


def bd_add(a: date, n: int) -> date:
    """a moved n business days (a weekend start rolls back for forward moves and forward for backward or zero moves, as a walk day by day would)."""
    return np.busday_offset(np.datetime64(a), int(n), roll="backward" if n > 0 else "forward").astype(date)


def bd_add_many(a: date, ns: np.ndarray) -> np.ndarray:
    """Vectorised bd_add: calendar-day offsets from `a` for many business-day moves at once."""
    ns = np.asarray(ns, dtype=int)
    d0 = np.datetime64(a)
    fwd = np.busday_offset(d0, ns, roll="backward")
    back = np.busday_offset(d0, ns, roll="forward")
    out = np.where(ns > 0, fwd, back)
    return out


@dataclass
class Profile:
    ref: str
    offsets: np.ndarray        # integer days relative to due date
    weights: np.ndarray        # sums to 1
    pay_prob_90d: float
    n: int
    basis: str                 # own|segment|company
    segment: str | None = None

    @property
    def mean(self) -> float:
        return float(np.dot(self.offsets, self.weights))


def _hist(days: list[int], smooth: float = 1.5) -> tuple[np.ndarray, np.ndarray]:
    lo, hi = SUPPORT
    xs = np.arange(lo, hi + 1)
    if not days:
        w = np.zeros_like(xs, dtype=float)
        w[-lo] = 1.0
        return xs, w
    d = np.clip(np.asarray(days), lo, hi)
    w = np.zeros(len(xs))
    np.add.at(w, d - lo, 1.0)
    if smooth > 0:                                  # small Gaussian kernel so a few observations still give a usable spread
        k = np.exp(-0.5 * (np.arange(-4, 5) / smooth) ** 2)
        w = np.convolve(w, k / k.sum(), mode="same")
    w = w / w.sum()
    keep = w > 1e-4
    return xs[keep], w[keep] / w[keep].sum()


def fit_profiles(items: list[dict], as_of: date) -> dict[str, Profile]:
    """items: {ref, segment, due_date, paid_date|None, status} for one kind (ar or ap), using only what was known before `as_of` (ACC-03)."""
    by_ref: dict[str, list[int]] = {}
    seg_days: dict[str, list[int]] = {}
    all_days: list[int] = []
    due90: dict[str, list[bool]] = {}
    seg_of: dict[str, str | None] = {}
    for it in items:
        due = date.fromisoformat(it["due_date"])
        seg_of[it["ref"]] = it.get("segment")
        paid = date.fromisoformat(it["paid_date"]) if it.get("paid_date") else None
        if paid and paid < as_of:
            late = bd_diff(due, paid)
            by_ref.setdefault(it["ref"], []).append(late)
            seg_days.setdefault(it.get("segment") or "", []).append(late)
            all_days.append(late)
        if (as_of - due).days >= 90:                # old enough to know whether it was paid within 90 days
            ok = bool(paid and paid < as_of and (paid - due).days <= 90)
            due90.setdefault(it["ref"], []).append(ok)
    comp = _hist(all_days)
    allp = [x for v in due90.values() for x in v]
    p_company = (sum(allp) / len(allp)) if allp else 0.99
    seg_h = {s: _hist(d) for s, d in seg_days.items() if len(d) >= MIN_ITEMS}
    out: dict[str, Profile] = {}
    for ref in set(seg_of):
        days = by_ref.get(ref, [])
        p90 = due90.get(ref, [])
        prob = (sum(p90) + PRIOR_ITEMS * p_company) / (len(p90) + PRIOR_ITEMS)
        if len(days) >= MIN_ITEMS:
            xs, w = _hist(days)
            basis = "own"
        elif (seg_of[ref] or "") in seg_h:
            xs, w = seg_h[seg_of[ref] or ""]
            basis = "segment"
        else:
            xs, w = comp
            basis = "company"
        out[ref] = Profile(ref, xs, w, min(prob, 1.0), len(days), basis, seg_of[ref])
    return out


def conditional(profile: Profile, due: date, as_of: date) -> tuple[np.ndarray, np.ndarray, bool]:
    """Distribution of payment day (calendar days from the as-of date, always a business day) for an item not paid yet.
    An item past nearly all observed lateness is 'overdue' and expected within the next three weeks (CP-18)."""
    days = (bd_add_many(due, profile.offsets) - np.datetime64(as_of)).astype(int)
    mask = days >= 0              # still open this morning, so it can be paid today
    overdue_now = due < as_of
    if mask.any() and profile.weights[mask].sum() > 1e-6:
        w = profile.weights[mask] / profile.weights[mask].sum()
        d, w2 = days[mask], w
        # merge offsets that land on the same day
        uniq, inv = np.unique(d, return_inverse=True)
        ww = np.zeros(len(uniq))
        np.add.at(ww, inv, w2)
        return uniq, ww / ww.sum(), overdue_now and profile.weights[mask].sum() < 0.25
    d = (bd_add_many(as_of, np.arange(0, 15)) - np.datetime64(as_of)).astype(int)
    return d, np.full(len(d), 1 / len(d)), True


def clearing_curve(issued: list[dict], as_of: date, stale_days: int = 180) -> dict:
    """CP-26: share of check value presented on each day after issue, from checks issued and paid before `as_of`."""
    lags, vals = [], []
    for c in issued:
        if c.get("paid_date") and c["paid_date"] < as_of.isoformat():
            lag = (date.fromisoformat(c["paid_date"]) - date.fromisoformat(c["issue_date"])).days
            if 0 <= lag <= stale_days:
                lags.append(lag)
                vals.append(float(c["amount"]))
    if len(lags) < 5:
        xs = np.arange(1, 31)
        w = np.exp(-xs / 7.0)
        return {"days": xs.tolist(), "share": (w / w.sum()).tolist(), "stale_days": stale_days, "n": len(lags)}
    xs = np.arange(0, stale_days + 1)
    w = np.zeros(len(xs))
    np.add.at(w, np.asarray(lags), np.asarray(vals))
    keep = w > 0
    return {"days": xs[keep].tolist(), "share": (w[keep] / w[keep].sum()).tolist(), "stale_days": stale_days, "n": len(lags)}


def check_conditional(curve: dict, age: int) -> tuple[np.ndarray, np.ndarray]:
    """Clearing day (relative to today) for a check issued `age` days ago and not yet presented."""
    xs = np.asarray(curve["days"]) - age
    w = np.asarray(curve["share"], dtype=float)
    m = xs >= 1
    if not m.any() or w[m].sum() < 1e-6:
        return np.arange(1, 8), np.full(7, 1 / 7)
    return xs[m], w[m] / w[m].sum()
