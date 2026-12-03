"""Seed accounts (SPEC 11): 850 Northwind accounts across the hierarchy, 40 Greenfield, Harbor, Maple (3), Riverton; every ACCT-16 type."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core import registries as R
from app.core import security
from app.core.types import uuid7
from app.formats.validators import iban_make
from app.models.accounts import Account, AccountGroup, AccountGroupMember, AccountNickname, Book, BookAccount
from app.models.entitlements import UserGrant
from app.models.identity import LegalEntity
from app.simulators import names

SUBTYPE_CATEGORY = {sub: cat for cat, sub, _ in R.ACCOUNT_TYPES}
SUBTYPE_LABEL = {sub: lab for _, sub, lab in R.ACCOUNT_TYPES}
FX_CCY = {"fx_dda_eur": "EUR", "fx_dda_gbp": "GBP", "fx_dda_cad": "CAD", "fx_dda_inr": "INR", "fx_dda_jpy": "JPY", "fx_dda_aud": "AUD", "fx_dda_chf": "CHF",
          "fx_dda_sgd": "SGD", "fx_dda_cny": "CNY", "fx_dda_mxn": "MXN"}
CCY_COUNTRY = {"EUR": "DE", "GBP": "GB", "CAD": "CA", "INR": "IN", "JPY": "JP", "AUD": "AU", "CHF": "CH", "SGD": "SG", "CNY": "CN", "MXN": "MX", "USD": "US"}
IBAN_FOR = {"DE", "GB", "FR", "NL", "ES", "IT", "CH", "IE", "BE"}
SERVICES_BY_SUBTYPE = {
    "operating": ["positive_pay", "payee_positive_pay", "ach_filter", "e_statements"], "disbursement": ["positive_pay", "payee_positive_pay", "e_statements"],
    "payroll": ["ach_filter", "e_statements"], "cda": ["cda", "positive_pay", "payee_positive_pay", "e_statements"], "cda_funding": ["sweeps", "e_statements"],
    "zba_master": ["sweeps", "e_statements"], "zba_sub": ["sweeps"], "target_balance_sub": ["sweeps"], "concentration_master": ["sweeps", "e_statements"],
    "lockbox_wholesale": ["lockbox", "e_statements"], "lockbox_retail": ["lockbox", "e_statements"], "deposit_only": ["rdc", "e_statements"],
    "positive_pay_only": ["positive_pay", "reverse_positive_pay"], "sweep_investment_mmf": ["investment_sweep"], "repo_sweep": ["investment_sweep"],
    "commercial_checking": ["e_statements"], "small_business_checking": ["e_statements", "rdc"],
}
INTEREST_SUBTYPES = {"interest_checking", "business_savings", "mmda", "time_deposit", "ecr", "personal_savings", "sweep_investment_mmf", "repo_sweep", "escrow", "iolta",
                     "trust", "public_funds"}


@dataclass
class Spec:
    ckey: str
    entity_idx: int
    subtype: str
    count: int = 1
    ccy: str = "USD"
    role: str = "standalone"
    nick: str = ""
    status: str = "open"
    external: int | None = None  # index into EXTERNAL_BANKS
    parent_key: str | None = None
    key: str | None = None
    overdraft: int = 0
    target: int | None = None
    tags: list[str] = field(default_factory=list)


def plan(scale: float) -> list[Spec]:
    full = scale >= 1
    P: list[Spec] = []

    def add(*a, **k):  # noqa: ANN002, ANN003
        P.append(Spec(*a, **k))

    # ---------------- Northwind Holdings (parent): treasury hub ----------------
    add("northwind", 1, "concentration_master", 3, nick="Concentration Master", tags=["treasury", "hub"])
    add("northwind", 0, "operating", 6, nick="Corporate Operating", overdraft=250000, tags=["operating"])
    add("northwind", 1, "zba_master", 2, nick="ZBA Master", role="master", key="nw_zba", tags=["structure"])
    for i in range(6 if full else 3):
        add("northwind", 1, "zba_sub", 1, nick=f"ZBA Sub {i + 1}", role="sub", parent_key="nw_zba")
    add("northwind", 1, "target_balance_sub", 6 if full else 3, nick="Target Balance Sub", role="sub", target=75000)
    add("northwind", 0, "interest_checking", 4, nick="Interest Checking")
    add("northwind", 1, "business_savings", 3, nick="Reserve Savings")
    add("northwind", 1, "mmda", 2, nick="Money Market")
    add("northwind", 1, "time_deposit", 3, nick="CD")
    add("northwind", 1, "sweep_investment_mmf", 3, nick="MMF Sweep")
    add("northwind", 1, "repo_sweep", 2, nick="Repo Sweep")
    add("northwind", 1, "ecr", 3, nick="ECR Account")
    add("northwind", 0, "escrow", 3, nick="Deal Escrow")
    add("northwind", 0, "iolta", 3, nick="Legal IOLTA")
    add("northwind", 0, "trust", 3, nick="Benefit Trust")
    add("northwind", 0, "client_funds", 3, nick="Segregated Client Funds")
    add("northwind", 0, "tenant_deposit", 3, nick="Tenant Deposits")
    add("northwind", 0, "analysed_checking", 4, nick="Analysed Checking")
    add("northwind", 0, "positive_pay_only", 3, nick="Positive-Pay-Only")
    add("northwind", 0, "deposit_only", 3, nick="Deposit-Only", tags=["rdc"])
    add("northwind", 1, "fx_dda_jpy", 1, "JPY", nick="JPY Operating")
    add("northwind", 1, "multi_currency", 3, nick="Multi-Currency")
    add("northwind", 1, "personal_checking", 3, nick="Executive Personal Checking")
    add("northwind", 1, "personal_savings", 3, nick="Executive Personal Savings")
    add("northwind", 0, "virtual_account", 3, nick="Virtual Account")
    add("northwind", 0, "virtual_collections", 3, nick="Virtual Collections")
    add("northwind", 0, "virtual_payments_obo", 3, nick="Virtual Payments OBO")
    for b in range(3):
        add("northwind", 1, "external_bank", 4, nick=f"{names.EXTERNAL_BANKS[b][0]} Account", external=b, tags=["multi-bank"])
    # ---------------- Manufacturing (3 entities: US, DE, IN) ----------------
    add("northwind-mfg", 0, "operating", 12, nick="Plant Operating", overdraft=100000)
    add("northwind-mfg", 0, "payroll", 8, nick="Plant Payroll", tags=["payroll"])
    add("northwind-mfg", 0, "disbursement", 10, nick="AP Disbursement", tags=["ap"])
    add("northwind-mfg", 0, "cda", 8, nick="Controlled Disbursement", tags=["cda"])
    add("northwind-mfg", 0, "cda_funding", 3, nick="CDA Funding")
    add("northwind-mfg", 0, "zba_master", 2, nick="Plant ZBA Master", role="master", key="mfg_zba")
    for i in range(8 if full else 3):
        add("northwind-mfg", 0, "zba_sub", 1, nick=f"Plant ZBA Sub {i + 1}", role="sub", parent_key="mfg_zba")
    add("northwind-mfg", 1, "fx_dda_eur", 2, "EUR", nick="EUR Operating")
    add("northwind-mfg", 2, "fx_dda_inr", 1, "INR", nick="INR Operating")
    add("northwind-mfg", 0, "small_business_checking", 3, nick="Small Biz Checking")
    add("northwind-mfg", 0, "term_loan", 1, nick="Term Loan A", key="loan_a")
    add("northwind-mfg", 0, "equipment_loan", 3, nick="Equipment Loan")
    add("northwind-mfg", 0, "commercial_mortgage", 3, nick="Plant Mortgage")
    add("northwind-mfg", 0, "letter_of_credit", 3, nick="Letter of Credit")
    add("northwind-mfg", 0, "commercial_card", 3, nick="Commercial Card Account")
    # ---------------- Logistics (US, GB) ----------------
    add("northwind-log", 0, "operating", 10, nick="Depot Operating", overdraft=150000)
    add("northwind-log", 0, "payroll", 6, nick="Driver Payroll", tags=["payroll"])
    add("northwind-log", 0, "disbursement", 8, nick="Fuel & Vendors")
    add("northwind-log", 0, "cda", 4, nick="Logistics CDA", tags=["cda"])
    add("northwind-log", 0, "lockbox_wholesale", 5, nick="Freight Lockbox", tags=["lockbox"])
    add("northwind-log", 0, "lockbox_retail", 3, nick="Retail Lockbox", tags=["lockbox"])
    add("northwind-log", 0, "term_loan", 1, nick="Term Loan B")
    add("northwind-log", 1, "fx_dda_gbp", 2, "GBP", nick="GBP Operating")
    add("northwind-log", 0, "overdraft_line", 3, nick="Overdraft Line")
    add("northwind-log", 0, "revolver", 1, nick="Revolving Credit Facility", key="revolver")
    # ---------------- Retail (US, SG) ----------------
    add("northwind-retail", 0, "operating", 8, nick="Store Operating", overdraft=75000)
    add("northwind-retail", 0, "payroll", 5, nick="Store Payroll", tags=["payroll"])
    add("northwind-retail", 0, "lockbox_retail", 2, nick="Retail Receipts Lockbox")
    add("northwind-retail", 0, "deposit_only", 6, nick="Store Deposit-Only", tags=["rdc"])
    add("northwind-retail", 1, "fx_dda_sgd", 2, "SGD", nick="SGD Operating")
    add("northwind-retail", 0, "zba_master", 1, nick="Retail ZBA Master", role="master", key="rt_zba")
    for i in range(10 if full else 3):
        add("northwind-retail", 0, "zba_sub", 1, nick=f"Store ZBA {i + 1}", role="sub", parent_key="rt_zba")
    # ---------------- Greenfield (40 accounts) ----------------
    add("greenfield", 0, "operating", 3, nick="Operating", overdraft=100000)
    add("greenfield", 0, "payroll", 2, nick="Payroll")
    add("greenfield", 0, "disbursement", 2, nick="AP Disbursement")
    add("greenfield", 0, "cda", 2, nick="CDA")
    add("greenfield", 0, "zba_master", 1, nick="ZBA Master", role="master", key="gf_zba")
    add("greenfield", 0, "zba_sub", 3, nick="ZBA Sub", role="sub", parent_key="gf_zba")
    add("greenfield", 0, "positive_pay_only", 1, nick="Positive Pay Only")
    add("greenfield", 0, "revolver", 1, nick="Working Capital Revolver")
    add("greenfield", 0, "commercial_card", 1, nick="Card Programme Account")
    add("greenfield", 0, "multi_currency", 1, nick="Multi-Currency")
    for sub, ccy in (("fx_dda_cad", "CAD"), ("fx_dda_aud", "AUD"), ("fx_dda_chf", "CHF"), ("fx_dda_cny", "CNY"), ("fx_dda_mxn", "MXN"), ("fx_dda_eur", "EUR"),
                     ("fx_dda_gbp", "GBP"), ("fx_dda_sgd", "SGD"), ("fx_dda_inr", "INR"), ("fx_dda_jpy", "JPY")):
        add("greenfield", 0, sub, 2 if ccy in ("CAD", "AUD", "CHF", "CNY", "MXN") else 1, ccy, nick=f"{ccy} Account")
    add("greenfield", 0, "commercial_checking", 8, nick="Terminal Checking")
    add("greenfield", 0, "business_savings", 1, nick="Reserve")
    # ---------------- Harbor Health (45) ----------------
    add("harbor", 0, "operating", 3, nick="Operating", overdraft=50000)
    add("harbor", 0, "payroll", 2, nick="Payroll")
    add("harbor", 0, "disbursement", 2, nick="Claims Disbursement")
    add("harbor", 0, "lockbox_wholesale", 4, nick="Payer Lockbox", tags=["lockbox"])
    add("harbor", 0, "lockbox_retail", 4, nick="Patient Lockbox", tags=["lockbox"])
    add("harbor", 0, "deposit_only", 4, nick="Clinic Deposit-Only", tags=["rdc"])
    add("harbor", 1, "virtual_collections", 8, nick="Virtual Payer Account")
    add("harbor", 0, "virtual_account", 3, nick="Virtual Account")
    add("harbor", 0, "commercial_checking", 8, nick="Clinic Checking")
    add("harbor", 0, "escrow", 1, nick="Escrow")
    add("harbor", 0, "tenant_deposit", 1, nick="Tenant Deposits")
    add("harbor", 0, "mmda", 1, nick="Money Market")
    add("harbor", 0, "time_deposit", 1, nick="CD")
    add("harbor", 0, "iolta", 1, nick="IOLTA")
    add("harbor", 0, "trust", 1, nick="Trust")
    # ---------------- Maple Street (3) ----------------
    add("maple", 0, "small_business_checking", 1, nick="Bakery Checking", overdraft=5000, tags=["simple"])
    add("maple", 0, "business_savings", 1, nick="Bakery Savings")
    add("maple", 0, "payroll", 1, nick="Bakery Payroll")
    # ---------------- Riverton (30) ----------------
    add("riverton", 0, "operating", 3, nick="General Fund", overdraft=0)
    add("riverton", 0, "payroll", 2, nick="Payroll")
    add("riverton", 0, "disbursement", 3, nick="AP Disbursement")
    add("riverton", 0, "public_funds", 3, nick="Public Funds (collateralised)")
    add("riverton", 1, "operating", 2, nick="Water Authority Operating")
    add("riverton", 0, "escrow", 1, nick="Escrow")
    add("riverton", 0, "positive_pay_only", 2, nick="Reverse Positive Pay")
    add("riverton", 0, "deposit_only", 2, nick="Tax Receipts Deposit-Only", tags=["rdc"])
    add("riverton", 0, "term_loan", 1, nick="Infrastructure Bond Loan")
    add("riverton", 0, "commercial_checking", 8, nick="Department Checking")
    add("riverton", 0, "business_savings", 2, nick="Reserve")
    add("riverton", 0, "cda", 1, nick="CDA")
    return P


TARGET_TOTALS = {"northwind": 120, "northwind-mfg": 320, "northwind-log": 230, "northwind-retail": 180}


def _acct_number(rng: random.Random) -> str:
    return f"{rng.randint(10**9, 10**10 - 1)}"


def seed_accounts(s: Session, rng: random.Random, ctx: dict) -> None:
    W, scale = ctx["W"], ctx["scale"]
    specs = plan(scale)
    # top-up with commercial checking until each Northwind company hits its target (tiny scale uses ~1/4 of the totals)
    totals: dict[str, int] = {}
    for sp in specs:
        totals[sp.ckey] = totals.get(sp.ckey, 0) + sp.count
    for ck, tgt in TARGET_TOTALS.items():
        goal = tgt if scale >= 1 else int(tgt * 0.2)
        extra = max(0, goal - totals.get(ck, 0))
        if extra:
            ents = len(W["entities"][ck])
            per = extra // ents
            for ei in range(ents):
                n = per + (extra - per * ents if ei == ents - 1 else 0)
                if n:
                    ccy = "USD"
                    sub = "commercial_checking"
                    if ck == "northwind-mfg" and ei == 1:
                        ccy, sub = "EUR", "fx_dda_eur"
                    if ck == "northwind-mfg" and ei == 2:
                        ccy, sub = "INR", "fx_dda_inr"
                    if ck == "northwind-log" and ei == 1:
                        ccy, sub = "GBP", "fx_dda_gbp"
                    if ck == "northwind-retail" and ei == 1:
                        ccy, sub = "SGD", "fx_dda_sgd"
                    specs.append(Spec(ck, ei, sub, n, ccy, nick="Branch Checking" if sub == "commercial_checking" else f"{ccy} Account"))
    # coverage: every ACCT-16 subtype at least 3 times across all companies
    counts: dict[str, int] = {}
    for sp in specs:
        counts[sp.subtype] = counts.get(sp.subtype, 0) + sp.count
    for cat, sub, label in R.ACCOUNT_TYPES:
        need = 3 - counts.get(sub, 0)
        if need > 0:
            ccy = FX_CCY.get(sub, "USD")
            specs.append(Spec("greenfield", 0, sub, need, ccy, nick=label))
    created: dict[str, list[dict]] = {}
    key_to_id: dict[str, str] = {}
    all_rows: list[dict] = []
    seq_by_nick: dict[str, int] = {}
    for sp in specs:
        company_id = W["companies"][sp.ckey]
        entity_id = W["entities"][sp.ckey][sp.entity_idx]
        for i in range(sp.count):
            subtype = sp.subtype
            ccy = sp.ccy if sp.subtype != "multi_currency" else "USD"
            country = CCY_COUNTRY.get(ccy, "US")
            if ccy == "USD":
                country = "US" if not (sp.ckey == "northwind-log" and sp.entity_idx == 1) else "GB"
            ent_country = {"northwind-mfg": ["US", "DE", "IN"], "northwind-log": ["US", "GB"], "northwind-retail": ["US", "SG"]}.get(sp.ckey, ["US", "US"])
            country = ent_country[min(sp.entity_idx, len(ent_country) - 1)] if ccy == "USD" else country
            number = _acct_number(rng)
            iban = bic = routing = None
            bank = "Demo Bank"
            ext = False
            source = "core"
            if sp.external is not None:
                bank, bic, routing = names.EXTERNAL_BANKS[sp.external]
                ext = True
                source = rng.choice(["bai2", "mt940", "mt942", "camt052", "camt053"])
            else:
                routing = "021000021" if country == "US" else None
                if country in IBAN_FOR:
                    bban = {"GB": "DEMO" + f"{rng.randint(0, 10**14 - 1):014d}", "DE": f"{rng.randint(0, 10**18 - 1):018d}", "FR": f"{rng.randint(0, 10**23 - 1):023d}",
                            "NL": "DEMO" + f"{rng.randint(0, 10**10 - 1):010d}", "ES": f"{rng.randint(0, 10**20 - 1):020d}", "IT": "X" + f"{rng.randint(0, 10**22 - 1):022d}",
                            "CH": f"{rng.randint(0, 10**17 - 1):017d}", "IE": "DEMO" + f"{rng.randint(0, 10**14 - 1):014d}", "BE": f"{rng.randint(0, 10**12 - 1):012d}"}[country]
                    iban = iban_make(country, bban)
                bic = {"DE": "DEMODEFF", "GB": "DEMOGB2L", "IN": "DEMOINBB", "SG": "DEMOSGSG", "US": "DEMOUS33", "JP": "DEMOJPJT", "CA": "DEMOCATT", "AU": "DEMOAU2S",
                       "CH": "DEMOCHZZ", "CN": "DEMOCNSH", "MX": "DEMOMXMM"}.get(country, "DEMOUS33")
            status = sp.status
            r = rng.random()
            if status == "open" and sp.subtype not in ("operating", "payroll", "concentration_master", "zba_master", "cda", "disbursement"):
                status = "dormant" if r < 0.012 else "frozen" if r < 0.017 else "closed" if r < 0.022 else "open"
            nn = seq_by_nick.get((sp.ckey, sp.nick), 0) + 1 if False else None
            seq_by_nick[sp.nick + sp.ckey] = seq_by_nick.get(sp.nick + sp.ckey, 0) + 1
            nick = f"{sp.nick} {seq_by_nick[sp.nick + sp.ckey]}" if sp.count > 1 or sp.nick in ("Branch Checking",) else sp.nick
            opened = f"{rng.randint(2010, 2024)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
            services = list(SERVICES_BY_SUBTYPE.get(subtype, ["e_statements"] if rng.random() < 0.6 else []))
            parent = key_to_id.get(sp.parent_key) if sp.parent_key else None
            acct = Account(id=uuid7(), company_id=company_id, legal_entity_id=entity_id, bank_name=bank, is_external=ext,
                           account_number_enc=security.encrypt(number), account_number_last4=number[-4:], routing_number=routing, bic=bic, iban=iban,
                           account_type=SUBTYPE_CATEGORY[subtype], account_subtype=subtype, role=sp.role, currency=ccy, country=country, nickname=nick,
                           status=status, opened_at=opened, interest_rate=Decimal(str(round(rng.uniform(0.25, 4.6), 3))) if subtype in INTEREST_SUBTYPES else None,
                           interest_bearing=subtype in INTEREST_SUBTYPES, overdraft_limit=Decimal(sp.overdraft), target_balance=Decimal(sp.target) if sp.target is not None else None,
                           parent_account_id=parent, cda_flag=subtype in ("cda",), services_json=services, tags_json=list(sp.tags),
                           branch=rng.choice(["Main Street", "Financial District", "Midtown", "Airport Plaza", "Harbor View"]), source_format=source)
            if sp.key and i == 0:
                key_to_id[sp.key] = acct.id
            if sp.role == "master" and sp.key is None:
                pass
            s.add(acct)
            all_rows.append({"id": acct.id, "ckey": sp.ckey, "company_id": company_id, "entity_id": entity_id, "subtype": subtype, "category": SUBTYPE_CATEGORY[subtype],
                             "currency": ccy, "role": sp.role, "parent_id": parent, "status": status, "external": ext, "source": source, "country": country,
                             "overdraft": sp.overdraft, "target": sp.target, "nick": nick, "services": services, "bank": bank, "last4": number[-4:]})
            created.setdefault(sp.ckey, []).append(all_rows[-1])
    s.flush()
    # a second ZBA master in Northwind parent also needs subs: link the leftover zba master to remaining target-balance subs is not required.
    ctx["accounts"] = all_rows
    ctx["accounts_by_company"] = created
    # ---- groups, books, nicknames, authority -------------------------------------------------------------
    _groups_books(s, rng, ctx)
    s.flush()


def _groups_books(s: Session, rng: random.Random, ctx: dict) -> None:
    W = ctx["W"]
    rows = ctx["accounts"]

    def group(ckey: str, name: str, pred, shared: bool = True, owner: str | None = None):  # noqa: ANN001, ANN202
        members = [r for r in rows if r["ckey"].startswith(ckey) and pred(r)]
        if not members:
            return
        cid = W["companies"][ckey]
        g = AccountGroup(id=uuid7(), company_id=cid, name=name, shared=shared, owner_user_id=W["users"].get((ckey, owner)) if owner else None)
        s.add(g)
        s.flush()
        for m in members:
            s.add(AccountGroupMember(group_id=g.id, account_id=m["id"]))

    group("northwind", "Payroll accounts", lambda r: r["subtype"] == "payroll")
    group("northwind", "West region payroll", lambda r: r["subtype"] == "payroll" and r["ckey"] == "northwind-mfg")
    group("northwind", "Disbursement & CDA", lambda r: r["subtype"] in ("disbursement", "cda", "cda_funding"))
    group("northwind", "Lockbox & receivables", lambda r: r["subtype"] in ("lockbox_wholesale", "lockbox_retail", "deposit_only"))
    group("northwind", "Foreign currency", lambda r: r["currency"] != "USD")
    group("northwind", "External banks", lambda r: r["external"])
    group("northwind", "Sweep structures", lambda r: r["subtype"] in ("zba_master", "zba_sub", "target_balance_sub"))
    group("northwind", "Operating accounts", lambda r: r["subtype"] == "operating", shared=False, owner="treasurer1")
    group("northwind", "Fiduciary", lambda r: r["category"] == "fiduciary")
    group("greenfield", "Payroll & AP", lambda r: r["subtype"] in ("payroll", "disbursement"))
    group("greenfield", "Foreign currency", lambda r: r["currency"] != "USD")
    group("harbor", "Lockboxes", lambda r: r["subtype"].startswith("lockbox"))
    group("harbor", "Virtual accounts", lambda r: r["category"] == "virtual")
    group("riverton", "Reverse positive pay", lambda r: r["subtype"] == "positive_pay_only")
    # books (ACCT-11): separate reporting sets with their own base currency and access list
    nw = W["companies"]["northwind"]

    def book(name: str, ccy: str, pred, users: list[str]):  # noqa: ANN001, ANN202
        members = [r for r in rows if r["ckey"].startswith("northwind") and pred(r)]
        b = Book(id=uuid7(), company_id=nw, name=name, base_currency=ccy, access_user_ids=[W["users"][("northwind", u)] for u in users])
        s.add(b)
        s.flush()
        for m in members:
            s.add(BookAccount(book_id=b.id, account_id=m["id"]))

    book("US operations", "USD", lambda r: r["country"] == "US" and not r["external"], ["treasurer1", "treasurer2", "viewer1"])
    book("EMEA", "EUR", lambda r: r["country"] in ("DE", "GB"), ["treasurer1", "viewer2"])
    book("APAC", "SGD", lambda r: r["country"] in ("SG", "IN", "JP"), ["treasurer1", "viewer3"])
    # user nicknames (per user) and account-level authority
    nwrows = [r for r in rows if r["ckey"] == "northwind"][:5]
    for r in nwrows:
        s.add(AccountNickname(account_id=r["id"], user_id=W["users"][("northwind", "treasurer1")], nickname=f"TM: {r['nick']}"))
    # init2 may only pay/transfer from Northwind operating accounts; viewer2 only sees the EMEA book
    ops = [r["id"] for r in rows if r["ckey"] == "northwind" and r["subtype"] == "operating"][:4]
    for key in ("payments.initiate", "transfers.initiate"):
        for aid in ops:
            s.add(UserGrant(id=uuid7(), user_id=W["users"][("northwind", "init2")], company_id=nw, permission_code=key, account_id=aid))
    emea = [r["id"] for r in rows if r["ckey"].startswith("northwind") and r["country"] in ("DE", "GB")]
    for aid in emea:
        s.add(UserGrant(id=uuid7(), user_id=W["users"][("northwind", "viewer2")], company_id=nw, permission_code="accounts.view", account_id=aid))
    _ = LegalEntity
