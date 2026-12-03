"""Phase 1 acceptance: AUTH-*, SAM entitlements, dual-admin approval, audit chain. (ADM-01..03, AUTH-01..09)"""
from __future__ import annotations

import time

import pyotp
import pytest

from app.core import security
from tests.conftest import call_with_step_up, login

pytestmark = pytest.mark.asyncio


async def test_login_mfa_and_me(app_client):
    h = await login(app_client, "northwind", "admin1")
    r = await app_client.get("/me", headers=h)
    assert r.status_code == 200 and r.json()["user"]["login_id"] == "admin1"
    ent = (await app_client.get("/me/entitlements", headers=h)).json()
    assert "admin.users.edit" in ent["permissions"] and "payments.wire.initiate" not in ent["permissions"]


async def test_bad_password_then_lock_after_five(app_client):
    for i in range(5):
        r = await app_client.post("/auth/login", json={"company_id": "greenfield", "login_id": "viewer1", "password": "wrong"})
        assert r.status_code == 401
    r = await app_client.post("/auth/login", json={"company_id": "greenfield", "login_id": "viewer1", "password": "Demo!2026pass"})
    assert r.status_code == 423 and r.json()["error"]["code"] == "ACCOUNT_LOCKED"  # AUTH-01
    h = await login(app_client, "greenfield", "admin1")
    r = await call_with_step_up(app_client, "GET", "/admin/users?q=viewer1", h, "greenfield", "admin1")
    uid = r.json()["items"][0]["id"]
    r = await call_with_step_up(app_client, "POST", f"/admin/users/{uid}/unlock", h, "greenfield", "admin1")
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"  # dual admin on by default
    h2 = await login(app_client, "greenfield", "admin2")
    pend = (await app_client.get("/admin/pending-changes", headers=h2)).json()["items"]
    cid = next(p["id"] for p in pend if p["change_type"] == "user_unlock")
    r = await call_with_step_up(app_client, "POST", f"/admin/pending-changes/{cid}/approve", h2, "greenfield", "admin2", json={})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    r = await app_client.post("/auth/login", json={"company_id": "greenfield", "login_id": "viewer1", "password": "Demo!2026pass"})
    assert r.status_code == 200


async def test_mfa_invalid_code(app_client):
    r = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "viewer1", "password": "Demo!2026pass", "fp": "x"})
    r = await app_client.post("/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": "000000"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "MFA_INVALID"


async def test_unauthenticated_and_forbidden(app_client):
    assert (await app_client.get("/admin/users")).status_code == 401
    h = await login(app_client, "northwind", "viewer1")
    r = await app_client.get("/admin/users", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"


async def test_dual_admin_user_creation_and_first_login(app_client):
    """Exit check phase 1: admin creates a user under dual approval; new user completes first-login and MFA."""
    h1 = await login(app_client, "northwind", "admin1")
    roles = (await app_client.get("/admin/roles", headers=h1)).json()["items"]
    viewer_role = next(r["id"] for r in roles if r["name"].startswith("Viewer"))
    body = {"login_id": "tester9", "display_name": "Terry Tester", "email": "tester9@northwind.example", "role_ids": [viewer_role]}
    r = await call_with_step_up(app_client, "POST", "/admin/users", h1, "northwind", "admin1", json=body)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    cid = r.json()["change_id"]
    # same admin cannot approve their own change
    r = await call_with_step_up(app_client, "POST", f"/admin/pending-changes/{cid}/approve", h1, "northwind", "admin1", json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SELF_APPROVAL"
    h2 = await login(app_client, "northwind", "admin2")
    r = await call_with_step_up(app_client, "POST", f"/admin/pending-changes/{cid}/approve", h2, "northwind", "admin2", json={})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    # activation email was written to the simulated mailbox
    mail = (await app_client.get("/dev/mailbox?to=tester9@")).json()["items"]
    assert mail and "activate?token=" in mail[0]["body"]
    token = mail[0]["body"].split("token=")[1].split()[0]
    r = await app_client.post("/auth/activate", json={"token": token})
    setup = r.json()["setup_token"]
    mfa = (await app_client.get(f"/auth/first-login/mfa-setup?setup_token={setup}")).json()
    complete = {"setup_token": setup, "new_password": "password1234", "security_phrase": "Red kite", "accept_terms": True, "totp_secret": mfa["secret"],
                "totp_code": pyotp.TOTP(mfa["secret"]).now()}
    r = await app_client.post("/auth/first-login/complete", json=complete)
    assert r.status_code == 422  # breached password refused (AUTH-04)
    complete["new_password"] = "Kestrel-Harbor-2026!"
    r = await app_client.post("/auth/first-login/complete", json=complete)
    assert r.status_code == 200 and r.json()["user"]["login_id"] == "tester9"
    # next login requires MFA with the newly enrolled factor
    r = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "tester9", "password": "Kestrel-Harbor-2026!"})
    assert r.status_code == 200 and r.json()["mfa_required"]


async def test_cannot_grant_beyond_what_you_hold(app_client):
    """admin3 is not marked 'can grant': assigning a payments role is refused (SPEC 6.2)."""
    h = await login(app_client, "northwind", "admin3")
    roles = (await app_client.get("/admin/roles", headers=h)).json()["items"]
    initiator = next(r["id"] for r in roles if r["name"] == "Payment Initiator")
    body = {"login_id": "tester10", "display_name": "Nope", "role_ids": [initiator]}
    r = await call_with_step_up(app_client, "POST", "/admin/users", h, "northwind", "admin3", json=body)
    assert r.status_code == 403, r.text


async def test_cannot_grant_beyond_company_services(app_client):
    """Maple Street has no ACH-IAT... it lacks wires_intl: granting that permission is refused even for an admin who can grant."""
    h = await login(app_client, "maple", "owner1")
    users = (await app_client.get("/admin/users", headers=h)).json()["items"]
    viewer = next(u for u in users if u["login_id"] == "viewer1")
    r = await call_with_step_up(app_client, "PATCH", "/admin/entitlements", h, "maple", "owner1",
                                json={"changes": [{"user_id": viewer["id"], "grant": ["payments.intl.initiate"]}]})
    assert r.status_code == 403 and "does not have the service" in r.json()["error"]["message"]


async def test_single_admin_company_applies_immediately(app_client):
    """Maple Street has dual administration off (the simple path)."""
    h = await login(app_client, "maple", "owner1")
    users = (await app_client.get("/admin/users", headers=h)).json()["items"]
    viewer = next(u for u in users if u["login_id"] == "viewer1")
    r = await call_with_step_up(app_client, "POST", f"/admin/users/{viewer['id']}/suspend", h, "maple", "owner1")
    assert r.status_code == 200 and r.json()["status"] == "applied"
    r = await call_with_step_up(app_client, "POST", f"/admin/users/{viewer['id']}/unsuspend", h, "maple", "owner1")
    assert r.json()["status"] == "applied"


async def test_audit_chain_verifies_and_detects_tampering(app_client):
    from sqlalchemy import text, update

    from app.core.audit import audit
    from app.core.db import write_session
    from app.models.platform import AuditEvent

    h = await login(app_client, "northwind", "audit1")
    async with write_session() as s:  # the chain must have something in it whatever order the tests ran in
        for i in range(6):
            await audit(s, None, "auth.chain_probe", "probe", str(i))
    r = await app_client.get("/admin/audit/verify", headers=h)
    assert r.status_code == 200 and r.json()["valid"] is True and r.json()["checked"] > 5
    # since phase 26 the database refuses to change audit rows, so simulate an attacker with direct file access by lifting the trigger for this check only
    async with write_session() as s:
        with pytest.raises(Exception, match="append-only"):
            await s.execute(update(AuditEvent).where(AuditEvent.seq == 2).values(reason="tampered"))
    async with write_session() as s:
        await s.execute(text("DROP TRIGGER audit_event_no_update"))
        await s.execute(update(AuditEvent).where(AuditEvent.seq == 1).values(reason="tampered"))
    try:
        r = await app_client.get("/admin/audit/verify", headers=h)
        assert r.json()["valid"] is False and r.json()["broken_at_seq"] == 1
    finally:  # restore so later tests are unaffected
        async with write_session() as s:
            await s.execute(update(AuditEvent).where(AuditEvent.seq == 1).values(reason=None))
            await s.execute(text("CREATE TRIGGER IF NOT EXISTS audit_event_no_update BEFORE UPDATE ON audit_event BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END"))


async def test_step_up_required_for_entitlement_change(app_client):
    h = await login(app_client, "northwind", "admin1")
    r = await app_client.patch("/admin/entitlements", headers=h, json={"changes": []})
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    assert r.json()["error"]["details"]["challenge_id"]


async def test_session_is_single_by_default(app_client):
    h1 = await login(app_client, "northwind", "viewer2")
    assert (await app_client.get("/me", headers=h1)).status_code == 200
    h2 = await login(app_client, "northwind", "viewer2", headers={"x-demo-ip": "127.0.0.1"})
    assert (await app_client.get("/me", headers=h2)).status_code == 200
    assert (await app_client.get("/me", headers=h1)).status_code == 401  # AUTH-05: older session revoked


async def test_new_device_alert_and_login_history(app_client):
    secret = security.deterministic_totp_secret("northwind:viewer3")
    for step, fp in enumerate(("devA", "devB")):  # a code works once per 30-second step, so the second sign-in uses the next step's code
        r = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "viewer3", "password": "Demo!2026pass", "fp": fp})
        r = await app_client.post("/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": pyotp.TOTP(secret).at(time.time() + 30 * step)})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    hist = (await app_client.get("/me/login-history", headers=h)).json()["items"]
    assert len(hist) >= 2
    devices = (await app_client.get("/me/devices", headers=h)).json()["items"]
    assert len(devices) >= 2
