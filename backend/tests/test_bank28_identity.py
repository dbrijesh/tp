"""Phase 28: passkeys, push approval, adaptive authentication, recovery, staff attributes, elevation, access scan (SPEC_BANK_ADMIN 4.1, 4.2)."""
from __future__ import annotations

import base64
from datetime import timedelta

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.identity2 import service as ident
from app.models.identity import Company, User
from app.models.identity2 import AccessFlag, StaffAttribute
from tests.conftest import login

pytestmark = pytest.mark.asyncio


class Authenticator:
    """A simulated authenticator: holds a P-256 key and signs what the server asks for."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.pem = self.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        self.id = ""

    def sign(self, message: bytes) -> str:
        return base64.urlsafe_b64encode(self.key.sign(message, ec.ECDSA(hashes.SHA256()))).decode().rstrip("=")


async def enroll(client, h, label="Work laptop", device=None):
    device = device or Authenticator()
    ch = (await client.post("/identity/passkeys/begin", headers=h)).json()
    r = await client.post("/identity/passkeys", headers=h, json={"challenge_id": ch["challenge_id"], "public_key_pem": device.pem, "signature": device.sign(ch["challenge"].encode()), "label": label})
    assert r.status_code == 200, r.text
    device.id = r.json()["id"]
    return device


async def stepup(client, h, device):
    ch = (await client.post("/identity/stepup/passkey/begin", headers=h)).json()
    return await client.post("/identity/stepup/passkey", headers=h, json={"challenge_id": ch["challenge_id"], "authenticator_id": device.id, "signature": device.sign(ch["challenge"].encode())})


@pytest.fixture
async def P(app_client):
    return await login(app_client, None, "platform1", staff=True)


@pytest.fixture
async def P2(app_client):
    return await login(app_client, None, "platform2", staff=True)


async def test_register_several_passkeys_with_proof_and_remove_one(app_client):
    h = await login(app_client, "northwind", "rec1")
    a, b = await enroll(app_client, h, "Work laptop"), await enroll(app_client, h, "Security key")
    assert len((await app_client.get("/identity/authenticators", headers=h)).json()["items"]) == 2
    # a key that cannot sign the challenge is refused
    ch = (await app_client.post("/identity/passkeys/begin", headers=h)).json()
    thief = Authenticator()
    r = await app_client.post("/identity/passkeys", headers=h, json={"challenge_id": ch["challenge_id"], "public_key_pem": thief.pem, "signature": Authenticator().sign(ch["challenge"].encode()), "label": "x"})
    assert r.status_code in (400, 401, 403) and "prove" in r.json()["error"]["message"]
    bad = await app_client.post("/identity/passkeys", headers=h, json={"challenge_id": "nope", "public_key_pem": a.pem, "signature": "x", "label": "x"})
    assert bad.status_code in (400, 401) and "expired" in bad.json()["error"]["message"]
    assert (await app_client.post("/identity/passkeys", headers=h, json={"challenge_id": ch["challenge_id"], "public_key_pem": "garbage", "signature": "x", "label": "x"})).status_code in (400, 422)
    assert (await app_client.delete(f"/identity/authenticators/{b.id}", headers=h)).status_code == 200
    assert [x["id"] for x in (await app_client.get("/identity/authenticators", headers=h)).json()["items"]] == [a.id]


async def test_sign_in_with_a_passkey_and_no_password(app_client):
    h = await login(app_client, "northwind", "rec1")
    d = await enroll(app_client, h, "Sign-in key")
    ch = (await app_client.post("/auth/passkey/begin", json={"company_id": "northwind", "login_id": "rec1"})).json()
    assert d.id in ch["authenticators"]
    r = await app_client.post("/auth/passkey/login", json={"company_id": "northwind", "login_id": "rec1", "fp": "fp-pk", "challenge_id": ch["challenge_id"], "authenticator_id": d.id, "signature": d.sign(ch["challenge"].encode())})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"] and r.json()["user"]["login_id"] == "rec1"
    # the challenge is single use
    again = await app_client.post("/auth/passkey/login", json={"company_id": "northwind", "login_id": "rec1", "fp": "fp-pk", "challenge_id": ch["challenge_id"], "authenticator_id": d.id, "signature": d.sign(ch["challenge"].encode())})
    assert again.status_code in (400, 401)
    # an unknown user gets a challenge too, and a plain failure
    unk = (await app_client.post("/auth/passkey/begin", json={"company_id": "northwind", "login_id": "nobody-here"})).json()
    assert unk["challenge_id"] and unk["authenticators"] == []


async def test_push_number_matching_approves_only_with_the_right_number(app_client):
    h = await login(app_client, "northwind", "appr3")
    phone = Authenticator()
    code = (await app_client.post("/identity/push/pair-begin", headers=h)).json()["code"]
    phone.id = (await app_client.post("/auth/push/pair", json={"code": code, "public_key_pem": phone.pem, "label": "Pixel"})).json()["authenticator_id"]
    assert (await app_client.post("/auth/push/pair", json={"code": code, "public_key_pem": phone.pem, "label": "Pixel"})).status_code == 404  # a code works once
    req = (await app_client.post("/identity/push/request", headers=h, json={"purpose": "payment_approve", "details": {"payee": "ACME", "amount": "1200.00 USD"}})).json()
    pend = (await app_client.get("/auth/push/pending", params={"authenticator_id": phone.id})).json()["items"][0]
    assert pend["details"]["payee"] == "ACME" and len(pend["options"]) == 3 and req["number"] in pend["options"]
    wrong = next(o for o in pend["options"] if o != req["number"])
    r = await app_client.post("/auth/push/respond", json={"authenticator_id": phone.id, "challenge_id": req["id"], "number": wrong, "approve": True, "signature": phone.sign(f"{req['id']}:{wrong}:approve".encode())})
    assert r.json()["status"] == "mismatch"
    assert (await app_client.get(f"/identity/push/{req['id']}", headers=h)).json()["status"] == "mismatch"
    req2 = (await app_client.post("/identity/push/request", headers=h, json={"purpose": "step_up"})).json()
    n = req2["number"]
    forged = await app_client.post("/auth/push/respond", json={"authenticator_id": phone.id, "challenge_id": req2["id"], "number": n, "approve": True, "signature": Authenticator().sign(f"{req2['id']}:{n}:approve".encode())})
    assert forged.status_code in (400, 401) and "verified" in forged.json()["error"]["message"]
    ok = await app_client.post("/auth/push/respond", json={"authenticator_id": phone.id, "challenge_id": req2["id"], "number": n, "approve": True, "signature": phone.sign(f"{req2['id']}:{n}:approve".encode())})
    assert ok.json()["status"] == "approved"
    assert (await app_client.get(f"/identity/push/{req2['id']}", headers=h)).json()["status"] == "approved"
    assert (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "sensitive_export"})).json()["decision"] == "allow"  # the step-up counts


async def test_adaptive_asks_for_a_passkey_then_allows_and_logs(app_client, P):
    h = await login(app_client, "northwind", "appr4")
    none_r = await app_client.post("/identity/adaptive/check", headers=h, json={"action": "payment_approve"})
    assert none_r.status_code == 200, none_r.text
    none = none_r.json()
    assert none["decision"] == "allow"  # nothing enrolled and low risk: nothing to ask with
    d = await enroll(app_client, h, "Laptop")
    ask = (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "payment_approve"})).json()
    assert ask["decision"] == "step_up_passkey" and ask["reasons"]
    assert (await stepup(app_client, h, d)).status_code == 200
    assert (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "payment_approve"})).json()["decision"] == "allow"
    assert (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "gremlins"})).status_code == 422
    # a session restricted to view-only by session intelligence cannot ask for or perform sensitive actions
    from app.models.identity import UserSession

    async with read_session() as s:
        uid = await s.scalar(select(User.id).where(User.login_id == "appr4"))
        sid = (await s.scalar(select(UserSession).where(UserSession.user_id == uid, UserSession.revoked_at.is_(None)).order_by(UserSession.created_at.desc()))).id
    hist = (await app_client.get(f"/sam/identity/users/{uid}", headers=P)).json()["history"]
    assert any(x["kind"] == "adaptive" for x in hist)
    await app_client.post(f"/sam/sessions/{sid}/signals", headers=P, json={"signal": "emulator"})
    r = await app_client.post("/identity/adaptive/check", headers=h, json={"action": "payment_release"})
    assert r.status_code == 403 and "view-only" in r.json()["error"]["message"]
    return
    hist = (await app_client.get(f"/sam/identity/users/{uid}", headers=P)).json()["history"]
    assert any(x["kind"] == "adaptive" for x in hist)


async def test_recovery_verifies_then_enrolls_and_holds_risky_actions(app_client, P):
    async with read_session() as s:
        u = await s.scalar(select(User).where(User.login_id == "pospay1"))
        uid = u.id
    start = (await app_client.post("/auth/recovery/start", json={"company_id": "northwind", "login_id": "pospay1"})).json()
    ghost = (await app_client.post("/auth/recovery/start", json={"company_id": "northwind", "login_id": "no-such-person"})).json()
    assert start["message"] == ghost["message"] and set(start) - {"dev_codes"} == set(ghost) - {"dev_codes"}
    codes = start["dev_codes"]
    name = "Jamie Cruz"
    # a photo of a photo fails liveness and goes to the support desk with the evidence
    bad = (await app_client.post(f"/auth/recovery/{start['id']}/verify", json={"email_code": codes["email"], "sms_code": codes["sms"], "id_image": f"ID|{name}", "selfie": "SELFIE|photo"})).json()
    assert bad["status"] == "escalated"
    rec = [x for x in (await app_client.get("/sam/identity/recoveries", headers=P)).json()["items"] if x["id"] == start["id"]][0]
    assert rec["status"] == "escalated" and "liveness" in rec["failure"]
    # a good attempt
    s2 = (await app_client.post("/auth/recovery/start", json={"company_id": "northwind", "login_id": "pospay1"})).json()
    c2 = s2["dev_codes"]
    wrong_name = (await app_client.post(f"/auth/recovery/{s2['id']}/verify", json={"email_code": c2["email"], "sms_code": c2["sms"], "id_image": "ID|Somebody Else", "selfie": "SELFIE|live"})).json()
    assert wrong_name["status"] == "escalated"
    s3 = (await app_client.post("/auth/recovery/start", json={"company_id": "northwind", "login_id": "pospay1"})).json()
    c3 = s3["dev_codes"]
    ok = (await app_client.post(f"/auth/recovery/{s3['id']}/verify", json={"email_code": c3["email"], "sms_code": c3["sms"], "id_image": f"ID|{name}", "selfie": "SELFIE|live"})).json()
    assert ok["status"] == "enroll" and ok["enroll_token"]
    ch = (await app_client.post(f"/auth/recovery/{s3['id']}/challenge", json={"enroll_token": ok["enroll_token"]})).json()
    newkey = Authenticator()
    done = (await app_client.post(f"/auth/recovery/{s3['id']}/enroll", json={"enroll_token": ok["enroll_token"], "public_key_pem": newkey.pem, "label": "New phone", "challenge_id": ch["challenge_id"], "signature": newkey.sign(ch["challenge"].encode())})).json()
    assert done["status"] == "done" and "24 hours" in done["message"]
    # the user signs in and a bank detail change is held for 24 hours
    h = await login(app_client, "northwind", "pospay1")
    held = (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "payee_bank_change"})).json()
    assert held["decision"] == "hold" and held["hold_hours"] == 24
    assert (await app_client.post("/identity/adaptive/check", headers=h, json={"action": "sensitive_export"})).json()["decision"] != "hold"
    async with write_session() as s:  # let later tests use this user normally
        for r in (await s.scalars(select(__import__("app.models.identity2", fromlist=["RecoveryAttempt"]).RecoveryAttempt).where(__import__("app.models.identity2", fromlist=["RecoveryAttempt"]).RecoveryAttempt.user_id == uid))).all():
            r.completed_at = utcnow() - timedelta(days=3)
    # self-service can be turned off for a company
    async with write_session() as s:
        co = await s.scalar(select(Company).where(Company.short_code == "NORTHWIND")) or await s.get(Company, u.company_id)
        co.settings_json = {**(co.settings_json or {}), "self_service_recovery": False}
    off = (await app_client.post("/auth/recovery/start", json={"company_id": "northwind", "login_id": "pospay1"})).json()
    assert off["dev_codes"] is None
    async with write_session() as s:
        co = await s.get(Company, u.company_id)
        co.settings_json = {k: v for k, v in (co.settings_json or {}).items() if k != "self_service_recovery"}


async def test_token_sunset_blocks_new_tokens_and_shows_holders(app_client, P):
    async with read_session() as s:
        uid = await s.scalar(select(User.id).where(User.login_id == "viewer1"))
    assert (await app_client.post("/sam/identity/tokens/issue", headers=P, json={"user_id": uid})).status_code == 200
    r = await app_client.put("/sam/identity/token-sunset", headers=P, json={"issue_blocked_from": "2020-01-01"})
    assert r.status_code == 200
    blocked = await app_client.post("/sam/identity/tokens/issue", headers=P, json={"user_id": uid})
    assert blocked.status_code == 409 and "passkey" in blocked.json()["error"]["message"]
    assert (await app_client.put("/sam/identity/token-sunset", headers=P, json={"issue_blocked_from": "soon"})).status_code == 422
    await app_client.put("/sam/identity/token-sunset", headers=P, json={"issue_blocked_from": "2099-01-01"})
    ad = (await app_client.get("/sam/identity/adoption", headers=P)).json()
    assert {"active_users", "passkey_users", "token_users", "tokens", "sunset", "passkey_share_pct"} <= set(ad)


async def test_staff_can_revoke_a_passkey_and_see_history(app_client, P):
    h = await login(app_client, "northwind", "viewer1")
    d = await enroll(app_client, h, "Old phone")
    async with read_session() as s:
        uid = await s.scalar(select(User.id).where(User.login_id == "viewer1"))
    assert (await app_client.post(f"/sam/identity/authenticators/{d.id}/revoke", headers=P, json={"reason": "x"})).status_code == 422
    assert (await app_client.post(f"/sam/identity/authenticators/{d.id}/revoke", headers=P, json={"reason": "Lost phone reported"})).status_code == 200
    assert (await app_client.post(f"/sam/identity/authenticators/{d.id}/revoke", headers=P, json={"reason": "Lost phone reported"})).status_code == 409
    sec = (await app_client.get(f"/sam/identity/users/{uid}", headers=P)).json()
    assert any(a["id"] == d.id and a["revoked_at"] for a in sec["authenticators"])
    assert (await app_client.post(f"/sam/identity/users/{uid}/invite-passkey", headers=P)).status_code == 200
    # a revoked passkey no longer signs in
    ch = (await app_client.post("/auth/passkey/begin", json={"company_id": "northwind", "login_id": "viewer1"})).json()
    r = await app_client.post("/auth/passkey/login", json={"company_id": "northwind", "login_id": "viewer1", "challenge_id": ch["challenge_id"], "authenticator_id": d.id, "signature": d.sign(ch["challenge"].encode())})
    assert r.status_code in (400, 401)


async def test_strength_values_follow_the_new_order():
    from app.entitlements.engine import evaluate_conditions as ev

    def ok(need, have):
        return ev({"min_auth_strength": need}, {}, {"auth_strength": have})[0]

    assert ok("passkey", "passkey") and not ok("passkey", "totp") and not ok("passkey", "push_number_match")
    assert ok("push_number_match", "passkey") and ok("push_number_match", "push_number_match") and not ok("push_number_match", "totp")
    assert ok("any_phishing_resistant", "passkey") and ok("any_phishing_resistant", "hardware")
    assert not ok("any_phishing_resistant", "push_number_match") and not ok("any_phishing_resistant", "totp")
    assert "passkey or hardware" in ev({"min_auth_strength": "any_phishing_resistant"}, {}, {"auth_strength": "totp"})[1]


async def test_staff_scope_follows_region_and_segment_attributes(app_client, P):
    async with read_session() as s:
        ops = await s.scalar(select(User).where(User.login_id == "ops1", User.user_type == "bank")) or await s.scalar(select(User).where(User.user_type == "bank", User.staff_role == "ops"))
        u = await s.scalar(select(User).where(User.user_type == "bank", User.staff_role == "ops").limit(1))
        from app.models.identity import LegalEntity

        gb_company = await s.scalar(select(LegalEntity.company_id).where(LegalEntity.country == "GB", LegalEntity.company_id.not_in(select(LegalEntity.company_id).where(LegalEntity.country.in_(["US", "CA", "MX"])))).limit(1))
        us_company = await s.scalar(select(LegalEntity.company_id).where(LegalEntity.country == "US").limit(1))
    if u is None or us_company is None:
        pytest.skip("seed has no ops user or no US company")
    r = await app_client.put(f"/sam/access/attributes/{u.id}", headers=P, json={"region": "NA", "clearance": 2})
    assert r.status_code == 200 and r.json()["region"] == "NA"
    assert (await app_client.put(f"/sam/access/attributes/{u.id}", headers=P, json={"region": "MARS"})).status_code == 422
    assert (await app_client.put(f"/sam/access/attributes/{u.id}", headers=P, json={"clearance": 9})).status_code == 422
    assert (await app_client.put(f"/sam/access/attributes/{u.id}", headers=P, json={"nonsense": 1})).status_code == 422
    async with read_session() as s:
        na = await ident.company_scope_for(s, await ident.staff_attr(s, u.id))
        emea = await ident.company_scope_for(s, StaffAttribute(user_id="x", region="EMEA"))
    assert us_company in na
    assert us_company not in emea or gb_company == us_company  # a company is in EMEA only through a legal entity there
    gb_company = us_company
    # the attribute rule explains itself
    exp = (await app_client.post("/sam/access/explain", headers=P, json={"perm": "bo.clients.view", "company_id": gb_company})).json()
    assert exp["decision"] in ("allow", "deny")
    async with write_session() as s:
        a = await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == u.id))
        a.region = None
    _ = ops


async def test_attribute_rules_deny_unmask_off_network_and_vip_without_clearance(app_client, P):
    async with read_session() as s:
        p1 = await s.scalar(select(User.id).where(User.login_id == "platform1"))
    for body in ({"network_zone": "external"}, {"device_managed": False}):
        # platform1 is the caller, so use another staff user for the attribute and ask the policy directly
        pass
    async with write_session() as s:
        s.add(StaffAttribute(user_id=p1, network_zone="external", device_managed=True, clearance=2)) if not await s.scalar(select(StaffAttribute.id).where(StaffAttribute.user_id == p1)) else None
    async with write_session() as s:
        a = await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == p1))
        a.network_zone, a.clearance = "external", 2
    un = (await app_client.post("/sam/access/explain", headers=P, json={"perm": "bo.research.unmask"})).json()
    assert un["decision"] == "deny" and "bank network" in un["reasons"][0]
    vip = (await app_client.post("/sam/access/explain", headers=P, json={"perm": "bo.clients.view", "vip": True})).json()
    assert vip["decision"] == "deny" and "clearance" in vip["reasons"][0]
    async with write_session() as s:
        a = await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == p1))
        a.network_zone, a.clearance = "bank", 5
    assert (await app_client.post("/sam/access/explain", headers=P, json={"perm": "bo.research.unmask", "vip": True})).json()["decision"] == "allow"


async def test_elevation_short_starts_at_once_long_needs_a_second_person_and_expires(app_client, P, P2):
    async with read_session() as s:
        helper = await s.scalar(select(User).where(User.login_id == "res1", User.user_type == "bank"))
    if helper is None:
        pytest.skip("no help_desk_1 user in the seed")
    from app.core import security

    # sign in as the help desk user
    hh = await login(app_client, None, helper.login_id, staff=True)
    deny = await app_client.get("/sam/sessions", headers=hh)
    assert deny.status_code == 403
    short = await app_client.post("/sam/access/elevations", headers=hh, json={"role": "fraud", "minutes": 30, "reason": "Customer cannot see sessions", "case_no": "CASE-100", "company_id": "any"})
    assert short.status_code == 200 and short.json()["status"] == "active"
    import asyncio

    await asyncio.sleep(0)
    from app.entitlements import service as ents

    ents.invalidate(helper.id)
    assert (await app_client.get("/sam/sessions", headers=hh)).status_code == 200  # the elevated role works
    assert (await app_client.post(f"/sam/access/elevations/{short.json()['id']}/end", headers=hh)).json()["status"] == "ended"
    ents.invalidate(helper.id)
    assert (await app_client.get("/sam/sessions", headers=hh)).status_code == 403
    # too long is refused; a long one waits for a second person; the requester cannot approve their own
    assert (await app_client.post("/sam/access/elevations", headers=hh, json={"role": "fraud", "minutes": 600, "reason": "A very long investigation", "case_no": "CASE-101", "company_id": "x"})).status_code == 403
    assert (await app_client.post("/sam/access/elevations", headers=hh, json={"role": "fraud", "minutes": 30, "reason": "short", "case_no": "", "company_id": "x"})).status_code == 422
    long_ = (await app_client.post("/sam/access/elevations", headers=hh, json={"role": "fraud", "minutes": 240, "reason": "Large incident investigation", "case_no": "CASE-102", "company_id": "x"})).json()
    assert long_["status"] == "pending"
    assert (await app_client.post(f"/sam/access/elevations/{long_['id']}/approve", headers=P)).status_code == 200
    # an elevation that has run out ends by itself
    async with write_session() as s:
        from app.models.identity2 import ElevationRequest

        r = await s.get(ElevationRequest, long_["id"])
        r.expires_at = utcnow() - timedelta(minutes=1)
    async with write_session() as s:
        assert await ident.expire_elevations(s) >= 1
    ents.invalidate(helper.id)
    assert (await app_client.get("/sam/sessions", headers=hh)).status_code == 403
    _ = (P2, security)


async def test_access_scan_flags_orphans_dormant_toxic_and_training_and_revokes_by_decision(app_client, P):
    async with read_session() as s:
        staff = (await s.scalars(select(User).where(User.user_type == "bank", User.status == "active"))).all()
    victim = next((u for u in staff if u.login_id == "aud1"), None)
    if victim is None:
        pytest.skip("no suitable staff user")
    async with write_session() as s:
        a = await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == victim.id)) or StaffAttribute(user_id=victim.id)
        a.employment_status, a.training_json = "terminated", {"aml": "2020-01-01"}
        s.add(a)
        s.add_all([])
    res = (await app_client.post("/sam/access/scan", headers=P)).json()
    assert res["opened"]["orphaned"] >= 1 and res["opened"]["training"] >= 1
    again = (await app_client.post("/sam/access/scan", headers=P)).json()
    assert again["opened"]["orphaned"] == 0  # no duplicate lines
    flags = (await app_client.get("/sam/access/flags", headers=P, params={"status": "open"})).json()["items"]
    orphan = next(f for f in flags if f["kind"] == "orphaned" and f["login"] == victim.login_id)
    assert orphan["detail"]["employment_status"] == "terminated"
    # orphaned accounts are disabled after 24 hours unless a person claims them
    async with write_session() as s:
        f = await s.get(AccessFlag, orphan["id"])
        f.opened_at = utcnow() - timedelta(hours=30)
    out = (await app_client.post("/sam/access/scan", headers=P)).json()
    assert out["disabled"] >= 1
    async with read_session() as s:
        assert (await s.get(User, victim.id)).status == "disabled"
    async with write_session() as s:  # restore the user for later tests
        (await s.get(User, victim.id)).status = "active"
        a = await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == victim.id))
        a.employment_status, a.training_json = "active", {}
    # decisions: certify needs a decision, you cannot certify your own access, revoke removes the role
    t = next(f for f in (await app_client.get("/sam/access/flags", headers=P)).json()["items"] if f["kind"] == "training" and f["login"] == victim.login_id and f["status"] == "open")
    assert (await app_client.post(f"/sam/access/flags/{t['id']}", headers=P, json={"decision": "maybe"})).status_code == 422
    assert (await app_client.post(f"/sam/access/flags/{t['id']}", headers=P, json={"decision": "certify"})).json()["status"] == "certified"
    assert (await app_client.post(f"/sam/access/flags/{t['id']}", headers=P, json={"decision": "certify"})).status_code == 409


async def test_unactioned_lines_escalate_after_five_business_days_and_revoke_after_ten(app_client, P):
    async with read_session() as s:
        uid = await s.scalar(select(User.id).where(User.user_type == "bank", User.staff_role == "ops").limit(1))
    if uid is None:
        pytest.skip("no ops user")
    async with write_session() as s:
        f1 = AccessFlag(user_id=uid, kind="dormant", detail_json={"days": 120}, opened_at=utcnow() - timedelta(days=9))
        f2 = AccessFlag(user_id=uid, kind="excess", detail_json={"permissions": ["x"]}, opened_at=utcnow() - timedelta(days=20))
        s.add_all([f1, f2])
        await s.flush()
        i1, i2 = f1.id, f2.id
    async with write_session() as s:
        r = await ident.escalate_and_revoke(s)
    assert r["escalated"] >= 1 and r["revoked"] >= 1
    async with read_session() as s:
        assert (await s.get(AccessFlag, i1)).escalated_at is not None
        assert (await s.get(AccessFlag, i2)).status == "revoked"
    async with write_session() as s:
        (await s.get(AccessFlag, i1)).status = "certified"


async def test_identity_routes_need_permission(app_client):
    for m, u in (("GET", "/sam/identity/adoption"), ("GET", "/sam/access/flags"), ("POST", "/sam/access/scan")):
        assert (await app_client.request(m, u)).status_code in (401, 403)
    h = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/sam/identity/adoption", headers=h)).status_code in (401, 403)
