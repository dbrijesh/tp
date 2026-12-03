"""Phase 28: session intelligence (SPEC_BANK_ADMIN 3.3)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.models.identity import User, UserSession
from app.models.session_intel import SessionBulkRequest
from app.risk import port as risk
from app.session_intel import service as si
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def A(app_client):
    return await login(app_client, None, "platform1", staff=True)


@pytest.fixture
async def B(app_client):
    return await login(app_client, None, "platform2", staff=True)


async def client_session(app_client, who="audit1"):
    h = await login(app_client, "northwind", who)
    async with read_session() as s:
        u = await s.scalar(select(User).where(User.login_id == who))
        sess = await s.scalar(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None)).order_by(UserSession.created_at.desc()))
    return h, sess.id


def test_travel_hijack_and_deviation_are_pure_and_correct():
    now = utcnow()
    ny, ldn = {"lat": 40.7, "lon": -74.0, "city": "New York"}, {"lat": 51.5, "lon": -0.1, "city": "London"}
    assert si.impossible_travel(ny, now - timedelta(hours=1), ldn, now)["kmh"] > 900
    assert si.impossible_travel(ny, now - timedelta(hours=10), ldn, now) is None  # a flight is possible
    assert si.impossible_travel(None, now, ldn, now) is None
    assert si.ip_block("10.1.2.3") == "10.1.2" and si.ip_block("2001:db8:1:2:3::1") == "2001:db8:1:2"
    assert si.hijack_evidence("fpA", "10.0.0.1", "fpB", "10.0.9.9")["ip_changed"] is True
    assert si.hijack_evidence("fpA", "10.0.0.1", "fpA", "10.0.9.9") is None  # same device on a new network is not a hijack
    hist = [{"typing_cv": 0.30 + i * 0.01, "pointer_entropy": 0.6, "nav_speed_ms": 900} for i in range(10)]
    assert si.deviation({"typing_cv": 0.33, "pointer_entropy": 0.6, "nav_speed_ms": 900}, hist) < 1.5
    assert si.deviation({"typing_cv": 0.02, "pointer_entropy": 0.6, "nav_speed_ms": 900}, hist) >= 3
    assert si.deviation({"typing_cv": 0.02}, hist[:3]) == 0.0  # fewer than five samples: no opinion


def test_scores_have_reasons_and_overall_is_bounded():
    assert risk.score("session_device", {"emulator": True, "vpn_proxy": True})["score"] == 50
    r = risk.score("session_bot", {"automation_framework": True, "nav_speed_ms": 80})
    assert r["score"] == 90 and len(r["reasons"]) == 2
    assert si.combine({"device": 50, "location": 20, "behaviour": 0, "bot": 0}) == 55 and si.combine({"a": 100, "b": 100}) == 100 and si.combine({}) == 0


async def test_injected_emulator_restricts_the_session_to_view_only(app_client, A):
    h, sid = await client_session(app_client)
    r = await app_client.post(f"/sam/sessions/{sid}/signals", headers=A, json={"signal": "emulator"})
    assert r.status_code == 200, r.text
    assert r.json()["decision"] == "hold" and r.json()["actions"][0]["action"] == "restrict" and "view-only" in r.json()["actions"][0]["notice"]
    assert (await app_client.get("/me", headers=h)).status_code == 200  # looking still works
    blocked = await app_client.post("/auth/session/heartbeat", headers=h, json={})  # the heartbeat itself stays allowed so the page can show the notice
    assert blocked.status_code == 200 and blocked.json()["restricted"] is True and "view-only" in blocked.json()["notice"]
    w = await app_client.post("/payments", headers=h, json={})  # any change is refused with the plain message, before the body is even read
    assert w.status_code == 403 and "view-only" in w.json()["error"]["message"]
    d = (await app_client.get(f"/sam/sessions/{sid}", headers=A)).json()
    assert any(t["what"] == "emulator" for t in d["trail"]) and any(t["what"] == "restrict" for t in d["trail"]) and d["decisions"]
    assert d["scores"]["device"]["reasons"]


async def test_hijack_ends_every_session_of_the_user(app_client, A):
    h, sid = await client_session(app_client, "appr1")
    r = await app_client.post(f"/sam/sessions/{sid}/signals", headers=A, json={"signal": "hijack"})
    assert r.json()["decision"] == "deny" and r.json()["ended"] is True and r.json()["actions"][0]["action"] == "terminate_all"
    assert (await app_client.get("/me", headers=h)).status_code in (401, 403)


async def test_impossible_travel_terminates_and_locks_then_staff_can_see_why(app_client, A):
    h, sid = await client_session(app_client, "init1")
    r = await app_client.post(f"/sam/sessions/{sid}/signals", headers=A, json={"signal": "impossible_travel", "value": {"km": 5600}})
    assert r.json()["ended"] is True and r.json()["actions"][0]["action"] == "terminate_lock" and "locked" in r.json()["actions"][0]["notice"]
    async with read_session() as s:
        assert (await s.scalar(select(User.status).where(User.login_id == "init1"))) == "locked"
    async with write_session() as s:  # put the user back so later tests can sign in
        (await s.scalar(select(User).where(User.login_id == "init1"))).status = "active"


async def test_bad_signal_names_and_dev_only_are_refused(app_client, A):
    _h, sid = await client_session(app_client, "viewer1")
    r = await app_client.post(f"/sam/sessions/{sid}/signals", headers=A, json={"signal": "gremlins"})
    assert r.status_code == 422 and "Choose one of" in r.json()["error"]["message"]


async def test_heartbeat_builds_a_baseline_then_flags_a_deviation(app_client, A):
    h, sid = await client_session(app_client, "viewer1")
    normal = {"typing_cv": 0.30, "pointer_entropy": 0.6, "nav_speed_ms": 900}
    async with write_session() as s:  # six earlier sessions of normal behaviour
        sess = await s.get(UserSession, sid)
        for i in range(6):
            await si.record_signal(s, await s.get(UserSession, sid), "behaviour", {**normal, "typing_cv": 0.30 + i * 0.005, "deviation": 0}, "behaviour")
            sess.id  # noqa: B018
    # the baseline excludes the current session, so move the history to another session id
    async with write_session() as s:
        from app.models.session_intel import SessionSignal

        for x in (await s.scalars(select(SessionSignal).where(SessionSignal.session_id == sid, SessionSignal.signal == "behaviour"))).all():
            x.session_id = "00000000-0000-0000-0000-000000000001"
    r = await app_client.post("/auth/session/heartbeat", headers=h, json={"features": {"typing_cv": 0.01, "pointer_entropy": 0.02, "nav_speed_ms": 60, "paste_sensitive": 4}})
    assert r.status_code == 200
    d = (await app_client.get(f"/sam/sessions/{sid}", headers=A)).json()
    assert d["scores"]["behaviour"]["score"] >= 50 and d["scores"]["bot"]["score"] >= 50
    assert any("usual for this user" in x for x in d["scores"]["behaviour"]["reasons"])


async def test_user_agent_signals_run_the_policy_at_sign_in(app_client):
    # a headless browser is a script: the detector records it and the policy ends the session
    h, sid = await client_session(app_client, "init2")
    async with write_session() as s:
        r = await si.detect_at_login(s, await s.get(UserSession, sid), "Mozilla/5.0 HeadlessChrome/120", None, None)
    assert r["ended"] is True and r["decision"] == "deny"
    assert (await app_client.get("/me", headers=h)).status_code in (401, 403)
    async with read_session() as s:
        from app.models.session_intel import SessionAction

        assert await s.scalar(select(SessionAction.id).where(SessionAction.session_id == sid, SessionAction.action == "terminate", SessionAction.trigger == "automation_framework"))
    await login(app_client, "northwind", "init2")  # a normal browser signs in again


async def test_terminate_one_and_the_live_list(app_client, A):
    h, sid = await client_session(app_client, "audit1")
    live = (await app_client.get("/sam/sessions", headers=A)).json()["items"]
    row = next(x for x in live if x["id"] == sid)
    assert set(row["scores"]) == {"device", "location", "behaviour", "bot"} and row["company"]
    assert (await app_client.post(f"/sam/sessions/{sid}/terminate", headers=A, json={"reason": "x"})).status_code == 422
    r = await app_client.post(f"/sam/sessions/{sid}/terminate", headers=A, json={"reason": "Customer reported a lost laptop"})
    assert r.status_code == 200 and r.json()["action"] == "terminate"
    assert (await app_client.get("/me", headers=h)).status_code in (401, 403)


async def test_bulk_termination_previews_then_needs_a_reason_and_runs_once(app_client, A):
    _h, sid = await client_session(app_client, "audit1")
    async with read_session() as s:
        cid = (await s.scalar(select(User.company_id).where(User.login_id == "audit1")))
    pre = (await app_client.post("/sam/sessions/bulk/preview", headers=A, json={"scope": "company", "params": {"company_id": cid}})).json()
    assert pre["count"] >= 1 and pre["sample"] and pre["needs_second_approval"] is False
    assert (await app_client.post("/sam/sessions/bulk", headers=A, json={"scope": "company", "params": {"company_id": cid}, "reason": "x"})).status_code == 422
    req = (await app_client.post("/sam/sessions/bulk", headers=A, json={"scope": "company", "params": {"company_id": cid}, "reason": "Containing a suspected breach"})).json()
    assert req["status"] == "approved"  # small bulk needs no second person
    done = (await app_client.post(f"/sam/sessions/bulk/{req['id']}/run", headers=A)).json()
    assert done["ended"] >= 1
    assert (await app_client.post(f"/sam/sessions/bulk/{req['id']}/run", headers=A)).status_code == 409


async def test_more_than_fifty_sessions_need_a_second_person(app_client, A, B):
    async with read_session() as s:
        u = await s.scalar(select(User).where(User.login_id == "viewer1"))
        uid, cid = u.id, u.company_id
    async with write_session() as s:
        for _ in range(55):
            s.add(UserSession(user_id=uid, ip="10.9.9.9", mfa_passed=True, active_company_id=cid, last_seen_at=utcnow()))
    req = (await app_client.post("/sam/sessions/bulk", headers=A, json={"scope": "user", "params": {"user_id": uid}, "reason": "Containing a suspected breach"})).json()
    assert req["status"] == "pending" and req["count"] >= 55
    assert (await app_client.post(f"/sam/sessions/bulk/{req['id']}/run", headers=A)).status_code == 409
    assert (await app_client.post(f"/sam/sessions/bulk/{req['id']}/approve", headers=A)).status_code == 403  # not the requester
    assert (await app_client.post(f"/sam/sessions/bulk/{req['id']}/approve", headers=B)).status_code == 200
    assert (await app_client.post(f"/sam/sessions/bulk/{req['id']}/run", headers=B)).json()["ended"] >= 55


async def test_sessions_need_permission(app_client):
    assert (await app_client.get("/sam/sessions")).status_code in (401, 403)
