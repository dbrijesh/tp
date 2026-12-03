"""SIM-02: levers are pure transforms of the engine inputs. The same function serves the slider fast path, the Monte Carlo, the optimiser and the agents,
so a scenario means exactly the same thing everywhere. Payroll, taxes and debt service are never deferred (OPT-02)."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import numpy as np

from app.cash.engine.core import Flow, Inputs, Pattern

NEVER_DEFER = {"payroll", "payroll_taxes", "corporate_tax", "indirect_tax", "debt_interest", "debt_principal"}
RECEIPTS = {"customer_receipts"}


class LeverError(ValueError):
    pass


def _day(inp: Inputs, v: str | None, default: int | None = None) -> int | None:
    if not v:
        return default
    return (date.fromisoformat(v) - inp.as_of).days


def resolve_refs(inp: Inputs, ref: str | None, kind: str = "ar") -> set[str] | None:
    """'@largest_customer', '@top5_customers', '@largest_supplier' resolve against the open items in the window; anything else is a counterparty ref."""
    if not ref:
        return None
    if not ref.startswith("@"):
        return {ref}
    sign = 1 if "customer" in ref else -1
    tot: dict[str, float] = {}
    for f in inp.flows:
        if f.counterparty and f.layer == "L2" and f.amount * sign > 0 and 0 <= f.expected_day < inp.horizon:
            tot[f.counterparty] = tot.get(f.counterparty, 0) + abs(f.amount)
    ranked = sorted(tot, key=lambda k: -tot[k])
    n = 5 if "top5" in ref else 1
    return set(ranked[:n])


def _match(f: Flow, lv: dict, refs: set[str] | None, sign: int) -> bool:
    if f.amount * sign <= 0:
        return False
    if refs is not None:
        return f.counterparty in refs
    if lv.get("segment"):
        return (f.segment or "").lower() == str(lv["segment"]).lower()
    if lv.get("category"):
        return f.category == lv["category"]
    return (f.category in RECEIPTS) if sign > 0 else f.layer == "L2"


def apply(inp: Inputs, levers: list[dict], templates: dict[str, dict] | None = None) -> tuple[Inputs, list[str]]:
    """Returns the changed inputs and plain-English notes about anything that could not be applied as asked."""
    flows = list(inp.flows)
    patterns = list(inp.patterns)
    notes: list[str] = []
    kw: dict = {"fx_shock": dict(inp.fx_shock), "facility_undrawn": inp.facility_undrawn, "facility_frozen": inp.facility_frozen, "rate_shock_bps": inp.rate_shock_bps}
    H = inp.horizon
    expanded: list[dict] = []
    for lv in levers:
        if lv.get("type") == "stress_template":
            t = (templates or {}).get(lv.get("template", ""))
            if not t:
                raise LeverError(f"There is no stress template called '{lv.get('template')}'.")
            expanded.extend(t["levers"])
        else:
            expanded.append(lv)
    for lv in expanded:
        t = lv.get("type")
        if t in ("delay_receipts", "accelerate_receipts"):
            weeks = int(lv.get("weeks", 0)) * (1 if t == "delay_receipts" else -1)
            refs = resolve_refs(inp, lv.get("counterparty"))
            n = 0
            for i, f in enumerate(flows):
                if f.layer in ("L2", "L5") and _match(f, lv, refs, +1):
                    flows[i] = replace(f, day=max(1, f.day + 7 * weeks))
                    n += 1
            if refs is None and not lv.get("segment"):
                patterns = [_shift(p, 7 * weeks) if p.category in RECEIPTS and p.source == "runrate" else p for p in patterns]
            if not n and refs is not None:
                notes.append("No open invoices matched that customer in the window.")
        elif t == "receipts_haircut":
            k = 1 - float(lv.get("pct", 0)) / 100
            until = 7 * int(lv["weeks"]) if lv.get("weeks") else H
            refs = resolve_refs(inp, lv.get("counterparty"))
            flows = [replace(f, amount=int(round(f.amount * k))) if (f.layer in ("L2", "L5") and _match(f, lv, refs, +1) and f.expected_day < until) else f for f in flows]
            if refs is None:
                patterns = [_scale(p, k, until) if p.category in RECEIPTS else p for p in patterns]
        elif t == "customer_default":
            refs = resolve_refs(inp, lv.get("counterparty"))
            if not refs:
                raise LeverError("Say which customer does not pay.")
            k = 1 - float(lv.get("pct", 100)) / 100
            flows = [replace(f, prob=f.prob * k) if (f.layer == "L2" and f.amount > 0 and f.counterparty in refs) else f for f in flows]
        elif t in ("defer_payment", "prepay_payment"):
            sign = 1 if t == "defer_payment" else -1
            refs = resolve_refs(inp, lv.get("counterparty"), "ap")
            n = 0
            for i, f in enumerate(flows):
                hit = (lv.get("flow_key") and f.key == lv["flow_key"]) or (not lv.get("flow_key") and f.amount < 0 and (
                    (refs is not None and f.counterparty in refs) or (refs is None and lv.get("category") and f.category == lv["category"])))
                if not hit:
                    continue
                if f.category in NEVER_DEFER and sign > 0:
                    notes.append(f"{f.label or f.category} cannot be deferred (payroll, taxes and debt service are never deferred).")
                    continue
                nd = _day(inp, lv.get("new_date"))
                new = nd if nd is not None else f.day + sign * 7 * int(lv.get("weeks", 1))
                if sign > 0 and f.latest is not None and new > f.latest and not lv.get("flow_key"):
                    new = f.latest
                flows[i] = replace(f, day=max(0, new), offsets=(), weights=())
                n += 1
            if not n:
                notes.append("No payment matched that change.")
        elif t == "one_off_flow":
            d = _day(inp, lv.get("date"), 1)
            amt = int(round(float(lv["amount"]) * 100)) * (1 if lv.get("direction", "out") == "in" else -1)
            cell = _cell_for(inp, lv.get("entity_id"), lv.get("currency"))
            flows.append(Flow(key=f"scenario:oneoff:{len(flows)}", cell=cell, currency=lv.get("currency") or inp.cells[cell], day=d, amount=amt,
                              category=lv.get("category") or ("other_in" if amt > 0 else "other_out"), layer="L5", certainty="scenario", label=lv.get("label") or "One-off item"))
        elif t == "facility_draw":
            if kw["facility_frozen"]:
                notes.append("The revolver is unavailable in this scenario, so the draw was not added.")
                continue
            amt = int(round(float(lv["amount"]) * 100))
            if amt > kw["facility_undrawn"]:
                notes.append("That is more than the undrawn revolver; the draw was capped.")
                amt = kw["facility_undrawn"]
            if amt <= 0:
                continue
            d = _day(inp, lv.get("date"), 0)
            rd = _day(inp, lv.get("repay_date"))
            cell = _cell_for(inp, None, "USD")
            flows.append(Flow(key=f"scenario:draw:{d}", cell=cell, currency="USD", day=d, amount=amt, category="borrowing", layer="L5", certainty="scenario", label="Revolver drawdown"))
            if rd is not None and rd < H:
                interest = int(round(amt * inp.facility_rate_bps / 10000 * (rd - d) / 365))
                flows.append(Flow(key=f"scenario:repay:{rd}", cell=cell, currency="USD", day=rd, amount=-(amt + interest), category="debt_principal", layer="L5", certainty="scenario", label="Revolver repayment"))
            kw["facility_undrawn"] -= amt
        elif t == "investment":
            amt = int(round(float(lv["amount"]) * 100))
            d = _day(inp, lv.get("date"), 1)
            m = d + 7 * int(lv.get("weeks", 4))
            r = int(lv.get("rate_bps", 450))
            cell = _cell_for(inp, None, "USD")
            flows.append(Flow(key=f"scenario:invest:{d}", cell=cell, currency="USD", day=d, amount=-amt, category="other_out", layer="L5", certainty="scenario", label="Deposit placed"))
            if m < H:
                flows.append(Flow(key=f"scenario:mature:{m}", cell=cell, currency="USD", day=m, amount=amt + int(round(amt * r / 10000 * (m - d) / 365)), category="investment_maturity",
                                  layer="L5", certainty="scenario", label="Deposit matures"))
        elif t == "fx_shock":
            ccy = str(lv["currency"]).upper()
            kw["fx_shock"][ccy] = (1 + float(lv.get("pct", 0)) / 100, _day(inp, lv.get("from_date"), 1))
        elif t == "rate_shock":
            kw["rate_shock_bps"] = int(lv.get("bps", 0))
            flows.extend(_rate_flows(inp, kw["rate_shock_bps"]))
        elif t == "volume_shock":
            k = 1 + float(lv.get("pct", 0)) / 100
            until = 7 * int(lv["weeks"]) if lv.get("weeks") else H
            cat = lv.get("category")
            patterns = [_scale(p, k, until) if p.category == cat else p for p in patterns]
            flows = [replace(f, amount=int(round(f.amount * k))) if (f.category == cat and f.layer == "L3" and f.expected_day < until) else f for f in flows]
        elif t == "payroll_change":
            k = 1 + float(lv.get("pct", 0) or 0) / 100
            dd = int(lv.get("days", 0) or 0)
            flows = [replace(f, amount=int(round(f.amount * k)), day=f.day + dd) if f.category in ("payroll", "payroll_taxes") else f for f in flows]
        elif t == "facility_freeze":
            kw["facility_frozen"] = True
        elif t == "sweep_change":
            notes.append("Sweeps move cash inside an entity and currency, so a new sweep target does not change the projection at this level.")
        else:
            raise LeverError(f"'{t}' is not a lever. Use one from the lever catalogue.")
    return replace(inp, flows=flows, patterns=patterns, **kw), notes


def _shift(p: Pattern, days: int) -> Pattern:
    m = p.mean.copy()
    if days > 0:
        m = np.concatenate([np.zeros(days), m[:-days]]) if days < len(m) else np.zeros_like(m)
    elif days < 0:
        m = np.concatenate([m[-days:], np.repeat(m[-1:], -days)])
    return replace(p, mean=m)


def _scale(p: Pattern, k: float, until: int) -> Pattern:
    m = p.mean.copy()
    m[:until] *= k
    b = p.blocks.copy() * k if len(p.blocks) else p.blocks
    return replace(p, mean=m, blocks=b)


def _cell_for(inp: Inputs, entity_id: str | None, ccy: str | None) -> str:
    want = (ccy or "USD").upper()
    cands = [c for c, cc in inp.cells.items() if (entity_id is None or c.startswith(f"{entity_id}|"))]
    for c in cands:
        if inp.cells[c] == want:
            return c
    if cands:
        return max(cands, key=lambda c: inp.opening.get(c, 0))
    return next(iter(inp.cells))


def _rate_flows(inp: Inputs, bps: int) -> list[Flow]:
    """Monthly interest change on floating debt (cost) and on deposits (half passed through), on the last day of each month in the horizon."""
    out: list[Flow] = []
    if not bps:
        return out
    cell = _cell_for(inp, None, "USD")
    d = inp.as_of
    for i in range(inp.horizon):
        day = d + timedelta(days=i)
        if (day + timedelta(days=1)).month != day.month:
            net = -inp.floating_debt * bps / 10000 / 12 + inp.deposits * bps / 10000 / 12 * 0.5
            if net:
                out.append(Flow(key=f"scenario:rate:{i}", cell=cell, currency="USD", day=i, amount=int(round(net)), category="debt_interest" if net < 0 else "interest_received",
                                layer="L5", certainty="scenario", label="Interest change from the rate shock"))
    return out


def label(lv: dict, names: dict[str, str] | None = None, categories: dict[str, str] | None = None) -> str:
    """Plain-English label generated from the parameters (SIM-02)."""
    names = names or {}
    categories = categories or {}
    t = lv.get("type")
    who = names.get(lv.get("counterparty") or "", None) or {"@largest_customer": "The largest customer", "@top5_customers": "The top 5 customers", "@largest_supplier": "The largest supplier"}.get(
        lv.get("counterparty") or "", lv.get("counterparty") or (lv.get("segment") or "").title() or "All customers")
    w = int(lv.get("weeks", 0) or 0)
    if t == "delay_receipts":
        return f"{who} pays {w} week{'s' if w != 1 else ''} late"
    if t == "accelerate_receipts":
        return f"{who} pays {w} week{'s' if w != 1 else ''} early"
    if t == "receipts_haircut":
        return f"Customer receipts {abs(float(lv.get('pct', 0))):g}% lower" + (f" for {w} weeks" if w else "")
    if t == "customer_default":
        return f"{who} does not pay {float(lv.get('pct', 100)):g}% of open invoices"
    if t == "defer_payment":
        what = lv.get("label") or categories.get(lv.get("category") or "", "the payment")
        return f"Defer {what}" + (f" to {lv['new_date']}" if lv.get("new_date") else f" by {w} week{'s' if w != 1 else ''}")
    if t == "prepay_payment":
        what = lv.get("label") or (names.get(lv.get("counterparty") or "") or categories.get(lv.get("category") or "", "the payment"))
        return f"Pay {what} early" + (f" on {lv['new_date']}" if lv.get("new_date") else f" by {w} week{'s' if w != 1 else ''}")
    if t == "one_off_flow":
        return f"One-off {'receipt' if lv.get('direction') == 'in' else 'payment'} on {lv.get('date')}"
    if t == "facility_draw":
        return f"Draw on the revolver on {lv.get('date')}"
    if t == "investment":
        return f"Place a {w or 4}-week deposit on {lv.get('date')}"
    if t == "fx_shock":
        p = float(lv.get("pct", 0))
        return f"{lv.get('currency')} {'+' if p > 0 else ''}{p:g}% against USD"
    if t == "rate_shock":
        return f"Rates {int(lv.get('bps', 0)):+d} bps"
    if t == "volume_shock":
        return f"{categories.get(lv.get('category') or '', lv.get('category'))} {float(lv.get('pct', 0)):+g}%"
    if t == "payroll_change":
        return "Payroll change"
    if t == "facility_freeze":
        return "Revolver unavailable"
    if t == "stress_template":
        return f"Stress test: {lv.get('template')}"
    return str(t)
