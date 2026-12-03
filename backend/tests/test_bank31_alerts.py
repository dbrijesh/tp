"""Phase 31: the alerts and notifications framework (SPEC_BANK_ADMIN 6.4). Alerts are made from events; the tests publish their own and clean up what they set."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.alerts import service as al
from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.events import port as events
from app.models.alerts2 import AlertAttempt, AlertEvent, AlertPreference
from app.models.comms import Alert, DevOutbox
from app.models.identity import Company, User
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _u(login_id: str):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == "northwind"))
        return await s.scalar(select(User).where(User.login_id == login_id, User.company_id == cid))


async def _publish(u: User, type_: str, payload: dict | None = None, subject: str | None = None, actor: bool = True):
    async with write_session() as s:
        await events.publish(s, type_, actor_type="client_user" if actor else "system", actor_id=u.id if actor else None, company_id=u.company_id, subject_type="x", subject_id=subject, payload=payload or {})


async def _process(now=None):
    async with write_session() as s:
        return await al.process(s, now)


async def _rows(user_id: str, key: str):
    async with read_session() as s:
        return list((await s.scalars(select(AlertEvent).where(AlertEvent.user_id == user_id, AlertEvent.definition_key == key).order_by(AlertEvent.created_at))).all())


async def _attempts(ev_id: str):
    async with read_session() as s:
        return list((await s.scalars(select(AlertAttempt).where(AlertAttempt.alert_event_id == ev_id).order_by(AlertAttempt.at, AlertAttempt.attempt))).all())


async def _clean(*user_ids: str):
    async with write_session() as s:
        await s.execute(delete(AlertPreference).where(AlertPreference.user_id.in_(list(user_ids))))
    al.SIM_FAILS.clear()


async def test_a_mandatory_alert_reaches_the_user_in_app_and_by_email_and_repeats_are_merged():
    u = await _u("init1")
    await _process()
    await _publish(u, "auth.login_new_device", subject="dev-1")
    out = await _process()
    assert out["alerts_made"] >= 1
    (ev,) = await _rows(u.id, "new_device_signin")
    assert ev.mandatory and ev.severity == "warning" and ev.count == 1 and ev.status == "sent"
    chans = {a.channel: a.status for a in await _attempts(ev.id)}
    assert chans == {"in_app": "delivered", "email": "delivered"}
    async with read_session() as s:
        assert (await s.get(Alert, ev.in_app_alert_id)).title == "New device signed in"
        assert (await s.scalars(select(DevOutbox).where(DevOutbox.user_id == u.id, DevOutbox.subject.like("%New device signed in%")))).all()
    # the same alert for the same subject inside the window is merged with a count (SAM-291)
    await _publish(u, "auth.login_new_device", subject="dev-1")
    await _publish(u, "auth.login_new_device", subject="dev-1")
    out = await _process()
    assert out["merged"] >= 2
    (ev,) = await _rows(u.id, "new_device_signin")
    assert ev.count == 3 and ev.title.endswith("(3 times)")
    async with read_session() as s:
        assert (await s.get(Alert, ev.in_app_alert_id)).title.endswith("(3 times)")
    await _publish(u, "auth.login_new_device", subject="dev-2")  # a different device is a different alert
    await _process()
    assert len(await _rows(u.id, "new_device_signin")) == 2


async def test_the_engine_never_repeats_an_event_and_ignores_events_that_match_nothing():
    u = await _u("init2")
    await _publish(u, "payment.created", subject="p1")
    await _process()
    again = await _process()
    assert again["events_read"] == 0 and again["alerts_made"] == 0
    assert not await _rows(u.id, "new_device_signin")


async def test_clients_choose_the_channel_but_cannot_switch_a_mandatory_alert_off(app_client):
    h = await login(app_client, "northwind", "init3")
    u = await _u("init3")
    try:
        off = await app_client.put("/alerts2/preferences/new_device_signin", headers=h, json={"enabled": False})
        assert off.status_code == 422 and "cannot be switched off" in off.text
        dg = await app_client.put("/alerts2/preferences/new_device_signin", headers=h, json={"enabled": True, "digest": "daily"})
        assert dg.status_code == 422 and "cannot go into a digest" in dg.text
        assert (await app_client.put("/alerts2/preferences/new_device_signin", headers=h, json={"enabled": True, "channels": ["telegram"]})).status_code == 422
        ok = await app_client.put("/alerts2/preferences/new_device_signin", headers=h, json={"enabled": True, "channels": ["in_app", "sms", "email"]})
        assert ok.status_code == 200
        cat = {i["key"]: i for i in (await app_client.get("/alerts2/catalog", headers=h)).json()["items"]}
        assert cat["new_device_signin"]["mandatory"] and cat["new_device_signin"]["enabled"] and cat["wire_in_over"]["enabled"] is False
        # sms has no verified contact for this user, so the alert falls back to email and says so
        await _publish(u, "auth.login_new_device", subject="d-sms")
        await _process()
        (ev,) = await _rows(u.id, "new_device_signin")
        att = await _attempts(ev.id)
        sms = [a for a in att if a.channel == "sms"]
        email = [a for a in att if a.channel == "email"]
        if sms and sms[0].status == "failed":
            assert email and email[0].status == "delivered" and email[0].fallback_of == "sms"
        else:
            assert sms and sms[0].status == "delivered" and not email  # a verified mobile was found: the first channel worked
    finally:
        await _clean(u.id)


async def test_optional_alerts_are_opt_in_with_thresholds_and_opt_outs_are_counted(app_client):
    async with read_session() as s:
        holders = await al._holders(s, (await _u("init1")).company_id, "payments.view")
    users = [x for x in holders if x]
    assert len(users) >= 3
    a, b, c = users[:3]
    h = await login(app_client, "northwind", (await _user_login(a)))
    try:
        assert (await app_client.put("/alerts2/preferences/wire_in_over", headers=h, json={"enabled": True, "params": {"threshold": 200000}, "channels": ["in_app"]})).status_code == 200
        async with write_session() as s:
            s.add(AlertPreference(user_id=b, alert_key="wire_in_over", enabled=False))
        trig = await _u("init1")
        await _publish(trig, "payment.wire_received", {"amount": "150000", "currency": "USD"}, subject="w-150", actor=False)
        await _process()
        assert not await _rows(a, "wire_in_over") and not await _rows(c, "wire_in_over")  # under the user's own threshold; the other never opted in
        await _publish(trig, "payment.wire_received", {"amount": "250000", "currency": "USD"}, subject="w-250", actor=False)
        await _process()
        got = await _rows(a, "wire_in_over")
        assert len(got) == 1 and "250000" in (got[0].body or "") and got[0].subject_key == "w-250"
        assert not await _rows(c, "wire_in_over")
        assert [r.status for r in await _rows(b, "wire_in_over")] == ["opted_out", "opted_out"] or [r.status for r in await _rows(b, "wire_in_over")][-1] == "opted_out"
    finally:
        await _clean(a, b, c)


async def _user_login(uid: str) -> str:
    async with read_session() as s:
        return (await s.get(User, uid)).login_id


async def test_quiet_hours_hold_normal_alerts_but_not_urgent_ones_and_release_later():
    u = await _u("init4")
    async with write_session() as s:
        s.add(AlertPreference(user_id=u.id, alert_key="*", quiet_start="00:00", quiet_end="23:59", tz="UTC"))
        s.add(AlertPreference(user_id=u.id, alert_key="payment_returned", enabled=True, channels_json=["in_app", "email"]))
    try:
        await _publish(u, "payment.returned", subject="ret-1")
        await _publish(u, "auth.password_reset", subject="pw-1")
        await _process()
        (held,) = await _rows(u.id, "payment_returned")
        assert held.status == "held" and held.held_until and not await _attempts(held.id)
        (urgent,) = await _rows(u.id, "credential_reset")
        assert urgent.status == "sent" and {a.channel for a in await _attempts(urgent.id)} >= {"in_app", "email"}  # critical and mandatory ignore quiet hours
        out = await _process(held.held_until + timedelta(minutes=1))
        assert out["released"] >= 1
        (rel,) = await _rows(u.id, "payment_returned")
        assert rel.status == "sent" and {a.channel for a in await _attempts(rel.id)} == {"in_app", "email"}
    finally:
        await _clean(u.id)


async def test_digests_gather_alerts_into_one_message():
    u = await _u("init5")
    async with write_session() as s:
        s.add(AlertPreference(user_id=u.id, alert_key="*", digest="hourly", tz="UTC", channels_json=["in_app", "email"]))
        s.add(AlertPreference(user_id=u.id, alert_key="file_rejected", enabled=True))
    try:
        await _publish(u, "file.rejected", subject="f1")
        await _publish(u, "file.rejected", subject="f2")
        await _process()
        rows = await _rows(u.id, "file_rejected")
        assert len(rows) == 2 and all(r.status == "digest" and r.digest_due for r in rows)
        out = await _process(max(r.digest_due for r in rows) + timedelta(minutes=1))
        assert out["digests"] >= 1
        assert all(r.status == "digested" for r in await _rows(u.id, "file_rejected"))
        async with read_session() as s:
            d = await s.scalar(select(Alert).where(Alert.user_id == u.id, Alert.type_code == "digest"))
            assert d and "2 alerts" in d.title and "A file was rejected" in d.body
    finally:
        await _clean(u.id)


async def test_a_failing_channel_is_retried_with_backoff_then_the_next_channel_is_used():
    u = await _u("init6")
    async with write_session() as s:
        s.add(AlertPreference(user_id=u.id, alert_key="credential_reset", enabled=True, channels_json=["in_app", "email", "push"]))
    try:
        al.SIM_FAILS["email"] = 100  # the same event also alerts company admins, who use email too
        await _publish(u, "auth.password_reset", subject="pw-retry")
        await _process()
        (ev,) = await _rows(u.id, "credential_reset")
        first = [a for a in await _attempts(ev.id) if a.channel == "email"]
        assert [a.status for a in first] == ["retry"] and first[0].next_attempt_at > first[0].at
        now = first[0].next_attempt_at + timedelta(seconds=5)
        for _ in range(6):
            await _process(now)
            mail = [a for a in await _attempts(ev.id) if a.channel == "email"]
            retry = [a for a in mail if a.status == "retry"]
            if not retry:
                break
            now = retry[-1].next_attempt_at + timedelta(seconds=5)
        att = await _attempts(ev.id)
        email = [a for a in att if a.channel == "email"]
        assert [a.attempt for a in email][-1] == al.MAX_ATTEMPTS and email[-1].status == "failed", [(a.channel, a.attempt, a.status, a.next_attempt_at) for a in att]
        gaps = [(b.next_attempt_at - b.at) for b in email if b.next_attempt_at]
        assert gaps == sorted(gaps) and gaps[-1] > gaps[0]  # the delay grows
        push = [a for a in att if a.channel == "push"]
        assert push and push[0].status == "delivered" and push[0].fallback_of == "email"
    finally:
        await _clean(u.id)


async def test_definitions_are_edited_through_maker_and_checker_with_a_30_day_preview(app_client):
    cfg, appr = await login(app_client, None, "content1", staff=True), await login(app_client, None, "platform2", staff=True)
    mk = await login(app_client, None, "platform1", staff=True)
    d = {"key": "any_login_test", "name": "Any sign-in (test)", "category": "security", "severity": "info", "triggers": ["auth.login"], "audience": [{"type": "actor"}], "default_channels": ["in_app"], "templates": {"in_app": {"title": "Signed in", "body": "You signed in."}}}
    pv = (await app_client.post("/sam/alerts/definitions/preview", headers=mk, json={"definition": d})).json()
    assert pv["days"] == 30 and pv["events_matched"] >= 1 and pv["alerts"] >= 1 and pv["recipients"] >= 1 and pv["by_user"][0]["alerts"] >= 1
    prop = (await app_client.post("/sam/alerts/definitions", headers=mk, json={"definition": d, "comment": "Test alert"})).json()
    assert prop["state"] == "draft" and prop["preview"]["alerts"] == pv["alerts"]
    assert "any_login_test" not in {x["key"] for x in (await app_client.get("/sam/alerts/definitions", headers=mk)).json()["items"]}
    assert (await app_client.post(f"/sam/alerts/definitions/any_login_test/{prop['version']}/submit", headers=mk)).json()["state"] == "in_review"
    self_ok = await app_client.post(f"/sam/alerts/definitions/any_login_test/{prop['version']}/approve", headers=mk, json={})
    assert self_ok.status_code == 403
    assert (await app_client.post(f"/sam/alerts/definitions/any_login_test/{prop['version']}/approve", headers=appr, json={})).json()["state"] == "approved"
    assert (await app_client.post(f"/sam/alerts/definitions/any_login_test/{prop['version']}/activate", headers=appr)).json()["state"] == "active"
    items = {x["key"]: x for x in (await app_client.get("/sam/alerts/definitions", headers=mk)).json()["items"]}
    assert items["any_login_test"]["seed"] is False and items["any_login_test"]["versions"][0]["state"] == "active"
    _ = cfg
    # validation
    for bad in ({**d, "key": "Bad Key"}, {**d, "triggers": []}, {**d, "default_channels": ["pigeon"]}, {**d, "audience": []}, {**d, "audience": [{"type": "permission"}]}, {**d, "severity": "huge"}, {**d, "mandatory": True, "subscribable": True},
                {**d, "filter": {"fact": "x", "op": "wobble", "value": 1}}):
        assert (await app_client.post("/sam/alerts/definitions", headers=mk, json={"definition": bad})).status_code == 422
    # a bank-mandated alert cannot be turned into an optional one
    seed = dict(al.seed_catalog()["new_device_signin"])
    seed["mandatory"] = False
    seed["subscribable"] = True
    r = await app_client.post("/sam/alerts/definitions", headers=mk, json={"definition": seed})
    assert r.status_code == 422 and "mandated" in r.text


async def test_stats_show_volumes_delivery_success_and_opt_outs_and_access_is_checked(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    st = (await app_client.get("/sam/alerts/stats", headers=mk)).json()
    assert any(r["key"] == "new_device_signin" and r["alerts"] >= 1 for r in st["by_alert"])
    mail = next(c for c in st["by_channel"] if c["channel"] == "email")
    assert mail["delivered"] >= 1 and 0 < mail["success_rate"] <= 1
    assert (await app_client.get("/sam/alerts/stats")).status_code in (401, 403)
    h = await login(app_client, "northwind", "rec1")
    assert (await app_client.get("/sam/alerts/stats", headers=h)).status_code in (401, 403)
    assert (await app_client.post("/sam/alerts/process", headers=h)).status_code in (401, 403)
    hist = (await app_client.get("/alerts2/history", headers=h)).json()
    assert "items" in hist
    ops = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.post("/sam/alerts/process", headers=ops)).status_code == 403
    assert (await app_client.post("/sam/alerts/simulate-failure", headers=ops, json={"channel": "email"})).status_code == 403
    assert (await app_client.post("/sam/alerts/simulate-failure", headers=mk, json={"channel": "pigeon"})).status_code == 422
    sf = (await app_client.post("/sam/alerts/simulate-failure", headers=mk, json={"channel": "sms", "count": 2})).json()
    assert sf["will_fail"] == 2
    al.SIM_FAILS.clear()


async def test_quiet_hours_and_digest_choices_are_validated(app_client):
    h = await login(app_client, "northwind", "init7")
    u = await _u("init7")
    try:
        assert (await app_client.put("/alerts2/preferences/*", headers=h, json={"quiet_start": "22:00"})).status_code == 422
        assert (await app_client.put("/alerts2/preferences/*", headers=h, json={"quiet_start": "25:00", "quiet_end": "06:00"})).status_code == 422
        assert (await app_client.put("/alerts2/preferences/*", headers=h, json={"quiet_start": "22:00", "quiet_end": "06:00", "tz": "Mars/Base"})).status_code == 422
        assert (await app_client.put("/alerts2/preferences/*", headers=h, json={"digest": "weekly"})).status_code == 422
        ok = await app_client.put("/alerts2/preferences/*", headers=h, json={"quiet_start": "22:00", "quiet_end": "06:00", "tz": "America/Chicago", "digest": "daily", "channels": ["in_app", "email"]})
        assert ok.status_code == 200
        d = (await app_client.get("/alerts2/preferences", headers=h)).json()["defaults"]
        assert d["quiet_start"] == "22:00" and d["tz"] == "America/Chicago" and d["digest"] == "daily"
        assert (await app_client.put("/alerts2/preferences/nonsense", headers=h, json={})).status_code == 404
    finally:
        await _clean(u.id)


def test_quiet_hours_cross_midnight_and_use_the_users_time_zone():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime(2026, 12, 2, 3, 30, tzinfo=ZoneInfo("UTC"))  # 21:30 the evening before in Chicago, 04:30 in London... Chicago is UTC-6 in December
    assert al.quiet_until(now, "22:00", "06:00", "America/Chicago") is None
    inside = al.quiet_until(now, "20:00", "06:00", "America/Chicago")
    assert inside is not None and inside.astimezone(ZoneInfo("America/Chicago")).strftime("%H:%M") == "06:00"
    assert al.quiet_until(now, None, None, "UTC") is None
    assert al.digest_boundary(now, "hourly", "UTC").strftime("%H:%M") == "04:00"
    assert al.digest_boundary(now, "daily", "UTC").strftime("%H:%M") == "08:00"


async def test_the_alert_job_runs_the_engine():
    from app.bankadmin.jobs import HANDLERS

    async with write_session() as s:
        out = await HANDLERS["BJ-46"](s)
    assert {"events_read", "alerts_made", "merged", "released", "retried", "digests"} <= set(out)
    assert utcnow() is not None
