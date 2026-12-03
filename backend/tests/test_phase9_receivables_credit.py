"""Phase 9b: lockbox, RDC, virtual accounts, matching, loans, cards (REC-*, LOAN-*, CARD-*)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_lockbox_batches_items_images_decision_export(app_client, h):
    b = (await app_client.get("/lockbox/batches?exceptions_only=true", headers=h)).json()
    assert b["items"], "seeded exception batches"
    bid = b["items"][0]["id"]
    d = (await app_client.get(f"/lockbox/batches/{bid}", headers=h)).json()
    assert d["items"]
    exc = next(i for i in d["items"] if i["remittance_status"] != "matched" and i["decision"] is None)
    img = await app_client.get(f"/lockbox/items/{exc['id']}/image?kind=front", headers=h)
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    assert (await app_client.get(f"/lockbox/items/{exc['id']}/image?kind=remittance", headers=h)).status_code == 200
    assert (await app_client.post(f"/lockbox/items/{exc['id']}/decision", headers=h, json={"decision": "reject"})).status_code == 422
    r = await app_client.post(f"/lockbox/items/{exc['id']}/decision", headers=h, json={"decision": "apply", "note": "Apply to oldest"})
    assert r.status_code == 200 and r.json()["decision"] == "apply"
    assert (await app_client.post(f"/lockbox/items/{exc['id']}/decision", headers=h, json={"decision": "apply"})).status_code == 409
    csv = await app_client.get(f"/lockbox/export?batch_id={bid}&format=csv", headers=h)
    assert csv.status_code == 200 and "remittance_status" in csv.text
    bai = await app_client.get(f"/lockbox/export?batch_id={bid}&format=bai2", headers=h)
    assert bai.text.startswith("02,") and "\n98," in bai.text


async def test_rdc_limits_duplicates_and_car_lar(app_client, h):
    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"]}, "limit": 1})).json()["items"][0]["id"]
    lim = (await app_client.get("/rdc/limits", headers=h)).json()
    assert Decimal(lim["daily_limit"]) > 0
    r = await app_client.post("/rdc/deposits", headers=h, json={"account_id": acct, "items": [{"check_number": "7001", "amount": "1200.00", "car_amount": "1200.00", "lar_amount": "1200.00"},
                                                                                                {"check_number": "7002", "amount": "800.00", "car_amount": "800.00", "lar_amount": "880.00"}]})
    assert r.status_code == 200, r.text
    assert r.json()["needs_review"] == 1 and r.json()["status"] == "review"
    dup = await app_client.post("/rdc/deposits", headers=h, json={"account_id": acct, "items": [{"check_number": "7001", "amount": "1200.00"}]})
    assert dup.json()["duplicates"] == 1 and dup.json()["status"] == "rejected"
    over = await app_client.post("/rdc/deposits", headers=h, json={"account_id": acct, "items": [{"check_number": "7100", "amount": "60000.00"}]})
    assert over.status_code == 422 and over.json()["error"]["code"] == "LIMIT_EXCEEDED"
    assert (await app_client.post("/rdc/deposits", headers=h, json={"account_id": acct, "items": [{"check_number": "7101", "amount": "-5"}]})).status_code == 422
    det = (await app_client.get(f"/rdc/deposits/{r.json()['id']}", headers=h)).json()
    assert any(i["car_lar_mismatch"] for i in det["items"])
    assert (await app_client.get("/rdc/deposits", headers=h)).json()["items"]


async def test_virtual_accounts_receive_and_reconcile(app_client, h):
    parent = (await app_client.get("/virtual-accounts", headers=h)).json()["items"][0]
    r = await app_client.post("/virtual-accounts", headers=h, json={"parent_account_id": parent["parent_account_id"], "name": "Acme Corp receivables", "reference": "ACME-1"})
    assert r.status_code == 200
    v = r.json()
    rc = await app_client.post(f"/virtual-accounts/{v['id']}/receive", headers=h, json={"amount": "2500.00", "payer": "Acme Corp"})
    assert rc.status_code == 200 and rc.json()["balance"] == "2500.0000" or Decimal(rc.json()["balance"]) == Decimal("2500")
    rec = (await app_client.get(f"/virtual-accounts/reconciliation?parent_account_id={v['parent_account_id']}", headers=h)).json()["items"]
    me = next(x for x in rec if x["id"] == v["id"])
    assert me["credits"] == 1 and Decimal(me["ledger_credits"]) == Decimal("2500")
    assert (await app_client.post(f"/virtual-accounts/{v['id']}/receive", headers=h, json={"amount": "0"})).status_code == 422
    assert (await app_client.post(f"/virtual-accounts/{v['id']}/close", headers=h)).json()["status"] == "closed"
    assert (await app_client.post(f"/virtual-accounts/{v['id']}/receive", headers=h, json={"amount": "5"})).status_code == 409


async def test_incoming_payments_and_invoice_matching(app_client, h):
    inc = (await app_client.post("/incoming-payments/search", headers=h, json={"limit": 20})).json()
    assert inc["total"] > 0 and all(i["dc"] == "C" for i in inc["items"])
    csv = "invoice_number,customer_name,amount,due_date\nTST-1001,Zenith Retail,4321.00,2026-10-20\nTST-1002,Zenith Retail,99.00,2026-10-21\nTST-1001,Dup,1,2026-10-20\nTST-1003,Bad,abc,2026-10-20\n"
    up = (await app_client.post("/receivables/invoices/upload", headers=h, files={"file": ("inv.csv", csv, "text/csv")})).json()
    assert up["created"] == 2 and len(up["errors"]) == 2
    # a receipt that references the invoice, with the right amount and payer, auto-matches
    from app.core.db import write_session
    from app.simulators import core_banking

    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"]}, "limit": 1})).json()["items"][0]["id"]
    async with write_session() as s:
        t = await core_banking.post(s, account_id=acct, dc="C", amount=Decimal("4321.00"), rail="ach", bai_code="165", description="ACH CREDIT ZENITH RETAIL", counterparty_name="Zenith Retail", remittance_text="PAYMENT FOR TST-1001",
                                    notify=False)
        tid = t.id
    r = (await app_client.post("/receivables/match/run", headers=h)).json()
    assert r["matched"] >= 1
    ms = (await app_client.get("/receivables/matches?status=matched", headers=h)).json()["items"]
    assert any(m["invoice_number"] == "TST-1001" and m["confidence"] >= 90 for m in ms)
    inv = (await app_client.get("/receivables/invoices?q=TST-1001", headers=h)).json()["items"][0]
    assert inv["status"] == "paid"
    # manual match for the other invoice
    inv2 = (await app_client.get("/receivables/invoices?q=TST-1002", headers=h)).json()["items"][0]
    un = (await app_client.get("/receivables/unmatched", headers=h)).json()["items"]
    assert un
    r = await app_client.post("/receivables/matches", headers=h, json={"transaction_id": un[0]["id"], "invoice_id": inv2["id"]})
    assert r.status_code == 200 and r.json()["method"] == "manual"
    assert (await app_client.post("/receivables/matches", headers=h, json={"transaction_id": tid, "invoice_id": inv["id"]})).status_code == 409
    assert "TST-1001" in (await app_client.get("/receivables/export", headers=h)).text


async def test_loans_detail_drawdown_and_payment(app_client, h):
    ls = (await app_client.get("/loans", headers=h)).json()
    assert ls["items"] and Decimal(ls["totals"]["principal"]) > 0
    rev = next(l for l in ls["items"] if l["loan_type"] == "revolver")
    term = next(l for l in ls["items"] if l["loan_type"] == "term")
    d = (await app_client.get(f"/loans/{term['id']}", headers=h)).json()
    assert len(d["schedule"]) == 60
    assert (await app_client.get(f"/loans/{term['id']}/schedule.csv", headers=h)).text.startswith("seq,")
    assert (await app_client.get(f"/loans/{rev['id']}/schedule.csv", headers=h)).status_code == 422
    dep = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"], "authority": "pay"}, "limit": 1})).json()["items"][0]
    too_much = str(Decimal(rev["available_credit"]) + 1)
    assert (await app_client.post(f"/loans/{rev['id']}/drawdown", headers=h, json={"to_account_id": dep["id"], "amount": too_much})).status_code == 422
    assert (await app_client.post(f"/loans/{term['id']}/drawdown", headers=h, json={"to_account_id": dep["id"], "amount": "1000"})).status_code == 422
    r = await app_client.post(f"/loans/{rev['id']}/drawdown", headers=h, json={"to_account_id": dep["id"], "amount": "25000.00"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "DRAFT"
    p = await app_client.post(f"/loans/{term['id']}/payment", headers=h, json={"from_account_id": dep["id"], "amount": "5000.00", "split": "principal", "recurring": {"frequency": "monthly"}})
    assert p.status_code == 200 and p.json()["recurring_id"], p.text
    assert (await app_client.get("/letters-of-credit", headers=h)).json()["items"]


async def test_cards_lifecycle_limits_virtual_and_payment(app_client, h):
    ht = h
    h = await login(app_client, "northwind", "card1")  # Card Administrator
    ov = (await app_client.get("/cards/overview", headers=h)).json()
    assert ov["programs"] and ov["cards_by_status"]
    cs = (await app_client.get("/cards?status=active", headers=h)).json()["items"]
    c = cs[0]
    assert (await app_client.post(f"/cards/{c['id']}/action", headers=h, json={"action": "unsuspend"})).status_code == 409
    assert (await app_client.post(f"/cards/{c['id']}/action", headers=h, json={"action": "suspend"})).json()["status"] == "suspended"
    assert (await app_client.post(f"/cards/{c['id']}/action", headers=h, json={"action": "unsuspend"})).json()["status"] == "active"
    r = await app_client.post("/cards", headers=h, json={"holder_name": "New Hire", "credit_limit": "7500", "mcc_blocks": ["7995"]})
    assert r.status_code == 200 and r.json()["status"] == "pending_issue" and r.json()["service_request"].startswith("SR-")
    assert (await app_client.post("/cards", headers=h, json={"holder_name": "X Y", "credit_limit": "9999999"})).status_code == 422
    lim = await app_client.post(f"/cards/{c['id']}/limit", headers=h, json={"credit_limit": "40000"})
    assert lim.status_code == 200 and lim.json()["approval_request_id"]
    now = next(x for x in (await app_client.get("/cards", headers=h)).json()["items"] if x["id"] == c["id"])
    assert Decimal(now["credit_limit"]) == Decimal("40000") or Decimal(now["pending_limit"]) == Decimal("40000")  # applied at once when no approval rule matches, otherwise pending
    t = (await app_client.post("/card-transactions/search", headers=h, json={"card_id": c["id"], "limit": 5})).json()
    assert t["total"] > 0
    assert (await app_client.post(f"/card-transactions/{t['items'][0]['id']}/flag", headers=h)).json()["flagged"] is not None
    vr = await app_client.post("/cards/virtual", headers=h, json={"supplier": "Printer Supplies Inc", "amount": "1800"}); assert vr.status_code == 200, vr.text; v = vr.json()
    assert len(v["number"].replace(" ", "")) == 16 and v["single_use"] and v["cvv"]
    assert (await app_client.post("/cards/virtual", headers=h, json={"supplier": "Big", "amount": "99999999"})).status_code == 422
    dep = (await app_client.post("/accounts/search", headers=ht, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"], "authority": "pay"}, "limit": 1})).json()["items"][0]
    p = await app_client.post("/cards/pay-balance", headers=h, json={"from_account_id": dep["id"], "amount": "1500.00"})
    assert p.status_code == 200 and p.json()["reference"].startswith("PAY-"), p.text
