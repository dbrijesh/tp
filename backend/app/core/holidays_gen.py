"""Best-effort holiday generators for seeding 7 years of calendars (SPEC 6.5). Editable in Back Office afterwards."""
from __future__ import annotations

from datetime import date, timedelta


def easter(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def observed_us(d: date) -> date:
    """Fed rule: Saturday holidays are NOT observed on Friday; Sunday -> Monday."""
    return d + timedelta(days=1) if d.weekday() == 6 else d


def observed_uk(d: date) -> date:
    if d.weekday() == 5:
        return d + timedelta(days=2)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def us_fed(y: int) -> list[tuple[date, str]]:
    return [
        (observed_us(date(y, 1, 1)), "New Year's Day"), (nth_weekday(y, 1, 0, 3), "Martin Luther King Jr. Day"),
        (nth_weekday(y, 2, 0, 3), "Washington's Birthday"), (last_weekday(y, 5, 0), "Memorial Day"),
        (observed_us(date(y, 6, 19)), "Juneteenth"), (observed_us(date(y, 7, 4)), "Independence Day"),
        (nth_weekday(y, 9, 0, 1), "Labor Day"), (nth_weekday(y, 10, 0, 2), "Columbus Day"),
        (observed_us(date(y, 11, 11)), "Veterans Day"), (nth_weekday(y, 11, 3, 4), "Thanksgiving Day"),
        (observed_us(date(y, 12, 25)), "Christmas Day"),
    ]


def target2(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(date(y, 1, 1), "New Year's Day"), (e - timedelta(days=2), "Good Friday"), (e + timedelta(days=1), "Easter Monday"),
            (date(y, 5, 1), "Labour Day"), (date(y, 12, 25), "Christmas Day"), (date(y, 12, 26), "Boxing Day")]


def gbp(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(observed_uk(date(y, 1, 1)), "New Year's Day"), (e - timedelta(days=2), "Good Friday"), (e + timedelta(days=1), "Easter Monday"),
            (nth_weekday(y, 5, 0, 1), "Early May bank holiday"), (last_weekday(y, 5, 0), "Spring bank holiday"),
            (last_weekday(y, 8, 0), "Summer bank holiday"), (observed_uk(date(y, 12, 25)), "Christmas Day"),
            (observed_uk(date(y, 12, 26)) if date(y, 12, 26).weekday() < 5 else date(y, 12, 28), "Boxing Day")]


def cad(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    victoria = date(y, 5, 24) - timedelta(days=(date(y, 5, 24).weekday() - 0) % 7 or 7)
    return [(observed_us(date(y, 1, 1)), "New Year's Day"), (nth_weekday(y, 2, 0, 3), "Family Day"), (e - timedelta(days=2), "Good Friday"),
            (victoria, "Victoria Day"), (observed_us(date(y, 7, 1)), "Canada Day"), (nth_weekday(y, 8, 0, 1), "Civic Holiday"),
            (nth_weekday(y, 9, 0, 1), "Labour Day"), (nth_weekday(y, 10, 0, 2), "Thanksgiving"), (date(y, 12, 25), "Christmas Day"),
            (date(y, 12, 26), "Boxing Day")]


def inr(y: int) -> list[tuple[date, str]]:
    diwali = {2023: date(2023, 11, 12), 2024: date(2024, 11, 1), 2025: date(2025, 10, 21), 2026: date(2026, 11, 8),
              2027: date(2027, 10, 29), 2028: date(2028, 10, 17), 2029: date(2029, 11, 5)}.get(y, date(y, 11, 1))
    return [(date(y, 1, 26), "Republic Day"), (date(y, 8, 15), "Independence Day"), (date(y, 10, 2), "Gandhi Jayanti"),
            (diwali, "Diwali"), (date(y, 12, 25), "Christmas Day")]


def jpy(y: int) -> list[tuple[date, str]]:
    return [(date(y, 1, 1), "New Year's Day"), (date(y, 1, 2), "Bank holiday"), (date(y, 1, 3), "Bank holiday"),
            (nth_weekday(y, 1, 0, 2), "Coming of Age Day"), (date(y, 2, 11), "National Foundation Day"), (date(y, 2, 23), "Emperor's Birthday"),
            (date(y, 4, 29), "Showa Day"), (date(y, 5, 3), "Constitution Day"), (date(y, 5, 4), "Greenery Day"), (date(y, 5, 5), "Children's Day"),
            (nth_weekday(y, 7, 0, 3), "Marine Day"), (date(y, 8, 11), "Mountain Day"), (nth_weekday(y, 9, 0, 3), "Respect for the Aged Day"),
            (nth_weekday(y, 10, 0, 2), "Sports Day"), (date(y, 11, 3), "Culture Day"), (date(y, 11, 23), "Labour Thanksgiving Day"),
            (date(y, 12, 31), "Bank holiday")]


def aud(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(observed_uk(date(y, 1, 1)), "New Year's Day"), (observed_uk(date(y, 1, 26)), "Australia Day"), (e - timedelta(days=2), "Good Friday"),
            (e + timedelta(days=1), "Easter Monday"), (date(y, 4, 25), "ANZAC Day"), (nth_weekday(y, 6, 0, 2), "King's Birthday"),
            (observed_uk(date(y, 12, 25)), "Christmas Day"), (date(y, 12, 26) if date(y, 12, 26).weekday() < 5 else date(y, 12, 28), "Boxing Day")]


def chf(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(date(y, 1, 1), "New Year's Day"), (date(y, 1, 2), "Berchtoldstag"), (e - timedelta(days=2), "Good Friday"),
            (e + timedelta(days=1), "Easter Monday"), (e + timedelta(days=39), "Ascension Day"), (e + timedelta(days=50), "Whit Monday"),
            (date(y, 8, 1), "Swiss National Day"), (date(y, 12, 25), "Christmas Day"), (date(y, 12, 26), "St. Stephen's Day")]


def sgd(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(date(y, 1, 1), "New Year's Day"), (e - timedelta(days=2), "Good Friday"), (date(y, 5, 1), "Labour Day"),
            (date(y, 8, 9), "National Day"), (date(y, 12, 25), "Christmas Day")]


def cny(y: int) -> list[tuple[date, str]]:
    lunar = {2023: date(2023, 1, 22), 2024: date(2024, 2, 10), 2025: date(2025, 1, 29), 2026: date(2026, 2, 17),
             2027: date(2027, 2, 6), 2028: date(2028, 1, 26), 2029: date(2029, 2, 13)}.get(y, date(y, 2, 1))
    out = [(date(y, 1, 1), "New Year's Day")]
    out += [(lunar + timedelta(days=i), "Spring Festival") for i in range(-1, 6)]
    out += [(date(y, 4, 5), "Qingming Festival"), (date(y, 5, 1), "Labour Day"), (date(y, 10, 1), "National Day"),
            (date(y, 10, 2), "National Day"), (date(y, 10, 3), "National Day")]
    return out


def mxn(y: int) -> list[tuple[date, str]]:
    e = easter(y)
    return [(date(y, 1, 1), "New Year's Day"), (nth_weekday(y, 2, 0, 1), "Constitution Day"), (nth_weekday(y, 3, 0, 3), "Benito Juarez Day"),
            (e - timedelta(days=3), "Maundy Thursday"), (e - timedelta(days=2), "Good Friday"), (date(y, 5, 1), "Labour Day"),
            (date(y, 9, 16), "Independence Day"), (nth_weekday(y, 11, 0, 3), "Revolution Day"), (date(y, 12, 12), "Our Lady of Guadalupe"),
            (date(y, 12, 25), "Christmas Day")]


CALENDARS = {
    # code: (name, currency, rail, is_24x7, generator)
    "USD-FED": ("US Federal Reserve / Fedwire", "USD", "wire", False, us_fed),
    "USD-ACH": ("US ACH operator", "USD", "ach", False, us_fed),
    "USD-RTP": ("RTP (24x7x365)", "USD", "rtp", True, None),
    "USD-FEDNOW": ("FedNow (24x7x365)", "USD", "fednow", True, None),
    "EUR-TARGET2": ("TARGET2", "EUR", "wire", False, target2),
    "GBP": ("UK CHAPS / Faster Payments", "GBP", "wire", False, gbp),
    "CAD": ("Canada Lynx", "CAD", "wire", False, cad),
    "INR": ("India RTGS", "INR", "wire", False, inr),
    "JPY": ("Japan BOJ-NET", "JPY", "wire", False, jpy),
    "AUD": ("Australia RITS", "AUD", "wire", False, aud),
    "CHF": ("Switzerland SIC", "CHF", "wire", False, chf),
    "SGD": ("Singapore MEPS+", "SGD", "wire", False, sgd),
    "CNY": ("China CNAPS", "CNY", "wire", False, cny),
    "MXN": ("Mexico SPEI", "MXN", "wire", False, mxn),
}

CURRENCY_CALENDAR = {"USD": "USD-FED", "EUR": "EUR-TARGET2", "GBP": "GBP", "CAD": "CAD", "INR": "INR", "JPY": "JPY",
                     "AUD": "AUD", "CHF": "CHF", "SGD": "SGD", "CNY": "CNY", "MXN": "MXN"}


def holidays_for(code: str, years: range) -> list[tuple[str, str]]:
    gen = CALENDARS[code][4]
    if gen is None:
        return []
    seen: dict[str, str] = {}
    for y in years:
        for d, name in gen(y):
            if d.weekday() < 5:  # weekend holidays are irrelevant to the business-day test
                seen.setdefault(d.isoformat(), name)
    return sorted(seen.items())
