"""Seed reference and configuration data: bank, services, permissions, roles, calendars, cut-offs, alert types, code tables,
bank directory, sanctions lists, fraud rules, fees."""
from __future__ import annotations

import random

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.holidays_gen import CALENDARS, holidays_for
from app.core.security import sha256
from app.core.types import uuid7
from app.domain.alerts.catalog import ALERT_TYPES
from app.entitlements import catalog as C
from app.formats.validators import aba_complete, iban_make
from app.models.comms import AlertType
from app.models.entitlements import Permission, Role, RolePermission, Service
from app.models.fraud import CountryRisk, FraudRule, SanctionsListEntry, WatchlistAccount
from app.models.identity import Bank
from app.models.payments import BankDirectory, FeeSchedule
from app.models.platform import BusinessCalendar, Cutoff, Holiday, ReferenceCode
from app.seed import ref_data as D

HOLIDAY_YEARS = range(2023, 2030)  # 3 past, current (2026), 3 future


async def seed_reference(s: AsyncSession, rng: random.Random) -> dict:
    out: dict = {}
    # bank
    bank = Bank(id=uuid7(), name="Demo Bank", primary_color="#54B848", timezone="America/New_York", base_currency="USD",
                login_message="Welcome to Demo Bank Treasury. This is a prototype environment with simulated data.")
    s.add(bank)
    out["bank_id"] = bank.id
    # services, permissions
    await s.execute(insert(Service), [{"code": c, "name": n, "category": cat} for c, n, cat in C.SERVICES])
    await s.execute(insert(Permission), [{"code": c, "description": d, "service_code": svc, "action": a} for c, d, svc, a in C.PERMISSIONS])
    # system roles (client)
    role_ids: dict[str, str] = {}
    for name, spec in C.SYSTEM_ROLES.items():
        rid = uuid7()
        role_ids[name] = rid
        s.add(Role(id=rid, company_id=None, name=name, description=spec["description"], is_system=True, role_type="client"))
    await s.flush()
    await s.execute(insert(RolePermission), [{"role_id": role_ids[n], "permission_code": p} for n, sp in C.SYSTEM_ROLES.items() for p in sp["perms"]])
    out["role_ids"] = role_ids
    # calendars + 7 years of holidays
    for code, (name, ccy, rail, is247, _gen) in CALENDARS.items():
        s.add(BusinessCalendar(code=code, name=name, currency=ccy, rail=rail, is_24x7=is247, weekend_days=[5, 6]))
    await s.flush()
    rows = [{"calendar_code": code, "date": d, "name": n} for code in CALENDARS for d, n in holidays_for(code, HOLIDAY_YEARS)]
    await s.execute(insert(Holiday), rows)
    # cut-offs
    for rail, product, t, label in [("book", "*", "19:00", "Book transfers"), ("ach_same_day", "*", "14:30", "Same-day ACH"), ("ach", "*", "17:00", "ACH next-day"),
                                    ("wire_domestic", "*", "17:00", "Domestic wires (Fedwire)"), ("wire_intl", "*", "15:00", "International wires (USD)"),
                                    ("wire_intl", "fx", "14:00", "International wires (FX)"), ("check", "*", "17:00", "Check issuance"),
                                    ("positive_pay_decision", "*", "14:00", "Positive pay decision"), ("cda_funding", "*", "14:00", "CDA funding")]:
        s.add(Cutoff(id=uuid7(), rail=rail, product=product, time=t, tz="America/New_York", label=label))
    # alert types
    await s.execute(insert(AlertType), [dict(a) for a in ALERT_TYPES])
    # reference codes
    refs: list[dict] = []
    refs += [{"kind": "country", "code": c, "name": n, "group": None, "extra_json": {"iban": c in __import__("app.formats.validators", fromlist=["x"]).IBAN_COUNTRIES}} for c, n in D.COUNTRY_LIST]
    refs += [{"kind": "currency", "code": c, "name": n, "group": "supported" if c in R.CURRENCIES else None, "extra_json": {"minor": int(m)}} for c, n, m in D.CURRENCY_LIST]
    refs += [{"kind": "bai2", "code": c, "name": d, "group": g, "extra_json": {"dc": dc}} for c, (g, d, dc) in R.BAI2_CODES.items()]
    refs += [{"kind": "bai2_balance", "code": b, "name": l, "group": "balance", "extra_json": {"column": k, "description": d}} for k, l, b, d in R.BALANCE_TYPES]
    refs += [{"kind": "sec", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in R.SEC_CODES]
    refs += [{"kind": "iso_reason", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in D.ISO_REASONS.items()]
    refs += [{"kind": "ach_return", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in D.ACH_RETURNS.items()]
    refs += [{"kind": "noc", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in D.NOC_CODES.items()]
    refs += [{"kind": "tax_type", "code": c, "name": n, "group": "federal" if c[0].isdigit() else "state", "extra_json": {}} for c, n in D.TAX_TYPES.items()]
    refs += [{"kind": "tax_sub", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in D.TAX_SUBCATEGORIES.items()]
    refs += [{"kind": "mcc", "code": c, "name": n, "group": None, "extra_json": {"blockable": c in D.BLOCKED_MCC}} for c, n in D.MCCS.items()]
    refs += [{"kind": "purpose", "code": f"{ctry}:{c}", "name": n, "group": ctry, "extra_json": {"country": ctry}} for ctry, m in D.PURPOSE_CODES.items() for c, n in m.items()]
    refs += [{"kind": "state", "code": c, "name": n, "group": None, "extra_json": {}} for c, n in D.STATES.items()]
    for i in range(0, len(refs), 400):
        await s.execute(insert(ReferenceCode), refs[i:i + 400])
    # country risk
    await s.execute(insert(CountryRisk), [{"country": c, "risk_level": lvl, "note": f"{lvl} risk jurisdiction"} for c, lvl in D.HIGH_RISK_COUNTRIES.items()])
    # sanctions
    for lst, name, aliases, ctry, typ in D.SANCTIONS:
        s.add(SanctionsListEntry(id=uuid7(), list_name=lst, name=name, aliases_json=aliases, country=ctry, type=typ))
    # fee schedule
    fees = [("ach_credit", "*", "0.25", "ACH credit"), ("ach_credit", "same_day", "0.75", "Same-day ACH credit"), ("ach_debit", "*", "0.30", "ACH debit"),
            ("wire_domestic", "*", "15.00", "Domestic wire"), ("wire_intl", "*", "35.00", "International wire (USD)"), ("wire_intl", "fx", "45.00", "International wire (FX)"),
            ("instant", "*", "0.45", "RTP / FedNow"), ("check", "*", "1.50", "Issued check"), ("check", "official_check", "10.00", "Official check"),
            ("book", "*", "0.00", "Book transfer"), ("stop_payment", "*", "25.00", "Stop payment"), ("positive_pay", "*", "5.00", "Positive pay exception")]
    for tier, mult in (("standard", 1.0), ("preferred", 0.8), ("premier", 0.6)):
        for rail, prod, fee, desc in fees:
            s.add(FeeSchedule(id=uuid7(), tier=tier, rail=rail, product=prod, fee=round(float(fee) * mult, 2), currency="USD", description=desc))
    # fraud rules
    for r in FRAUD_RULES:
        s.add(FraudRule(id=uuid7(), code=r[0], name=r[1], description=r[2], conditions_json=r[3], weight=r[4], action=r[5], rule_version=1, active=True))
    # mule watch list (fictional accounts)
    for i in range(12):
        acct = f"{rng.randint(10**9, 10**10 - 1)}"
        s.add(WatchlistAccount(id=uuid7(), list_type="mule", account_number_hash=sha256(acct), last4=acct[-4:], routing_or_bic=None,
                               name=f"Mule account {i + 1}", note="Reported in fraud case network"))
    out["mule_account"] = None
    await s.flush()
    await seed_bank_directory(s, rng)
    return out


FRAUD_RULES = [
    ("velocity_count", "Payment velocity (count)", "More payments in the last hour/day than this company's history.", {"window_min": 60, "max": 8}, 220, "hold"),
    ("velocity_amount", "Payment velocity (amount)", "Total amount today far above normal.", {"multiple": 4}, 200, "score"),
    ("new_payee_large", "New payee with large amount", "First payment to a new payee above the threshold.", {"min_amount": 100000, "payee_age_days": 7}, 260, "score"),
    ("new_country", "First payment to a new country", "No earlier payment from this company to that country.", {}, 200, "score"),
    ("payee_bank_changed", "Payee bank details changed recently", "Bank details for this payee changed within N days.", {"days": 7}, 420, "hold"),
    ("after_hours", "After-hours initiation", "Initiated outside the user's normal working window.", {"normal_start": 7, "normal_end": 20}, 120, "score"),
    ("new_device_geo", "New device or impossible travel", "Session on a new device or far from the last location.", {"min_session_risk": 250}, 250, "score"),
    ("round_amount", "Round-amount pattern", "Large amount that is an exact multiple of 10,000.", {"min_amount": 50000, "multiple": 10000}, 70, "score"),
    ("just_under_threshold", "Amount just under approval threshold", "Within 5% below an approval or reporting threshold (structuring).", {"pct": 5, "thresholds": [10000, 100000, 250000, 1000000]}, 230, "score"),
    ("duplicate_payment", "Duplicate payment", "Same payee, amount and date within 3 days.", {"days": 3}, 260, "hold"),
    ("mule_account", "Beneficiary on internal mule list", "The beneficiary account is on the bank's mule watch list.", {}, 800, "block"),
    ("name_mismatch", "Payee verification mismatch", "Account verification returned no match or a close match.", {}, 240, "score"),
    ("unusual_currency", "Unusual currency for this client", "Currency never used by this company before.", {}, 180, "score"),
    ("same_device_approver", "Initiator and approver share a device or IP", "Maker and checker on the same device/IP.", {}, 280, "score"),
    ("high_risk_country", "High-risk destination country", "Destination country on the bank's risk table.", {}, 300, "score"),
    ("intl_callback", "Large international wire call-back", "Company rule: hold international wires over $250k for call-back.", {"min_amount": 250000}, 0, "callback"),
]

_BANK_WORDS = ["First", "Union", "Pioneer", "Harbor", "Summit", "Granite", "Lakeside", "Riverbend", "Prairie", "Evergreen", "Heritage", "Keystone",
               "Liberty", "Frontier", "Capitol", "Meridian", "Beacon", "Cardinal", "Crescent", "Sterling", "Atlas", "Ironwood", "Redwood", "Bayview"]
_BANK_SUFFIX = ["Bank", "Savings Bank", "Trust Company", "National Bank", "Community Bank", "Federal Credit Union", "Bank & Trust"]
_CITIES = ["Springfield", "Riverton", "Fairview", "Madison", "Georgetown", "Clinton", "Franklin", "Salem", "Greenville", "Bristol", "Oxford", "Ashland",
           "Dayton", "Lexington", "Milton", "Newport", "Centerville", "Kingston", "Auburn", "Hudson"]
_INTL = [("GB", "London", "GB"), ("DE", "Frankfurt", "FF"), ("FR", "Paris", "PP"), ("IN", "Mumbai", "MM"), ("SG", "Singapore", "SG"), ("JP", "Tokyo", "TT"),
         ("AU", "Sydney", "2X"), ("CH", "Zurich", "ZZ"), ("CA", "Toronto", "TT"), ("CN", "Shanghai", "SH"), ("MX", "Mexico City", "MM"), ("NL", "Amsterdam", "2A"),
         ("ES", "Madrid", "MM"), ("IT", "Milan", "MI"), ("AE", "Dubai", "DU"), ("BR", "Sao Paulo", "SP"), ("HK", "Hong Kong", "HH"), ("IE", "Dublin", "2D"),
         ("SE", "Stockholm", "SS"), ("BE", "Brussels", "BB")]


async def seed_bank_directory(s: AsyncSession, rng: random.Random) -> None:
    rows: list[dict] = []
    seen: set[str] = set()
    # ABA: Demo Bank itself plus ~380 fictional US banks with valid check digits
    rows.append({"identifier": "021000021", "type": "aba", "name": "Demo Bank", "address": "1 Demo Plaza", "city": "New York", "country": "US",
                 "ach_participant": True, "wire_participant": True, "rtp_participant": True, "fednow_participant": True})
    seen.add("021000021")
    while len(rows) < 381:
        first8 = f"{rng.choice(['02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12'])}{rng.randint(0, 999999):06d}"
        aba = aba_complete(first8)
        if aba in seen:
            continue
        seen.add(aba)
        city = rng.choice(_CITIES)
        rows.append({"identifier": aba, "type": "aba", "name": f"{rng.choice(_BANK_WORDS)} {rng.choice(_BANK_SUFFIX)} of {city}", "address": f"{rng.randint(1, 999)} Main St",
                     "city": city, "country": "US", "ach_participant": rng.random() < 0.97, "wire_participant": rng.random() < 0.8,
                     "rtp_participant": rng.random() < 0.4, "fednow_participant": rng.random() < 0.35})
    # BIC entries (fictional institutions, valid-format BICs)
    bseen: set[str] = set()
    while len(rows) < 500:
        ctry, city, loc = rng.choice(_INTL)
        name = f"{rng.choice(_BANK_WORDS)} {rng.choice(['Bank', 'Banque', 'Bankhaus', 'Banco', 'Banca'])} {city}"
        code4 = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(4))
        bic = f"{code4}{ctry}{loc}"
        if bic in bseen:
            continue
        bseen.add(bic)
        rows.append({"identifier": bic, "type": "bic", "name": name, "address": f"{rng.randint(1, 120)} Bank Street", "city": city, "country": ctry,
                     "ach_participant": False, "wire_participant": True, "rtp_participant": False, "fednow_participant": False})
    await s.execute(insert(BankDirectory), rows)


async def seed_workbench_ibans(rng: random.Random, country: str) -> str:
    """A syntactically valid fictional IBAN for seeded payees."""
    bban_map = {"GB": "WEST" + f"{rng.randint(0, 99999999999999):014d}", "DE": f"{rng.randint(0, 10**18 - 1):018d}", "FR": f"{rng.randint(0, 10**23 - 1):023d}",
                "NL": "TEST" + f"{rng.randint(0, 10**10 - 1):010d}", "ES": f"{rng.randint(0, 10**20 - 1):020d}", "IT": "X" + f"{rng.randint(0, 10**22 - 1):022d}",
                "CH": f"{rng.randint(0, 10**17 - 1):017d}", "IE": "TEST" + f"{rng.randint(0, 10**14 - 1):014d}", "BE": f"{rng.randint(0, 10**12 - 1):012d}"}
    return iban_make(country, bban_map[country])


_ = select
