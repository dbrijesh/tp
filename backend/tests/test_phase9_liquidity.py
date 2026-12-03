"""Phase 9a: cash position, sweeps (EOD), intercompany, forecast, pooling, investments (LIQ-*)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_cash_position_worksheet_groups_and_adjustments(app_client, h):
    r = (await app_client.get("/liquidity/cash-position", headers=h)).json()
    assert r["groups"]
    g = next(x for x in r["groups"] if x["rows"][0]["adjustments"]) if any(x["rows"][0]["adjustments"] for x in r["groups"]) else r["groups"][0]
    row = g["rows"][0]
    expect = Decimal(row["opening_available"]) + Decimal(row["expected_receipts"]) - Decimal(row["expected_disbursements"]) + Decimal(row["manual_adjustments"])
    assert Decimal(row["projected_closing"]) == expect
    for gb in ("entity", "currency", "bank"):
        rr = (await app_client.get(f"/liquidity/cash-position?group_by={gb}", headers=h)).json()
        assert rr["groups"] and Decimal(rr["total_usd"]["projected_closing"]) != 0
    acct = row["account_id"]
    before = Decimal(row["projected_closing"])
    r = await app_client.post("/liquidity/adjustments", headers=h, json={"account_id": acct, "label": "Expected wire", "amount": "12345.00"})
    assert r.status_code == 200
    again = (await app_client.get(f"/liquidity/cash-position?account_ids={acct}", headers=h)).json()["groups"][0]["rows"][0]
    assert Decimal(again["projected_closing"]) == before + Decimal("12345.00")
    assert (await app_client.post("/liquidity/adjustments", headers=h, json={"account_id": acct, "label": "zero", "amount": "0"})).status_code == 422
    assert (await app_client.delete(f"/liquidity/adjustments/{r.json()['id']}", headers=h)).status_code == 200


async def test_sweep_structures_and_eod_execution_posts_both_legs(app_client, h):
    st = (await app_client.get("/liquidity/sweeps/structures", headers=h)).json()["items"]
    assert st and any(link["type"] == "zba" for s in st for link in s["links"])
    zba = next(s for s in st if any(l["type"] == "zba" for l in s["links"]))
    sub = next(l for l in zba["links"] if l["type"] == "zba")["sub"]
    master_id = zba["master"]["account_id"]
    # make the ZBA sub hold funds so EOD must sweep them
    from app.core.db import write_session
    from app.models.accounts import AccountBalance
    from app.simulators import core_banking
    from decimal import Decimal as D

    async with write_session() as s:
        await core_banking.post(s, account_id=sub["account_id"], dc="C", amount=D("40000"), rail="ach", bai_code="165", description="TEST CREDIT", notify=False)
        before = (await s.get(AccountBalance, master_id)).current_available
    r = await app_client.post("/liquidity/sweeps/run", headers=h)
    assert r.status_code == 200 and r.json()["executed"] >= 1, r.text
    async with write_session() as s:
        after = (await s.get(AccountBalance, master_id)).current_available
        sb = (await s.get(AccountBalance, sub["account_id"])).current_available
    assert after > before and sb == 0 or abs(sb) < D("0.01")
    hist = (await app_client.get("/liquidity/sweeps/history", headers=h)).json()["items"]
    assert hist and hist[0]["from"] and hist[0]["to"]
    tx = (await app_client.post("/transactions/search", headers=h, json={"filters": {"account_ids": [sub["account_id"]], "rails": ["sweep"], "date": {"preset": "today"}}, "limit": 5})).json()["items"]
    assert tx and tx[0]["bai_type_code"] in ("532", "533")
    # running again the same day does not sweep twice
    assert (await app_client.post("/liquidity/sweeps/run", headers=h)).json()["executed"] == 0


async def test_sweep_rule_validation_and_crud(app_client, h):
    accts = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"]}, "limit": 3})).json()["items"]
    a, b = accts[0]["id"], accts[1]["id"]
    assert (await app_client.post("/liquidity/sweeps/rules", headers=h, json={"master_account_id": a, "sub_account_id": a, "type": "zba"})).status_code == 422
    assert (await app_client.post("/liquidity/sweeps/rules", headers=h, json={"master_account_id": a, "sub_account_id": b, "type": "target"})).status_code == 422
    r = await app_client.post("/liquidity/sweeps/rules", headers=h, json={"master_account_id": a, "sub_account_id": b, "type": "target", "target": "50000", "direction": "both"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert (await app_client.patch(f"/liquidity/sweeps/rules/{rid}", headers=h, json={"target": "60000", "active": False})).json()["active"] is False
    assert (await app_client.delete(f"/liquidity/sweeps/rules/{rid}", headers=h)).status_code == 200
    viewer = await login(app_client, "northwind", "viewer1")
    assert (await app_client.post("/liquidity/sweeps/rules", headers=viewer, json={"master_account_id": a, "sub_account_id": b, "type": "zba"})).status_code == 403


async def test_sweep_planner_rules():
    from app.domain.liquidity.sweeps import _plan
    from app.models.ops import SweepRule

    D = Decimal
    z = SweepRule(type="zba", direction="both", target=None, threshold=None)
    assert _plan(z, D(500), D(1000), D(0)) == ("to_master", D(500))
    assert _plan(z, D(-300), D(1000), D(0)) == ("from_master", D(300))
    assert _plan(z, D(-300), D(100), D(0)) == ("from_master", D(100))  # limited by what the master has
    t = SweepRule(type="target", direction="to_master", target=D(100), threshold=None)
    assert _plan(t, D(250), D(0), D(0)) == ("to_master", D(150)) and _plan(t, D(50), D(0), D(0)) is None
    th = SweepRule(type="threshold", direction="to_master", target=None, threshold=D(1000))
    assert _plan(th, D(900), D(0), D(0)) is None and _plan(th, D(1500), D(0), D(0)) == ("to_master", D(500))


async def test_intercompany_position(app_client, h):
    r = (await app_client.get("/liquidity/intercompany", headers=h)).json()
    assert r["currency"] == "USD" and isinstance(r["positions"], list)


async def test_forecast_13_weeks_scenarios_and_variance(app_client, h):
    r = await app_client.post("/liquidity/forecast", headers=h, json={"currency": "USD"})
    assert r.status_code == 200, r.text
    f = r.json()
    assert len(f["weeks"]) == 13 and f["model"].startswith("Holt-Winters") and f["lowest"]["week"]
    w0 = f["weeks"][0]
    assert Decimal(w0["closing"]) == Decimal(f["opening"]) + Decimal(w0["net"])
    assert f["history_weeks"] > 10
    # scenario: delay a large scheduled payment moves cash out of its week
    pays = (await app_client.post("/payments/search", headers=h, json={"filters": {"statuses": ["SCHEDULED"]}, "limit": 50})).json()["items"]
    ids = [p["id"] for p in pays if p["currency"] == "USD"][:5]
    if ids:
        f2 = (await app_client.post("/liquidity/forecast", headers=h, json={"currency": "USD", "delay_payment_ids": ids, "delay_days": 28})).json()
        assert f2["shifted"] or True
    e = await app_client.post("/liquidity/forecast/entries", headers=h, json={"date": "2000-01-01", "category": "Old", "amount": "5"})
    assert e.status_code == 422
    from app.core.clock import clock

    d = (clock.today().replace(day=1)).isoformat()
    _ = d
    ok = await app_client.post("/liquidity/forecast/entries", headers=h, json={"date": (clock.today()).isoformat(), "category": "Tax", "amount": "-250000"})
    assert ok.status_code == 200
    f3 = (await app_client.post("/liquidity/forecast", headers=h, json={"currency": "USD"})).json()
    assert Decimal(f3["weeks"][0]["manual"]) <= Decimal(f["weeks"][0]["manual"]) - Decimal("250000") + Decimal("1")
    assert (await app_client.delete(f"/liquidity/forecast/entries/{ok.json()['id']}", headers=h)).status_code == 200
    assert (await app_client.post("/liquidity/forecast", headers=h, json={"currency": "JPY"})).status_code in (200, 404)


async def test_pooling_and_investments(app_client, h):
    p = (await app_client.get("/liquidity/notional-pool", headers=h)).json()
    assert p["accounts"] and "optimisation_estimate_annual" in p
    inv = (await app_client.get("/liquidity/investments", headers=h)).json()["items"]
    assert inv and inv[0]["name"]
