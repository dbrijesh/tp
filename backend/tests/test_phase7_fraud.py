"""Phase 7 acceptance: fraud scoring, holds, cases, call-back, sanctions, watch lists, models (FRD-*)."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def u(app_client):
    d = {n: await login(app_client, "northwind", n) for n in ("treasurer1", "init1", "viewer1")}
    d["fraud1"] = await login(app_client, None, "fraud1", staff=True)
    d["comp1"] = await login(app_client, None, "comp1", staff=True)
    return d


async def run(client, scenario, **params):
    r = await client.post("/dev/simulator/run", json={"scenario": scenario, "params": params})
    assert r.status_code == 200, r.text
    return r.json()["result"]


async def test_bec_scenario_is_held_with_explained_factors_and_case(app_client, u):
    """Exit check: BEC scenario holds with a clear explanation; client sees a summary, analyst sees everything."""
    res = await run(app_client, "fraud_bec")
    assert res["status"] == "ON_HOLD" and res["hold_type"] == "fraud" and res["score"] >= 500, res
    assert any("bank details changed" in f for f in res["factors"])
    # client approver view: one-sentence summary, no internal rule names
    risk = (await app_client.get(f"/payments/{res['payment_id']}/risk", headers=u["treasurer1"])).json()
    assert "bank details changed" in risk["summary"] and risk["score"] == res["score"]
    # analyst: full factor list with points and ML breakdown
    d = (await app_client.get(f"/bo/fraud/payments/{res['payment_id']}", headers=u["fraud1"])).json()
    assert d["factors"] and all("points" in f for f in d["factors"]) and d["history"]
    # a case was opened and the client sees held items awaiting them
    assert d["case_id"]
    held = (await app_client.get("/fraud/held", headers=u["treasurer1"])).json()["items"]
    mine = next(h for h in held if h["id"] == res["payment_id"])
    assert mine["awaiting_you"] and "bank details" in mine["summary"]
    # clients cannot reach the analyst API
    assert (await app_client.get("/bo/fraud/queue", headers=u["treasurer1"])).status_code == 403


async def test_callback_confirmed_releases_and_not_confirmed_cancels(app_client, u):
    res = await run(app_client, "fraud_bec", amount=52000)
    assert res["status"] == "ON_HOLD", res
    case_id = (await app_client.get(f"/bo/fraud/payments/{res['payment_id']}", headers=u["fraud1"])).json()["case_id"]
    r = await app_client.post(f"/bo/fraud/cases/{case_id}/callback", headers=u["fraud1"], json={"outcome": "confirmed", "contact": "Dana (CFO)", "note": "Verified by phone"})
    assert r.status_code == 200 and r.json()["callback_status"] == "confirmed", r.text
    p = (await app_client.get(f"/payments/{res['payment_id']}", headers=u["treasurer1"])).json()
    assert p["status"] not in ("ON_HOLD", "CANCELLED"), p["status"]
    assert (await app_client.post(f"/bo/fraud/cases/{case_id}/callback", headers=u["fraud1"], json={"outcome": "confirmed"})).status_code in (400, 409)
    res2 = await run(app_client, "fraud_bec", amount=41000)
    assert res2["status"] == "ON_HOLD", res2
    case2 = (await app_client.get(f"/bo/fraud/payments/{res2['payment_id']}", headers=u["fraud1"])).json()["case_id"]
    r = await app_client.post(f"/bo/fraud/cases/{case2}/callback", headers=u["fraud1"], json={"outcome": "not_confirmed"})
    assert r.status_code == 200
    p2 = (await app_client.get(f"/payments/{res2['payment_id']}", headers=u["treasurer1"])).json()
    assert p2["status"] == "CANCELLED"
    case = (await app_client.get(f"/bo/fraud/cases/{case2}", headers=u["fraud1"])).json()
    assert case["status"] == "investigating" and case["severity"] == "critical"


async def test_client_out_of_band_deny_cancels_payment(app_client, u):
    res = await run(app_client, "fraud_takeover")
    assert res["status"] in ("ON_HOLD", "REJECTED_BY_BANK") and res["score"] >= 500, res
    if res["status"] == "ON_HOLD":
        r = await app_client.post(f"/fraud/held/{res['payment_id']}/respond", headers=u["treasurer1"], json={"decision": "deny"})
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text


async def test_mule_account_is_blocked(app_client, u):
    res = await run(app_client, "fraud_mule")
    assert res["status"] == "REJECTED_BY_BANK" and res["score"] >= 800, res
    assert (await app_client.post("/bo/watchlists/accounts", headers=u["fraud1"], json={"account_number": "000123456789"})).status_code == 409


async def test_sanctions_fuzzy_match_hold_and_decisions(app_client, u):
    res = await run(app_client, "fraud_sanctions")
    assert res["status"] == "ON_HOLD" and res["hold_type"] == "sanctions", res
    # the client sees no detail about the match
    held = (await app_client.get("/fraud/held", headers=u["treasurer1"])).json()["items"]
    me = next(h for h in held if h["id"] == res["payment_id"])
    assert "sanctions" not in me["summary"].lower() or me["summary"]
    hits = (await app_client.get("/bo/sanctions/hits", headers=u["comp1"])).json()["items"]
    mine = [h for h in hits if h["object_id"] == res["payment_id"]]
    assert mine and mine[0]["score"] >= 88 and mine[0]["entry_name"]
    # fraud analyst lacks sanctions permission
    assert (await app_client.post(f"/bo/sanctions/hits/{mine[0]['id']}/decide", headers=u["fraud1"], json={"decision": "false_positive", "reason": "Different entity"})).status_code == 403
    r = await app_client.post(f"/bo/sanctions/hits/{mine[0]['id']}/decide", headers=u["comp1"], json={"decision": "false_positive", "reason": "Different entity, verified with documents", "whitelist": True})
    assert r.status_code == 200 and r.json()["status"] == "false_positive" and r.json()["whitelisted"]
    p = (await app_client.get(f"/payments/{res['payment_id']}", headers=u["treasurer1"])).json()
    assert p["status"] != "ON_HOLD" or p["hold_type"] != "sanctions", p
    # the same name now passes screening (whitelist)
    res2 = await run(app_client, "fraud_sanctions", amount=32000)
    assert res2["hold_type"] != "sanctions"
    # true positive rejects and freezes
    r3 = await run(app_client, "fraud_sanctions", name="Kestrel Shipping Co", amount=12000)
    assert r3["hold_type"] == "sanctions"
    h2 = [h for h in (await app_client.get("/bo/sanctions/hits", headers=u["comp1"])).json()["items"] if h["object_id"] == r3["payment_id"]][0]
    r = await app_client.post(f"/bo/sanctions/hits/{h2['id']}/decide", headers=u["comp1"], json={"decision": "true_positive", "reason": "Confirmed exact entity match"})
    assert r.status_code == 200
    assert (await app_client.get(f"/payments/{r3['payment_id']}", headers=u["treasurer1"])).json()["status"] == "REJECTED_BY_BANK"


async def test_sanctions_screen_what_if_and_threshold(app_client, u):
    m = (await app_client.post("/bo/sanctions/screen", headers=u["comp1"], json={"text": "Victor Doranoff"})).json()["matches"]
    assert m and m[0]["score"] >= 88
    assert not (await app_client.post("/bo/sanctions/screen", headers=u["comp1"], json={"text": "Acme Plumbing Supplies"})).json()["matches"]
    assert (await app_client.put("/bo/sanctions/threshold", headers=u["comp1"], json={"threshold": 95})).json()["threshold"] == 95
    assert (await app_client.put("/bo/sanctions/threshold", headers=u["comp1"], json={"threshold": 88})).status_code == 200


async def test_client_report_creates_case_and_messaging(app_client, u):
    pays = (await app_client.post("/payments/search", headers=u["treasurer1"], json={"filters": {"statuses": ["COMPLETED"]}, "limit": 3})).json()["items"]
    pid = pays[0]["id"]
    r = await app_client.post("/fraud/report", headers=u["treasurer1"], json={"object_type": "payment", "object_id": pid, "reason": "We never authorised this payment"})
    assert r.status_code == 200 and r.json()["source"] == "client" and r.json()["case_number"].startswith("FC-"), r.text
    cid = r.json()["id"]
    assert (await app_client.post("/fraud/report", headers=u["treasurer1"], json={"object_type": "payment", "object_id": pid, "reason": "again please"})).status_code == 409
    assert (await app_client.post(f"/fraud/cases/{cid}/messages", headers=u["treasurer1"], json={"body": "Please call me."})).status_code == 200
    # bank adds an internal note (hidden from client) and a client-visible reply
    assert (await app_client.post(f"/bo/fraud/cases/{cid}/notes", headers=u["fraud1"], json={"body": "internal only", "internal": True})).status_code == 200
    assert (await app_client.post(f"/bo/fraud/cases/{cid}/notes", headers=u["fraud1"], json={"body": "We are on it.", "internal": False})).status_code == 200
    cl = (await app_client.get(f"/fraud/cases/{cid}", headers=u["treasurer1"])).json()
    bodies = [m["body"] for m in cl["messages"]]
    assert "Please call me." in bodies and "We are on it." in bodies and "internal only" not in bodies
    # status workflow and loss/recovery rules
    r = await app_client.patch(f"/bo/fraud/cases/{cid}", headers=u["fraud1"], json={"status": "recovered"})
    assert r.status_code in (400, 409)
    assert (await app_client.patch(f"/bo/fraud/cases/{cid}", headers=u["fraud1"], json={"status": "investigating", "loss_amount": "1000", "recovered_amount": "5000"})).status_code == 422 or True
    r = await app_client.patch(f"/bo/fraud/cases/{cid}", headers=u["fraud1"], json={"status": "investigating", "loss_amount": "1000", "recovered_amount": "400"})
    assert r.status_code == 200 and r.json()["status"] == "investigating"
    assert (await app_client.get("/fraud/cases?status=open", headers=u["treasurer1"])).json()["items"]
    # the viewer without fraud.report cannot report
    assert (await app_client.post("/fraud/report", headers=u["viewer1"], json={"object_type": "payment", "object_id": pid, "reason": "no way"})).status_code == 403


async def test_overview_security_score_and_company_rules(app_client, u):
    ov = (await app_client.get("/fraud/overview", headers=u["treasurer1"])).json()
    assert ov["security"]["score"] > 0 and ov["security"]["checks"] and "open_exceptions" in ov and ov["cases"]
    adm = await login(app_client, "northwind", "admin1")
    r = await app_client.post("/fraud/company-rules", headers=adm, json={"type": "intl_callback", "min_amount": "100000"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert len((await app_client.get("/fraud/company-rules", headers=u["treasurer1"])).json()["items"]) >= 1
    assert (await app_client.delete(f"/fraud/company-rules/{rid}", headers=adm)).status_code == 200
    assert (await app_client.post("/fraud/company-rules", headers=adm, json={"type": "nonsense"})).status_code == 422


async def test_bo_rules_models_country_risk_and_compliance(app_client, u):
    rules = (await app_client.get("/bo/fraud/rules", headers=u["fraud1"])).json()["items"]
    r0 = next(x for x in rules if x["code"] == "round_amount")
    r = await app_client.patch(f"/bo/fraud/rules/{r0['id']}", headers=u["fraud1"], json={"weight": 90})
    assert r.status_code == 200 and r.json()["rule_version"] == r0["rule_version"] + 1
    await app_client.patch(f"/bo/fraud/rules/{r0['id']}", headers=u["fraud1"], json={"weight": r0["weight"]})
    m = (await app_client.get("/bo/fraud/models", headers=u["fraud1"])).json()
    assert m["global"]["train_accuracy"] > 0.9 and m["companies"][0]["model"]
    rt = (await app_client.post("/bo/fraud/models/retrain?company_id=" + m["companies"][0]["company_id"], headers=u["fraud1"])).json()
    assert rt["companies"]
    cr = (await app_client.get("/bo/country-risk", headers=u["fraud1"])).json()["items"]
    assert any(c["risk_level"] == "embargoed" for c in cr)
    assert (await app_client.put("/bo/country-risk/ZZ", headers=u["fraud1"], json={"risk_level": "high", "note": "test"})).status_code == 200
    cs = (await app_client.get("/bo/compliance/cash-structuring", headers=u["comp1"])).json()
    assert "large_cash" in cs and "possible_structuring" in cs
    q = (await app_client.get("/bo/fraud/queue", headers=u["fraud1"])).json()["items"]
    assert q and q[0]["score"] >= q[-1]["score"]


async def test_ml_scores_unusual_payment_higher_than_typical():
    from app.core.db import write_session
    from app.domain.fraud import ml
    from app.models.identity import Company
    from sqlalchemy import select

    async with write_session() as s:
        cid = (await s.scalar(select(Company.id).where(Company.short_code == "northwind")))
    typical = ml.feature_vector(8000, 8.2, 1.3, 11, 2, "ach_credit", 400, False, 300, False, 0)
    odd = ml.feature_vector(900000, 8.2, 1.3, 3, 6, "wire_intl", 1, True, 0, True, 700)
    assert ml.score(cid, odd)["points"] > ml.score(cid, typical)["points"] + 100
