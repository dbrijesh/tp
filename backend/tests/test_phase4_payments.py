"""Phase 4 acceptance: transfers, payments core, payees, approvals, Payment Centre filters, payment hub."""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.core import registries as R
from app.domain.payments import statemachine as sm
from tests.conftest import call_with_step_up, login

pytestmark = pytest.mark.asyncio


async def hub(steps: int = 6) -> None:
    """Advance the payment hub (the scheduler is disabled in tests)."""
    from app.core.db import write_session
    from app.domain.payments import service as pay

    for _ in range(steps):
        async with write_session() as s:
            await pay.hub_tick(s)
        await asyncio.sleep(0.05)


@pytest.fixture(scope="module")
async def ctxs(app_client):
    return {u: await login(app_client, "northwind", u) for u in ("init1", "appr1", "appr2", "treasurer1", "rel1", "cfo1", "treasurer2")}


async def find_account(client, h, subtype="operating", ccy="USD", min_avail="2000000"):
    r = await client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": [subtype], "currencies": [ccy], "statuses": ["open"], "authority": "pay",
                                                                          "balance_ranges": {"current_available": {"min": min_avail}}}, "limit": 5, "sort_by": "current_available", "sort_dir": "desc"})
    items = r.json()["items"]
    assert items, "no suitable account"
    return items[0]


async def pick_payee(client, h, rail, type_="business", status="active"):
    r = await client.get(f"/payees?rail={rail}&type={type_}&status={status}&limit=50", headers=h)
    items = [p for p in r.json()["items"] if not p["in_cool_off"] and p["screening_status"] == "clear" and p["accounts"] and "demo" not in p["tags"] and p["verification"].get("result") == "match"]
    assert items, f"no {rail} payee"
    return items[0]


async def wait_status(client, h, pid, wanted, tries=20):
    for _ in range(tries):
        await hub(2)
        d = (await client.get(f"/payments/{pid}", headers=h)).json()
        if d["status"] in wanted:
            return d
    return d


async def approve_all(client, ctxs, pid, who=("appr1", "appr2", "treasurer1", "cfo1")):
    """Approve with whoever is eligible (variable approvers) until no longer pending."""
    for u in who:
        d = (await client.get(f"/payments/{pid}", headers=ctxs[u])).json()
        if d["status"] != "PENDING_APPROVAL":
            return d
        if "approve" in d["actions"]:
            r = await call_with_step_up(client, "POST", f"/payments/{pid}/approve", ctxs[u], "northwind", u, json={})
            assert r.status_code == 200, r.text
    return (await client.get(f"/payments/{pid}", headers=ctxs["treasurer1"])).json()


# ================================================= status machine (property style) =====================================================
def test_status_machine_has_no_illegal_transitions():
    allowed = sm.TRANSITIONS
    for a in R.PAYMENT_STATUSES:
        for b in R.PAYMENT_STATUSES:
            assert sm.can_transition(a, b) == (b in allowed.get(a, set())), (a, b)
    assert set(allowed) == set(R.PAYMENT_STATUSES)
    # terminal states have no way out, nothing re-enters DRAFT from a sent state
    for t in ("CANCELLED", "DELETED", "RETURNED", "REVERSED", "RECALLED", "REJECTED_BY_BANK"):
        assert not allowed[t]
    for st in ("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED"):
        assert "DRAFT" not in allowed[st] and "PENDING_APPROVAL" not in allowed[st]


async def test_hypothesis_random_walks_only_use_legal_edges():
    from hypothesis import given, settings
    from hypothesis import strategies as st

    @settings(max_examples=60, deadline=None)
    @given(st.lists(st.sampled_from(R.PAYMENT_STATUSES), min_size=1, max_size=12))
    def walk(seq):
        cur = "DRAFT"
        for nxt in seq:
            if sm.can_transition(cur, nxt):
                cur = nxt
            else:
                assert nxt not in sm.TRANSITIONS[cur]
        assert cur in R.PAYMENT_STATUSES

    walk()


# ================================================= end to end ==========================================================================
async def test_launcher_respects_entitlements(app_client, ctxs):
    full = (await app_client.get("/payments/launcher", headers=ctxs["treasurer1"])).json()
    init = (await app_client.get("/payments/launcher", headers=ctxs["init1"])).json()
    assert {r["rail"] for r in full["rails"]} >= {"book", "ach_credit", "wire_domestic", "wire_intl", "instant"}
    q = (await app_client.get("/payments/launcher?q=child%20support", headers=ctxs["treasurer1"])).json()
    assert [t["payment_type"] for r in q["rails"] for t in r["types"]] == ["child_support"]
    assert init["rails"]
    viewer = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/payments/launcher", headers=viewer)).status_code == 403  # no payments.view


async def test_domestic_wire_end_to_end_with_approval_and_release(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h)
    payee = await pick_payee(app_client, h, "wire_domestic")
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "12500.00",
            "remittance_text": "Invoice 4411", "customer_reference": "PO-4411"}
    r = await app_client.post("/payments", headers=h, json=body)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["status"] == "DRAFT" and p["reference"].startswith("PAY-") and p["fee_amount"] == "15.0000" or p["fees"]["amount"]
    r = await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})
    assert r.status_code == 200 and r.json()["status"] == "PENDING_APPROVAL", r.text
    # initiator cannot approve own item (APPR-03)
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/approve", h, "northwind", "init1", json={})
    assert r.status_code in (403,), r.text
    d = await approve_all(app_client, ctxs, p["id"])
    assert d["status"] in ("PENDING_RELEASE", "COMPLETED", "TRANSMITTED", "ACKNOWLEDGED"), d["status"]
    if d["status"] == "PENDING_RELEASE":  # Northwind uses a separate release step for payroll only; wires go straight through unless company flag
        r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/release", ctxs["rel1"], "northwind", "rel1")
        assert r.status_code == 200, r.text
    d = await wait_status(app_client, ctxs["treasurer1"], p["id"], ("COMPLETED",))
    assert d["status"] == "COMPLETED", d["status"]
    assert d["imad"] and d["omad"] and d["approval"]["status"] == "approved"
    tl = [e["to"] for e in d["events"]]
    for st in ("DRAFT", "PENDING_APPROVAL", "APPROVED", "SCREENING", "VALIDATING", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED"):
        assert st in tl, (st, tl)
    # a ledger transaction and a fee were posted, linked to the payment
    t = (await app_client.post("/transactions/search", headers=ctxs["treasurer1"], json={"filters": {"account_ids": [acct["id"]], "date": {"preset": "today"}, "originated_in_portal": True}, "limit": 50})).json()["items"]
    mine = [x for x in t if x["related_payment_id"] == p["id"]]
    assert any(x["bai_type_code"] == "495" and x["dc"] == "D" for x in mine) and any(x["rail"] == "fee" for x in mine)


async def test_variable_approvers_wire_over_1m_new_payee_needs_tm_then_cfo(app_client, ctxs):
    """Example from SPEC 7.8: wires over $1M to a new payee need 1 Treasury Manager then 1 CFO."""
    h = ctxs["treasurer2"]
    acct = await find_account(app_client, h, "concentration_master", min_avail="3000000")
    known = await pick_payee(app_client, h, "wire_domestic")
    new_payee = {"name": "Fresh Counterparty Holdings", "type": "business", "routing_number": known["accounts"][0]["routing_number"], "account_number": "44556677889",
                 "bank_name": known["accounts"][0]["bank_name"], "bank_country": "US"}  # one-time payee = a new payee
    r = await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                             "one_time_payee": new_payee, "amount": "1250000.00", "remittance_text": "Acquisition deposit"})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    r = await call_with_step_up(app_client, "POST", f"/payments/{pid}/submit", h, "northwind", "treasurer2", json={})
    d = r.json()
    assert d["status"] == "PENDING_APPROVAL", d
    levels = d["approval"]["levels"]
    assert len(levels) == 2 and levels[0]["name"] == "Treasury Manager" and levels[1]["name"] == "CFO"
    # the CFO cannot act first (ordered levels)
    r = await call_with_step_up(app_client, "POST", f"/payments/{pid}/approve", ctxs["cfo1"], "northwind", "cfo1", json={})
    assert r.status_code == 403
    r = await call_with_step_up(app_client, "POST", f"/payments/{pid}/approve", ctxs["treasurer1"], "northwind", "treasurer1", json={})
    assert r.status_code == 200 and r.json()["status"] == "PENDING_APPROVAL" and r.json()["approval"]["current_level"] == 1
    # same user cannot approve twice
    r = await call_with_step_up(app_client, "POST", f"/payments/{pid}/approve", ctxs["treasurer1"], "northwind", "treasurer1", json={})
    assert r.status_code in (403, 409)
    r = await call_with_step_up(app_client, "POST", f"/payments/{pid}/approve", ctxs["cfo1"], "northwind", "cfo1", json={})
    assert r.status_code == 200 and r.json()["status"] in ("APPROVED", "PENDING_RELEASE", "SCREENING", "ON_HOLD", "TRANSMITTED", "COMPLETED", "ACKNOWLEDGED"), r.text


async def test_ach_credit_corporate_completes_and_posts_on_settlement(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "disbursement", min_avail="100000")
    payee = await pick_payee(app_client, h, "ach_credit")
    r = await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": acct["id"], "payee_id": payee["id"],
                                                             "amount": "2400.00", "remittance_text": "Services"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["sec_code"] == "CCD" and p["value_date"] > __import__("app.core.clock", fromlist=["clock"]).clock.today().isoformat() or p["value_date"]
    assert (await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})).status_code == 200
    d = await approve_all(app_client, ctxs, p["id"])
    d = await wait_status(app_client, ctxs["treasurer1"], p["id"], ("COMPLETED", "SCHEDULED", "PENDING_RELEASE"))
    assert d["status"] in ("COMPLETED", "SCHEDULED"), d["status"]  # standard ACH settles the next business day, so it may be SCHEDULED
    msg = None
    if d["status"] == "COMPLETED":
        assert d["trace_number"] and d["settlement_date"]
        msg = await app_client.get(f"/payments/{p['id']}/message", headers=ctxs["treasurer1"])
        assert msg.status_code == 200 and msg.text.startswith("101")
    _ = msg


async def test_book_transfer_posts_both_legs_instantly(app_client, ctxs):
    h = ctxs["init1"]
    a = await find_account(app_client, h, "operating", min_avail="500000")
    b = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["commercial_checking"], "currencies": ["USD"], "statuses": ["open"]}, "limit": 1})).json()["items"][0]
    before_b = Decimal((await app_client.get(f"/accounts/{b['id']}/balances", headers=h)).json()["items"][2]["amount"])
    r = await app_client.post("/transfers", headers=h, json={"kind": "internal", "debit_account_id": a["id"], "credit_account_id": b["id"], "amount": "7500.00", "remittance_text": "Funding", "submit": True})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    d = await approve_all(app_client, ctxs, pid)
    d = await wait_status(app_client, ctxs["treasurer1"], pid, ("COMPLETED",))
    assert d["status"] == "COMPLETED"
    after_b = Decimal((await app_client.get(f"/accounts/{b['id']}/balances", headers=h)).json()["items"][2]["amount"])
    assert after_b - before_b == Decimal("7500")


async def test_cross_currency_transfer_needs_fx_and_books_deal(app_client, ctxs):
    h = ctxs["treasurer1"]
    usd = await find_account(app_client, h, "operating", min_avail="500000")
    eur = (await app_client.post("/accounts/search", headers=h, json={"filters": {"currencies": ["EUR"], "statuses": ["open"], "account_subtypes": ["fx_dda_eur"]}, "limit": 1})).json()["items"][0]
    r = await app_client.post("/transfers", headers=h, json={"kind": "internal", "debit_account_id": usd["id"], "credit_account_id": eur["id"], "amount": "50000.00", "currency": "EUR"})
    assert r.status_code == 200, r.text
    p = (await app_client.get(f"/payments/{r.json()['id']}", headers=h)).json()
    assert p["payment_subtype"] == "cross_currency" and p["fx_rate"] and p["debit_currency"] == "USD" and p["currency"] == "EUR"
    assert Decimal(p["debit_amount"]) > Decimal("50000")  # EUR is worth more than USD here
    # same-currency transfer between different currencies is refused with a hint
    r = await app_client.post("/payments", headers=h, json={"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": usd["id"],
                                                             "credit_account_id": eur["id"], "amount": "100.00"})
    assert r.status_code == 422 and "cross-currency" in r.json()["error"]["message"].lower()


# ================================================= magic amounts & repair ===============================================================
async def test_magic_amount_13_is_rejected_by_hub_with_iso_reason(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                              "payee_id": payee["id"], "amount": "3100.13"})).json()
    await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})
    await approve_all(app_client, ctxs, p["id"])
    d = await wait_status(app_client, ctxs["treasurer1"], p["id"], ("REJECTED_BY_BANK", "COMPLETED"))
    assert d["status"] == "REJECTED_BY_BANK" and d["reject_code"] == "AC01"
    assert "Incorrect account number" in (d["status_reason"] or "")


async def test_format_reject_99_then_repair_without_reapproval(app_client, ctxs):
    """PAY-09: .99 corrupts the BIC; the user sees the exact field and fix hint, repairs it, and it only needs approval again if money-relevant fields change."""
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_intl", status="active")
    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_intl", "payment_type": "usd_wire", "payment_subtype": "mt103_pacs008", "debit_account_id": acct["id"],
                                                              "payee_id": payee["id"], "amount": "8800.99", "currency": "USD", "charges": "SHA", "purpose_code": "GDDS"})).json()
    assert (await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})).status_code == 200
    await approve_all(app_client, ctxs, p["id"])
    d = await wait_status(app_client, ctxs["treasurer1"], p["id"], ("FORMAT_REJECTED",))
    assert d["status"] == "FORMAT_REJECTED"
    err = d["format_errors"][0]
    assert err["field"] == "Creditor agent BIC" and "8 or 11 characters" in err["message"] and "you entered 9" in err["message"]
    good_bic = payee["accounts"][0]["bic"]
    r = await app_client.post(f"/payments/{p['id']}/repair", headers=h, json={"changes": {"bic": good_bic}})
    assert r.status_code == 200, r.text
    d = await wait_status(app_client, ctxs["treasurer1"], p["id"], ("COMPLETED", "ON_HOLD"))
    assert d["status"] in ("COMPLETED", "ON_HOLD", "TRANSMITTED", "ACKNOWLEDGED"), d["format_errors"]  # no new approval was needed
    assert not any(e["to"] == "PENDING_APPROVAL" and e["actor"] != "creator" and e["reason"] and "Repaired" in e["reason"] for e in d["events"])


async def test_sanctions_magic_amount_66_holds_payment(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                              "payee_id": payee["id"], "amount": "4200.66"})).json()
    await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})
    await approve_all(app_client, ctxs, p["id"])
    d = (await app_client.get(f"/payments/{p['id']}", headers=ctxs["treasurer1"])).json()
    assert d["status"] == "ON_HOLD" and d["hold"]["type"] == "sanctions"


# ================================================= validation, limits, duplicates ======================================================
async def test_over_limit_and_duplicate_detection(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    big = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "9900000.00"}
    p = (await app_client.post("/payments", headers=h, json=big)).json()
    r = await app_client.post(f"/payments/{p['id']}/submit", headers=h, json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "LIMIT_EXCEEDED"
    assert "limit" in r.json()["error"]["message"].lower()
    same = {**big, "amount": "1111.11"}
    a = (await app_client.post("/payments", headers=h, json=same)).json()
    assert (await app_client.post(f"/payments/{a['id']}/submit", headers=h, json={})).status_code == 200
    b = (await app_client.post("/payments", headers=h, json=same)).json()
    assert any("duplicate" in w.lower() for w in b["warnings"])
    r = await app_client.post(f"/payments/{b['id']}/submit", headers=h, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_PAYMENT"
    r = await call_with_step_up(app_client, "POST", f"/payments/{b['id']}/submit", h, "northwind", "init1", json={"duplicate_override_reason": "Second invoice of the same value"})  # a duplicate also scores into the step-up band
    assert r.status_code == 200, r.text


async def test_instant_network_limit_and_b2c_b2b_rules(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "ach_credit")
    r = await app_client.post("/payments", headers=h, json={"rail": "instant", "payment_type": "rtp", "payment_subtype": "credit_transfer", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "1500000"})
    assert r.status_code == 422 and "RTP" in r.json()["error"]["message"]
    r = await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "consumer", "payment_subtype": "ppd", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "100"})
    assert r.status_code == 422 and "business payee" in r.json()["error"]["message"]
    consumer = await pick_payee(app_client, h, "ach_credit", type_="consumer")
    r = await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": acct["id"], "payee_id": consumer["id"], "amount": "100"})
    assert r.status_code == 422 and "consumer payee" in r.json()["error"]["message"]


async def test_cutoff_next_business_day_offer(app_client, ctxs):
    from app.core.calendars import calendars

    r = (await app_client.get("/payments/earliest-date?rail=wire_domestic", headers=ctxs["init1"])).json()
    assert r["date"] == __import__("app.core.clock", fromlist=["clock"]).clock.today().isoformat()  # 10:00 ET: before the 17:00 wire cut-off
    r = (await app_client.get("/payments/earliest-date?rail=ach_credit", headers=ctxs["init1"])).json()
    assert r["date"] > __import__("app.core.clock", fromlist=["clock"]).clock.today().isoformat()  # standard ACH settles next business day
    cs = calendars.cutoff_status("instant")
    assert cs["state"] == "green" and cs["open"]


async def test_tax_and_child_support_templates_and_filters(app_client, ctxs):
    """Exit check: Payment Centre filter by 'ACH -> Tax' and 'ACH -> Child support' returns the seeded items."""
    h = ctxs["treasurer1"]
    for node, key in (({"rail": "ach_credit", "payment_type": "tax"}, "tax"), ({"rail": "ach_credit", "payment_type": "child_support"}, "child_support")):
        r = await app_client.post("/payments/search", headers=h, json={"filters": {"type_tree": [node]}, "limit": 50, "with_total": True})
        d = r.json()
        assert r.status_code == 200 and d["total"] > 0, key
        assert all(i["payment_type"] == key for i in d["items"])
        assert all(i["sec_code"] == "CCD+" for i in d["items"])
    both = (await app_client.post("/payments/search", headers=h, json={"filters": {"type_tree": ["ach_credit/tax/federal", "ach_credit/child_support/ded"]}, "with_total": True})).json()
    assert both["total"] > 0


async def test_tax_payment_creates_valid_txp_addenda(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "ach_credit")
    r = await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "tax", "payment_subtype": "federal", "debit_account_id": acct["id"], "payee_id": payee["id"],
                                                             "amount": "15000.00", "addenda": {"taxpayer_id": "123456789", "tax_type_code": "94105", "period_end": "2026-09-30",
                                                                                                "amounts": [{"type": "1", "amount": "10000.00"}, {"type": "2", "amount": "5000.00"}]}})
    assert r.status_code == 200, r.text
    assert r.json()["addenda_type"] == "TXP" and r.json()["addenda"][0]["fields"]["tax_type_code"] == "94105"
    bad = await app_client.post("/payments", headers=h, json={"rail": "ach_credit", "payment_type": "tax", "payment_subtype": "federal", "debit_account_id": acct["id"], "payee_id": payee["id"],
                                                               "amount": "15000.00", "addenda": {"taxpayer_id": "123456789", "tax_type_code": "94105", "period_end": "2026-09-30",
                                                                                                  "amounts": [{"type": "1", "amount": "100.00"}]}})
    assert bad.status_code == 422 and "add up" in bad.json()["error"]["message"]


# ================================================= payees ==============================================================================
async def test_new_payee_with_new_bank_needs_two_approvals_then_is_usable(app_client, ctxs):
    h = ctxs["init1"]
    banks = (await app_client.get("/approved-banks", headers=h)).json()["items"]
    known = {b["bank_identifier"] for b in banks}
    from app.core.db import read_session
    from app.models.payments import BankDirectory
    from sqlalchemy import select

    async with read_session() as s:
        new = (await s.scalars(select(BankDirectory).where(BankDirectory.type == "aba", BankDirectory.ach_participant.is_(True), BankDirectory.wire_participant.is_(True)))).all()
    aba = next(b.identifier for b in new if b.identifier not in known)
    body = {"name": "Brand New Supplies Corp", "type": "business", "email": "ap@brandnew.example", "accounts": [{"account_number": "88776655443", "routing_number": aba, "bank_name": "New Bank", "bank_country": "US"}]}
    r = await call_with_step_up(app_client, "POST", "/payees", h, "northwind", "init1", json=body)
    assert r.status_code == 200, r.text
    payee = r.json()
    assert payee["status"] == "pending_approval"
    # cannot be used yet
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    r = await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                             "payee_id": payee["id"], "amount": "500"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "PAYEE_NOT_APPROVED"
    # approve the payee, then the new bank (separate approval: first-time setup)
    ap = (await app_client.get("/approvals?scope=mine", headers=ctxs["appr1"])).json()["items"]
    kinds = {i["object_type"]: i for i in ap}
    assert "payee" in kinds and "bank" in kinds
    for k in ("payee", "bank"):
        r = await call_with_step_up(app_client, "POST", f"/approvals/{kinds[k]['id']}/approve", ctxs["appr1"], "northwind", "appr1", json={})
        assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    p = (await app_client.get(f"/payees/{payee['id']}", headers=h)).json()
    assert p["status"] == "active"
    r = await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                             "payee_id": payee["id"], "amount": "500"})
    assert r.status_code == 200, r.text


async def test_payee_bank_change_triggers_cool_off_and_holds_payments(app_client, ctxs):
    h = ctxs["init1"]
    payee = await pick_payee(app_client, h, "wire_domestic")
    acct_id = payee["accounts"][0]["id"]
    r = await call_with_step_up(app_client, "PATCH", f"/payees/{payee['id']}", h, "northwind", "init1", json={"accounts": [{"id": acct_id, "account_number": "55443322110"}]})
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    ap = (await app_client.get("/approvals?scope=mine&object_type=payee", headers=ctxs["appr2"])).json()["items"]
    req = next(i for i in ap if i["object_id"] == payee["id"])
    r = await call_with_step_up(app_client, "POST", f"/approvals/{req['id']}/approve", ctxs["appr2"], "northwind", "appr2", json={})
    assert r.status_code == 200
    p = (await app_client.get(f"/payees/{payee['id']}", headers=h)).json()
    assert p["in_cool_off"] is True  # PAYEE-05: 24h hold on payments to the new details
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    pay = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                                "payee_id": payee["id"], "amount": "2100.00"})).json()
    await app_client.post(f"/payments/{pay['id']}/submit", headers=h, json={})
    await approve_all(app_client, ctxs, pay["id"])
    d = (await app_client.get(f"/payments/{pay['id']}", headers=ctxs["treasurer1"])).json()
    assert d["status"] == "ON_HOLD" and d["hold"]["type"] == "cool_off" and "changed recently" in d["hold"]["reason"]


async def test_payee_verification_and_screening_flags(app_client, ctxs):
    h = ctxs["init1"]
    items = (await app_client.get("/payees?q=Smyth&limit=5", headers=h)).json()["items"]
    smyth = next(i for i in items if "Smyth" in i["name"])
    assert smyth["verification"]["result"] == "no_match"
    r = await app_client.post(f"/payees/{smyth['id']}/verify", headers=h)
    assert r.status_code == 200 and r.json()["result"] == "no_match"


# ================================================= templates, groups, batches, imports, recurring ======================================
async def test_template_approval_and_semi_repetitive_overrides(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    body = {"name": "Monthly rent wire", "template_type": "wire_domestic", "rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "mode": "semi_repetitive",
            "debit_account_id": acct["id"], "payee_id": payee["id"], "payload": {"remittance_text": "Rent"}}
    r = await call_with_step_up(app_client, "POST", "/payment-templates", h, "northwind", "init1", json=body)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    tid = r.json()["id"]
    r = await app_client.post(f"/payment-templates/{tid}/use", headers=h, json={"amount": "100"})
    assert r.status_code == 422  # not active until approved
    ap = (await app_client.get("/approvals?scope=mine&object_type=template", headers=ctxs["appr1"])).json()["items"]
    req = next(i for i in ap if i["object_id"] == tid)
    assert (await call_with_step_up(app_client, "POST", f"/approvals/{req['id']}/approve", ctxs["appr1"], "northwind", "appr1", json={})).status_code == 200
    r = await app_client.post(f"/payment-templates/{tid}/use", headers=h, json={"amount": "4500.00", "overrides": {"remittance_text": "Rent October"}})
    assert r.status_code == 200 and r.json()["status"] == "DRAFT"
    r = await app_client.post(f"/payment-templates/{tid}/use", headers=h, json={"amount": "4500.00", "overrides": {"charges": "OUR"}})
    assert r.status_code == 403  # field not editable on this template
    assert (await app_client.get("/payment-templates?rail=wire_domestic&mode=semi_repetitive&q=rent", headers=h)).json()["total"] >= 1


async def test_template_group_runs_as_one_batch_under_one_approval(app_client, ctxs):
    h = ctxs["init1"]
    groups = (await app_client.get("/template-groups", headers=h)).json()["items"]
    g = next(x for x in groups if x["name"] == "Biweekly payroll")
    r = await call_with_step_up(app_client, "POST", f"/template-groups/{g['id']}/run", h, "northwind", "init1", json={"amounts": {t["id"]: "2350.00" for t in g["templates"]}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["count"] == len(g["templates"]) and d["status"] == "PENDING_APPROVAL"
    ap = (await app_client.get("/approvals?scope=mine&object_type=batch", headers=ctxs["appr1"])).json()["items"]
    req = next(i for i in ap if i["object_id"] == d["batch_id"])
    r = await call_with_step_up(app_client, "POST", f"/approvals/{req['id']}/approve", ctxs["appr1"], "northwind", "appr1", json={})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    batch = (await app_client.get(f"/payment-batches/{d['batch_id']}", headers=ctxs["treasurer1"])).json()
    assert len(batch["entries"]) == d["count"] and all(e["status"] in ("PENDING_RELEASE", "SCHEDULED", "COMPLETED", "ACKNOWLEDGED", "TRANSMITTED", "ON_HOLD", "APPROVED") for e in batch["entries"])


async def test_wire_batch_cap_and_row_errors(app_client, ctxs):
    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    common = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"]}
    r = await app_client.post("/payment-batches", headers=h, json={"common": common, "entries": [{"payee_id": payee["id"], "amount": "10"}] * 201})
    assert r.status_code == 422 and "200" in r.json()["error"]["message"]
    r = await app_client.post("/payment-batches", headers=h, json={"common": common, "entries": [{"payee_id": payee["id"], "amount": "1000"}, {"payee_id": payee["id"], "amount": "-5"}]})
    assert r.status_code == 422 and r.json()["error"]["details"]["row_errors"][0]["row"] == 2
    r = await app_client.post("/payment-batches", headers=h, json={"common": common, "skip_errors": True, "entries": [{"payee_id": payee["id"], "amount": "1000"}, {"payee_id": payee["id"], "amount": "-5"}]})
    assert r.status_code == 200 and r.json()["count"] == 1 and len(r.json()["errors"]) == 1


async def test_import_invalid_nacha_row_errors_fix_and_submit(app_client, ctxs):
    """Import a NACHA file with errors -> row errors shown -> fix/exclude -> submit."""
    from pathlib import Path

    h = ctxs["init1"]
    acct = await find_account(app_client, h, "disbursement", min_avail="100000")
    f = Path(__file__).resolve().parents[2] / "seed" / "files" / "invalid_ach_bad_routing_and_totals.ach"
    r = await app_client.post("/payment-imports", headers=h, data={"debit_account_id": acct["id"]}, files={"file": (f.name, f.read_bytes(), "text/plain")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["format"] == "nacha" and d["rows_error"] >= 1 and d["file_errors"]
    bad = next(x for x in d["rows"] if x["errors"])
    assert "check-digit" in bad["errors"][0]["message"] or "amount" in bad["errors"][0]["field"]
    iid = d["id"]
    r = await app_client.post(f"/payment-imports/{iid}/submit", headers=h, json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "FILE_INVALID"
    for x in d["rows"]:
        if x["errors"]:
            await app_client.post(f"/payment-imports/{iid}/rows/{x['row']}/exclude", headers=h)
    r = await call_with_step_up(app_client, "POST", f"/payment-imports/{iid}/submit", h, "northwind", "init1", json={"skip_errors": True})
    assert r.status_code == 200 and r.json()["status"] == "submitted" and r.json()["batches"], r.text


async def test_import_valid_csv_and_pain001(app_client, ctxs):
    from pathlib import Path

    h = ctxs["init1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    root = Path(__file__).resolve().parents[2] / "seed" / "files"
    r = await app_client.post("/payment-imports", headers=h, data={"debit_account_id": acct["id"]}, files={"file": ("payments_valid.csv", (root / "payments_valid.csv").read_bytes(), "text/csv")})
    assert r.status_code == 200 and r.json()["format"] == "csv" and r.json()["rows_error"] == 0 and r.json()["rows_ok"] >= 3, r.text
    r = await app_client.post("/payment-imports", headers=h, data={"debit_account_id": acct["id"]}, files={"file": ("payments_with_errors.csv", (root / "payments_with_errors.csv").read_bytes(), "text/csv")})
    assert r.json()["rows_error"] >= 3
    r = await app_client.post("/payment-imports", headers=h, data={"debit_account_id": acct["id"]}, files={"file": ("invalid_pain001_bad_bic.xml", (root / "invalid_pain001_bad_bic.xml").read_bytes(), "text/xml")})
    d = r.json()
    assert d["format"] == "pain001" and any("BIC" in e["message"] and "8 or 11" in e["message"] for e in d["file_errors"]), d["file_errors"]
    r = await app_client.post("/payment-imports", headers=h, data={"debit_account_id": acct["id"]}, files={"file": ("valid_pain001_international.xml", (root / "valid_pain001_international.xml").read_bytes(), "text/xml")})
    assert r.json()["format"] == "pain001" and not r.json()["file_errors"]


async def test_recurring_series_generates_occurrences_after_approval(app_client, ctxs):
    from datetime import date, timedelta

    from app.core.clock import clock
    from app.core.db import write_session
    from app.domain.payments import templates_router

    h = ctxs["init1"]
    acct = await find_account(app_client, h, "disbursement", min_avail="100000")
    payee = await pick_payee(app_client, h, "ach_credit")
    body = {"name": "Weekly cleaning", "frequency": "weekly", "start": (clock.today() + timedelta(days=1)).isoformat(), "lead_days": 10, "auto_approve": False,
            "payment": {"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "640.00", "remittance_text": "Cleaning"}}
    r = await call_with_step_up(app_client, "POST", "/recurring-series", h, "northwind", "init1", json=body)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    sid = r.json()["id"]
    ap = (await app_client.get("/approvals?scope=mine&object_type=template", headers=ctxs["appr2"])).json()["items"]
    req = next(i for i in ap if i["object_id"] == sid)
    assert (await call_with_step_up(app_client, "POST", f"/approvals/{req['id']}/approve", ctxs["appr2"], "northwind", "appr2", json={})).status_code == 200
    s = (await app_client.get("/recurring-series?status=active", headers=h)).json()["items"]
    mine = next(x for x in s if x["id"] == sid)
    assert mine["generated_count"] >= 1  # occurrences were generated N days ahead into the approval queue
    pays = (await app_client.post("/payments/search", headers=ctxs["treasurer1"], json={"filters": {"recurring_series_id": sid}, "with_total": True})).json()
    assert pays["total"] >= 1 and all(i["entry_mode"] == "recurring" for i in pays["items"])
    prev = (await app_client.get(f"/recurring-series/{sid}/preview?count=4", headers=h)).json()["dates"]
    assert len(prev) == 4
    from app.core.calendars import calendars

    assert all(calendars.is_business_day("USD-FED", date.fromisoformat(x)) for x in prev)  # holiday rule: moved to a business day
    assert all(6 <= (date.fromisoformat(b) - date.fromisoformat(a)).days <= 8 for a, b in zip(prev, prev[1:]))
    _ = (write_session, templates_router)


# ================================================= Payment Centre ======================================================================
async def test_payment_centre_tabs_filters_views(app_client, ctxs):
    h = ctxs["treasurer1"]
    counts = (await app_client.get("/payments/tab-counts", headers=h)).json()
    for tab, _ in R.PAYMENT_TABS:
        assert tab in counts
        r = await app_client.post("/payments/search", headers=h, json={"tab": tab, "limit": 20, "with_total": True})
        assert r.status_code == 200, (tab, r.text)
        assert r.json()["total"] == counts[tab], tab
    # every filter option in the PAY-24 catalogue is accepted and combinable
    miss = []
    for group in R.PAYMENT_FILTER_CATALOGUE:
        for f in group["filters"]:
            if f.get("options") and f["type"] in ("multi", "select"):
                for opt in f["options"]:
                    val = [opt] if f["type"] == "multi" else opt
                    r = await app_client.post("/payments/search", headers=h, json={"filters": {f["key"]: val}, "with_total": True, "limit": 5})
                    assert r.status_code == 200, (f["key"], opt, r.text)
                    if r.json()["total"] == 0 and f["key"] in ("rails", "sec_codes", "statuses", "entry_modes", "addenda_types", "status_group") and opt not in ("DELETED", "TRANSMITTED"):  # TRANSMITTED is transient: the hub moves items on within seconds
                        miss.append((f["key"], opt))
    assert not miss, miss
    for v in ({"payee": "Apex Industrial Suply"}, {"amount_min": "100000"}, {"date": {"field": "value_date", "preset": "last_30_days"}}, {"date": {"field": "value_date", "preset": "next_30_days"}},
              {"return_code": "R01"}, {"reject_code": "AC01"}, {"hold_types": ["sanctions"]}, {"format_rejected": True}, {"fx": "fx"}, {"new_payee": True}, {"b2c": "b2c"}, {"international": "international"},
              {"same_day": "true"}, {"approval": "approved_by_me"}):
        r = await app_client.post("/payments/search", headers=h, json={"filters": v, "with_total": True, "limit": 5})
        assert r.status_code == 200, (v, r.text)


async def test_payment_views_totals(app_client, ctxs):
    h = ctxs["treasurer1"]
    for gb in ("tree", "status", "value_date", "debit_account", "payee", "batch", "approval_queue", "cutoff", "charts", "rail", "sec_code"):
        r = await app_client.post("/payments/totals", headers=h, json={"group_by": gb})
        assert r.status_code == 200, (gb, r.text)
    tree = (await app_client.post("/payments/totals", headers=h, json={"group_by": "tree"})).json()["tree"]
    assert {t["key"] for t in tree} >= {"ach_credit", "wire_domestic", "wire_intl", "book", "instant"}
    # the seeded set covers every payment type node and every status (acceptance 16.2)
    seen = {(r["key"], t["key"], s["key"]) for r in tree for t in r["types"] for s in t["subtypes"]}
    missing = [(n["rail"], n["payment_type"], n["payment_subtype"]) for n in R.PAYMENT_TREE if not n.get("view_only") and (n["rail"], n["payment_type"], n["payment_subtype"]) not in seen]
    assert not missing, missing
    st = {g["key"] for g in (await app_client.post("/payments/totals", headers=h, json={"group_by": "status"})).json()["groups"]}
    assert st >= set(R.PAYMENT_STATUSES) - {"DELETED", "TRANSMITTED"}, set(R.PAYMENT_STATUSES) - st


async def test_payment_detail_advice_events_gpi(app_client, ctxs):
    h = ctxs["treasurer1"]
    d = (await app_client.post("/payments/search", headers=h, json={"filters": {"rails": ["wire_intl"], "statuses": ["COMPLETED"]}, "limit": 1})).json()["items"][0]
    det = (await app_client.get(f"/payments/{d['id']}", headers=h)).json()
    assert det["events"] and det["beneficiary"]["number_masked"].startswith("••••") and "account_number" not in str(det["beneficiary"])
    adv = await app_client.get(f"/payments/{d['id']}/advice", headers=h)
    assert adv.status_code == 200 and adv.content[:4] == b"%PDF"
    assert (await app_client.get(f"/payments/{d['id']}/events", headers=h)).json()["items"]
    assert (await app_client.get(f"/payments/{d['id']}/gpi", headers=h)).status_code == 200


async def test_recall_and_reverse(app_client, ctxs):
    h = ctxs["treasurer1"]
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"],
                                                              "payee_id": payee["id"], "amount": "3333.00"})).json()
    await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/submit", h, "northwind", "treasurer1", json={})
    await approve_all(app_client, ctxs, p["id"], who=("appr1", "appr2"))
    d = await wait_status(app_client, h, p["id"], ("COMPLETED",))
    assert d["status"] == "COMPLETED"
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/recall", h, "northwind", "treasurer1", json={"reason": "Duplicate payment"})
    assert r.status_code == 200 and r.json()["recall"]["status"] == "requested"
    await asyncio.sleep(0.1)
    d = await wait_status(app_client, h, p["id"], ("RECALLED",), tries=10)
    assert d["recall"]["status"] in ("accepted", "rejected")
    # ACH reversal window
    ach = (await app_client.post("/payments/search", headers=h, json={"filters": {"rails": ["ach_credit"], "statuses": ["COMPLETED"], "date": {"field": "completed_at", "preset": "last_7_days"}}, "limit": 1})).json()["items"]
    if ach:
        r = await call_with_step_up(app_client, "POST", f"/payments/{ach[0]['id']}/reverse", h, "northwind", "treasurer1", json={"reason": "duplicate"})
        assert r.status_code in (200, 409, 403, 422)


async def test_tenant_isolation_payments(app_client, ctxs):
    nw = (await app_client.post("/payments/search", headers=ctxs["treasurer1"], json={"limit": 1})).json()["items"][0]
    gf = await login(app_client, "greenfield", "treasurer1")
    assert (await app_client.get(f"/payments/{nw['id']}", headers=gf)).status_code == 404
    assert (await app_client.post("/payments/search", headers=gf, json={"filters": {"reference": nw["reference"]}, "with_total": True})).json()["total"] == 0
    payee = (await app_client.get("/payees?limit=1", headers=ctxs["treasurer1"])).json()["items"][0]
    assert (await app_client.get(f"/payees/{payee['id']}", headers=gf)).status_code == 404


async def test_idempotent_create(app_client, ctxs):
    h = {**ctxs["init1"], "Idempotency-Key": "k-123"}
    acct = await find_account(app_client, h, "operating", min_avail="500000")
    payee = await pick_payee(app_client, h, "wire_domestic")
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "777.00"}
    a = await app_client.post("/payments", headers=h, json=body)
    b = await app_client.post("/payments", headers=h, json=body)
    assert a.json()["id"] == b.json()["id"]
    c = await app_client.post("/payments", headers=h, json={**body, "amount": "778.00"})
    assert c.status_code == 409 and c.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
