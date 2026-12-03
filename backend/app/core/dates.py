"""Resolve date presets (SPEC 5.5) to concrete ranges. Presets are stored by name in saved searches, so they stay relative."""
from __future__ import annotations

import calendar as _cal
from dataclasses import dataclass
from datetime import date, timedelta

from app.core.calendars import calendars
from app.core.clock import clock
from app.core.errors import AppError


@dataclass
class DateSpec:
    preset: str | None = None
    from_date: str | None = None
    to_date: str | None = None
    month: str | None = None      # YYYY-MM
    quarter: str | None = None    # YYYY-Qn
    year: int | None = None
    include_non_business: bool = True
    time_after: str | None = None  # HH:MM bank time (current-day views)
    field: str | None = None


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _month_end(y: int, m: int) -> date:
    return date(y, m, _cal.monthrange(y, m)[1])


def quarter_start(d: date) -> date:
    return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)


def fiscal_start(d: date, start_month: int) -> date:
    y = d.year if d.month >= start_month else d.year - 1
    return date(y, start_month, 1)


def max_history_start(today: date) -> date:
    return date(today.year - 7, today.month, min(today.day, 28))


def resolve(spec: DateSpec | dict | None, fiscal_start_month: int = 1, today: date | None = None, cal: str = "USD-FED") -> tuple[date | None, date | None]:
    if spec is None:
        return None, None
    if isinstance(spec, dict):
        spec = DateSpec(**{k: v for k, v in spec.items() if k in DateSpec.__dataclass_fields__})
    today = today or clock.today()
    p = spec.preset
    lo: date | None
    hi: date | None
    if not p and not (spec.from_date or spec.to_date or spec.month or spec.quarter or spec.year):
        return None, None
    nb = calendars.next_business_day
    pb = calendars.prev_business_day
    if p in (None, "range", "custom_future"):
        lo = _d(spec.from_date) if spec.from_date else None
        hi = _d(spec.to_date) if spec.to_date else None
        if spec.month:
            y, m = (int(x) for x in spec.month.split("-"))
            lo, hi = date(y, m, 1), _month_end(y, m)
        elif spec.quarter:
            y, q = spec.quarter.split("-Q")
            m0 = 3 * (int(q) - 1) + 1
            lo, hi = date(int(y), m0, 1), _month_end(int(y), m0 + 2)
        elif spec.year:
            lo, hi = date(spec.year, 1, 1), date(spec.year, 12, 31)
    elif p == "single_date":
        lo = hi = _d(spec.from_date or today.isoformat())
    elif p == "month":
        y, m = (int(x) for x in (spec.month or today.strftime("%Y-%m")).split("-"))
        lo, hi = date(y, m, 1), _month_end(y, m)
    elif p == "quarter":
        y, q = (spec.quarter or f"{today.year}-Q{(today.month - 1) // 3 + 1}").split("-Q")
        m0 = 3 * (int(q) - 1) + 1
        lo, hi = date(int(y), m0, 1), _month_end(int(y), m0 + 2)
    elif p == "year":
        y = spec.year or today.year
        lo, hi = date(y, 1, 1), date(y, 12, 31)
    elif p == "statement_period":
        y, m = (int(x) for x in (spec.month or today.strftime("%Y-%m")).split("-"))
        lo, hi = date(y, m, 1), _month_end(y, m)
    elif p in ("current_day", "today"):
        lo = hi = today
    elif p == "yesterday":
        lo = hi = today - timedelta(days=1)
    elif p in ("prior_day", "last_business_day"):
        lo = hi = pb(cal, today)
    elif p == "last_2_business_days":
        hi = pb(cal, today)
        lo = pb(cal, hi)
    elif p == "last_5_business_days":
        hi = pb(cal, today)
        lo = pb(cal, today, 5)
    elif p in ("this_week", "week_to_date"):
        lo = today - timedelta(days=today.weekday())
        hi = lo + timedelta(days=6) if p == "this_week" else today
    elif p == "last_week":
        lo = today - timedelta(days=today.weekday() + 7)
        hi = lo + timedelta(days=6)
    elif p.startswith("last_") and p.endswith("_days"):
        n = int(p.split("_")[1])
        lo, hi = today - timedelta(days=n - 1), today
    elif p == "month_to_date":
        lo, hi = today.replace(day=1), today
    elif p == "last_month":
        e = today.replace(day=1) - timedelta(days=1)
        lo, hi = e.replace(day=1), e
    elif p in ("last_3_months", "last_6_months"):
        n = int(p.split("_")[1])
        m = today.month - n
        y = today.year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        lo, hi = date(y, m, min(today.day, _cal.monthrange(y, m)[1])), today
    elif p == "quarter_to_date":
        lo, hi = quarter_start(today), today
    elif p == "last_quarter":
        e = quarter_start(today) - timedelta(days=1)
        lo, hi = quarter_start(e), e
    elif p == "year_to_date":
        lo, hi = date(today.year, 1, 1), today
    elif p == "last_year":
        lo, hi = date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    elif p == "fiscal_ytd":
        lo, hi = fiscal_start(today, fiscal_start_month), today
    elif p == "last_fiscal_year":
        cur = fiscal_start(today, fiscal_start_month)
        lo, hi = date(cur.year - 1, cur.month, 1), cur - timedelta(days=1)
    elif p in ("last_2_years", "last_3_years", "last_5_years", "last_7_years"):
        n = int(p.split("_")[1])
        lo, hi = date(today.year - n, today.month, min(today.day, 28)), today
    elif p == "tomorrow":
        lo = hi = today + timedelta(days=1)
    elif p == "next_business_day":
        lo = hi = nb(cal, today)
    elif p in ("next_7_days", "next_30_days", "next_90_days"):
        n = int(p.split("_")[1])
        lo, hi = today, today + timedelta(days=n)
    elif p == "this_month_remaining":
        lo, hi = today, _month_end(today.year, today.month)
    elif p == "next_month":
        first = _month_end(today.year, today.month) + timedelta(days=1)
        lo, hi = first, _month_end(first.year, first.month)
    else:
        raise AppError("VALIDATION_ERROR", f"Unknown date option '{p}'.")
    # Range limit: 7 years back for history, no other cap.
    floor = max_history_start(today)
    if lo and lo < floor and (hi is None or hi <= today):
        raise AppError("VALIDATION_ERROR", "History is available for up to 7 years. Choose a later start date.")
    return lo, hi


def business_days_in(lo: date, hi: date, cal: str = "USD-FED") -> list[date]:
    out, cur = [], lo
    while cur <= hi:
        if calendars.is_business_day(cal, cur):
            out.append(cur)
        cur += timedelta(days=1)
    return out
