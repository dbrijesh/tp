"""Phase 32: the client engagement engine (SPEC_BANK_ADMIN 5.1). Each test aims its campaign at one user, so the shared demo data is not disturbed, and removes what it made."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.engage import service as eg
from app.models.alerts2 import AlertPreference
from app.models.comms import Alert
from app.models.engage32 import Campaign, CampaignControl, CampaignDelivery, CampaignEvent, SavedAudience
from app.models.identity import Company, User
from app.models.identity2 import Authenticator
from tests.conftest import login

pytestmark = pytest.mark.asyncio

NOTE = "Terms apply. Subject to approval."


async def _u(login_id: str):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == "northwind"))
        return await s.scalar(select(User).where(User.login_id == login_id, User.company_id == cid))


def body(uid: str, **kw):
    b = {"name": "Test " + uuid7()[:6], "purpose": "service_notice", "channels": ["inbox"], "content": {"inbox": {"title": "Hello {{user.first_name}}", "body": "A note for {{company.name}}."}},
         "audience": {"rules": {"fact": "user_id", "op": "eq", "value": uid}}, "freq": {"per_day": 5, "total": 5}, "start_at": (utcnow() - timedelta(hours=1)).isoformat()}
    b.update(kw)
    return b


async def _approve(app_client, cid: str, mk: dict, ck: dict):  # one session per user: callers log in once and pass the headers
    assert (await app_client.post(f"/sam/campaigns/{cid}/submit", headers=mk)).json()["status"] == "in_review"
    assert (await app_client.post(f"/sam/campaigns/{cid}/decision", headers=ck, json={"approve": True, "note": "ok"})).json()["status"] == "approved"


async def _run(now=None):
    async with write_session() as s:
        return await eg.run(s, now)


async def _clean(*uids: str):
    async with write_session() as s:
        ids = (await s.scalars(select(Campaign.id).where(Campaign.name.like("Test %")))).all()
        for t in (CampaignDelivery, CampaignEvent):
            await s.execute(delete(t).where(t.campaign_id.in_(ids or ["-"])))
        await s.execute(delete(Campaign).where(Campaign.id.in_(ids or ["-"])))
        await s.execute(delete(AlertPreference).where(AlertPreference.user_id.in_(list(uids) or ["-"])))
        await s.execute(delete(Alert).where(Alert.type_code == "campaign"))
        await s.execute(delete(SavedAudience).where(SavedAudience.name.like("Test %")))
        c = await s.get(CampaignControl, "marketing_paused")
        if c:
            c.value = "no"
        if uids:
            await s.execute(delete(Authenticator).where(Authenticator.user_id.in_(list(uids)), Authenticator.label == "campaign test"))


def test_content_is_checked_against_limits_variables_and_disclaimers():
    ok = body("u")
    eg.validate(dict(ok))
    for bad in ({**ok, "name": " "}, {**ok, "purpose": "spam"}, {**ok, "channels": []}, {**ok, "channels": ["fax"]},
                {**ok, "channels": ["sms"], "content": {"sms": {"body": "x" * 161}}},
                {**ok, "channels": ["push"], "content": {"push": {"title": "t" * 41, "body": "ok"}}},
                {**ok, "content": {"inbox": {"title": "t", "body": "Hello {{user.password}}"}}},
                {**ok, "content": {"inbox": {"title": "t", "body": " "}}},
                {**ok, "purpose": "product_offer", "channels": ["email"], "content": {"email": {"title": "Offer", "body": "Buy now."}}},
                {**ok, "audience": {"rules": {"fact": "x", "op": "wobble", "value": 1}}}):
        with pytest.raises(AppError):
            eg.validate(dict(bad))
    eg.validate({**ok, "purpose": "product_offer", "channels": ["email"], "content": {"email": {"title": "Offer", "body": f"Buy now. {NOTE}"}}})
    assert eg.render("Hi {{user.first_name}} at {{company.name}}", {"first_name": "Ana", "company_name": "Acme"}) == "Hi Ana at Acme"


async def test_the_audience_preview_counts_people_and_companies_and_saved_audiences_are_reusable(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    pv = (await app_client.post("/sam/campaigns/audience/preview", headers=mk, json={"audience": {"rules": {"fact": "authenticator", "op": "eq", "value": "password"}}})).json()
    assert pv["users"] >= 1 and pv["companies"] >= 1 and len(pv["sample"]) >= 1
    everyone = (await app_client.post("/sam/campaigns/audience/preview", headers=mk, json={"audience": {}})).json()
    assert everyone["users"] >= pv["users"]
    one = (await app_client.post("/sam/campaigns/audience/preview", headers=mk, json={"audience": {"rules": {"all": [{"fact": "segment", "op": "eq", "value": "nonexistent"}]}}})).json()
    assert one["users"] == 0
    assert (await app_client.post("/sam/campaigns/audience/preview", headers=mk, json={"audience": {"rules": {"fact": "a", "op": "wobble"}}})).status_code == 422
    r = await app_client.post("/sam/audiences", headers=mk, json={"name": "Test password users", "audience": {"rules": {"fact": "authenticator", "op": "eq", "value": "password"}}})
    assert r.status_code == 200
    assert (await app_client.post("/sam/audiences", headers=mk, json={"name": "Test password users", "audience": {}})).status_code == 409
    saved = r.json()["id"]
    pv2 = (await app_client.post("/sam/campaigns/audience/preview", headers=mk, json={"audience": {"saved_id": saved}})).json()
    assert pv2["users"] == pv["users"]
    await _clean()


async def test_a_campaign_needs_a_different_compliance_approver_and_an_edit_sends_it_back(app_client):
    u = await _u("init1")
    cont = await login(app_client, None, "content1", staff=True)
    plat, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    try:
        c = (await app_client.post("/sam/campaigns", headers=cont, json=body(u.id))).json()
        assert c["status"] == "draft"
        assert (await app_client.post(f"/sam/campaigns/{c['id']}/decision", headers=ck, json={"approve": True})).status_code == 400  # not in review yet
        assert (await app_client.post(f"/sam/campaigns/{c['id']}/submit", headers=cont)).json()["status"] == "in_review"
        assert (await app_client.post(f"/sam/campaigns/{c['id']}/decision", headers=cont, json={"approve": True})).status_code == 403  # the maker has no approval right
        assert (await app_client.post(f"/sam/campaigns/{c['id']}/submit", headers=plat)).status_code == 400
        # platform1 holds both rights but submitted nothing here, so it cannot approve its own submission:
        c2 = (await app_client.post("/sam/campaigns", headers=plat, json=body(u.id))).json()
        await app_client.post(f"/sam/campaigns/{c2['id']}/submit", headers=plat)
        own = await app_client.post(f"/sam/campaigns/{c2['id']}/decision", headers=plat, json={"approve": True})
        assert own.status_code == 403 and "different person" in own.text
        assert (await app_client.post(f"/sam/campaigns/{c2['id']}/decision", headers=ck, json={"approve": False})).status_code == 422  # a rejection says why
        rej = (await app_client.post(f"/sam/campaigns/{c2['id']}/decision", headers=ck, json={"approve": False, "note": "Fix the wording"})).json()
        assert rej["status"] == "rejected" and rej["decision_note"] == "Fix the wording"
        ok = (await app_client.post(f"/sam/campaigns/{c['id']}/decision", headers=ck, json={"approve": True, "note": "Checked"})).json()
        assert ok["status"] == "approved" and ok["review"]["audience"]["users"] == 1 and "inbox" in ok["review"]["renderings"]
        edited = (await app_client.put(f"/sam/campaigns/{c['id']}", headers=cont, json=body(u.id, name="Test changed"))).json()
        assert edited["status"] == "draft" and edited["revision"] == 2  # an edit after approval goes back for review
        assert (await app_client.get(f"/sam/campaigns/{c['id']}", headers=cont)).json()["performance"]["delivered_total"] == 0
    finally:
        await _clean()


async def test_the_job_starts_campaigns_sends_each_channel_once_and_expires_them(app_client):
    u = await _u("init2")
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    try:
        c = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, channels=["inbox", "email"], content={"inbox": {"title": "Hello {{user.first_name}}", "body": "A note for {{company.name}}."},
                                                                                                                   "email": {"title": "A note", "body": "Hello {{user.first_name}}."}}, end_at=(utcnow() + timedelta(days=1)).isoformat()))).json()
        out = await _run()
        assert out["started"] == 0  # not approved yet
        await _approve(app_client, c["id"], mk, ck)
        out = await _run()
        assert out["started"] >= 1 and out["sent"] >= 1
        async with read_session() as s:
            rows = (await s.scalars(select(CampaignDelivery).where(CampaignDelivery.campaign_id == c["id"]))).all()
            assert {r.channel for r in rows} >= {"inbox"} and all(r.user_id == u.id for r in rows)
            a = await s.scalar(select(Alert).where(Alert.user_id == u.id, Alert.type_code == "campaign"))
            assert a and a.title.startswith("Hello ") and "{{" not in a.body
        again = await _run()
        assert again["sent"] == 0  # a channel is sent once per person
        pf = (await app_client.get(f"/sam/campaigns/{c['id']}", headers=mk)).json()["performance"]
        assert pf["delivered_total"] >= 1 and pf["status"] == "active"
        out = await _run(utcnow() + timedelta(days=2))
        assert out["expired"] >= 1
        assert (await app_client.get(f"/sam/campaigns/{c['id']}", headers=mk)).json()["status"] == "expired"
    finally:
        await _clean(u.id)


async def test_caps_opt_outs_the_kill_switch_and_quiet_hours_apply_to_marketing_but_not_to_notices(app_client):
    u = await _u("init3")
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    offer = dict(purpose="product_offer", channels=["inbox"], content={"inbox": {"title": "Offer", "body": f"Send ACH from the portal. {NOTE}"}})
    try:
        # opt-out: a person who opted out of marketing still gets a regulatory notice
        async with write_session() as s:
            s.add(AlertPreference(user_id=u.id, alert_key="marketing", enabled=False))
        m = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, **offer))).json()
        r = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, purpose="regulatory_notice", channels=["inbox"], content={"inbox": {"title": "Notice", "body": "Terms have changed."}}))).json()
        await _approve(app_client, m["id"], mk, ck)
        await _approve(app_client, r["id"], mk, ck)
        out = await _run()
        async with read_session() as s:
            kinds = {d.purpose for d in (await s.scalars(select(CampaignDelivery).where(CampaignDelivery.user_id == u.id))).all()}
        assert kinds == {"regulatory_notice"} and out["skipped"] >= 1
        # quiet hours hold marketing but a regulatory notice overrides them
        async with write_session() as s:
            await s.execute(delete(AlertPreference).where(AlertPreference.user_id == u.id))
            s.add(AlertPreference(user_id=u.id, alert_key="*", quiet_start="00:00", quiet_end="23:59", tz="UTC"))
        async with read_session() as s:
            f = (await eg.user_facts(s, user_ids=[u.id]))[0]
            mc, rc = await s.get(Campaign, m["id"]), await s.get(Campaign, r["id"])
            assert await eg.blocked(s, mc, f, utcnow()) == "Quiet hours"
            assert await eg.blocked(s, rc, f, utcnow()) in (None, "The campaign cap for this user is reached")
        # kill switch: pauses marketing at once, not notices
        async with write_session() as s:
            await s.execute(delete(AlertPreference).where(AlertPreference.user_id == u.id))
        assert (await app_client.post("/sam/marketing/pause", headers=mk, json={"on": True, "reason": ""})).status_code == 422
        assert (await app_client.post("/sam/marketing/pause", headers=mk, json={"on": True, "reason": "Incident in flight"})).json()["paused"] is True
        async with read_session() as s:
            f = (await eg.user_facts(s, user_ids=[u.id]))[0]
            assert await eg.blocked(s, await s.get(Campaign, m["id"]), f, utcnow()) == "Marketing is paused"
        aud = await login(app_client, None, "aud1", staff=True)
        assert (await app_client.post("/sam/marketing/pause", headers=aud, json={"on": False, "reason": "x"})).status_code == 403
        await app_client.post("/sam/marketing/pause", headers=mk, json={"on": False, "reason": "Incident over"})
    finally:
        await _clean(u.id)


async def test_a_user_gets_at_most_two_marketing_touches_a_week_across_campaigns(app_client):
    u = await _u("init4")
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    try:
        ids = []
        for i in range(3):
            c = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, purpose="adoption_nudge", name=f"Test nudge {i}", channels=["inbox"], content={"inbox": {"title": f"Nudge {i}", "body": "Try a passkey."}}))).json()
            await _approve(app_client, c["id"], mk, ck)
            ids.append(c["id"])
        await _run()
        async with read_session() as s:
            n = len((await s.scalars(select(CampaignDelivery).where(CampaignDelivery.user_id == u.id, CampaignDelivery.status == "sent", CampaignDelivery.campaign_id.in_(ids)))).all())
        assert n == eg.cfg()["global_marketing_per_week"] == 2
    finally:
        await _clean(u.id)


async def test_per_campaign_caps_stop_repeat_touches():
    u = await _u("init5")
    async with write_session() as s:
        c = Campaign(id=uuid7(), name="Test cap", purpose="service_notice", channels_json=["inbox"], content_json={"inbox": {"body": "x"}}, freq_json={"per_day": 1, "total": 3}, status="active")
        s.add(c)
        s.add(CampaignDelivery(id=uuid7(), campaign_id=c.id, user_id=u.id, channel="inbox", purpose="service_notice", status="sent"))
    try:
        async with read_session() as s:
            f = (await eg.user_facts(s, user_ids=[u.id]))[0]
            cc = await s.scalar(select(Campaign).where(Campaign.name == "Test cap"))
            assert await eg.blocked(s, cc, f, utcnow()) == "The daily cap for this user is reached"
            assert await eg.blocked(s, cc, f, utcnow() + timedelta(days=2)) == "The campaign cap for this user is reached" or await eg.blocked(s, cc, f, utcnow() + timedelta(days=2)) is None
    finally:
        await _clean()


async def test_banners_and_interstitials_follow_placement_and_acknowledgement_rules(app_client):
    u = await _u("init6")
    h = await login(app_client, "northwind", "init6")
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    try:
        ban = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, purpose="adoption_nudge", channels=["banner"], placement=["ach-entry"], content={"banner": {"title": "Same-day ACH", "body": "Hi {{user.first_name}}"}}))).json()
        notice = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, purpose="regulatory_notice", channels=["interstitial"], content={"interstitial": {"title": "Notice", "body": "Please read."}}))).json()
        await _approve(app_client, ban["id"], mk, ck)
        await _approve(app_client, notice["id"], mk, ck)
        await _run()
        home = (await app_client.get("/engage/active?screen=dashboard", headers=h)).json()["items"]
        assert [i["channel"] for i in home] == ["interstitial"] and home[0]["requires_ack"] is True  # the banner is only for the ACH entry screen
        ach = (await app_client.get("/engage/active?screen=ach-entry", headers=h)).json()["items"]
        assert [i["channel"] for i in ach][0] == "interstitial" and any(i["channel"] == "banner" and "{{" not in i["body"] for i in ach)
        nid = home[0]["id"]
        no = await app_client.post(f"/engage/{nid}/event", headers=h, json={"kind": "dismiss", "channel": "interstitial"})
        assert no.status_code == 422 and "acknowledged" in no.text
        assert (await app_client.post(f"/engage/{nid}/event", headers=h, json={"kind": "bogus"})).status_code == 422
        for k in ("impression", "impression", "click"):
            assert (await app_client.post(f"/engage/{nid}/event", headers=h, json={"kind": k, "channel": "interstitial", "screen": "dashboard"})).status_code == 200
        assert (await app_client.post(f"/engage/{nid}/event", headers=h, json={"kind": "ack", "channel": "interstitial"})).status_code == 200
        assert (await app_client.get("/engage/active?screen=dashboard", headers=h)).json()["items"] == []
        bid = ban["id"]
        assert (await app_client.post(f"/engage/{bid}/event", headers=h, json={"kind": "dismiss", "channel": "banner"})).status_code == 200
        assert (await app_client.get("/engage/active?screen=ach-entry", headers=h)).json()["items"] == []
        pf = (await app_client.get(f"/sam/campaigns/{nid}", headers=mk)).json()["performance"]
        assert pf["impressions"] == 1 and pf["clicks"] == 1 and pf["acknowledgements"] == 1  # a repeat impression on one screen counts once
        staff = (await app_client.get("/engage/active", headers=mk)).json()
        assert staff["items"] == []
        assert (await app_client.post(f"/engage/{nid}/event", headers=mk, json={"kind": "click"})).status_code == 403
    finally:
        await _clean(u.id)


async def test_conversions_are_counted_once_inside_the_window(app_client):
    u = await _u("init7")
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    try:
        c = (await app_client.post("/sam/campaigns", headers=mk, json=body(u.id, purpose="adoption_nudge", goal_metric="passkey_enrolled", conversion_days=7))).json()
        await _approve(app_client, c["id"], mk, ck)
        await _run()
        async with write_session() as s:
            s.add(Authenticator(id=uuid7(), user_id=u.id, company_id=u.company_id, kind="passkey", platform="platform", label="campaign test", public_key_pem="x"))
        r1, r2 = await _run(), await _run()
        assert r1["conversions"] == 1 and r2["conversions"] == 0
        assert (await app_client.get(f"/sam/campaigns/{c['id']}", headers=mk)).json()["performance"]["conversions"] == 1
    finally:
        await _clean(u.id)


async def test_staff_permissions_and_the_marketing_opt_out_setting(app_client):
    aud = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.get("/sam/campaigns", headers=aud)).status_code == 200
    assert (await app_client.post("/sam/campaigns", headers=aud, json=body("x"))).status_code == 403
    assert (await app_client.post("/sam/engage/run", headers=aud)).status_code == 403
    assert (await app_client.get("/sam/campaigns")).status_code in (401, 403)
    h = await login(app_client, "northwind", "init8")
    u = await _u("init8")
    try:
        assert (await app_client.put("/alerts2/preferences/marketing", headers=h, json={"enabled": False})).status_code == 200
        async with read_session() as s:
            p = await s.scalar(select(AlertPreference).where(AlertPreference.user_id == u.id, AlertPreference.alert_key == "marketing"))
            assert p and p.enabled is False
    finally:
        await _clean(u.id)


async def test_the_campaign_job_runs():
    from app.bankadmin.jobs import HANDLERS

    async with write_session() as s:
        out = await HANDLERS["BJ-39"](s)
    assert {"started", "expired", "sent", "skipped", "conversions"} <= set(out)
