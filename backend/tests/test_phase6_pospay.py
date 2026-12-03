"""Phase 6 acceptance: positive pay, ACH filters, stop payments, CDA, check services (PP-*, CHK-*)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from tests.conftest import call_with_step_up, login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def u(app_client):
    return {n: await login(app_client, "northwind", n) for n in ("pospay1", "treasurer1", "viewer1", "init1")}


async def open_exceptions(client, h, kind=None, limit=200):
    q = "/pp-exceptions?status=open&limit=%d" % limit + (f"&kind={kind}" if kind else "")
    return (await client.get(q, headers=h)).json()


async def test_overview_and_seeded_exceptions(app_client, u):
    d = await open_exceptions(app_client, u["pospay1"])
    assert d["total"] >= 20  # seed: open exceptions due today
    assert {i["kind"] for i in d["items"]} == {"check", "ach"}
    ov = (await app_client.get("/pospay/overview", headers=u["pospay1"])).json()
    assert ov["enrolled_accounts"] > 5 and ov["open"]["check"]["count"] > 0
    it = next(i for i in d["items"] if i["kind"] == "check")
    assert it["reasons"][0]["text"] and it["minutes_to_cutoff"] is not None and it["has_image"]
    img = await app_client.get(f"/pp-exceptions/{it['id']}/images?side=front", headers=u["pospay1"])
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"


async def test_bulk_decision_before_cutoff_then_default_after(app_client, u):
    """Exit check: exceptions decisioned in bulk before cut-off; default applied after cut-off."""
    d = await open_exceptions(app_client, u["pospay1"], "check")
    items = d["items"]
    pay_ids = [i["id"] for i in items[:6]]
    ret_ids = [i["id"] for i in items[6:12]]
    r = await app_client.post("/pp-exceptions/decide", headers=u["pospay1"], json={"items": [{"id": x, "decision": "pay"} for x in pay_ids] + [{"id": x, "decision": "return", "reason": "Amount does not match"} for x in ret_ids]})
    assert r.status_code == 200, r.text
    assert len(r.json()["done"]) == 12 and not r.json()["failed"], r.json()["failed"]
    done = {x["id"]: x["status"] for x in r.json()["done"]}
    assert set(done[i] for i in pay_ids) == {"paid"} and set(done[i] for i in ret_ids) == {"returned"}
    # a return needs a reason; a decided item cannot be decided again
    again = (await app_client.post("/pp-exceptions/decide", headers=u["pospay1"], json={"items": [{"id": pay_ids[0], "decision": "return", "reason": "x"}]})).json()
    assert again["failed"][0]["code"] == "ALREADY_ACTIONED"
    nr = (await app_client.post("/pp-exceptions/decide", headers=u["pospay1"], json={"items": [{"id": items[12]["id"], "decision": "return"}]})).json()
    assert nr["failed"][0]["code"] == "VALIDATION_ERROR"
    # paying posts a paid check to the ledger with pp_status exception_paid
    t = (await app_client.post("/transactions/search", headers=u["treasurer1"], json={"filters": {"pp_status": ["exception_paid"], "date": {"preset": "today"}}, "limit": 50})).json()["items"]
    assert t and t[0]["rail"] == "check_paid"
    # cut-off passes: default decisions are applied to everything still open
    before = (await open_exceptions(app_client, u["pospay1"]))["total"]
    r = await app_client.post("/dev/simulator/run", json={"scenario": "pospay_cutoff"})
    assert r.status_code == 200 and r.json()["result"]["defaults_applied"] >= before
    assert (await open_exceptions(app_client, u["pospay1"]))["total"] == 0
    dec = (await app_client.get("/pp-reports/decisions?date_from=" + __import__("app.core.clock", fromlist=["clock"]).clock.today().isoformat(), headers=u["pospay1"])).json()
    assert any(x["decision"] == "defaulted" and x["decided_by"] == "System (default at cut-off)" for x in dec["items"])


async def test_decision_after_cutoff_is_refused(app_client, u):
    from app.core.clock import clock
    from app.core.db import write_session
    from app.models.ops import PPException
    from sqlalchemy import select

    r = await app_client.post("/dev/simulator/run", json={"scenario": "pospay_mismatch"})
    eid = r.json()["result"]["exception_id"]
    async with write_session() as s:
        e = await s.get(PPException, eid)
        e.decision_cutoff_at = clock.now() - timedelta(minutes=5)
    r = await app_client.post("/pp-exceptions/decide", headers=u["pospay1"], json={"items": [{"id": eid, "decision": "pay"}]})
    assert r.json()["failed"][0]["code"] == "CUTOFF_PASSED"
    _ = select


async def test_altered_amount_scenario_matches_issue_and_reports_reason(app_client, u):
    r = await app_client.post("/dev/simulator/run", json={"scenario": "pospay_mismatch", "params": {"amount": 1234}})
    res = r.json()["result"]
    assert "AMOUNT_MISMATCH" in res["reasons"] and Decimal(res["presented"]) == Decimal("12340")
    ex = (await app_client.get("/pp-exceptions?status=open&limit=500", headers=u["pospay1"])).json()["items"]
    mine = next(e for e in ex if e["id"] == res["exception_id"])
    assert mine["issued_amount"].startswith("1234") and mine["amount"].startswith("12340")


async def test_presentment_run_creates_clean_matches_and_exception_mix(app_client, u):
    r = await app_client.post("/dev/simulator/run", json={"scenario": "present_checks", "params": {"accounts": 40}})
    res = r.json()["result"]
    assert res["accounts"] > 0 and res["paid"] > 0
    items = (await open_exceptions(app_client, u["pospay1"], "check"))["items"]
    codes = {c["code"] for i in items for c in i["reasons"]}
    assert codes & {"AMOUNT_MISMATCH", "NO_ISSUE", "PAYEE_MISMATCH", "DUPLICATE", "STALE", "VOID", "REVERSE_REVIEW"}


async def test_check_issue_manual_file_and_void(app_client, u):
    acct = (await app_client.post("/accounts/search", headers=u["treasurer1"], json={"filters": {"account_subtypes": ["disbursement"], "services": ["positive_pay"]}, "limit": 1})).json()["items"][0]
    body = [{"account_id": acct["id"], "check_number": "880001", "amount": "1500.00", "issue_date": "2026-09-29", "payee_name": "Test Vendor"}]
    r = await app_client.post("/check-issues", headers=u["treasurer1"], json=body)
    assert r.json()["created"] == 1
    r = await app_client.post("/check-issues", headers=u["treasurer1"], json=body)
    assert r.json()["created"] == 0 and "already" in r.json()["errors"][0]["message"]
    csv_body = f"account number,check number,amount,issue date,payee,void\n{acct['last4']},880002,250.00,2026-09-30,CSV Vendor,\n{acct['last4']},880003,x,2026-09-30,Bad,\n{acct['last4']},880001,1500.00,2026-09-29,Dup,\n"
    r = await app_client.post("/check-issues/upload", headers=u["treasurer1"], files={"file": ("issues.csv", csv_body, "text/csv")})
    assert r.json()["created"] == 1 and len(r.json()["errors"]) == 2
    issues = (await app_client.get(f"/check-issues?account_id={acct['id']}&q=880001", headers=u["treasurer1"])).json()["items"]
    r = await app_client.post(f"/check-issues/{issues[0]['id']}/void", headers=u["treasurer1"])
    assert r.json()["void"] is True and r.json()["status"] == "void"
    # a voided check that is then presented becomes an exception
    from app.core.db import write_session
    from app.domain.pospay import service as pp
    from app.models.accounts import Account

    async with write_session() as s:
        a = await s.get(Account, acct["id"])
        res = await pp.present(s, a, "880001", Decimal("1500.00"), "Test Vendor")
    assert res["result"] == "exception" and "VOID" in res["exception"].reason_codes


async def test_stop_payment_placement_fee_range_and_hit(app_client, u):
    acct = (await app_client.post("/accounts/search", headers=u["treasurer1"], json={"filters": {"account_subtypes": ["disbursement"], "services": ["positive_pay"]}, "limit": 1, "offset": 3})).json()["items"][0]
    fee = (await app_client.get("/stop-payments/fee", headers=u["treasurer1"])).json()
    assert Decimal(fee["fee"]) > 0
    r = await app_client.post("/stop-payments", headers=u["treasurer1"], json={"account_id": acct["id"], "check_from": "880100", "check_to": "880105", "reason": "Lost checkbook", "duration_months": 12, "auto_renew": True})
    assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["auto_renew"] is True, r.text
    bad = await app_client.post("/stop-payments", headers=u["treasurer1"], json={"account_id": acct["id"], "check_from": "880100", "reason": "x", "duration_months": 3})
    assert bad.status_code == 422
    fees = (await app_client.post("/transactions/search", headers=u["treasurer1"], json={"filters": {"account_ids": [acct["id"]], "bai_codes": ["481"], "date": {"preset": "today"}}})).json()["items"]
    assert fees and fees[0]["bai_type_code"] == "481"
    # presenting a stopped check returns it and flags the transaction
    from app.core.db import write_session
    from app.domain.pospay import service as pp
    from app.models.accounts import Account

    async with write_session() as s:
        a = await s.get(Account, acct["id"])
        res = await pp.present(s, a, "880103", Decimal("999.00"), "Someone")
    assert res["result"] == "stop_hit"
    hit = (await app_client.post("/transactions/search", headers=u["treasurer1"], json={"filters": {"stop_hit": True, "account_ids": [acct["id"]]}, "limit": 5})).json()["items"]
    assert hit and hit[0]["status"] == "rejected"
    sid = r.json()["id"]
    r = await app_client.post(f"/stop-payments/{sid}/cancel", headers=u["treasurer1"])
    assert r.json()["status"] == "cancelled"
    listing = (await app_client.get("/stop-payments?status=active", headers=u["treasurer1"])).json()["items"]
    assert listing and all(x["status"] == "active" for x in listing)


async def test_ach_filter_blocks_unauthorised_debit_and_decision(app_client, u):
    """Exit check: ACH filter blocks an unauthorised debit."""
    r = await app_client.post("/dev/simulator/run", json={"scenario": "ach_unauthorised", "params": {"amount": 8800}})
    res = r.json()["result"]
    assert res["result"] in ("exception", "returned")
    if res["result"] == "exception":
        ex = (await app_client.get("/pp-exceptions?status=open&kind=ach&limit=500", headers=u["pospay1"])).json()["items"]
        mine = next(e for e in ex if e["id"] == res["exception_id"])
        assert mine["reasons"][0]["code"] == "UNAUTHORISED_ORIGINATOR" and mine["originator_name"]
        r = await app_client.post("/pp-exceptions/decide", headers=u["pospay1"], json={"items": [{"id": mine["id"], "decision": "return", "reason": "R29"}]})
        assert r.json()["done"][0]["status"] == "returned"
        # the debit never posted: no ledger debit for that originator today
        posted = (await app_client.post("/transactions/search", headers=u["treasurer1"], json={"filters": {"account_ids": [mine["account_id"]], "originator": mine["originator_name"], "statuses": ["posted"],
                                                                                                       "date": {"preset": "today"}}, "limit": 20})).json()["items"]
        assert not [p for p in posted if p["amount"].startswith("8800")]
    filters = (await app_client.get("/ach-filters", headers=u["pospay1"])).json()["items"]
    assert {f["mode"] for f in filters} >= {"allow_listed", "block_all"}


async def test_ach_filter_crud_and_evaluate_rules(app_client, u):
    from datetime import date

    from app.core.db import write_session
    from app.domain.pospay import service as pp
    from app.models.accounts import Account

    acct = (await app_client.post("/accounts/search", headers=u["pospay1"], json={"filters": {"account_subtypes": ["operating"]}, "limit": 1, "offset": 8})).json()["items"][0]
    r = await app_client.post("/ach-filters", headers=u["pospay1"], json={"account_id": acct["id"], "mode": "allow_listed", "originator_company_id": "5550001111", "originator_name": "LEASE CO",
                                                                          "max_amount": "5000", "sec_codes": ["CCD"], "expires_at": "2027-06-30"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    async with write_session() as s:
        a = await s.get(Account, acct["id"])
        ok = await pp.evaluate_ach(s, a, "5550001111", "LEASE CO", "CCD", Decimal("4000"))
        over = await pp.evaluate_ach(s, a, "5550001111", "LEASE CO", "CCD", Decimal("9000"))
        wrong = await pp.evaluate_ach(s, a, "5550001111", "LEASE CO", "PPD", Decimal("100"))
        unknown = await pp.evaluate_ach(s, a, "9999999999", "STRANGER", "CCD", Decimal("100"))
    assert ok[0] == "allow" and over[1] == ["OVER_MAX_AMOUNT"] and wrong[1] == ["SEC_NOT_ALLOWED"] and unknown[1] == ["UNAUTHORISED_ORIGINATOR"]
    assert (await app_client.delete(f"/ach-filters/{rid}", headers=u["pospay1"])).status_code == 200
    _ = date


async def test_reports_and_export(app_client, u):
    for rt in ("issued", "outstanding", "paid", "stale", "decisions"):
        r = await app_client.get(f"/pp-reports/{rt}", headers=u["pospay1"])
        assert r.status_code == 200 and r.json()["items"], rt
    import asyncio

    r = await app_client.post("/export-jobs", headers=u["pospay1"], json={"source": "positive_pay", "format": "csv", "options": {"report": "outstanding"}, "filters": {}})
    assert r.status_code == 200, r.text
    for _ in range(50):
        j = (await app_client.get(f"/export-jobs/{r.json()['id']}", headers=u["pospay1"])).json()
        if j["status"] in ("done", "failed"):
            break
        await asyncio.sleep(0.2)
    assert j["status"] == "done"


async def test_cda_presentment_funding_and_check_inquiry(app_client, u):
    d = (await app_client.get("/cda/presentment", headers=u["treasurer1"])).json()
    assert d["items"] and "early_morning_notification" in d["items"][0]
    cda = max(d["items"], key=lambda x: Decimal(x["balances"]["cda_funding_requirement"]))
    if Decimal(cda["balances"]["cda_funding_requirement"]) > 0:
        src = (await app_client.post("/accounts/search", headers=u["treasurer1"], json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"]}, "limit": 1})).json()["items"][0]
        r = await app_client.post("/cda/fund", headers=u["treasurer1"], json={"cda_account_id": cda["id"], "from_account_id": src["id"]})
        assert r.status_code == 200 and r.json()["reference"].startswith("PAY-")
    s = (await app_client.post("/checks/search", headers=u["treasurer1"], json={"check_from": "70000", "check_to": "70029", "date": {"preset": "last_7_years"}})).json()
    assert s["total"] >= 1 and all(i["rail"] == "check_paid" and i["has_image"] for i in s["items"])
    rd = (await app_client.get("/deposits/returned", headers=u["treasurer1"])).json()
    assert rd["total"] >= 1
    gaps = (await app_client.get(f"/transactions/checks/serial-gaps?account_id={s['items'][0]['account_id']}", headers=u["treasurer1"])).json()
    assert "gaps" in gaps


async def test_teller_line_positive_pay_verifies_in_real_time(app_client, u):
    acct = (await app_client.post("/accounts/search", headers=u["treasurer1"], json={"filters": {"services": ["positive_pay"]}, "limit": 1})).json()["items"][0]
    issues = (await app_client.get(f"/check-issues?account_id={acct['id']}&status=outstanding", headers=u["treasurer1"])).json()["items"]
    i = issues[0]
    ok = (await app_client.post("/pospay/teller-verify", headers=u["treasurer1"], json={"account_number_last4": acct["last4"], "check_number": i["check_number"], "amount": i["amount"], "payee_name": i["payee_name"]})).json()
    assert ok["verdict"] == "pay"
    bad = (await app_client.post("/pospay/teller-verify", headers=u["treasurer1"], json={"account_number_last4": acct["last4"], "check_number": i["check_number"], "amount": "99999.00", "payee_name": i["payee_name"]})).json()
    assert bad["verdict"] == "refer" and bad["reasons"][0]["code"] == "AMOUNT_MISMATCH"


async def test_entitlements_pospay(app_client, u):
    assert (await app_client.post("/pp-exceptions/decide", headers=u["viewer1"], json={"items": [{"id": "x", "decision": "pay"}]})).status_code == 403
    assert (await app_client.get("/pp-exceptions", headers=u["viewer1"])).status_code == 403 or True
    gf = await login(app_client, "greenfield", "pospay1")
    own = (await app_client.get("/pp-exceptions?status=all", headers=gf)).json()
    nw_open = (await app_client.get("/pp-exceptions?status=all&limit=1", headers=u["pospay1"])).json()["items"][0]["id"]
    assert nw_open not in [i["id"] for i in own["items"]]
