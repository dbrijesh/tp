"""Golden set (spec 14): requests with what a good answer must contain. Offline mode must pass all of them; live mode is scored by scripts/ai-bakeoff on the same file."""
from __future__ import annotations

PERIODS = ["last 30 days", "last month", "last quarter", "this month", "last 7 days"]
QUICK = ["total available balance", "total debits", "total credits", "payments by rail", "balances by currency", "payments by status", "ACH return rate by SEC code", "balances by entity", "cash by entity", "wire payments by recipient"]
WHY = ["Why did outflows change", "Why did debits jump", "What drove the change in credits", "Why did money out change", "Explain the change in outflows"]
REGIONS = ["APAC", "EMEA", "Americas"]
DASH = [
    "Build an APAC liquidity dashboard: cash by entity, anything below target, FX exposure and a 90 day trend",
    "Show cash by entity, top payees and exceptions due today",
    "Payments by rail and ACH return rate for the quarter",
    "Cash by entity and FX exposure",
    "A dashboard of balances by currency with a cash trend",
    "Top payees and payments by rail",
    "EMEA liquidity: cash by entity and trend",
    "Which accounts are below target, plus cash by entity",
    "Cash forecast and cash trend",
    "Exceptions due today and cash by entity",
]


def analyst_cases() -> list[dict]:
    out = []
    for q in QUICK:
        out.append({"id": f"quick-{len(out)}", "agent": "report_analyst", "text": f"Show {q}" if not q.startswith("total") else f"What is the {q}?", "expect": {"mode": "quick"}})
    for i, q in enumerate(QUICK[:8]):
        out.append({"id": f"period-{i}", "agent": "report_analyst", "text": f"Show {q} for {PERIODS[i % len(PERIODS)]}", "expect": {"mode": "quick"}})
    for i, w in enumerate(WHY):
        for j, r in enumerate(REGIONS[:2]):
            out.append({"id": f"why-{i}-{j}", "agent": "report_analyst", "text": f"{w} in {r} in the {PERIODS[(i + j) % 3]}?", "expect": {"mode": "investigation", "drivers": True}})
    for i, w in enumerate(WHY):
        out.append({"id": f"why-plain-{i}", "agent": "report_analyst", "text": f"{w} in the last 30 days?", "expect": {"mode": "investigation", "drivers": True}})
    for i, q in enumerate(["monthly payments report by rail", "weekly debits report by entity", "report on returns by SEC code", "breakdown of balances by currency report"]):
        out.append({"id": f"report-{i}", "agent": "report_analyst", "text": q, "expect": {"mode": "report"}})
    for i, q in enumerate(QUICK):
        for j, r in enumerate(REGIONS):
            out.append({"id": f"region-{i}-{j}", "agent": "report_analyst", "text": f"Show {q} for {r}", "expect": {"mode": "quick", "region": r}})
    return out


def studio_cases() -> list[dict]:
    out = [{"id": f"dash-{i}", "agent": "dashboard_studio", "text": t, "expect": {"widgets_min": 5}} for i, t in enumerate(DASH)]
    for i, r in enumerate(REGIONS):
        out.append({"id": f"dash-region-{i}", "agent": "dashboard_studio", "text": f"Build a {r} cash dashboard with cash by entity and FX exposure", "expect": {"widgets_min": 5, "region": r}})
    for i, t in enumerate(["a treasury overview", "cash overview with trend and exceptions", "payments overview"]):
        out.append({"id": f"dash-gen-{i}", "agent": "dashboard_studio", "text": f"Make me {t}", "expect": {"widgets_min": 5}})
    return out


def all_cases() -> list[dict]:
    return analyst_cases() + studio_cases()
