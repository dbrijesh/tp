"""NOTE-30: an approver sees a side-by-side view of a waiting recipient change, with bank-detail changes marked and account numbers masked."""
from __future__ import annotations

import pytest

from tests.conftest import call_with_step_up, login
from tests.test_phase4_payments import pick_payee


@pytest.fixture(scope="module")
async def hs(app_client):
    return {u: await login(app_client, "northwind", u) for u in ("init1", "appr1", "treasurer1")}


async def test_review_shows_before_and_after(app_client, hs):
    c, h = app_client, hs["init1"]
    payee = await pick_payee(c, h, "wire_domestic")
    assert (await c.get(f"/payees/{payee['id']}/review", headers=h)).status_code == 404                                              # nothing waiting yet
    acct = payee["accounts"][0]
    body = {"name": payee["name"] + " Ltd", "accounts": [{"id": acct["id"], "account_number": "55443322110"}]}
    r = await call_with_step_up(c, "PATCH", f"/payees/{payee['id']}", h, "northwind", "init1", json=body)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    try:
        rv = (await c.get(f"/payees/{payee['id']}/review", headers=hs["appr1"])).json()
        assert rv["kind"] == "change" and rv["bank_details_change"] is True and rv["cool_off_hours"] == 24
        by = {x["field"]: x for x in rv["changes"]}
        assert by["name"]["current"] == payee["name"] and by["name"]["proposed"] == payee["name"] + " Ltd" and by["name"]["bank_detail"] is False
        num = by[f"{acct['id']}.account_number"]
        assert num["bank_detail"] is True and num["proposed"].endswith("2110") and "55443322110" not in str(rv)                          # only the last four digits ever leave the server
        assert rv["request_id"]
        assert (await c.get(f"/payees/{payee['id']}/review", headers=await login(c, "greenfield", "treasurer1"))).status_code == 404         # another company cannot see it
    finally:
        rej = await call_with_step_up(c, "POST", f"/approvals/{rv['request_id']}/reject", hs["appr1"], "northwind", "appr1", json={"reason": "Test clean-up"})
        assert rej.status_code == 200, rej.text
    assert (await c.get(f"/payees/{payee['id']}/review", headers=h)).status_code == 404                                              # rejected: nothing waiting, details unchanged
