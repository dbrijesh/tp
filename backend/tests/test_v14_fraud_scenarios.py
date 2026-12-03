"""Phase 7/14 exit check: all 10 demo fraud scenarios run from the control panel and leave the full trail (SPEC 10.1)."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio

PAYMENT_SCENARIOS = {
    "pospay_mismatch": None,  # #1 positive pay: exception rather than a payment
    "fraud_bec": {},  # #2
    "fraud_duplicate_wire": {},  # #3
    "fraud_sanctions": {},  # #4
    "fraud_velocity": {},  # #5
    "fraud_structuring": {},  # #6
    "fraud_new_payee_intl": {},  # #7
    "fraud_fx_anomaly": {},  # #8
    "fraud_mule": {},  # #9
}


async def run(client, name, params=None):
    r = await client.post("/dev/simulator/run", json={"scenario": name, "params": params or {}})
    assert r.status_code == 200, (name, r.text)
    return r.json()["result"]


async def test_all_ten_scenarios_leave_a_full_trail(app_client):
    fraud = await login(app_client, None, "fraud1", staff=True)
    h = await login(app_client, "northwind", "treasurer1")
    queue_before = {i["id"] for i in (await app_client.get("/bo/fraud/queue?limit=500", headers=fraud)).json()["items"]}
    held_ids = {}
    for name in PAYMENT_SCENARIOS:
        if name == "pospay_mismatch":
            res = await run(app_client, name)
            assert "AMOUNT_MISMATCH" in res["reasons"] and res["exception_id"], res
            continue
        from app.core.config import settings

        settings.fraud_velocity_multiplier = 1.0 if name == "fraud_velocity" else 1000.0  # the suite relaxes the velocity rule; this scenario needs it live
        res = await run(app_client, name)
        assert res["status"] in ("ON_HOLD", "REJECTED_BY_BANK"), (name, res["score"], res["factors"], res.get("payments_created"))
        if res["hold_type"] == "sanctions":  # a compliance hold: the trail is the screening hit, not a fraud score
            comp = await login(app_client, None, "comp1", staff=True)
            hits = (await app_client.get("/bo/sanctions/hits", headers=comp)).json()["items"]
            assert any(h["object_id"] == res["payment_id"] and h["score"] >= 88 for h in hits), name
            held_ids[name] = (res["payment_id"], None, "sanctions")
            continue
        assert res["score"] >= 200 and res["factors"], (name, res)
        # explanation for the analyst and the client
        d = (await app_client.get(f"/bo/fraud/payments/{res['payment_id']}", headers=fraud)).json()
        assert d["factors"] and all("points" in f for f in d["factors"]), name
        risk = (await app_client.get(f"/payments/{res['payment_id']}/risk", headers=h)).json()
        assert risk["score"] == res["score"], name
        held_ids[name] = (res["payment_id"], d["case_id"], res["hold_type"])
    # held items appear in the Back Office queue; each hold (not block or sanctions) opened a case
    queue_after = {i["id"] for i in (await app_client.get("/bo/fraud/queue?limit=500", headers=fraud)).json()["items"]}
    for name, (pid, case_id, hold) in held_ids.items():
        if hold in ("fraud", "callback"):
            assert pid in queue_after - queue_before and case_id, name  # blocked payments (mule) are queued with a case too
        if hold == "sanctions":
            assert pid in queue_after, name
    # client alerts include held payments
    alerts = (await app_client.post("/alerts/search", headers=h, json={"types": ["pay.held_fraud"], "limit": 100})).json()
    assert alerts["total"] >= 5


async def test_login_takeover_scenario_scores_login_and_payee_change(app_client):
    res = await run(app_client, "fraud_login_takeover")  # #10
    assert res["login_score"] >= 500 and res["payee_change_score"] >= 500 and res["outcome"] in ("hold", "block")
    fraud = await login(app_client, None, "fraud1", staff=True)
    cases = (await app_client.get("/bo/fraud/cases?status=open", headers=fraud)).json()["items"]
    mine = next(c for c in cases if c["case_number"] == res["case"])
    assert mine["type"] == "account_takeover" and mine["severity"] == "critical"
    h = await login(app_client, "northwind", "treasurer1")
    sec = (await app_client.post("/alerts/search", headers=h, json={"types": ["sec.new_device"], "limit": 10})).json()
    assert sec["total"] >= 1


async def test_multibank_drop_and_scenario_catalogue(app_client):
    res = await run(app_client, "multibank_files")
    assert {f["kind"] for f in res["files"]} == {"bai2", "mt940", "mt942", "camt053"}
    h = await login(app_client, "northwind", "treasurer1")
    inbox = (await app_client.get("/files?direction=in&limit=20", headers=h)).json()["items"]
    assert any(i["filename"].startswith("otherbank_") for i in inbox)
    cat = (await app_client.get("/dev/simulator")).json()
    keys = {s["key"] for g in cat.get("groups", []) for s in g.get("scenarios", [])} or {s["key"] for s in cat.get("scenarios", [])}
    assert {"fraud_bec", "fraud_duplicate_wire", "fraud_velocity", "fraud_structuring", "fraud_new_payee_intl", "fraud_fx_anomaly", "fraud_mule", "fraud_sanctions", "fraud_login_takeover", "pospay_mismatch", "multibank_files"} <= keys
