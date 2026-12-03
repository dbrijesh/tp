"""Phase 21: staff access reviews, unmask with reason and expiry, break-glass (SPEC_ENHANCEMENTS ENT-19, ENT-27..29, SAM-101)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.entitlements import governance as gov
from app.entitlements import service as ents
from app.entitlements.catalog import STAFF_ROLES
from app.models.accounts import Account
from app.models.ent2 import RecertCampaign, RecertItem
from app.models.enh21 import BreakGlass, UnmaskGrant
from app.models.identity import User
from tests.conftest import login


@pytest.fixture(scope="module")
async def st(app_client):
    return {k: await login(app_client, None, k, staff=True) for k in ("platform1", "platform2", "res1", "aud1")}


def test_staff_roles_cover_the_spec_list():
    for r in ("help_desk_1", "help_desk_2", "account_researcher", "auditor", "relationship_manager", "config_manager", "config_approver", "personnel_admin", "sam_super_admin"):
        assert STAFF_ROLES[r]
    assert "bo.support.impersonate" in STAFF_ROLES["help_desk_2"] and "bo.support.impersonate" not in STAFF_ROLES["help_desk_1"]
    assert "bo.breakglass.approve" not in STAFF_ROLES["sam_super_admin"]


async def test_staff_access_review_end_to_end(app_client, st):
    c, h = app_client, st["platform1"]
    assert (await c.get("/sam/access-reviews", headers=st["res1"])).status_code == 403
    camp = (await c.post("/sam/access-reviews", headers=h, json={"name": "Q-test staff review", "due_on": (utcnow() - timedelta(days=4)).date().isoformat()})).json()
    cid = camp["id"]
    try:
        items = (await c.get(f"/sam/access-reviews/{cid}/items", headers=h)).json()["items"]
        assert camp["results"]["total"] == len(items) >= 4 and any(i["risk_flag"] for i in items)
        mine = next(i for i in items if i["user_name"] == "Pat Okafor")
        assert (await c.patch(f"/sam/access-review-items/{mine['id']}", headers=h, json={"decision": "certify"})).status_code == 403   # not your own access
        assert (await c.post(f"/sam/access-reviews/{cid}/close", headers=h)).status_code == 422                                       # lines still pending
        assert (await c.post(f"/sam/access-reviews/{cid}/escalate", headers=h)).json()["escalated"] >= len(items)                      # overdue lines go to the bank
        aud = next(i for i in items if i["user_name"] == "Avery Quill")
        assert (await c.patch(f"/sam/access-review-items/{aud['id']}", headers=h, json={"decision": "revoke"})).status_code == 200
        async with read_session() as s:
            assert (await s.get(User, aud["user_id"])).staff_role is None
        for i in items:
            if i["id"] != aud["id"]:
                who = st["platform2"] if i["id"] == mine["id"] else h
                assert (await c.patch(f"/sam/access-review-items/{i['id']}", headers=who, json={"decision": "certify"})).status_code == 200
        res = (await c.post(f"/sam/access-reviews/{cid}/close", headers=h)).json()
        assert res["status"] == "closed" and res["results"]["revoked"] == 1 and res["results"]["pending"] == 0
    finally:
        async with write_session() as s:
            await s.execute(delete(RecertItem).where(RecertItem.campaign_id == cid))
            await s.execute(delete(RecertCampaign).where(RecertCampaign.id == cid))
            u = await s.scalar(select(User).where(User.login_id == "aud1"))
            u.staff_role = "auditor"
        ents.invalidate()


async def test_unmask_needs_reason_and_expires(app_client, st):
    c, h = app_client, st["res1"]
    async with read_session() as s:
        a = (await s.scalars(select(Account).where(Account.account_number_enc.is_not(None), Account.is_external.is_(False)).limit(1))).first()
    base = f"/sam/accounts/{a.id}"
    try:
        assert (await c.get(f"{base}/number", headers=h)).json()["masked"] is True
        assert (await c.post(f"{base}/unmask", headers=h, json={"reason": "x"})).status_code == 422                                           # reason too short
        assert (await c.post(f"{base}/unmask", headers=h, json={"reason": "Customer called about a returned wire"})).status_code == 422     # this role needs a case number
        r = await c.post(f"{base}/unmask", headers=h, json={"reason": "Customer called about a returned wire", "case_no": "CASE-1042"})
        assert r.status_code == 200 and r.json()["valid_minutes"] == 30 and r.json()["account_number"].endswith(a.account_number_last4)
        assert (await c.get(f"{base}/number", headers=h)).json()["masked"] is False
        assert (await c.post(f"{base}/unmask", headers=st["aud1"], json={"reason": "just looking around"})).status_code == 403             # auditor has no unmask right
        async with write_session() as s:                                                                                                  # time passes
            for g in (await s.scalars(select(UnmaskGrant).where(UnmaskGrant.object_id == a.id))).all():
                g.expires_at = utcnow() - timedelta(minutes=1)
        again = (await c.get(f"{base}/number", headers=h)).json()
        assert again["masked"] is True and again["account_number"].endswith(a.account_number_last4) and "•" in again["account_number"]
        log = (await c.get("/sam/unmask-log", headers=st["platform1"])).json()["items"]
        assert any(x["object_id"] == a.id and x["case_no"] == "CASE-1042" and x["reason"] for x in log)
    finally:
        async with write_session() as s:
            await s.execute(delete(UnmaskGrant).where(UnmaskGrant.object_id == a.id))


async def test_break_glass_two_person_and_two_hours(app_client, st):
    c = app_client
    assert (await c.post("/sam/break-glass", headers=st["res1"], json={"reason": "I want everything please"})).status_code == 403          # only platform admins ask
    g = (await c.post("/sam/break-glass", headers=st["platform2"], json={"reason": "Core outage: need to reverse stuck loads"})).json()
    gid = g["id"]
    try:
        assert g["status"] == "requested"
        assert (await c.post(f"/sam/break-glass/{gid}/approve", headers=st["platform2"])).status_code == 403                                  # not your own request
        a = (await c.post(f"/sam/break-glass/{gid}/approve", headers=st["platform1"])).json()
        assert a["status"] == "active" and a["approved_by"]
        start, end = (__import__("datetime").datetime.fromisoformat(a[k]) for k in ("starts_at", "expires_at"))
        assert end - start == timedelta(hours=2)
        async with read_session() as s:
            assert await gov.active_break_glass(s, a["staff_user_id"]) is not None
        await c.get("/sam/home", headers=st["platform2"])                                                                                   # something done under emergency access
        act = (await c.get(f"/sam/break-glass/{gid}/activity", headers=st["platform1"])).json()
        assert act["break_glass"]["id"] == gid and isinstance(act["activity"], list)
        async with write_session() as s:                                                                                                  # two hours pass
            (await s.get(BreakGlass, gid)).expires_at = utcnow() - timedelta(minutes=1)
        async with write_session() as s:
            assert await gov.expire_break_glass(s) == 1
        async with read_session() as s:
            assert await gov.active_break_glass(s, a["staff_user_id"]) is None
        assert (await c.post("/sam/break-glass", headers=st["platform2"], json={"reason": "Second emergency right after"})).status_code == 200
    finally:
        async with write_session() as s:
            await s.execute(delete(BreakGlass))
        ents.invalidate()
