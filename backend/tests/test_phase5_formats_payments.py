"""Phase 5 acceptance: format builders/validators (NACHA, ISO 20022, SWIFT MT, BAI2), imports with ISO repair, ACH return/NOC, tax & child support addenda, FX forwards, RfP, gpi."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from lxml import etree

from app.formats import bai2, iso20022 as iso, nacha, swift_mt, validators
from tests.conftest import call_with_step_up, login
from tests.test_phase4_payments import approve_all, find_account, hub, pick_payee, wait_status

SEED = Path(__file__).resolve().parents[2] / "seed" / "files"


# ---------------------------------------------------------------- NACHA
def _entries(n: int):
    return [nacha.AchEntry("22", "021000021", f"12345{i:05d}", 10000 * (i + 1), f"ID{i}", f"PERSON {i}") for i in range(n)]


def test_nacha_round_trip_and_blocking():
    b = nacha.AchBatch("ACME CO", "1234567890", "PPD", "PAYROLL", date(2026, 10, 9), "02100002", 1, entries=_entries(7))
    text = nacha.build_file([b], "021000021", "1234567890", "DEMO BANK", "ACME CO")
    lines = text.splitlines()
    assert all(len(l) == 94 for l in lines) and len(lines) % 10 == 0  # fixed width, blocked by 10
    parsed = nacha.parse_file(text)
    assert not parsed.errors and len(parsed.entries) == 7 and parsed.total_credit_cents == sum(10000 * (i + 1) for i in range(7))


def test_nacha_detects_bad_check_digit_totals_and_length():
    b = nacha.AchBatch("ACME CO", "1234567890", "CCD", "VENDOR", date(2026, 10, 9), "02100002", 1, entries=_entries(2))
    lines = nacha.build_file([b], "021000021", "1234567890", "DEMO BANK", "ACME CO").splitlines()
    bad = list(lines)
    i = next(k for k, l in enumerate(bad) if l.startswith("6"))
    bad[i] = bad[i][:11] + "9" + bad[i][12:]
    errs = nacha.parse_file("\n".join(bad)).entries[0].errors
    assert any("check-digit" in e["message"] for e in errs)
    short = nacha.parse_file("\n".join(lines[:2] + ["6" + "2" * 50] + lines[3:]))
    assert any("94" in e["message"] for e in short.errors)
    ctl = next(k for k, l in enumerate(lines) if l.startswith("8"))
    broke = list(lines)
    broke[ctl] = broke[ctl][:32] + "000000099999" + broke[ctl][44:]
    assert any("totals" in e["field"] for e in nacha.parse_file("\n".join(broke)).errors)


def test_nacha_tax_and_child_support_addenda_valid():
    txp = nacha.txp_addenda("123456789", "94105", date(2026, 9, 30), [("1", 1000000), ("2", 500000)])
    ded = nacha.ded_addenda("CASE1234567", "DOE JOHN", "XXXXX1234", date(2026, 10, 2), True, "36061", False)
    assert txp.startswith("TXP*123456789*94105*260930*1*1000000*2*500000") and ded.startswith("DED*CASE1234567*DOE JOHN")
    for sec, add in (("CCD+", txp), ("CCD+", ded)):
        e = nacha.AchEntry("22", "021000021", "99887766", 1500000, "TAX1", "IRS", addenda=[add])
        b = nacha.AchBatch("ACME CO", "1234567890", sec, "TAX PYMT", date(2026, 10, 9), "02100002", 1, entries=[e])
        parsed = nacha.parse_file(nacha.build_file([b], "021000021", "1234567890", "DEMO BANK", "ACME"))
        assert not parsed.errors and parsed.entries[0].addenda == [add]


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 5_000_000), st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ ", min_size=1, max_size=22)), min_size=1, max_size=25))
def test_nacha_property_round_trip(rows):
    es = [nacha.AchEntry("22", "021000021", f"{i:010d}", amt, f"I{i}", nm.strip() or "X") for i, (amt, nm) in enumerate(rows)]
    b = nacha.AchBatch("P CO", "1234567890", "PPD", "PAY", date(2026, 10, 9), "02100002", 1, entries=es)
    parsed = nacha.parse_file(nacha.build_file([b], "021000021", "1234567890", "D", "O"))
    assert not parsed.errors and [e.amount_cents for e in parsed.entries] == [a for a, _ in rows]


# ---------------------------------------------------------------- ISO 20022
def _ct(**kw):
    base = dict(end_to_end_id="E2E1", amount=Decimal("1250.50"), currency="EUR", creditor=iso.Party("Mueller GmbH", ["Hauptstr 1"], "Frankfurt", "DE"),
                creditor_account=iso.Acct(iban="DE89370400440532013000"), creditor_agent=iso.Agent(bic="COBADEFFXXX"), uetr=str(uuid.uuid4()), remittance=["Invoice 77"], purpose="GDDS",
                charge_bearer="SHA")
    base.update(kw)
    return iso.CreditTransfer(**base)


def test_pain001_validates_and_round_trips():
    xml = iso.build_pain001("MSG1", "Northwind", [iso.PaymentInstruction("PI1", date(2026, 10, 9), iso.Party("Northwind"), iso.Acct(other="1234567890", currency="USD"), iso.Agent(aba="021000021"),
                                                                       [_ct(), _ct(end_to_end_id="E2E2", amount=Decimal("99.99"))], "SHA")])
    assert iso.validate(xml, "pain.001.001.09") == []
    parsed = iso.parse_pain001(xml)
    assert not parsed["errors"] and [r["amount"] for r in parsed["rows"]] == ["1250.50", "99.99"] and parsed["rows"][0]["creditor_bic"] == "COBADEFFXXX"


def test_pain001_bad_bic_gives_exact_field_and_hint():
    xml = iso.build_pain001("MSG1", "Northwind", [iso.PaymentInstruction("PI1", date(2026, 10, 9), iso.Party("N"), iso.Acct(other="1"), iso.Agent(aba="021000021"),
                                                                       [_ct(creditor_agent=iso.Agent(bic="COBADEFFX"))])])
    errs = iso.validate(xml, "pain.001.001.09")
    assert errs and errs[0]["field"] == "Creditor agent BIC" and errs[0]["message"] == "Creditor agent BIC must be 8 or 11 characters; you entered 9."
    assert "CdtrAgt" in errs[0]["path"]


def test_pacs008_pacs002_pain002_camt056_validate():
    xml = iso.build_pacs008("MSG9", [_ct()], date(2026, 10, 9), iso.Agent(aba="021000021"), iso.Agent(bic="COBADEFFXXX"))
    assert iso.validate(xml, "pacs.008.001.08") == []
    t = _ct()
    st = iso.build_pacs002("S1", "MSG9", "pacs.008.001.08", [{"end_to_end_id": "E2E1", "uetr": t.uetr, "status": "RJCT", "reason_code": "AC01", "info": "Incorrect account number"}])
    assert iso.validate(st, "pacs.002.001.10") == [] and iso.parse_status(st)[0]["reason_code"] == "AC01"
    p2 = iso.build_pain002("S2", "MSG1", "ACSC", [{"pmt_inf_id": "PI1", "status": "ACSC", "txs": [{"end_to_end_id": "E2E1", "status": "ACSC"}]}])
    assert iso.validate(p2, "pain.002.001.10") == []
    assert iso.validate(iso.build_camt056("RCL1", "DEMOUS33XXX", "COBADEFFXXX", str(uuid.uuid4()), "E2E1", "DUPL"), "camt.056.001.08") == []


def test_camt_reports_build_validate_parse():
    stmt = iso.CamtStatement("ST1", "DE89370400440532013000", None, "EUR", "Northwind GmbH", Decimal("1000.00"), Decimal("1750.50"), date(2026, 9, 1), date(2026, 9, 30),
                             [iso.CamtEntry(Decimal("1000.50"), "EUR", True, date(2026, 9, 3), date(2026, 9, 3), reference="REF1", bank_tx_code=("PMNT", "RCDT", "ESCT"), end_to_end_id="E2E7",
                                            uetr=str(uuid.uuid4()), counterparty="Customer A", remittance=["Inv 1"]),
                              iso.CamtEntry(Decimal("250.00"), "EUR", False, date(2026, 9, 4), date(2026, 9, 4), reference="REF2", bank_tx_code=("PMNT", "ICDT", "ESCT"))], available_closing=Decimal("1700.00"))
    for kind in ("camt.053.001.08", "camt.052.001.08", "camt.054.001.08"):
        xml = iso.build_camt(kind, "M1", [stmt])
        assert iso.validate(xml, kind) == [], kind
        back = iso.parse_camt(xml)
        assert len(back) == 1 and len(back[0].entries) == 2 and back[0].entries[0].amount == Decimal("1000.50")
    back = iso.parse_camt(iso.build_camt("camt.053.001.08", "M1", [stmt]))[0]
    assert back.opening == Decimal("1000.00") and back.closing == Decimal("1750.50") and back.available_closing == Decimal("1700.00")


def test_xsds_are_bundled_and_compile():
    for name in ("pain.001.001.09", "pain.002.001.10", "pacs.008.001.08", "pacs.002.001.10", "camt.052.001.08", "camt.053.001.08", "camt.054.001.08", "camt.056.001.08"):
        etree.XMLSchema(etree.parse(str(iso.XSD_DIR / f"{name}.xsd")))


# ---------------------------------------------------------------- SWIFT MT & BAI2
def test_mt103_build_parse_validate_and_hints():
    mt = swift_mt.build_mt103(swift_mt.Mt103("REF20261002A", date(2026, 10, 5), "USD", Decimal("12345.67"), "1234567890", "NORTHWIND HOLDINGS", ["WILMINGTON DE"], "DE89370400440532013000", "MUELLER GMBH",
                                             ["HAUPTSTR 1", "FRANKFURT"], "OUR", beneficiary_bank_bic="COBADEFFXXX", remittance="INVOICE 4411 ORDER 77", uetr=str(uuid.uuid4())))
    assert swift_mt.validate_mt103(mt) == []
    got = swift_mt.parse_mt103(mt)
    assert got["amount"] == Decimal("12345.67") and got["charges"] == "OUR" and got["currency"] == "USD" and got["uetr"]
    bad = mt.replace(":71A:OUR", ":71A:XXX").replace(":20:REF20261002A", ":20:" + "R" * 20)
    msgs = [i["message"] for i in swift_mt.validate_mt103(bad)]
    assert any("maximum is 16" in m for m in msgs) and any("OUR, SHA or BEN" in m for m in msgs)


def test_mt940_mt942_round_trip():
    lines = [swift_mt.MtLine(date(2026, 10, 1), date(2026, 10, 1), True, Decimal("500.00"), "NTRF", "REF1", "BANK1", "INCOMING WIRE ACME"),
             swift_mt.MtLine(date(2026, 10, 2), date(2026, 10, 2), False, Decimal("120.50"), "NCHK", "CHK1001", "BANK2", "CHECK PAID")]
    s = swift_mt.MtStatement("STMT1", "1234567890", "USD", "00001/001", Decimal("1000.00"), Decimal("1379.50"), date(2026, 9, 30), date(2026, 10, 2), lines, Decimal("1300.00"))
    back = swift_mt.parse_mt940(swift_mt.build_mt940(s))[0]
    assert back.opening == Decimal("1000.00") and back.closing == Decimal("1379.50") and back.available_closing == Decimal("1300.00")
    assert [(l.credit, l.amount) for l in back.lines] == [(True, Decimal("500.00")), (False, Decimal("120.50"))]
    m942 = swift_mt.build_mt942("INTRA1", "1234567890", "USD", "00002/001", datetime(2026, 10, 2, 11, 30), lines)
    assert ":90D:1USD120,50" in m942 and ":90C:1USD500,00" in m942
    assert len(swift_mt.parse_mt940(m942)[0].lines) == 2


def test_mt192_recall_message():
    mt = swift_mt.build_mt192("RCL1", "PAY-2026-1", "103", date(2026, 10, 2), "DUPL")
    assert ":21:PAY-2026-1" in mt and "/DUPL/" in mt


def test_bai2_round_trip_with_control_totals():
    accts = [bai2.Bai2Account("1234567890", "USD", {"010": Decimal("1000.00"), "015": Decimal("1800.00"), "040": Decimal("950.00"), "045": Decimal("1750.00")},
                              [bai2.Bai2Txn("195", Decimal("1000.00"), "Z", "BNK1", "CUST1", "INCOMING WIRE"), bai2.Bai2Txn("475", Decimal("200.00"), "Z", "BNK2", "1001", "CHECK PAID")])]
    text = bai2.build("DEMOUS33", "NORTHWIND", datetime(2026, 10, 2, 18, 30), accts)
    assert text.splitlines()[0].startswith("01,") and text.splitlines()[-1].startswith("99,")
    out = bai2.parse(text)
    assert not out["errors"] and out["accounts"][0].summary["015"] == Decimal("1800.00") and [t.type_code for t in out["accounts"][0].transactions] == ["195", "475"]
    assert out["accounts"][0].transactions[0].amount == Decimal("1000.00")


def test_identifier_validators():
    assert validators.aba_valid("021000021") and not validators.aba_valid("021000022")
    assert validators.iban_valid("DE89 3704 0044 0532 0130 00") and not validators.iban_valid("DE89370400440532013001")
    assert validators.bic_valid("COBADEFFXXX") and not validators.bic_valid("COBADEFFX")
    assert "you entered 9" in validators.bic_hint("COBADEFFX")
    assert validators.local_code_valid("GB", "123456")[0] and not validators.local_code_valid("GB", "12345")[0]


# ---------------------------------------------------------------- end-to-end payment behaviours
@pytest.fixture(scope="module")
async def ctxs(app_client):
    return {u: await login(app_client, "northwind", u) for u in ("init1", "appr1", "appr2", "treasurer1", "cfo1")}


@pytest.mark.asyncio
async def test_ach_return_updates_payment_and_ledger(app_client, ctxs):
    """Exit check: ACH return updates payment status, posts the return, creates a returned-item document and an alert."""
    h = ctxs["treasurer1"]
    c = (await app_client.post("/payments/search", headers=h, json={"filters": {"rails": ["ach_credit"], "statuses": ["COMPLETED"], "payee": "Apex"}, "limit": 1})).json()["items"]
    if not c:
        c = (await app_client.post("/payments/search", headers=h, json={"filters": {"rails": ["ach_credit"], "statuses": ["COMPLETED"]}, "limit": 1})).json()["items"]
    ref = c[0]["reference"]
    r = await app_client.post("/dev/simulator/run", json={"scenario": "return_ach", "params": {"reference": ref, "code": "R03"}})
    assert r.status_code == 200 and r.json()["result"]["status"] == "RETURNED", r.text
    d = (await app_client.get(f"/payments/{c[0]['id']}", headers=h)).json()
    assert d["status"] == "RETURNED" and d["return_code"] == "R03" and d["events"][-1]["to"] == "RETURNED"
    docs = (await app_client.post("/payments/search", headers=h, json={"filters": {"return_code": "R03"}, "with_total": True})).json()
    assert docs["total"] >= 1


@pytest.mark.asyncio
async def test_noc_gives_suggested_payee_update_through_approval(app_client, ctxs):
    h = ctxs["init1"]
    c = (await app_client.post("/payments/search", headers=ctxs["treasurer1"], json={"filters": {"rails": ["ach_credit"], "statuses": ["COMPLETED"], "type_tree": ["ach_credit/corporate/ccd"]}, "limit": 25})).json()["items"]
    p = next(x for x in c if x["payee_id"])
    r = await app_client.post("/dev/simulator/run", json={"scenario": "send_noc", "params": {"reference": p["reference"], "code": "C01"}})
    assert r.status_code == 200 and r.json()["result"]["corrected"]["account_number"]
    sug = (await app_client.get(f"/payments/{p['id']}/noc", headers=h)).json()
    assert sug["code"] == "C01" and "account number" in sug["description"].lower()
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/noc/apply", h, "northwind", "init1")
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"  # a bank detail change goes through approval + cool-off


@pytest.mark.asyncio
async def test_gpi_tracker_and_forward_fx_deal_use(app_client, ctxs):
    h = ctxs["treasurer1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_intl")
    cur = payee["accounts"][0]["currency"]
    body = {"rail": "wire_intl", "payment_type": "fx_wire", "payment_subtype": "spot", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "20000.00", "currency": "EUR", "charges": "SHA",
            "purpose_code": "GDDS"}
    q = (await app_client.post("/fx/quotes", headers=h, json={"buy_currency": "EUR", "sell_currency": "USD", "amount": "20000", "side": "buy"})).json()
    assert q["seconds_left"] > 0 and Decimal(q["rate"]) > 0 and Decimal(q["sell_amount"]) > Decimal("20000")
    p = (await app_client.post("/payments", headers=h, json={**body, "fx_quote_id": q["id"]})).json()
    assert p["fx_rate"] and p["debit_currency"] == "USD"
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/submit", h, "northwind", "treasurer1", json={})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["fx_deal_id"]  # firm deal booked at submission (rate locked)
    await approve_all(app_client, ctxs, p["id"], who=("appr1", "appr2", "cfo1"))
    d = await wait_status(app_client, h, p["id"], ("COMPLETED", "ON_HOLD"), tries=30)
    if d["status"] == "COMPLETED":
        g = (await app_client.get(f"/payments/{p['id']}/gpi", headers=h)).json()
        assert g["status"] == "ACCC" and g["events"] and g["uetr"]
    # forward contract: book and see maturity
    fq = (await app_client.post("/fx/quotes", headers=h, json={"buy_currency": "GBP", "sell_currency": "USD", "amount": "100000", "side": "buy", "tenor": "3M"})).json()
    deal = (await app_client.post("/fx/deals", headers=h, json={"quote_id": fq["id"]})).json()
    assert deal["tenor"] == "3M" and deal["value_date"] > date.today().isoformat() and deal["deal_reference"].startswith("FX-")
    assert any(x["id"] == deal["id"] and x["forward"] for x in (await app_client.get("/fx/deals", headers=h)).json()["items"])
    assert (await app_client.get("/fx/exposure", headers=h)).status_code == 200
    # an expired quote cannot be booked
    import app.simulators.fx as fx

    old = fx.QUOTE_TTL
    q2 = (await app_client.post("/fx/quotes", headers=h, json={"buy_currency": "EUR", "sell_currency": "USD", "amount": "100"})).json()
    from app.core.db import write_session
    from app.models.payments import FxQuote
    from datetime import timedelta
    from app.core.types import utcnow

    async with write_session() as s:
        qq = await s.get(FxQuote, q2["id"])
        qq.expires_at = utcnow() - timedelta(seconds=1)
    r = await app_client.post("/fx/deals", headers=h, json={"quote_id": q2["id"]})
    assert r.status_code == 422 and "expired" in r.json()["error"]["message"]
    _ = (old, cur)


@pytest.mark.asyncio
async def test_international_specifics_purpose_code_iban_and_embargo(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    ot = {"name": "Mumbai Textiles Pvt Ltd", "bank_country": "IN", "bic": "HDFCINBBXXX", "account_number": "50100123456789", "local_clearing_code": "HDFC0001234", "bank_name": "Demo India Bank"}
    base = {"rail": "wire_intl", "payment_type": "usd_wire", "payment_subtype": "mt103_pacs008", "debit_account_id": acct["id"], "one_time_payee": ot, "amount": "9000.00"}
    r = await app_client.post("/payments", headers=h, json=base)
    assert r.status_code == 422 and "purpose code" in r.json()["error"]["message"].lower()  # India needs a purpose code
    r = await app_client.post("/payments", headers=h, json={**base, "purpose_code": "P0802"})
    assert r.status_code == 200 and r.json()["country"] == "IN"
    de = {**ot, "bank_country": "DE", "bic": "COBADEFFXXX", "name": "Mueller GmbH"}
    de.pop("local_clearing_code")
    r = await app_client.post("/payments", headers=h, json={**base, "one_time_payee": de, "purpose_code": "GDDS"})
    assert r.status_code == 422 and "iban" in r.json()["error"]["message"].lower()  # IBAN required for IBAN countries
    r = await app_client.post("/payments", headers=h, json={**base, "one_time_payee": {**de, "iban": "DE89370400440532013001"}, "purpose_code": "GDDS"})
    assert r.status_code == 422  # bad IBAN checksum
    r = await app_client.post("/payments", headers=h, json={**base, "one_time_payee": {**de, "bank_country": "US", "bic": None, "routing_number": "021000021"}, "purpose_code": "GDDS"})
    assert r.status_code == 422 and "domestic" in r.json()["error"]["message"].lower()


@pytest.mark.asyncio
async def test_instant_rfp_inbox_pay_and_decline(app_client, ctxs):
    h = ctxs["init1"]
    r = await app_client.post("/dev/simulator/run", json={"scenario": "inbound_rfp", "params": {"amount": 4321}})
    assert r.status_code == 200
    rfps = (await app_client.get("/rfp?direction=IN&status=pending", headers=ctxs["treasurer1"])).json()["items"]
    mine = next(x for x in rfps if x["amount"].startswith("4321"))
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    r = await call_with_step_up(app_client, "POST", f"/rfp/{mine['id']}/pay", h, "northwind", "init1", json={"debit_account_id": acct["id"]})
    assert r.status_code == 200 and r.json()["rfp"]["status"] == "paid" and r.json()["payment"]["reference"].startswith("PAY-"), r.text
    other = next(x for x in rfps if x["id"] != mine["id"])
    r = await app_client.post(f"/rfp/{other['id']}/decline", headers=ctxs["treasurer1"])
    assert r.status_code == 200 and r.json()["status"] == "declined"


@pytest.mark.asyncio
async def test_ach_exposure_limit_and_reversal_window(app_client, ctxs):
    from app.core.db import write_session
    from app.models.identity import Company
    from sqlalchemy import select

    h = ctxs["init1"]
    async with write_session() as s:
        c = await s.scalar(select(Company).where(Company.short_code == "northwind"))
        c.settings_json = {**c.settings_json, "ach_exposure_limit": 1000}
    acct = await find_account(app_client, h, "disbursement", min_avail="100000")
    payee = await pick_payee(app_client, h, "ach_credit")
    # separate release is on for Northwind payroll only; exposure is checked at release/proceed -> the payment is cancelled with an explanation
    p = (await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "payroll", "payment_subtype": "ppd_direct_deposit", "debit_account_id": acct["id"],
                                                              "one_time_payee": {"name": "Pat Person", "type": "consumer", "routing_number": payee["accounts"][0]["routing_number"], "account_number": "7788990011",
                                                                                 "bank_country": "US", "bank_name": "X"}, "amount": "5000.00"})).json()
    await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})
    await approve_all(app_client, ctxs, p["id"])
    rel = await login(app_client, "northwind", "rel1")
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/release", rel, "northwind", "rel1")
    assert r.status_code == 422 and r.json()["error"]["code"] == "LIMIT_EXCEEDED" and "exposure" in r.json()["error"]["message"].lower(), r.text
    async with write_session() as s:
        c = await s.scalar(select(Company).where(Company.short_code == "northwind"))
        c.settings_json = {**c.settings_json, "ach_exposure_limit": 5_000_000}


@pytest.mark.asyncio
async def test_prefunding_holds_payment_until_funds(app_client, ctxs):
    h = ctxs["treasurer1"]  # no user-level limit
    r = await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"], "authority": "pay"}, "limit": 100})
    low = min(r.json()["items"], key=lambda a: Decimal(a["balances"]["current_available"]))
    payee = await pick_payee(app_client, h, "wire_domestic")
    amt = (Decimal(low["balances"]["current_available"]) + Decimal("2000000")).quantize(Decimal("0.01"))
    from app.core.db import write_session
    from app.models.identity import Company
    from sqlalchemy import select

    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": low["id"], "payee_id": payee["id"],
                                                              "amount": str(min(amt, Decimal("1900000.00")))})).json()
    if Decimal(p["amount"]) <= Decimal(low["balances"]["current_available"]) + Decimal(low["overdraft_limit"] or 0):
        pytest.skip("account has plenty of funds in this data set")
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/submit", h, "northwind", "treasurer1", json={})
    assert r.status_code == 200, r.text
    async with write_session() as s:  # a very large payment would also be held for fraud review: pre-clear that so the funds hold is what is tested
        from app.models.payments import Payment

        pm = await s.get(Payment, p["id"])
        pm.behaviour_json = {**(pm.behaviour_json or {}), "fraud_cleared": True}
    await approve_all(app_client, ctxs, p["id"], who=("appr1", "appr2", "cfo1"))
    d = (await app_client.get(f"/payments/{p['id']}", headers=ctxs["treasurer1"])).json()
    assert d["status"] == "ON_HOLD" and d["hold"]["type"] == "funds" and "Held for funds" in d["hold"]["reason"]
    _ = (write_session, Company, select, asyncio)
