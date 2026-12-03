"""SAM-76: transaction types and groups. Adding, changing and retiring a host code goes through the two-person approval and can be rolled back."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from app.core.db import write_session
from app.models.fileops import ConfigChange
from app.models.sam import TxnCodeMap
from tests.conftest import login

CODE = "ZT901"


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"maker": await login(app_client, None, "spec1", staff=True), "c1": await login(app_client, None, "platform1", staff=True), "c2": await login(app_client, None, "platform2", staff=True),
            "client": await login(app_client, "northwind", "treasurer1")}


async def test_txn_type_lifecycle(app_client, hs):
    c = app_client
    body = {"host_code": CODE, "master_type": "Payroll credit", "bai2_code": "142", "iso_code": "PMNT-ICDT-SALA", "groups": ["payroll", "credits"], "split_by_context": False}
    try:
        assert (await c.post("/sam/txn-types", headers=hs["client"], json=body)).status_code == 403                                  # clients have no say in the host map
        assert (await c.post("/sam/txn-types", headers=hs["maker"], json={**body, "bai2_code": "ab"})).status_code == 422          # BAI2 codes are digits
        ch = (await c.post("/sam/txn-types", headers=hs["maker"], json=body)).json()
        assert ch["status"] == "pending" and ch["required_approvals"] == 2
        assert CODE not in [t["host_code"] for t in (await c.get("/sam/txn-types", headers=hs["maker"])).json()["items"]]            # nothing happens until approved
        pend = (await c.get("/sam/txn-types", headers=hs["maker"])).json()["pending"]
        assert any(p["host_code"] == CODE for p in pend)
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["maker"], json={})).status_code == 403                    # not the maker
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["c1"], json={})).json()["status"] == "pending"           # first of two
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["c2"], json={})).json()["status"] == "applied"
        lst = (await c.get("/sam/txn-types", headers=hs["maker"], params={"q": CODE})).json()
        assert [t["host_code"] for t in lst["items"]] == [CODE] and lst["items"][0]["groups"] == ["credits", "payroll"] and "payroll" in lst["groups"]
        assert [t["host_code"] for t in (await c.get("/sam/txn-types", headers=hs["maker"], params={"group": "payroll"})).json()["items"]].count(CODE) == 1

        edit = (await c.post("/sam/txn-types", headers=hs["maker"], json={**body, "master_type": "Salary credit", "groups": ["payroll"]})).json()
        assert {d["path"] for d in edit["review_json"]["diff"]} >= {"master_type", "groups"}                                         # the checker sees what changes
        await c.post(f"/sam/changes/{edit['id']}/approve", headers=hs["c1"], json={})
        await c.post(f"/sam/changes/{edit['id']}/approve", headers=hs["c2"], json={})
        assert (await c.get("/sam/txn-types", headers=hs["maker"], params={"q": CODE})).json()["items"][0]["master_type"] == "Salary credit"
        rb = await c.post(f"/sam/changes/{edit['id']}/rollback", headers=hs["c1"])
        assert rb.status_code == 200, rb.text
        back = (await c.get("/sam/txn-types", headers=hs["maker"], params={"q": CODE})).json()["items"][0]
        assert back["master_type"] == "Payroll credit" and back["groups"] == ["credits", "payroll"]                                  # the old mapping is back

        ret = (await c.post(f"/sam/txn-types/{CODE}/retire", headers=hs["maker"])).json()
        await c.post(f"/sam/changes/{ret['id']}/approve", headers=hs["c1"], json={})
        await c.post(f"/sam/changes/{ret['id']}/approve", headers=hs["c2"], json={})
        assert (await c.get("/sam/txn-types", headers=hs["maker"], params={"q": CODE})).json()["items"][0]["status"] == "retired"
        assert (await c.post(f"/sam/txn-types/{CODE}/retire", headers=hs["maker"])).status_code == 404                              # already retired
    finally:
        async with write_session() as s:
            await s.execute(delete(TxnCodeMap).where(TxnCodeMap.host_code == CODE))
            await s.execute(delete(ConfigChange).where(ConfigChange.object_key == CODE))
