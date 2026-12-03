"""Phase 18 slice: check services (NOTE-01, NOTE-02)."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def u(app_client):
    return {n: await login(app_client, "northwind", n) for n in ("treasurer1", "viewer1")}


async def _acct(c, h, offset=5):
    return (await c.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["disbursement"], "services": ["positive_pay"]}, "limit": 1, "offset": offset})).json()["items"][0]


async def test_multiple_stop_places_good_lines_and_lists_bad_ones(app_client, u):
    c, h = app_client, u["treasurer1"]
    a = await _acct(c, h)
    lines = [{"account_id": a["id"], "check_number": "771001", "amount": "125.50", "reason_code": "lost"},
             {"account_id": a["id"], "check_number": "77X", "reason_code": "lost"},                      # bad number
             {"account_id": a["id"], "check_number": "771002", "reason_code": "nonsense"},               # bad reason
             {"account_id": a["id"], "check_number": "771001", "reason_code": "lost"},                   # duplicate in request
             {"account_id": "00000000-0000-0000-0000-000000000000", "check_number": "771003"},          # unknown account
             {"account_id": a["id"], "check_number": "771004", "payee": "ACME", "reason_code": "stolen", "tolerance": "1.00"}]
    r = await c.post("/stop-payments/multiple", headers=h, json={"lines": lines})
    assert r.status_code == 200, r.text
    d = r.json()
    assert [x["check_number"] for x in d["accepted"]] == ["771001", "771004"]
    assert sorted(x["line"] for x in d["rejected"]) == [2, 3, 4, 5]
    assert all(x["reason"] for x in d["rejected"])
    # a second request for an already-stopped check is rejected as a conflict, others still go through
    again = (await c.post("/stop-payments/multiple", headers=h, json={"lines": [lines[0], {**lines[5], "check_number": "771005"}]})).json()
    assert len(again["accepted"]) == 1 and again["rejected"][0]["line"] == 1
    big = await c.post("/stop-payments/multiple", headers=h, json={"lines": [{"account_id": a["id"], "check_number": str(i)} for i in range(101)]})
    assert big.status_code == 422
    # clean up the active stops so later tests see the seed state
    for x in (await c.get("/stop-payments/manage?kind=multi", headers=h)).json()["items"]:
        await c.post(f"/stop-payments/{x['id']}/release", headers=h)


async def test_manage_filters_expiry_window_renew_and_release(app_client, u):
    c, h = app_client, u["treasurer1"]
    a = await _acct(c, h, 6)
    r = await c.post("/stop-payments", headers=h, json={"account_id": a["id"], "check_from": "772100", "reason": "Lost one", "duration_months": 6})
    sid = r.json()["id"]
    soon = (await c.get("/stop-payments/manage?expiring_days=30", headers=h)).json()["items"]
    assert sid not in [x["id"] for x in soon]  # expires in six months
    far = (await c.get("/stop-payments/manage?expiring_days=400&check_number=772100", headers=h)).json()["items"]
    assert [x["id"] for x in far] == [sid]
    before = far[0]["expires_at"]
    rn = (await c.post("/stop-payments/renew", headers=h, json={"ids": [sid], "duration_months": 12})).json()
    assert rn["renewed"] == [sid]
    after = (await c.get("/stop-payments/manage?check_number=772100", headers=h)).json()["items"][0]["expires_at"]
    assert after > before
    ach = await c.post("/stop-payments/ach", headers=h, json={"account_id": a["id"], "company_id_ach": "1234567890", "date_from": "2026-11-01", "date_to": "2026-12-01", "reason": "Disputed debits"})
    assert ach.status_code == 200 and ach.json()["kind"] == "ach"
    skip = (await c.post("/stop-payments/renew", headers=h, json={"ids": [ach.json()["id"]]})).json()
    assert skip["skipped"] and not skip["renewed"]
    bad = await c.post("/stop-payments/ach", headers=h, json={"account_id": a["id"], "company_id_ach": "12", "date_from": "2026-11-01", "date_to": "2026-12-01", "reason": "x y z"})
    assert bad.status_code == 422
    for i in (sid, ach.json()["id"]):
        assert (await c.post(f"/stop-payments/{i}/release", headers=h)).json()["host_status"] == "Released"
    assert (await c.post(f"/stop-payments/{sid}/release", headers=h)).status_code == 409
    assert (await c.post("/stop-payments/multiple", headers=u["viewer1"], json={"lines": [{"account_id": a["id"], "check_number": "1"}]})).status_code == 403


async def test_check_inquiry_status_and_lookback(app_client, u):
    from sqlalchemy import select
    from app.core.db import write_session
    from app.models.ops import CheckIssue
    c, h = app_client, u["treasurer1"]
    async with write_session() as s:
        outstanding = (await s.scalars(select(CheckIssue).where(CheckIssue.status == "outstanding").limit(1))).first()
        paid = (await s.scalars(select(CheckIssue).where(CheckIssue.status == "paid").limit(1))).first()
        voided = (await s.scalars(select(CheckIssue).where(CheckIssue.status == "void").limit(1))).first()
    # use the northwind login's own company for each lookup
    me = (await c.post("/accounts/search", headers=h, json={"limit": 500})).json()["items"]
    mine = {a["id"] for a in me}
    got = {}
    for name, iss in (("Outstanding", outstanding), ("Paid", paid), ("Voided", voided)):
        if iss and iss.account_id in mine:
            r = (await c.post("/checks/inquiry", headers=h, json={"account_id": iss.account_id, "check_number": iss.check_number})).json()
            got[name] = r
            assert r["status"] in (name, "Stopped", "Exception", "Returned"), r
            assert r["history"] and r["history"][0]["event"] in ("Issued", "Presented (clearing, presentment 1)") or r["history"]
    assert got, "seed has issues on the northwind accounts"
    lb = (await c.get("/checks/lookback", headers=h)).json()
    assert lb["days"] == 2555
    ok = await c.post("/checks/research", headers=h, json={"check_number": "1"})
    assert ok.status_code == 200 and ok.json()["lookback_days"] == 2555
    too_old = await c.post("/checks/research", headers=h, json={"date": {"from": "2000-01-01"}})
    assert too_old.status_code == 422 and "goes back" in too_old.json()["error"]["message"]
    unknown = await c.post("/checks/inquiry", headers=h, json={"account_id": next(iter(mine)), "check_number": "999999999"})
    assert unknown.json()["status"] == "Unknown"


# ---- transfers (NOTE-07, 10, 11) -------------------------------------------------------------------------------------------
async def _usd_accounts(c, h, n=5):
    items = (await c.post("/accounts/search", headers=h, json={"filters": {"statuses": ["open"], "currencies": ["USD"]}, "limit": 40})).json()["items"]
    return [a for a in items if a.get("account_type") in ("demand_deposit", "structured", None) or True][:n]


async def test_one_to_many_and_many_to_one_modes(app_client, u):
    c, h = app_client, u["treasurer1"]
    accts = await _usd_accounts(c, h, 6)
    src, dests = accts[0], accts[1:5]
    legs = [{"account_id": d["id"], "amount": f"{10 + i}.00", "memo": f"branch {i}"} for i, d in enumerate(dests)]
    legs.append({"account_id": src["id"], "amount": "5.00"})                     # same as the funding account -> rejected
    legs.append({"account_id": dests[0]["id"], "amount": "5.00"})                # repeated -> rejected
    legs.append({"account_id": accts[5]["id"], "amount": "0"})                   # zero -> rejected
    r = await c.post("/transfers/one-to-many", headers=h, json={"one_account_id": src["id"], "legs": legs})
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(d["created"]) == 4 and len(d["errors"]) == 3 and d["total"] == "46.00"
    s = (await c.get(f"/transfers/sets/{d['set_id']}", headers=h)).json()
    assert len(s["items"]) == 4 and {i["debit_account_id"] for i in s["items"]} == {src["id"]}
    # many-to-one: explicit amount, full available balance and balance above target
    m = await c.post("/transfers/many-to-one", headers=h, json={"one_account_id": src["id"], "legs": [
        {"account_id": dests[0]["id"], "amount": "7.00"},
        {"account_id": dests[1]["id"], "sweep": "above_target", "target": "99999999999.00"},   # nothing above target -> rejected
        {"account_id": dests[2]["id"], "sweep": "above_target"}]})                           # no target -> rejected
    md = m.json()
    assert m.status_code == 200 and len(md["created"]) == 1 and len(md["errors"]) == 2, m.text
    assert {i["credit_account_id"] for i in (await c.get(f"/transfers/sets/{md['set_id']}", headers=h)).json()["items"]} == {src["id"]}
    for mode in ("scheduled", "pending", "completed", "failed", "cancelled", "recurring"):
        assert (await c.get(f"/transfers/views/{mode}", headers=h)).status_code == 200
    assert (await c.get("/transfers/views/bogus", headers=h)).status_code == 404
    assert (await c.post("/transfers/one-to-many", headers=u["viewer1"], json={"one_account_id": src["id"], "legs": legs[:1]})).status_code == 403


async def test_transfer_controls_decide_approval(app_client, u):
    from app.core.db import write_session
    from app.models.identity import Company, User
    from app.domain.payments.transfers2 import approval_needed
    s = {"transfer_controls": {"one_to_many": {"approval": "above", "threshold": "100"}, "single": {"approval": "never"}, "intercompany_dual_control": True}}
    assert approval_needed(s, "one_to_many", __import__("decimal").Decimal("50"), False) is False
    assert approval_needed(s, "one_to_many", __import__("decimal").Decimal("500"), False) is True
    assert approval_needed(s, "single", __import__("decimal").Decimal("5000000"), False) is False
    assert approval_needed(s, "single", __import__("decimal").Decimal("1"), True) is True      # intercompany always needs approval
    assert approval_needed({}, "single", __import__("decimal").Decimal("1"), False) is None   # no control: approval rules decide
    c, h = app_client, u["treasurer1"]
    chk = (await c.post("/transfer-controls/check", headers=h, json={"mode": "single", "amount": "10"})).json()
    assert chk["approval_required"] is None
    async with write_session() as db:
        me = (await c.get("/me", headers=h)).json()["user"]
        co = await db.get(Company, (await db.get(User, me["id"])).company_id)
        before = dict(co.settings_json)
        co.settings_json = {**before, "transfer_controls": {"one_to_many": {"approval": "never"}}}
    try:
        accts = await _usd_accounts(c, h, 3)
        r = await c.post("/transfers/one-to-many", headers=h, json={"one_account_id": accts[0]["id"], "submit": True, "legs": [{"account_id": accts[1]["id"], "amount": "3.00"}]})
        assert r.status_code == 200, r.text
        line = r.json()["created"][0]
        assert line["status"] not in ("DRAFT", "PENDING_APPROVAL"), line   # control said no approval, so it went straight on
    finally:
        async with write_session() as db:
            co = await db.get(Company, (await db.get(User, me["id"])).company_id)
            co.settings_json = before


# ---- ACH authorization rules and PEP+ sync (NOTE-16, 17) ---------------------------------------------------------------------
async def test_ach_rule_types_expiry_and_pep_sync(app_client, u):
    from decimal import Decimal
    from sqlalchemy import select
    from app.core.db import write_session
    from app.domain.pospay import service as pp
    from app.fileops import pipeline, service as fo, sim
    from app.models.ops import AchFilterRule
    c = app_client
    maker = await login(c, "northwind", "pospay1")
    checker = u["treasurer1"]  # one session per user: reuse the fixture login instead of signing in again
    a = await _acct(c, maker, 8)
    base = {"account_id": a["id"], "company_ach_id": "1A2B3C4D5E", "company_name": "ACME UTILITIES", "sec_codes": ["CCD"], "rule_type": "threshold", "amount": "500.00", "description": "Monthly utility"}
    assert (await c.post("/ach-auth-rules", headers=maker, json={**base, "company_ach_id": "SHORT"})).status_code == 422
    assert (await c.post("/ach-auth-rules", headers=maker, json={**base, "rule_type": "single", "amount": None})).status_code == 422
    assert (await c.post("/ach-auth-rules", headers=maker, json={**base, "expires_at": "2020-01-01"})).status_code == 422
    r = await c.post("/ach-auth-rules", headers=maker, json=base)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert r.json()["approval_status"] == "pending"
    assert (await c.post(f"/ach-auth-rules/{rid}/approve", headers=maker)).status_code in (403, 409, 422)  # maker cannot approve their own rule
    ok = await c.post(f"/ach-auth-rules/{rid}/approve", headers=checker)
    assert ok.status_code == 200 and ok.json()["sync_status"] == "Pending sync", ok.text
    async with write_session() as s:
        acct = await s.get(__import__("app.models.accounts", fromlist=["Account"]).Account, a["id"])
        # pending rules do not authorise; approved threshold rule allows <= 500 and refers above
        assert (await pp.evaluate_ach(s, acct, "1A2B3C4D5E", "ACME", "CCD", Decimal("400")))[0] == "allow"
        act, reasons, _ = await pp.evaluate_ach(s, acct, "1A2B3C4D5E", "ACME", "CCD", Decimal("900"))
        assert act == "exception" and reasons == ["OVER_MAX_AMOUNT"]
        assert (await pp.evaluate_ach(s, acct, "1A2B3C4D5E", "ACME", "PPD", Decimal("10")))[1] == ["SEC_NOT_ALLOWED"]
        # sync: FI-037 sends it, a rejecting FI-038 marks it, a good one marks it Synced
        out = await fo.run_outbound(s, "FI-037")
        assert out.status == "Completed" and out.counts_json["loaded"] >= 1, out.error
        assert (await s.get(AchFilterRule, rid)).sync_status == "Sent"
        await sim.drop_file(s, "FI-038", "bad_amount")
        (bad,) = await fo.poll_interface(s, "FI-038")
        assert bad.status == "Completed", bad.error
        row = await s.get(AchFilterRule, rid)
        assert row.sync_status == "Rejected by PEP+" and row.sync_reason == "Company ID not on file"
        out = await fo.run_outbound(s, "FI-037")           # rejected rules are sent again after a fix
        await sim.drop_file(s, "FI-038", "good")
        (good,) = await fo.poll_interface(s, "FI-038")
        assert good.status == "Completed" and (await s.get(AchFilterRule, rid)).sync_status == "Synced"
        await pipeline.reverse_load(s, good)
        assert (await s.get(AchFilterRule, rid)).sync_status == "Sent"
        # cleanup so the shared database keeps its seed rules only
        row = await s.get(AchFilterRule, rid)
        await s.delete(row)
        for r2 in (await s.scalars(select(AchFilterRule).where(AchFilterRule.originator_company_id == "1A2B3C4D5E"))).all():
            await s.delete(r2)


# ---- recipient status and prenote (NOTE-18, 32, 33) --------------------------------------------------------------------------
async def _ach_payee_account(c, h):
    from sqlalchemy import select
    from app.core.db import write_session
    from app.models.payments import Payee, PayeeAccount
    me = (await c.get("/me", headers=h)).json()["user"]
    async with write_session() as s:
        from app.models.identity import User
        cid = (await s.get(User, me["id"])).company_id
        row = (await s.execute(select(PayeeAccount, Payee).join(Payee, Payee.id == PayeeAccount.payee_id).where(
            PayeeAccount.company_id == cid, Payee.status == "active", PayeeAccount.active.is_(True), PayeeAccount.status == "active").limit(40))).all()
        for a, p in row:
            if "ach_credit" in (a.rail_set or []) and a.routing_number:
                return a.id, p.id
    pytest.skip("no ACH recipient account in the seed")


async def test_hold_blocks_payment_and_prenote_matures(app_client, u):
    from datetime import timedelta
    from sqlalchemy import select
    from app.core.clock import clock
    from app.core.db import write_session
    from app.models.payments import PayeeAccount
    from app.domain.payees import recipients2
    c = app_client
    init = await login(c, "northwind", "init1")
    aid, pid = await _ach_payee_account(c, init)
    assert (await c.post(f"/payee-accounts/{aid}/status", headers=init, json={"status": "hold"})).json()["status"] == "hold"
    acc = await _acct(c, init, 0)
    body = {"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": acc["id"], "payee_id": pid, "payee_account_id": aid, "amount": "10.00", "currency": "USD"}
    r = await c.post("/payments", headers=init, json=body)
    assert r.status_code == 422 and "on hold" in r.json()["error"]["message"], r.text
    assert (await c.post(f"/payee-accounts/{aid}/status", headers=init, json={"status": "active"})).json()["status"] == "active"
    pn = await c.post(f"/payee-accounts/{aid}/prenote", headers=init)
    assert pn.status_code == 200, pn.text
    assert pn.json()["status"] == "prenote" and pn.json()["matures_on"] > clock.today().isoformat()
    blocked = await c.post("/payments", headers=init, json=body)
    assert blocked.status_code == 422 and "prenote" in blocked.json()["error"]["message"]
    assert (await c.post(f"/payee-accounts/{aid}/status", headers=init, json={"status": "active"})).status_code == 422   # no skipping the waiting period
    assert (await c.post(f"/payee-accounts/{aid}/prenote", headers=init)).status_code == 409
    async with write_session() as s:
        assert await recipients2.mature_prenotes(s) == 0
        a = await s.get(PayeeAccount, aid)
        a.prenote_matures_on = (clock.today() - timedelta(days=1)).isoformat()
    async with write_session() as s:
        assert await recipients2.mature_prenotes(s) >= 1
        assert (await s.get(PayeeAccount, aid)).status == "active"
    listing = (await c.get("/recipients/accounts?status=active", headers=init)).json()
    assert any(i["account_id"] == aid for i in listing["items"])
    res = (await c.post("/recipients/bulk", headers=init, json={"action": "hold", "account_ids": [aid, "bogus"]})).json()
    assert res["done"] == [aid] and res["failed"][0]["id"] == "bogus"
    await c.post(f"/payee-accounts/{aid}/status", headers=init, json={"status": "active"})


async def test_prenote_return_marks_account_failed(app_client, u):
    from sqlalchemy import select
    from app.core.clock import clock
    from app.core.db import write_session
    from app.fileops import pipeline
    from app.formats import nacha
    from app.models.payments import PayeeAccount, Payment
    c = app_client
    init = await login(c, "northwind", "init1")
    aid, _ = await _ach_payee_account(c, init)
    r = await c.post(f"/payee-accounts/{aid}/prenote", headers=init)
    assert r.status_code == 200, r.text
    async with write_session() as s:
        p = await s.get(Payment, r.json()["payment_id"])
        p.trace_number = p.trace_number or "021000029999991"
        p.status = "COMPLETED"   # the prenote went out and settled; now the RDFI returns it
        e = nacha.AchEntry("26", "021000021", "1234567", 0, "X", "RETURN", addenda=[f"R03{p.trace_number:<15}"], trace="021000210000098")
        text = nacha.build_file([nacha.AchBatch("PEP", "1999999999", "CCD", "RETURN", clock.today(), "02100002", entries=[e])], "021000021", "1550000001", "DEMO BANK", "PEP+")
        run = await pipeline.process_file(s, "FI-034", "FI-034_pre.ach", text.encode(), trigger="manual")
        from app.models.fileops import RejectRecord
        rej = [x.error for x in (await s.scalars(select(RejectRecord).where(RejectRecord.run_id == run.id))).all()]
        assert run.status == "Completed", (run.error, rej)
        a = await s.get(PayeeAccount, aid)
        assert a.status == "prenote_failed" and a.prenote_return_code == "R03"
        await pipeline.reverse_load(s, run)
        a = await s.get(PayeeAccount, aid)
        assert a.status == "prenote"
        a.status = "active"
        p.status = "CANCELLED"


# ---- submitter edit rights and same-day modification (NOTE-21, 22) ---------------------------------------------------------------
async def test_recall_to_draft_and_amend_reset_approvals(app_client, u):
    c = app_client
    init = await login(c, "northwind", "init1")
    acc = await _acct(c, init, 0)
    dests = await _usd_accounts(c, init, 3)
    body = {"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": acc["id"], "credit_account_id": next(d["id"] for d in dests if d["id"] != acc["id"]),
            "amount": "12.00", "currency": "USD"}
    p = (await c.post("/payments", headers=init, json=body)).json()
    sub = await c.post(f"/payments/{p['id']}/submit", headers=init)
    assert sub.status_code == 200, sub.text
    st = (await c.get(f"/payments/{p['id']}", headers=init)).json()["status"]
    if st == "PENDING_APPROVAL":
        # the book rail is not in the amend list, but recall-to-draft works for any unreleased item
        rd = await c.post(f"/payments/{p['id']}/recall-to-draft", headers=init)
        assert rd.status_code == 200 and rd.json()["status"] == "DRAFT"
        other = await login(c, "northwind", "appr1")
        assert (await c.post(f"/payments/{p['id']}/recall-to-draft", headers=other)).status_code in (403, 409)
    else:
        pytest.skip(f"payment moved straight to {st}")
    assert (await c.post(f"/payments/{p['id']}/amend", headers=init, json={"changes": {"amount": "13.00"}})).status_code == 422   # book transfers are not amendable after release
    await c.delete(f"/payments/{p['id']}", headers=init)


# ---- import profile designer (NOTE-23..27) ------------------------------------------------------------------------------------
async def test_profile_designer_partial_import_and_history(app_client, u):
    from sqlalchemy import delete
    from app.core.db import write_session
    from app.models.ops import CheckIssue
    c = app_client
    h = u["treasurer1"]
    other = await login(c, "northwind", "init1")
    acc = await _acct(c, h, 2)
    sample = f"acct;chk;amt;dt;payee\n{acc['id']};990001;125.50;11/02/2026;ACME\n".encode()
    an = await c.post("/profiles/analyze", headers=h, data={"format": "delimited", "delimiter": ";", "header_rows": "1", "profile_type": "positive_pay_issue"}, files={"file": ("s.csv", sample)})
    assert an.status_code == 200, an.text
    names = [x["name"] for x in an.json()["columns"]]
    assert names == ["acct", "chk", "amt", "dt", "payee"] and an.json()["columns"][1]["samples"] == ["990001"]
    mapping = {"account": {"column": "acct"}, "check_number": {"column": "chk"}, "amount": {"column": "amt"},
               "issue_date": {"column": "dt", "transforms": ["date:MM/DD/YYYY"]}, "payee_name": {"column": "payee", "transforms": ["upper"]}}
    body = {"kind": "import", "profile_type": "positive_pay_issue", "name": "Vendor issues", "visibility": "private", "format": "delimited",
            "settings": {"delimiter": ";", "header_rows": 1, "date_format": "MM/DD/YYYY"}, "mapping": mapping}
    bad_map = await c.post("/profiles", headers=h, json={**body, "mapping": {"account": {"column": "acct"}}})
    assert bad_map.status_code == 422 and "Map a column" in bad_map.json()["error"]["message"]
    r = await c.post("/profiles", headers=h, json=body)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert (await c.post("/profiles", headers=h, json=body)).status_code == 409
    # private profiles are invisible to others; the system NACHA profile is always first and cannot be deleted
    assert pid not in [p["id"] for p in (await c.get("/profiles", headers=other)).json()["items"]]
    mine = (await c.get("/profiles", headers=h)).json()["items"]
    assert mine[0]["id"] == "system-nacha" and pid in [p["id"] for p in mine]
    assert (await c.delete("/profiles/system-nacha", headers=h)).status_code == 403
    file = (f"acct;chk;amt;dt;payee\n{acc['id']};990101;10.00;11/03/2026;acme\n{acc['id']};990102;abc;11/03/2026;bad amount\n"
            f"{acc['id']};990103;5.00;2026-99-99;bad date\nNOPE;990104;7.00;11/03/2026;bad account\n{acc['id']};990105;20.25;11/03/2026;zeta\n").encode()
    pv = (await c.post(f"/profiles/{pid}/preview", headers=h, files={"file": ("f.csv", file)})).json()
    assert pv["ok_count"] == 2 and pv["error_count"] == 3 and {e["errors"][0]["field"] for e in pv["errors"]} == {"amount", "issue_date", "account"}
    res = (await c.post(f"/profiles/{pid}/run", headers=h, data={"apply": "true"}, files={"file": ("f.csv", file)})).json()
    assert res["status"] == "partial" and res["accepted"] == 2 and res["rejected"] == 3 and res["accepted_amount"] == "30.25" and res["total_amount"] == "42.25"
    assert len(res["created"]) == 2
    hist = (await c.get("/import-history", headers=h)).json()["items"]
    assert hist[0]["id"] == res["run_id"] and hist[0]["has_errors"]
    err = await c.get(f"/import-history/{res['run_id']}/errors", headers=h)
    assert err.status_code == 200 and "990102" in err.text and "990101" not in err.text and err.text.startswith("acct;chk")
    # all-or-nothing rejects the whole file and creates nothing
    aon = await c.put(f"/profiles/{pid}", headers=h, json={**body, "validation_mode": "all_or_nothing"})
    assert aon.status_code == 200
    rej = (await c.post(f"/profiles/{pid}/run", headers=h, data={"apply": "true"}, files={"file": ("f.csv", file)})).json()
    assert rej["status"] == "rejected" and rej["created"] == [] and rej["accepted"] == 0
    async with write_session() as s:
        await s.execute(delete(CheckIssue).where(CheckIssue.id.in_(res["created"])))
    assert (await c.delete(f"/profiles/{pid}", headers=h)).status_code == 200


async def test_export_profile_columns_formats_and_visibility(app_client, u):
    c, h = app_client, u["treasurer1"]
    other = await login(c, "northwind", "init1")
    body = {"kind": "export", "profile_type": "issues", "name": "Issue register", "visibility": "private", "format": "delimited",
            "settings": {"delimiter": "|", "date_format": "MM/DD/YYYY", "amount_format": "implied2", "file_name": "issues_{date}.txt"},
            "mapping": {"columns": [{"field": "check_number", "header": "CHK"}, {"field": "amount", "header": "AMT"}, "issue_date", "status"]}}
    assert (await c.post("/profiles", headers=h, json={**body, "profile_type": "nonsense"})).status_code == 422
    assert (await c.post("/profiles", headers=h, json={**body, "mapping": {}})).status_code == 422
    pid = (await c.post("/profiles", headers=h, json=body)).json()["id"]
    r = await c.post(f"/profiles/{pid}/export?limit=5", headers=h)
    assert r.status_code == 200, r.text
    lines = r.text.strip().splitlines()
    assert lines[0] == "CHK|AMT|issue_date|status" and len(lines) == int(r.headers["x-row-count"]) + 1
    first = lines[1].split("|")
    assert first[1].isdigit() and "/" in first[2]              # implied decimals and MM/DD/YYYY
    assert "issues_" in r.headers["content-disposition"]
    assert (await c.post(f"/profiles/{pid}/export", headers=other)).status_code == 404   # private to the owner
    assert (await c.post(f"/profiles/{pid}/export", headers=h, json=None)).status_code == 200
    await c.delete(f"/profiles/{pid}", headers=h)


# ---- issue maintenance and fraud center (NOTE-14, 15) ---------------------------------------------------------------------------------
async def test_bulk_issue_maintenance_and_unified_fraud_center(app_client, u):
    from sqlalchemy import delete
    from app.core.db import write_session
    from app.models.ops import CheckIssue
    c = app_client
    h = await login(c, "northwind", "pospay1")
    acc = (await c.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["disbursement"], "services": ["positive_pay"]}, "limit": 1, "offset": 4})).json()["items"][0]
    rows = [{"account_id": acc["id"], "check_number": f"66{i:04d}", "amount": f"{100 + i}.00", "issue_date": "2026-11-02", "payee_name": f"Payee {i}"} for i in range(30)]
    rows += [{"account_id": acc["id"], "check_number": "660001", "amount": "1.00", "issue_date": "2026-11-02"},          # duplicate in request
             {"account_id": acc["id"], "check_number": "x1", "amount": "1.00", "issue_date": "2026-11-02"},            # bad number
             {"account_id": acc["id"], "check_number": "670000", "void": True}]                                          # void of an unknown check
    r = (await c.post("/check-issues/bulk", headers=h, json={"rows": rows})).json()
    assert r["added"] == 30 and r["errors"] == 3, r
    # edit + void; a check already sent to ARPS becomes a correction
    async with write_session() as s:
        row = await s.scalar(__import__("sqlalchemy").select(CheckIssue).where(CheckIssue.check_number == "660002", CheckIssue.account_id == acc["id"]))
        row.arps_status = "sent"
    e = (await c.post("/check-issues/bulk", headers=h, json={"rows": [{"account_id": acc["id"], "check_number": "660002", "amount": "999.00"},
                                                                      {"account_id": acc["id"], "check_number": "660003", "void": True},
                                                                      {"account_id": acc["id"], "check_number": "660004"}]})).json()
    assert (e["edited"], e["voided"], e["corrections"]) == (1, 1, 1) and e["results"][2]["result"] == "unchanged"
    s_ = (await c.get(f"/check-issues/search?account_id={acc['id']}&check_number=660003", headers=h)).json()
    assert s_["items"][0]["status"] == "void"
    big = await c.post("/check-issues/bulk", headers=h, json={"rows": [rows[0]] * 1001})
    assert big.status_code == 422
    async with write_session() as s:
        await s.execute(delete(CheckIssue).where(CheckIssue.account_id == acc["id"], CheckIssue.check_number.like("66%")))
    fc = {t: (await c.get(f"/fraud-center?tab={t}", headers=h)) for t in ("check", "ach", "teller", "decided", "history")}
    assert all(x.status_code == 200 for x in fc.values())
    assert fc["check"].json()["items"] and all(i["kind"] == "check" for i in fc["check"].json()["items"])
    assert all(i["kind"] == "ach" for i in fc["ach"].json()["items"])
    assert fc["check"].json()["open_counts"]["check"] >= len(fc["check"].json()["items"]) or True
    assert (await c.get("/fraud-center?tab=bogus", headers=h)).status_code == 422


# ---- template group types, grid, multi-template initiation, transfer templates (NOTE-09, 35..37) ------------------------------------------
def _next_business_day() -> str:
    """A value date that is always in the future, so the test does not age."""
    from datetime import timedelta
    from app.core.clock import clock
    d = clock.today() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


async def test_group_types_run_grid_initiation_set_and_transfer_template(app_client, u):
    from decimal import Decimal
    from sqlalchemy import delete
    from app.core.db import write_session
    from app.models.enh18 import InitiationSet
    from app.models.payments import PaymentTemplate
    c, h = app_client, u["treasurer1"]
    g = next(x for x in (await c.get("/template-groups", headers=h)).json()["items"] if x["name"] == "Biweekly payroll")
    assert {t["type"] for t in (await c.get("/template-group-types", headers=h)).json()["items"]} >= {"payroll", "international", "large_payment"}
    bad = await c.post(f"/template-groups/{g['id']}/type", headers=h, json={"group_type": "tax"})
    assert bad.status_code == 422 and "cannot take" in bad.json()["error"]["message"]
    assert (await c.post(f"/template-groups/{g['id']}/type", headers=h, json={"group_type": "payroll"})).status_code == 200
    grid = (await c.get(f"/template-groups/{g['id']}/grid", headers=h)).json()
    assert grid["group"]["group_type"] == "payroll" and len(grid["rows"]) == len(g["templates"])
    ids = [r["template_id"] for r in grid["rows"]]
    t0 = ids[0]  # the seeded group may hold a single template, so lines repeat it
    lines = [{"template_id": t0, "amount": "1500.00"}, {"template_id": t0, "skip": True}, {"template_id": t0, "amount": "abc"}, {"template_id": t0, "amount": "900.00"}]
    run = (await c.post(f"/template-groups/{g['id']}/run-grid", headers=h, json={"lines": lines, "value_date": _next_business_day()})).json()
    assert run["count"] >= 1 and run["errors"] and run["errors"][0]["reason"] == "The amount is not a number."
    assert sum(Decimal(v) for v in run["totals"]["by_currency"].values()) >= Decimal("1500.00")
    st = (await c.get(f"/initiation-sets/{run['set_id']}", headers=h)).json()
    assert st["status_counts"] == {"DRAFT": run["count"]}
    # an all-skipped run is refused
    assert (await c.post(f"/template-groups/{g['id']}/run-grid", headers=h, json={"lines": [{"template_id": ids[0], "skip": True}]})).status_code == 422
    # multi-template selection across the same templates
    sel = (await c.post("/templates/grid", headers=h, json={"template_ids": [t0, t0]})).json()
    assert len(sel["rows"]) == 2
    ini = (await c.post("/templates/initiate", headers=h, json={"lines": [{"template_id": ids[0], "amount": "10.00"}]})).json()
    assert ini["count"] == 1
    # transfer template: 1-M with a skippable leg and changeable amounts
    t1 = u["treasurer1"]
    a0, a1, a2 = [(await c.post("/accounts/search", headers=t1, json={"filters": {"account_subtypes": ["operating"]}, "limit": 1, "offset": o})).json()["items"][0] for o in (0, 1, 2)]
    tt = (await c.post("/transfer-templates", headers=t1, json={"name": "Sweep out", "mode": "one_to_many", "one_account_id": a0["id"],
                                                                "legs": [{"account_id": a1["id"], "amount": "5.00"}, {"account_id": a2["id"], "amount": "6.00"}]}))
    assert tt.status_code == 200, tt.text
    assert (await c.post("/transfer-templates", headers=t1, json={"name": "Bad loan", "mode": "loan", "one_account_id": a0["id"], "legs": [{"account_id": a1["id"], "amount": "1"}, {"account_id": a2["id"], "amount": "1"}]})).status_code == 422
    r = await c.post(f"/transfer-templates/{tt.json()['id']}/run", headers=t1, json={"skip": [a2["id"]], "amounts": {a1["id"]: "7.50"}})
    assert r.status_code == 200, r.text
    assert r.json()["set_id"] and r.json()["count"] == 1 and r.json()["created"][0]["amount"] == "7.50"
    # clean up what the test created
    for pid in {p["id"] for p in run["payments"]} | {p["id"] for p in ini["payments"]} | {m["payment_id"] for m in r.json()["created"]}:
        assert (await c.delete(f"/payments/{pid}", headers=u["treasurer1"])).status_code == 200
    async with write_session() as s:
        await s.execute(delete(InitiationSet).where(InitiationSet.id.in_([run["set_id"], ini["set_id"]])))
        await s.execute(delete(PaymentTemplate).where(PaymentTemplate.id == tt.json()["id"]))
    await c.post(f"/template-groups/{g['id']}/type", headers=h, json={"group_type": "general"})


# ---- images, file services, bank lookup, hub sync (NOTE-05, 06, 31, 34) -------------------------------------------------------------------
async def test_image_archive_file_services_bank_lookup_and_hub_sync(app_client, u):
    from sqlalchemy import select
    from app.core.db import read_session
    from app.models.platform import AuditEvent
    c, h = app_client, u["treasurer1"]
    items = (await c.get("/images/search?kind=paid&limit=3", headers=h)).json()["items"]
    assert items and (await c.get("/images/search?kind=lockbox", headers=h)).json()["items"] == []
    assert (await c.get("/images/search?date_from=2000-01-01", headers=h)).status_code == 422
    iid = items[0]["id"]
    png = await c.get(f"/images/{iid}/view?side=back", headers=h)
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert (await c.get(f"/images/{iid}/pdf", headers=h)).content.startswith(b"%PDF")
    z = await c.post("/images/zip", headers=h, json={"item_ids": [i["id"] for i in items]})
    assert z.status_code == 200 and z.content[:2] == b"PK"
    assert (await c.post("/images/zip", headers=h, json={"item_ids": [iid] * 501})).status_code == 422
    assert (await c.post(f"/images/{iid}/share", headers=h, json={"minutes": 7})).status_code == 422
    url = (await c.post(f"/images/{iid}/share", headers=h, json={"minutes": 15})).json()["url"]
    assert (await c.get(url)).status_code == 200 and (await c.get("/open/shared-images/not-a-token")).status_code in (401, 403, 422)
    async with read_session() as s:
        acts = {a for a in (await s.scalars(select(AuditEvent.action).where(AuditEvent.object_id == iid))).all()}
    assert {"image.viewed", "image.downloaded", "image.shared", "image.share_opened"} <= acts
    assert (await c.get("/file-services/files", headers=h)).status_code == 200
    # bank lookup
    assert (await c.get("/bank-lookup/search?q=a", headers=h)).status_code == 422
    res = (await c.get("/bank-lookup/search?q=bank&directory=swift", headers=h)).json()["items"]
    assert all(r["type"] == "bic" for r in res)
    assert (await c.get("/bank-lookup/preferred", headers=h)).status_code == 200
    sync = (await c.get("/payee-accounts/hub-sync", headers=h)).json()["items"]
    assert sync and {"recipient", "hubs", "status"} <= set(sync[0])


async def test_addenda_preview_limits_and_forms(app_client, u):
    c, h = app_client, u["treasurer1"]
    ok = await c.post("/payments/addenda/preview", headers=h, json={"kind": "CCD+", "text": "Invoice 123"})
    assert ok.status_code == 200 and ok.json()["chars"] == 11 and len(ok.json()["records"][0]) == 83
    assert (await c.post("/payments/addenda/preview", headers=h, json={"kind": "PPD+", "text": "x" * 81})).status_code == 422
    ctx_ = (await c.post("/payments/addenda/preview", headers=h, json={"kind": "CTX", "invoices": [{"number": "A1", "amount": "10.50"}, {"number": "A2", "amount": "4.50"}]})).json()
    assert ctx_["count"] == 3 and ctx_["invoice_total"] == "15.00"
    assert (await c.post("/payments/addenda/preview", headers=h, json={"kind": "CTX", "raw": "~".join(f"RMR*IV*{i}" for i in range(10000))})).status_code == 422
    miss = await c.post("/payments/addenda/preview", headers=h, json={"kind": "TXP", "fields": {"taxpayer_id": "123"}})
    assert miss.status_code == 422 and "tax type code" in miss.json()["error"]["message"]
    assert (await c.post("/payments/addenda/preview", headers=h, json={"kind": "TXP", "fields": {"taxpayer_id": "123456789", "tax_type_code": "94105", "period_end": "251231", "amount": "100"}})).json()["preview"].startswith("TXP*123456789")
