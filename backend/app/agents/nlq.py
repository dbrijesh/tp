"""Plain-English question -> report spec against the semantic layer (SPEC_ENHANCEMENTS AIR-01, AIR-02, AIR-05). Deterministic, so it works with no model.
The parser only chooses names that exist in the semantic layer; it never computes a figure."""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from app.core.clock import clock
from app.semantic import engine

MODEL_WORDS = [
    ("balance_history", r"balance (history|trend)|below (the )?target|lowest balance"),
    ("positive_pay", r"positive pay|check exceptions?|presented|exceptions?\b"),
    ("forecast", r"forecast"),
    ("balances", r"balances?\b|cash position|liquidity|how much cash"),
    ("transactions", r"transactions?|return rate|returns? by|\bdebits\b|\bcredits\b"),
    ("payments", r"wires?|\bach\b|payments?|transfers?|instant|payroll|batch"),
]
GROUP_WORDS = {"entity": r"entit(?:y|ies)|legal entit(?:y|ies)", "rail": r"rails?", "month": r"month(?:ly)?", "day": r"day|daily", "account_name": r"accounts?", "currency": r"currenc(?:y|ies)",
               "status": r"status", "recipient": r"recipients?|payees?|vendors?|beneficiar(?:y|ies)", "sec_code": r"sec codes?", "originator": r"originators?", "payment_type": r"payment types?",
               "category": r"categor(?:y|ies)", "direction": r"direction", "bank": r"banks?"}
MEASURE_WORDS = [("return_rate", r"return rate"), ("failure_rate", r"failure rate|fail rate"), ("count", r"how many|number of|count of|\bcount\b"), ("average", r"average|\bavg\b|mean"),
                 ("largest", r"largest|biggest|maximum|\bmax\b")]
DEFAULT_MEASURE = {"payments": "amount", "transactions": "amount", "positive_pay": "count", "balances": "available", "balance_history": "balance", "forecast": "amount"}
RAIL_WORDS = [(r"international wires?|intl wires?|cross[- ]border wires?", ["wire_intl"]), (r"domestic wires?", ["wire_domestic"]), (r"\bwires?\b", ["wire_domestic", "wire_intl"]),
              (r"ach debits?", ["ach_debit"]), (r"ach credits?", ["ach_credit"]), (r"\bach\b", ["ach_credit", "ach_debit"]), (r"instant|rtp|fednow", ["instant"]), (r"\bchecks?\b", ["check"]),
              (r"book transfers?|internal transfers?", ["book"])]


class Unanswerable(Exception):
    def __init__(self, message: str, missing: list[str] | None = None):
        super().__init__(message)
        self.message, self.missing = message, missing or []


def parse_amount(text: str) -> Decimal | None:
    m = re.search(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(m(?:illion|m)?|k|thousand|b(?:illion)?)?\b", text, re.I)
    if not m:
        return None
    v = Decimal(m.group(1).replace(",", ""))
    mult = {"m": 10**6, "million": 10**6, "mm": 10**6, "k": 10**3, "thousand": 10**3, "b": 10**9, "billion": 10**9}.get((m.group(2) or "").lower(), 1)
    return v * mult


def _q_bounds(today: date, back: int) -> tuple[date, date]:
    q = (today.month - 1) // 3 - back
    y = today.year + q // 4
    q %= 4
    start = date(y, q * 3 + 1, 1)
    nxt = date(y + (q + 1) // 4, (q + 1) % 4 * 3 + 1, 1)
    return start, nxt - timedelta(days=1)


def _months_back(today: date, n: int) -> date:
    m = today.month - 1 - n
    return date(today.year + m // 12, m % 12 + 1, min(today.day, 28))


def parse_dates(low: str, today: date | None = None) -> tuple[str | None, str | None, str | None]:
    """Returns (from, to, phrase) for the first period phrase found."""
    t = today or clock.today()
    if m := re.search(r"last (\d+) (day|week|month|year)s?", low):
        n, u = int(m.group(1)), m.group(2)
        start = t - timedelta(days=n) if u == "day" else t - timedelta(weeks=n) if u == "week" else _months_back(t, n) if u == "month" else date(t.year - n, t.month, min(t.day, 28))
        return start.isoformat(), t.isoformat(), m.group(0)
    if "last quarter" in low or "previous quarter" in low:
        a, b = _q_bounds(t, 1)
        return a.isoformat(), b.isoformat(), "last quarter"
    if "this quarter" in low or "quarter to date" in low:
        a, _b = _q_bounds(t, 0)
        return a.isoformat(), t.isoformat(), "this quarter"
    if "last month" in low:
        first = t.replace(day=1)
        return (first - timedelta(days=1)).replace(day=1).isoformat(), (first - timedelta(days=1)).isoformat(), "last month"
    if "this month" in low or "month to date" in low:
        return t.replace(day=1).isoformat(), t.isoformat(), "this month"
    if "last week" in low:
        start = t - timedelta(days=t.weekday() + 7)
        return start.isoformat(), (start + timedelta(days=6)).isoformat(), "last week"
    if "this week" in low:
        return (t - timedelta(days=t.weekday())).isoformat(), t.isoformat(), "this week"
    if "yesterday" in low:
        return (t - timedelta(days=1)).isoformat(), (t - timedelta(days=1)).isoformat(), "yesterday"
    if "today" in low:
        return t.isoformat(), t.isoformat(), "today"
    if "year to date" in low or "ytd" in low or "this year" in low:
        return date(t.year, 1, 1).isoformat(), t.isoformat(), "this year"
    if "last year" in low:
        return date(t.year - 1, 1, 1).isoformat(), date(t.year - 1, 12, 31).isoformat(), "last year"
    return None, None, None


def parse(question: str) -> dict:
    """Returns {spec, readable, notes}. Raises Unanswerable with what is missing (AIR-05)."""
    low = " " + question.lower().strip().rstrip("?.!") + " "
    if re.search(r"\btarget\b", low) and "balance" in low:
        raise Unanswerable("Target balances are not stored in the data models yet, so I can't count how often an account went below one.", ["target balance"])
    model = next((m for m, w in MODEL_WORDS if re.search(w, low)), None)
    if model is None:
        raise Unanswerable("I could not tell which data you mean. Name something like payments, wires, ACH, balances, transactions or positive pay exceptions.", ["data subject"])
    m = engine.load()[model]
    measure = next((n for n, w in MEASURE_WORDS if re.search(w, low) and n in m["measures"]), None)
    if "balance" in low and model == "balance_history" and re.search(r"lowest|minimum|\bmin\b", low):
        measure = "lowest"
    measure = measure or DEFAULT_MEASURE[model]
    dims: list[str] = []
    for name, syn in GROUP_WORDS.items():
        if name in m["dimensions"] and re.search(rf"\b(?:by|per|for each|each|split by|broken down by|grouped by)\s+(?:{syn})\b", low):
            dims.append(name)
    if re.search(r"\bmonthly\b|\bover time\b|\btrend\b", low) and "month" in m["dimensions"] and "month" not in dims:
        dims.append("month")
    if re.search(r"\bdaily\b|\bper day\b|\beach day\b", low) and "day" in m["dimensions"] and "day" not in dims:
        dims.append("day")
    filters: dict = {}
    readable_f: list[str] = []
    if model == "payments":
        for pat, rails in RAIL_WORDS:
            if re.search(pat, low):
                filters["rail"] = rails if len(rails) > 1 else rails[0]
                readable_f.append("rail is " + " or ".join(rails))
                break
    elif model == "transactions" and re.search(r"\bach\b", low):
        filters["rail"] = ["ach_credit", "ach_debit"]
        readable_f.append("rail is ACH")
    amt_field = "amount" if "amount" in (m.get("fields") or {}) else None
    if a := re.search(r"(?:over|above|more than|greater than|exceeding|at least|>=?)\s+(\$?\s*\d[\d,.]*\s*(?:million|thousand|billion|mm|m|k|b)?)\b", low):
        v = parse_amount(a.group(1))
        if v is not None and amt_field:
            filters["amount"] = {"gte": str(v)}
            readable_f.append(f"amount is at least {v:,.0f}")
        elif v is not None:
            raise Unanswerable(f"{m['label']} cannot be filtered by amount.", ["amount filter"])
    elif a := re.search(r"(?:under|below|less than|at most|<=?)\s+(\$?\s*\d[\d,.]*\s*(?:million|thousand|billion|mm|m|k|b)?)\b", low):
        v = parse_amount(a.group(1))
        if v is not None and amt_field:
            filters["amount"] = {"lte": str(v)}
            readable_f.append(f"amount is at most {v:,.0f}")
    d_from, d_to, phrase = parse_dates(low)
    if (d_from or d_to) and not m.get("date"):
        d_from = d_to = phrase = None
    if phrase:
        readable_f.append(f"period is {phrase} ({d_from} to {d_to})")
    mdef = m["measures"][measure]
    chart = "kpi" if not dims else "line" if dims[0] in ("day", "month") else "bar"
    enc: dict = {"value": measure} if chart == "kpi" else {"x": dims[0], "y": measure}
    if len(dims) > 1:
        enc["series"] = dims[1]
    sort = measure if dims and dims[0] not in ("day", "month") else None
    spec = {"type": chart, "title": f"{mdef['label']} by {m['dimensions'][dims[0]]['label'].lower()}" if dims else f"{mdef['label']} ({m['label'].lower()})", "takeaway": "", "encodings": enc,
            "query": {"model": model, "dimensions": dims, "measures": [measure], "filters": filters, "date_from": d_from, "date_to": d_to, "sort": sort, "desc": True, "limit": 200}}
    readable = {"measure": f"{mdef['label']}: {mdef['definition']}", "filters": readable_f, "grouped_by": [m["dimensions"][d]["label"] for d in dims], "source": m["label"]}
    return {"spec": spec, "readable": readable}


def describe(parsed: dict) -> str:
    r = parsed["readable"]
    parts = [f"Measure: {r['measure']}"]
    if r["filters"]:
        parts.append("Filter: " + "; ".join(r["filters"]) + ".")
    if r["grouped_by"]:
        parts.append("Grouped by: " + ", ".join(r["grouped_by"]) + ".")
    return " ".join(parts)
