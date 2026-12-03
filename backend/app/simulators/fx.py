"""FX simulator (SPEC 6.6, 10): indicative rates with a small random walk every 60 s; firm quotes valid 30 s with spread by tier;
deal booking returns a deal reference. Rates are quoted as units of USD per 1 unit of the foreign currency."""
from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal

# USD per 1 unit of currency (mid)
SEED_MID = {"USD": 1.0, "EUR": 1.0835, "GBP": 1.2710, "CAD": 0.7385, "INR": 0.01195, "JPY": 0.006690, "AUD": 0.6630, "CHF": 1.1240, "SGD": 0.7455,
            "CNY": 0.1389, "MXN": 0.0545, "AED": 0.2723, "BRL": 0.1760}
SPREAD_BPS = {"standard": 60, "preferred": 40, "premier": 25}
FORWARD_POINTS_BPS_PER_MONTH = {"EUR": -12, "GBP": -5, "CAD": -8, "INR": -45, "JPY": 22, "AUD": -9, "CHF": 18, "SGD": 6, "CNY": 12, "MXN": -55}


class FxRates:
    def __init__(self) -> None:
        self.mid: dict[str, float] = dict(SEED_MID)
        self.prev: dict[str, float] = dict(SEED_MID)
        self._rng = random.Random(7)

    def tick(self) -> None:
        self.prev = dict(self.mid)
        for ccy, base in SEED_MID.items():
            if ccy == "USD":
                continue
            drift = self._rng.gauss(0, 0.0006)
            new = self.mid[ccy] * (1 + drift)
            self.mid[ccy] = min(max(new, base * 0.93), base * 1.07)  # keep the walk bounded

    def rate(self, frm: str, to: str) -> Decimal:
        """Indicative rate: units of `to` per 1 unit of `frm`."""
        if frm == to:
            return Decimal(1)
        r = self.mid.get(frm, 1.0) / self.mid.get(to, 1.0)
        return Decimal(str(round(r, 8)))

    def convert(self, amount: Decimal, frm: str, to: str) -> Decimal:
        if frm == to:
            return amount
        return (amount * self.rate(frm, to)).quantize(Decimal("0.0001"))

    def pair_mid(self, pair: str) -> Decimal:
        base, quote = pair.split("/")
        return self.rate(base, quote)

    def change_pct(self, ccy: str) -> float:
        p = self.prev.get(ccy) or 1
        return (self.mid.get(ccy, 1) - p) / p * 100

    def firm_rate(self, sell: str, buy: str, tier: str, tenor: str = "SPOT") -> tuple[Decimal, Decimal, int]:
        """Rate the client gets selling `sell` to buy `buy`: mid worsened by the tier spread (+ forward points)."""
        mid = self.rate(sell, buy)
        bps = SPREAD_BPS.get(tier, 60)
        months = {"SPOT": 0, "1W": 0.25, "1M": 1, "3M": 3, "6M": 6, "12M": 12}.get(tenor, 0)
        ccy = buy if sell == "USD" else sell
        fwd = FORWARD_POINTS_BPS_PER_MONTH.get(ccy, 0) * months
        if sell != "USD":
            fwd = -fwd
        rate = mid * (Decimal(1) - Decimal(bps) / Decimal(10000) + Decimal(fwd) / Decimal(10000))
        return rate.quantize(Decimal("0.00000001")), mid, bps


rates = FxRates()
QUOTE_TTL = timedelta(seconds=30)
