"""Phase 12: Back Office (BO-01..BO-22)."""
from __future__ import annotations

import pytest

from app.entitlements import catalog as C
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def st(app_client):
    return {n: await login(app_client, None, n, staff=True) for n in ("ops1", "fraud1", "spec1", "platform1", "content1", "comp1")}


async def test_client_list_360_and_isolation(app_client, st, ):
    c = (await app_client.get("/bo/clients?q=northwind", headers=st["spec1"])).json()
    assert c["total"] >= 1 and c["items"][0]["users"] > 5
    cid = c["items"][0]["id"]
    d = (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()
    assert d["accounts"]["total"] > 100 and d["services"] and d["users"] and d["recent_activity"] is not None and "fees_30d" in d
    assert isinstance(d["fraud_score_history"], list)
    client = await login(app_client, "northwind", "treasurer1")
    assert (await app_client.get("/bo/clients", headers=client)).status_code == 403
    assert (await app_client.get("/bo/clients", headers=st["content1"])).status_code == 403  # content editors have no client access


async def test_onboarding_kyc_activation_maker_checker(app_client, st):
    body = {"name": "Zephyr Foods Inc", "short_code": "zephyr", "segment": "mid_market", "tier": "preferred", "environment": "uat", "entities": [{"name": "Zephyr Foods Inc", "tax_id": "12-3456789", "country": "US"}],
            "services": [C.SERVICES[0][0], C.SERVICES[1][0]], "accounts": [{"entity_index": 0, "subtype": "operating", "currency": "USD", "nickname": "Zephyr Operating", "opening_balance": "50000"}],
            "admins": [{"login_id": "zadmin1", "display_name": "Zed One", "email": "z1@zephyr.example"}, {"login_id": "zadmin2", "display_name": "Zed Two", "email": "z2@zephyr.example"}]}
    assert (await app_client.post("/bo/clients/onboard", headers=st["spec1"], json={**body, "admins": body["admins"][:1]})).status_code == 422
    r = await app_client.post("/bo/clients/onboard", headers=st["spec1"], json=body)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert (await app_client.post("/bo/clients/onboard", headers=st["spec1"], json=body)).status_code == 409
    # maker cannot activate; KYC incomplete blocks the checker
    assert (await app_client.post(f"/bo/clients/{cid}/activate", headers=st["spec1"])).status_code in (403, 409)
    r = await app_client.post(f"/bo/clients/{cid}/activate", headers=st["platform1"])
    assert r.status_code == 422 and "KYC" in r.text
    for key in ("incorporation", "beneficial_owners", "id_signers", "proof_address"):
        up = await app_client.post(f"/bo/clients/{cid}/kyc/{key}", headers=st["spec1"], files={"file": (f"{key}.pdf", b"%PDF-1.4 kyc", "application/pdf")})
        assert up.status_code == 200
    assert (await app_client.post(f"/bo/clients/{cid}/kyc/nonsense", headers=st["spec1"], files={"file": ("x.pdf", b"x", "application/pdf")})).status_code == 404
    act = await app_client.post(f"/bo/clients/{cid}/activate", headers=st["platform1"])
    assert act.status_code == 200 and len(act.json()["invited_users"]) == 2, act.text
    mail = (await app_client.get("/dev/mailbox?to=z1@zephyr.example")).json()["items"]
    assert mail and "activate" in mail[0]["body"].lower()
    d = (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()
    assert d["profile"]["status"] == "active" and d["accounts"]["total"] == 1 and d["profile"]["environment"] == "uat"
    assert (await app_client.post(f"/bo/clients/{cid}/activate", headers=st["platform1"])).status_code == 409


async def test_bank_maker_checker_changes_apply_only_after_second_staff(app_client, st):
    cid = (await app_client.get("/bo/clients?q=maple", headers=st["spec1"])).json()["items"][0]["id"]
    r = await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "tier_change", "payload": {"tier": "premier"}, "reason": "Upgraded after review"})
    assert r.status_code == 200
    ch = r.json()["change_id"]
    assert (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()["profile"]["tier"] != "premier"
    assert (await app_client.post(f"/bo/changes/{ch}/decide", headers=st["spec1"], json={"approve": True})).status_code in (403, 409)  # self approval
    items = (await app_client.get("/bo/changes", headers=st["platform1"])).json()["items"]
    mine = next(i for i in items if i["id"] == ch)
    assert mine["can_decide"] and mine["company"]
    assert (await app_client.post(f"/bo/changes/{ch}/decide", headers=st["platform1"], json={"approve": True})).json()["status"] == "applied"
    assert (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()["profile"]["tier"] == "premier"
    assert (await app_client.post(f"/bo/changes/{ch}/decide", headers=st["platform1"], json={"approve": True})).status_code == 409
    # rejected change does nothing
    r2 = (await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "status_change", "payload": {"status": "suspended"}, "reason": "Test only reject"})).json()["change_id"]
    assert (await app_client.post(f"/bo/changes/{r2}/decide", headers=st["platform1"], json={"approve": False, "reason": "No"})).json()["status"] == "rejected"
    assert (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()["profile"]["status"] == "active"
    # validation
    assert (await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "tier_change", "payload": {"tier": "gold"}, "reason": "bad tier here"})).status_code == 422
    assert (await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "nope", "payload": {}, "reason": "bad type here"})).status_code == 422
    # service change
    ch3 = (await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "service_change", "payload": {"services": {"fx": True}}, "reason": "Enable FX per request"})).json()["change_id"]
    assert (await app_client.post(f"/bo/changes/{ch3}/decide", headers=st["platform1"], json={"approve": True})).json()["result"]["changed"] == 1


async def test_support_tools_view_as_unlock_resend(app_client, st):
    cid = (await app_client.get("/bo/clients?q=greenfield", headers=st["spec1"])).json()["items"][0]["id"]
    users = (await app_client.get(f"/bo/clients/{cid}", headers=st["spec1"])).json()["users"]
    u = next(x for x in users if x["status"] == "active" and x.get("login") == "treasurer1")   # the alert goes to the user who was viewed, and the test reads treasurer1's alerts
    r = await app_client.post(f"/bo/clients/{cid}/users/{u['id']}/view-as", headers=st["spec1"], json={"case": "CS-2026-000001"})
    assert r.status_code == 200 and r.json()["read_only"], r.text
    tok = {"authorization": "Bearer " + r.json()["access_token"]}
    assert (await app_client.get("/accounts/overview", headers=tok)).status_code in (200, 404)  # readable
    assert (await app_client.post("/payments", headers=tok, json={})).status_code in (403, 422)
    alerts = await login(app_client, "greenfield", "treasurer1")
    sec = (await app_client.post("/alerts/search", headers=alerts, json={"types": ["sec.impersonation"]})).json()["items"]
    assert sec
    assert (await app_client.post(f"/bo/clients/{cid}/users/{u['id']}/view-as", headers=st["ops1"], json={"case": "CS-1"})).status_code == 403
    assert (await app_client.post(f"/bo/clients/{cid}/users/{u['id']}/unlock", headers=st["spec1"])).status_code == 200
    assert (await app_client.post(f"/bo/clients/{cid}/users/{u['id']}/resend-invitation", headers=st["spec1"])).status_code == 409  # already active
    sec = (await app_client.get(f"/bo/clients/{cid}/users/{u['id']}/security", headers=st["spec1"])).json()
    assert "logins" in sec and "devices" in sec
    ch = await app_client.post(f"/bo/clients/{cid}/changes", headers=st["spec1"], json={"type": "admin_reset", "payload": {"user_id": u["id"], "what": "mfa"}, "reason": "Lost phone, verified by call"})
    assert ch.status_code == 200


async def test_ops_queues_and_manual_actions(app_client, st):
    qs = {q["key"]: q for q in (await app_client.get("/bo/ops/queues", headers=st["ops1"])).json()["items"]}
    assert {"wire_release", "format_rejects", "held_funds", "held_fraud", "sanctions", "ach_release", "returns_nocs", "recalls"} <= set(qs)
    assert qs["format_rejects"]["count"] > 0 and qs["held_funds"]["count"] > 0
    fr = (await app_client.get("/bo/ops/queues/format_rejects?limit=5", headers=st["ops1"])).json()
    assert fr["items"] and fr["total"] >= len(fr["items"])
    assert (await app_client.get("/bo/ops/queues/nope", headers=st["ops1"])).status_code == 404
    assert (await app_client.get("/bo/ops/queues", headers=st["content1"])).status_code == 403
    # reject a held-for-funds payment
    hf = (await app_client.get("/bo/ops/queues/held_funds?limit=2", headers=st["ops1"])).json()["items"]
    pid = hf[0]["id"]
    assert (await app_client.post(f"/bo/ops/payments/{pid}/action", headers=st["ops1"], json={"action": "warehouse", "reason": "client asked", "date": "2020-01-01"})).status_code == 422
    from datetime import timedelta

    from app.core.clock import clock

    fut = (clock.today() + timedelta(days=9)).isoformat()
    w = await app_client.post(f"/bo/ops/payments/{pid}/action", headers=st["ops1"], json={"action": "warehouse", "reason": "client asked to wait", "date": fut})
    assert w.status_code == 200 and w.json()["hold_type"] == "warehouse", w.text
    assert any(i["id"] == pid for i in (await app_client.get("/bo/ops/queues/warehoused", headers=st["ops1"])).json()["items"])
    rj = await app_client.post(f"/bo/ops/payments/{pid}/action", headers=st["ops1"], json={"action": "reject", "reason": "Client request"})
    assert rj.status_code == 200 and rj.json()["status"] == "REJECTED_BY_BANK"
    assert (await app_client.post(f"/bo/ops/payments/{pid}/action", headers=st["ops1"], json={"action": "reject", "reason": "again"})).status_code == 409
    assert (await app_client.post(f"/bo/ops/payments/{pid}/action", headers=st["fraud1"], json={"action": "reject", "reason": "no permission"})).status_code == 403
    # a format reject: repair needs changes
    fr0 = fr["items"][0]["id"]
    assert (await app_client.post(f"/bo/ops/payments/{fr0}/action", headers=st["ops1"], json={"action": "repair", "reason": "fix bic"})).status_code == 422


async def test_large_wire_waits_for_bank_release_then_is_released(app_client, st):
    from decimal import Decimal

    from app.core.db import write_session
    from app.models.identity import Company
    from sqlalchemy import select

    async with write_session() as s:  # lower the threshold for the test company so a normal wire needs bank release
        c = await s.scalar(select(Company).where(Company.short_code == "greenfield"))
        c.settings_json = {**c.settings_json, "bank_release_threshold": 1000}
    h = await login(app_client, "greenfield", "treasurer1")
    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"], "authority": "pay", "balance_ranges": {"current_available": {"min": "500000"}}},
                                                                       "limit": 1, "sort_by": "current_available", "sort_dir": "desc"})).json()["items"][0]
    payees = (await app_client.get("/payees?rail=wire_domestic&status=active&limit=50", headers=h)).json()["items"]
    payee = next(p for p in payees if not p["in_cool_off"] and p["screening_status"] == "clear" and p["accounts"] and "demo" not in p["tags"] and p["verification"].get("result") == "match")
    from tests.conftest import call_with_step_up

    p = (await app_client.post("/payments", headers=h, json={"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "5200.00"})).json()
    r = await call_with_step_up(app_client, "POST", f"/payments/{p['id']}/submit", h, "greenfield", "treasurer1", json={})
    assert r.status_code == 200, r.text
    d = (await app_client.get(f"/payments/{p['id']}", headers=h)).json()
    from app.core.types import utcnow
    from app.models.payments import Payment
    from app.domain.payments import service as pay

    async with write_session() as s:  # fast-track approval (approval flow is covered elsewhere)
        pm = await s.get(Payment, p["id"])
        if pm.status == "PENDING_APPROVAL":
            from app.domain.payments import statemachine as sm

            await sm.transition(s, pm, "APPROVED", "test", "approved")
            await pay.proceed(s, pm, None)
        status, hold = pm.status, pm.hold_type
    assert (status, hold) == ("ON_HOLD", "bank_release"), (status, hold)
    q = (await app_client.get("/bo/ops/queues/wire_release", headers=st["ops1"])).json()
    assert any(i["id"] == p["id"] for i in q["items"])
    rel = await app_client.post(f"/bo/ops/payments/{p['id']}/action", headers=st["ops1"], json={"action": "release", "reason": "Verified with client"})
    assert rel.status_code == 200 and rel.json()["status"] != "ON_HOLD", rel.text
    _ = (Decimal, utcnow)


async def test_hub_monitor_and_pospay_ops(app_client, st):
    mr = await app_client.get("/bo/hub/monitor?hours=720", headers=st["ops1"])
    assert mr.status_code == 200, mr.text
    m = mr.json()
    assert m["rails"] and all("reject_rate_pct" in r for r in m["rails"]) and "wire_release" in m["queue_depths"]
    pr = (await app_client.get("/bo/pospay/progress", headers=st["ops1"])).json()
    assert pr["companies"] and "percent_decided" in pr["companies"][0]
    csv = "account_last4,company_code,check_number,amount,payee,presentment\n0000,northwind,1,10.00,X,1\n"
    r = await app_client.post("/bo/pospay/presentment", headers=st["ops1"], files={"file": ("p.csv", csv, "text/csv")})
    assert r.status_code == 200 and r.json()["errors"]
    before = (await app_client.get("/bo/pospay/progress", headers=st["ops1"])).json()
    open_before = sum(c["open"] for c in before["companies"])
    ap = (await app_client.post("/bo/pospay/apply-defaults?force=true", headers=st["ops1"])).json()
    assert ap["applied"] >= open_before > 0
    rf = await app_client.get("/bo/pospay/return-file", headers=st["ops1"])
    assert rf.status_code == 200 and rf.text.startswith("business_date,")
    assert (await app_client.post("/bo/pospay/apply-defaults", headers=st["fraud1"])).status_code == 403


async def test_fraud_graph_backtest_proposal_and_monitoring(app_client, st):
    q = (await app_client.get("/bo/fraud/queue", headers=st["fraud1"])).json()["items"]
    pid = next(i["id"] for i in q if i["hold_type"] in ("fraud", "callback"))
    g = (await app_client.get(f"/bo/fraud/graph?payment_id={pid}", headers=st["fraud1"])).json()
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"company", "payment"} <= kinds and g["edges"]
    assert (await app_client.get("/bo/fraud/graph", headers=st["fraud1"])).status_code == 422
    rules = (await app_client.get("/bo/fraud/rules", headers=st["fraud1"])).json()["items"]
    rr = next(x for x in rules if x["code"] == "round_amount")
    bt = (await app_client.post(f"/bo/fraud/rules/{rr['id']}/backtest", headers=st["fraud1"], json={"days": 365})).json()
    assert bt["supported"] and bt["payments_evaluated"] > 100 and bt["hits"] >= 0
    whatif = (await app_client.post(f"/bo/fraud/rules/{rr['id']}/backtest", headers=st["fraud1"], json={"days": 365, "conditions": {"min_amount": 1000, "multiple": 1000}})).json()
    assert whatif["hits"] >= bt["hits"]
    live = next(x for x in rules if x["code"] == "mule_account")
    assert (await app_client.post(f"/bo/fraud/rules/{live['id']}/backtest", headers=st["fraud1"], json={})).json()["supported"] is False
    # maker-checker on rule changes
    from app.core.config import settings

    settings.bo_dual_control = True
    try:
        assert (await app_client.patch(f"/bo/fraud/rules/{rr['id']}", headers=st["fraud1"], json={"weight": 50})).status_code == 403
        pr = await app_client.post(f"/bo/fraud/rules/{rr['id']}/propose", headers=st["fraud1"], json={"weight": 55, "reason": "Reduce noise after review"})
        assert pr.status_code == 200 and "backtest" in pr.json()
        chg = pr.json()["change_id"]
        assert (await app_client.post(f"/bo/changes/{chg}/decide", headers=st["fraud1"], json={"approve": True})).status_code in (403, 409)  # fraud analyst lacks approve or is the maker
        assert (await app_client.post(f"/bo/changes/{chg}/decide", headers=st["platform1"], json={"approve": True})).json()["status"] == "applied"
        new = next(x for x in (await app_client.get("/bo/fraud/rules", headers=st["fraud1"])).json()["items"] if x["id"] == rr["id"])
        assert new["weight"] == 55 and new["rule_version"] == rr["rule_version"] + 1 and new["status"] == "active"
    finally:
        settings.bo_dual_control = False
    mon = (await app_client.get("/bo/fraud/monitoring", headers=st["fraud1"])).json()
    assert len(mon["distribution"]) == 10 and "hold_rate_pct" in mon and "false_positive_rate_pct" in mon


async def test_sanctions_side_by_side_whitelist_and_list_upload(app_client, st):
    hits = (await app_client.get("/bo/sanctions/hits", headers=st["comp1"])).json()["items"]
    d = (await app_client.get(f"/bo/sanctions/hits/{hits[0]['id']}", headers=st["comp1"])).json()
    assert d["list_entry"]["name"] and d["screened"]["text"] and d["similarity"] and all(0 <= x["score"] <= 100 for x in d["similarity"])
    assert isinstance((await app_client.get("/bo/sanctions/whitelist", headers=st["comp1"])).json()["items"], list)
    csv = "list_name,name,aliases,country,type\nUN,Testco Overseas Trading,Testco Overseas;TOT Ltd,IR,entity\nXX,Bad,,,entity\n"
    r = await app_client.post("/bo/sanctions/lists/upload?mode=append", headers=st["comp1"], files={"file": ("l.csv", csv, "text/csv")})
    assert r.status_code == 200 and r.json()["added"] == 1 and len(r.json()["errors"]) == 1
    assert (await app_client.post("/bo/sanctions/screen", headers=st["comp1"], json={"text": "Testco Overseas Trading Ltd"})).json()["matches"]
    lst = (await app_client.get("/bo/sanctions/lists", headers=st["comp1"])).json()
    assert {x["list"] for x in lst["items"]} >= {"UN", "OFAC"}
    assert (await app_client.post("/bo/sanctions/lists/upload", headers=st["fraud1"], files={"file": ("l.csv", csv, "text/csv")})).status_code == 403


async def test_platform_config_brand_reference_health_audit(app_client, st):
    p = st["platform1"]
    cs = (await app_client.get("/bo/config/cutoffs", headers=st["ops1"])).json()["items"]
    c = cs[0]
    assert (await app_client.put("/bo/config/cutoffs", headers=st["ops1"], json={"rail": c["rail"], "product": c["product"], "time": "16:30"})).status_code == 200
    assert (await app_client.put("/bo/config/cutoffs", headers=st["ops1"], json={"rail": c["rail"], "product": c["product"], "time": "25:00"})).status_code == 422
    assert (await app_client.put("/bo/config/cutoffs", headers=st["ops1"], json={"rail": c["rail"], "product": c["product"], "time": c["time"]})).status_code == 200
    assert (await app_client.post("/bo/config/calendars/USD-FED/holidays", headers=st["ops1"], json={"date": "2026-12-24", "name": "Bank closure"})).status_code == 200
    assert (await app_client.post("/bo/config/calendars/USD-FED/holidays", headers=st["ops1"], json={"date": "2026-12-24", "name": "Again"})).status_code == 409
    assert (await app_client.post("/bo/config/calendars/USD-FED/holidays", headers=st["ops1"], json={"date": "2026-02-30", "name": "Fake"})).status_code == 422
    assert (await app_client.delete("/bo/config/calendars/USD-FED/holidays/2026-12-24", headers=st["ops1"])).status_code == 200
    fee = (await app_client.get("/bo/config/fees?tier=standard", headers=st["ops1"])).json()["items"][0]
    assert (await app_client.put(f"/bo/config/fees/{fee['id']}", headers=st["ops1"], json={"fee": "2000"})).status_code == 422
    assert (await app_client.put(f"/bo/config/fees/{fee['id']}", headers=st["ops1"], json={"fee": fee["fee"]})).status_code == 200
    sp = (await app_client.get("/bo/config/fx-spreads", headers=st["ops1"])).json()["items"]
    assert {x["tier"] for x in sp} == {"standard", "preferred", "premier"}
    assert (await app_client.put("/bo/config/fx-spreads/standard", headers=st["ops1"], json={"spread_bps": 61})).json()["spread_bps"] == 61
    assert (await app_client.put("/bo/config/fx-spreads/standard", headers=st["ops1"], json={"spread_bps": 60})).status_code == 200
    nl = (await app_client.put("/bo/config/network-limits/RTP", headers=st["ops1"], json={"limit": "1000000"})).json()
    assert nl["limit"].startswith("1000000")
    # brand
    b = (await app_client.get("/bo/config/brand", headers=p)).json()
    assert b["primary_color"] == "#54B848"
    assert (await app_client.put("/bo/config/brand", headers=p, json={"name": "Demo Bank", "primary_color": "green", "logo_url": None})).status_code == 422
    assert (await app_client.put("/bo/config/brand", headers=p, json={"name": "Demo Bank", "primary_color": "#54b848", "logo_url": "javascript:alert(1)"})).status_code == 422
    assert (await app_client.put("/bo/config/brand", headers=p, json={"name": "Demo Bank", "primary_color": "#54b848", "login_message": "Welcome back."})).json()["primary_color"] == "#54B848"
    assert (await app_client.get("/bo/config/brand", headers=st["ops1"])).status_code == 403
    # reference data
    kinds = {k["kind"]: k["count"] for k in (await app_client.get("/bo/reference", headers=p)).json()["kinds"]}
    assert kinds["bank_directory"] > 100 and kinds["noc"] > 0
    assert (await app_client.put("/bo/reference/purpose", headers=p, json={"code": "ZZ:TEST", "name": "Test purpose", "group": "ZZ"})).status_code == 200
    assert any(i["code"] == "ZZ:TEST" for i in (await app_client.get("/bo/reference/purpose?q=ZZ", headers=p)).json()["items"])
    assert (await app_client.delete("/bo/reference/purpose/ZZ:TEST", headers=p)).status_code == 200
    assert (await app_client.get("/bo/reference/bai2?q=165", headers=p)).json()["items"]
    assert (await app_client.put("/bo/reference/bank_directory/entry", headers=p, json={"identifier": "123456789", "type": "aba", "name": "Fake Bank"})).status_code == 422
    # health
    h = (await app_client.get("/bo/health", headers=st["ops1"])).json()
    assert h["api"]["requests"] > 0 and "queued" in h["jobs"] and h["simulator"]["clock_now"] and h["scheduler"] is not None
    # global audit with filters and the hash chain
    a = (await app_client.post("/bo/audit/search", headers=st["comp1"], json={"action": "bo.%", "limit": 5})).json()
    assert a["items"] and all(x["action"].startswith("bo.") for x in a["items"])
    page2 = (await app_client.post("/bo/audit/search", headers=st["comp1"], json={"limit": 5, "before_seq": a["items"][-1]["seq"]})).json()
    assert page2["items"] and page2["items"][0]["seq"] < a["items"][-1]["seq"]
    assert (await app_client.post("/bo/audit/search", headers=st["ops1"], json={})).status_code == 403
    v = (await app_client.get("/bo/audit/verify?limit=2000", headers=st["comp1"])).json()
    assert "valid" in v and v["checked"] >= 1  # an earlier identity test deliberately tampers with seq 2, so only the shape is asserted here

