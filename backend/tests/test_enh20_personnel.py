"""SAM-94..99: personnel directory, HR feed, leaver workflow and approval limits."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.core.types import uuid7
from app.models.fileops import ConfigChange
from app.models.identity import User
from app.models.sam import HoldingCompany, Personnel
from tests.conftest import login

TEMP = ["E9001", "E9002"]


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"maker": await login(app_client, None, "spec1", staff=True), "checker": await login(app_client, None, "platform1", staff=True), "client": await login(app_client, "northwind", "treasurer1"), "ops": await login(app_client, None, "ops1", staff=True)}


async def test_directory_and_limits(app_client, hs):
    c = app_client
    assert (await c.get("/sam/personnel", headers=hs["client"])).status_code == 403
    lst = (await c.get("/sam/personnel", headers=hs["maker"], params={"q": "whitfield"})).json()
    assert [p["employee_id"] for p in lst["items"]] == ["E1012"] and lst["items"][0]["limits"]["wire_release"] == "25000000.00"      # money is a decimal string
    assert "Wire Ops" in lst["teams"]
    one = (await c.get("/sam/personnel/E1012", headers=hs["maker"])).json()
    assert one["reports"], "the supervisor has people reporting in"
    bad = await c.post("/sam/personnel/E1001/limits", headers=hs["maker"], json={"limits": {"wire_release": "-5"}})
    assert bad.status_code == 422 or bad.status_code == 400
    assert (await c.post("/sam/personnel/E1001/limits", headers=hs["maker"], json={"limits": {"made_up": "1"}})).status_code in (400, 422)
    ch = (await c.post("/sam/personnel/E1001/limits", headers=hs["maker"], json={"limits": {"wire_release": "7500000", "cutoff_extension_minutes": "30"}})).json()
    try:
        assert ch["status"] == "pending" and ch["required_approvals"] == 1
        assert (await c.get("/sam/personnel/E1001", headers=hs["maker"])).json()["limits"]["wire_release"] == "5000000.00"             # unchanged until approved
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["checker"], json={})).json()["status"] == "applied"
        assert (await c.get("/sam/personnel/E1001", headers=hs["maker"])).json()["limits"] == {"wire_release": "7500000.00", "cutoff_extension_minutes": "30"}
        assert (await c.post(f"/sam/changes/{ch['id']}/rollback", headers=hs["checker"])).status_code == 200
        assert (await c.get("/sam/personnel/E1001", headers=hs["maker"])).json()["limits"]["wire_release"] == "5000000.00"
    finally:
        async with write_session() as s:
            await s.execute(delete(ConfigChange).where(ConfigChange.object_key == "E1001"))


async def test_feed_and_leaver(app_client, hs):
    c = app_client
    uid, hid, huid = uuid7(), uuid7(), uuid7()
    async with write_session() as s:
        s.add(User(id=uid, company_id=None, user_type="bank", login_id="tmpleaver", display_name="Temp Leaver", status="active", staff_role="ops", first_login_done=True))
        s.add(User(id=huid, company_id=None, user_type="bank", login_id="tmpheir", display_name="Temp Heir", status="active", staff_role="ops", first_login_done=True))
        s.add(HoldingCompany(id=hid, code="ZTHOLD", name="Zed Test Holding", relationship_manager_id=uid, treasury_officer_id=uid))
    try:
        feed = {"rows": [{"employee_id": "E9002", "name": "Temp Heir", "login_id": "tmpheir", "team": "ACH Ops", "manager_employee_id": "E1012"}, {"employee_id": "E9001", "name": "Temp Leaver", "login_id": "tmpleaver", "team": "ACH Ops", "manager_employee_id": "E9002"}]}
        assert (await c.post("/sam/personnel/sync", headers=hs["ops"], json=feed)).status_code == 403                                  # approving rights are needed to run the feed
        r = (await c.post("/sam/personnel/sync", headers=hs["checker"], json=feed)).json()
        assert r == {"created": 2, "updated": 0, "left": 0}
        assert (await c.post("/sam/personnel/sync", headers=hs["checker"], json=feed)).json() == {"created": 0, "updated": 2, "left": 0}      # running it twice changes nothing
        one = (await c.get("/sam/personnel/E9001", headers=hs["maker"])).json()
        assert one["portfolio"] == [{"id": hid, "name": "Zed Test Holding", "role": "Relationship manager"}] or one["portfolio"][0]["name"] == "Zed Test Holding"
        # a future end date is noted but access stays
        fut = {"rows": [{"employee_id": "E9001", "name": "Temp Leaver", "status": "terminated", "end_date": "2099-01-01"}]}
        assert (await c.post("/sam/personnel/sync", headers=hs["checker"], json=fut)).json()["left"] == 0
        # a termination dated today ends access, ends sessions and moves the portfolio to the manager
        gone = {"rows": [{"employee_id": "E9001", "name": "Temp Leaver", "status": "terminated"}]}
        assert (await c.post("/sam/personnel/sync", headers=hs["checker"], json=gone)).json()["left"] == 1
        after = (await c.get("/sam/personnel/E9001", headers=hs["maker"])).json()
        assert after["status"] == "terminated" and after["reassigned_to"] == "E9002" and after["portfolio"] == []
        async with read_session() as s:
            assert (await s.get(User, uid)).status == "suspended"
            heir = await s.scalar(select(Personnel).where(Personnel.employee_id == "E9002"))
            assert (await s.get(HoldingCompany, hid)).relationship_manager_id == heir.user_id
        again = await c.post("/sam/personnel/E9001/leave", headers=hs["checker"], json={})
        assert again.status_code in (400, 409)                                                                                      # already gone
        me = (await c.post("/sam/personnel/E1006/leave", headers=hs["checker"], json={"reassign_to": "E1012"}))
        assert me.status_code == 403                                                                                                # nobody ends their own access (platform1 is E1006)
    finally:
        async with write_session() as s:
            await s.execute(delete(HoldingCompany).where(HoldingCompany.id == hid))
            await s.execute(delete(Personnel).where(Personnel.employee_id.in_(TEMP)))
            await s.execute(delete(User).where(User.id.in_([uid, huid])))
