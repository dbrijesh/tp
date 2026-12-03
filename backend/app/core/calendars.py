"""Business calendars, cut-offs and effective-date logic (SPEC 6.5). Held in memory, loaded from the DB."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.holidays_gen import CURRENCY_CALENDAR

# rail -> default calendar code
RAIL_CALENDAR = {
    "book": "USD-FED", "internal": "USD-FED", "ach_credit": "USD-ACH", "ach_debit": "USD-ACH", "ach": "USD-ACH",
    "wire_domestic": "USD-FED", "wire_intl": "USD-FED", "check": "USD-FED", "card": "USD-FED",
    "rtp": "USD-RTP", "fednow": "USD-FEDNOW", "instant": "USD-RTP", "ach_same_day": "USD-ACH",
    "positive_pay_decision": "USD-FED", "cda_funding": "USD-FED",
}


@dataclass
class CutoffInfo:
    rail: str
    product: str
    time: str
    tz: str
    label: str | None = None


class CalendarService:
    def __init__(self) -> None:
        self.holidays: dict[str, set[str]] = {}
        self.calendars: dict[str, dict] = {}
        self.cutoffs: list[CutoffInfo] = []
        self.extensions: list[tuple[str, str | None, str, str]] = []  # (rail, company_id or None, day, until HH:MM): cut-offs held open (SAM-245)

    async def load(self, s: AsyncSession) -> None:
        from app.models.platform import BusinessCalendar, Cutoff, Holiday

        self.calendars = {c.code: {"is_24x7": c.is_24x7, "weekend_days": list(c.weekend_days or [5, 6]), "name": c.name,
                                   "currency": c.currency} for c in (await s.scalars(select(BusinessCalendar))).all()}
        self.holidays = {}
        for h in (await s.scalars(select(Holiday))).all():
            self.holidays.setdefault(h.calendar_code, set()).add(h.date)
        self.cutoffs = [CutoffInfo(c.rail, c.product, c.time, c.tz, c.label) for c in (await s.scalars(select(Cutoff))).all()]
        from app.models.ops30 import CutoffExtension

        self.extensions = [(e.rail, e.company_id, e.day, e.until) for e in (await s.scalars(select(CutoffExtension).where(CutoffExtension.status == "active"))).all()]

    # ---- helpers --------------------------------------------------------------------------------------
    @staticmethod
    def calendar_for(rail: str, currency: str = "USD") -> str:
        if rail in ("wire_intl",) and currency in CURRENCY_CALENDAR:
            return CURRENCY_CALENDAR[currency]
        return RAIL_CALENDAR.get(rail, "USD-FED")

    def is_business_day(self, cal: str, d: date) -> bool:
        info = self.calendars.get(cal)
        if info and info["is_24x7"]:
            return True
        weekend = info["weekend_days"] if info else [5, 6]
        if d.weekday() in weekend:
            return False
        return d.isoformat() not in self.holidays.get(cal, set())

    def is_holiday(self, cal: str, d: date) -> bool:
        return d.isoformat() in self.holidays.get(cal, set())

    def next_business_day(self, cal: str, d: date, n: int = 1) -> date:
        cur = d
        while n > 0:
            cur += timedelta(days=1)
            if self.is_business_day(cal, cur):
                n -= 1
        return cur

    def prev_business_day(self, cal: str, d: date, n: int = 1) -> date:
        cur = d
        while n > 0:
            cur -= timedelta(days=1)
            if self.is_business_day(cal, cur):
                n -= 1
        return cur

    def roll_forward(self, cal: str, d: date) -> date:
        cur = d
        while not self.is_business_day(cal, cur):
            cur += timedelta(days=1)
        return cur

    def roll_back(self, cal: str, d: date) -> date:
        cur = d
        while not self.is_business_day(cal, cur):
            cur -= timedelta(days=1)
        return cur

    def business_days_between(self, cal: str, start: date, end: date) -> int:
        n, cur = 0, start
        while cur < end:
            cur += timedelta(days=1)
            if self.is_business_day(cal, cur):
                n += 1
        return n

    # ---- cut-offs -------------------------------------------------------------------------------------
    def cutoff_for(self, rail: str, product: str = "*") -> CutoffInfo | None:
        for c in self.cutoffs:
            if c.rail == rail and c.product == product:
                return c
        for c in self.cutoffs:
            if c.rail == rail and c.product == "*":
                return c
        return None

    def cutoff_status(self, rail: str, now: datetime | None = None, product: str = "*", currency: str = "USD", company_id: str | None = None) -> dict:
        """Returns state green/amber/red, minutes_left, cut-off time, and whether today is a business day."""
        now = (now or clock.now()).astimezone(clock.tz)
        cal = self.calendar_for(rail, currency)
        info = self.calendars.get(cal)
        if info and info["is_24x7"] or rail in ("instant", "rtp", "fednow"):
            return {"rail": rail, "state": "green", "minutes_left": None, "cutoff": None, "open": True, "calendar": cal,
                    "label": "24x7x365", "business_day": True}
        c = self.cutoff_for(rail if rail != "ach_credit" and rail != "ach_debit" else "ach", product)
        biz = self.is_business_day(cal, now.date())
        if c is None:
            return {"rail": rail, "state": "green", "minutes_left": None, "cutoff": None, "open": biz, "calendar": cal,
                    "label": None, "business_day": biz}
        until = c.time
        for er, ec, ed, eu in self.extensions:  # a held-open cut-off applies to everyone, or to one client only
            if er == c.rail and ed == now.date().isoformat() and (ec is None or ec == company_id) and eu > until:
                until = eu
        hh, mm = (int(x) for x in until.split(":"))
        cutoff_dt = datetime.combine(now.date(), time(hh, mm), tzinfo=clock.tz)
        left = int((cutoff_dt - now).total_seconds() // 60)
        is_open = biz and left > 0
        state = "red" if not is_open else ("amber" if left <= 60 else "green")
        return {"rail": rail, "state": state, "minutes_left": max(left, 0) if biz else 0, "cutoff": until, "base_cutoff": c.time, "extended": until != c.time, "open": is_open,
                "calendar": cal, "label": c.label, "business_day": biz}

    def effective_date_for(self, rail: str, requested: date, now: datetime | None = None, product: str = "*",
                           currency: str = "USD") -> dict:
        """Effective (settlement/processing) date for a requested date, with a plain-language reason."""
        now = (now or clock.now()).astimezone(clock.tz)
        cal = self.calendar_for(rail, currency)
        today = now.date()
        eff = requested if requested >= today else today
        reason = None
        if rail in ("instant", "rtp", "fednow"):
            return {"effective_date": eff.isoformat(), "calendar": cal, "adjusted": eff != requested, "reason": None,
                    "cutoff_passed": False}
        cutoff_passed = False
        if eff == today:
            st = self.cutoff_status(rail, now, product, currency)
            if st["business_day"] and not st["open"]:
                cutoff_passed = True
        rolled = eff
        if not self.is_business_day(cal, rolled) or cutoff_passed:
            rolled = self.next_business_day(cal, eff) if cutoff_passed or self.is_business_day(cal, eff) else self.roll_forward(cal, eff)
            if cutoff_passed:
                reason = "The cut-off time for today has passed, so the earliest date is the next business day."
            else:
                reason = "The requested date is not a business day, so it moves to the next business day."
        return {"effective_date": rolled.isoformat(), "calendar": cal, "adjusted": rolled != requested, "reason": reason,
                "cutoff_passed": cutoff_passed}


calendars = CalendarService()
