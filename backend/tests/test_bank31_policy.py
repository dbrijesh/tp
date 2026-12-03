"""Phase 31: approval requirements as policy, the ISO 20022 taxonomy, rule migration, the what-if simulator and fraud locks (SPEC_BANK_ADMIN 6.2, ENT-34..45)."""
from __future__ import annotations

import re
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.approvalpol import service as ap
from app.core.db import read_session, write_session
from app.core.deps import build_ctx
from app.core.errors import AppError
from app.core.types import uuid7
from app.domain.approvals import service as appr
from app.entitlements import admin as ent_admin
from app.entitlements import service as ents
from app.models.identity import Company, User
from app.models.ops import ApprovalRequest, ApprovalRule
from app.models.payments import Payment
from app.models.policy31 import FraudLock
from app.policy import core, store
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _seed():
    async with write_session() as s:
        await store.seed(s)


async def _user(login_id: str, code="northwind"):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == code))
        return await s.scalar(select(User).where(User.login_id == login_id, User.company_id == cid))


def F(**kw):
    base = {"iso_family": "ach", "amount_base": Decimal("100"), "from_template": False, "payee_age_days": 9999, "payee_bank_changed_days": 9999, "session_risk": 0, "channel": "portal"}
    return {**base, **kw}


async def _eval(facts):
    async with write_session() as s:
        return await ap.evaluate_all(s, facts, "t", log=False)


async def test_seed_policies_decide_the_number_of_approvers_roles_and_extra_steps():
    await _seed()
    r = await _eval(F(iso_family="wire", from_template=True, amount_base=Decimal("20000")))
    assert r["approvals"] == 1 and r["roles"] == []
    r = await _eval(F(iso_family="wire", amount_base=Decimal("250000")))
    assert r["approvals"] == 2
    r = await _eval(F(iso_family="wire", amount_base=Decimal("100"), payee_age_days=3))
    assert r["approvals"] == 2
    r = await _eval(F(iso_family="wire", amount_base=Decimal("2500000")))
    assert r["approvals"] == 3 and "treasurer" in r["roles"] and {"type": "step_up", "method": "passkey"} in r["obligations"]
    r = await _eval(F(iso_family="wire", session_risk=90))
    assert r["approvals"] == 3
    r = await _eval(F(channel="file", amount_base=Decimal("6000000")))
    assert r["approvals"] == 3
    r = await _eval(F(payee_bank_changed_days=2))
    assert r["approvals"] == 2 and {"type": "callback"} in r["obligations"]
    r = await _eval(F(iso_family="wire", amount_base=Decimal("2500000"), payee_bank_changed_days=1))  # the strictest of several policies
    assert r["approvals"] == 3 and {"type": "callback"} in r["obligations"] and len(r["policies"]) >= 2
    none = await _eval(F())
    assert none["approvals"] == 0 and none["policies"] == []


async def test_every_seed_policy_ships_with_passing_tests():
    for d in store.load_files():
        if d["kind"] == "approval":
            assert d.get("tests") and all(r["passed"] for r in core.run_tests(d["body"], d["tests"])), d["key"]


async def test_iso_20022_keys_cover_every_rail_in_use_and_unmapped_rails_fail():
    async with read_session() as s:
        rails = (await s.scalars(select(Payment.rail).distinct())).all()
    assert rails
    for r in rails:
        k = ap.iso(r)
        assert re.fullmatch(r"[A-Z]{4}\.[A-Z]{4}\.[A-Z]{4}", k["key"]) and k["family"]
    assert ap.iso("wire_domestic")["key"] == "PMNT.ICDT.DMCT"
    assert ap.taxonomy()["received"]["wire"]["key"] == "PMNT.RCDT.ESCT"
    with pytest.raises(AppError):
        ap.iso("carrier_pigeon")


async def test_every_company_rule_converts_to_a_policy_that_matches_the_same_payments():
    async with read_session() as s:
        rules = (await s.scalars(select(ApprovalRule))).all()
    assert rules
    grid = []
    for rail in ("wire_domestic", "wire_intl", "ach_credit", "book", "instant"):
        for amt in ("10", "9999.99", "10000", "250000", "2000000"):
            for new in (True, False):
                for tpl in (True, False):
                    for ccy, cty in (("USD", "US"), ("EUR", "DE")):
                        grid.append({"rail": rail, "payment_type": "x", "base_amount": Decimal(amt), "amount": Decimal(amt), "new_payee": new, "from_template": tpl, "currency": ccy, "country": cty,
                                     "entry_mode": "template" if tpl else "single", "initiator_id": "u1", "debit_account_id": "a1", "group_ids": ["g1"]})
    checked = 0
    for r in rules:
        pol = ap.rule_to_policy(r)
        assert not core.validate_body(pol), (r.name, core.validate_body(pol))
        when = pol["rules"][0]["when"]
        for f in grid:
            assert appr._cond_match(r.conditions_json or {}, f) == core.matches(when, ap.policy_facts_for_rule(f)), (r.name, r.conditions_json, f)
            checked += 1
        approvers = sum(int(lv.get("k", 1)) for lv in r.levels_json or [])
        got = [o for o in pol["rules"][0]["then"]["obligations"] if o["type"] == "approvals"]
        assert (got[0]["count"] if got else 0) == approvers
    assert checked >= 40


async def test_bank_policies_add_approvers_on_top_of_the_company_rule_only_when_the_overlay_is_on(app_client):
    await _seed()
    plat = await login(app_client, None, "platform1", staff=True)
    u = await _user("init1")
    facts = {"rail": "wire_domestic", "payment_type": "wire", "base_amount": Decimal("2000000"), "amount": Decimal("2000000"), "new_payee": False, "from_template": False, "entry_mode": "single", "currency": "USD", "country": "US"}
    made: list[str] = []

    async def run():
        async with write_session() as s:
            ctx = await build_ctx(s, u.id)
            req = await appr.create_request(s, ctx, "transfer", uuid7(), dict(facts), "Policy test wire", Decimal("2000000"), "USD")
            made.append(req.id)
            return req.id, [lv["name"] for lv in req.levels_json], sum(lv["k"] for lv in req.levels_json), req.summary

    try:
        rid_off, names_off, k_off, _ = await run()
        assert not any(n.startswith("Bank policy") for n in names_off)
        assert (await app_client.post(f"/sam/companies/{u.company_id}/approval-overlay", headers=plat, json={"on": True})).json()["on"] is True
        rid, names, k, summary = await run()
        assert any(n.startswith("Bank policy") for n in names) or k_off >= 3
        assert k >= max(k_off, 3) or any("treasurer" in n for n in names)
        assert "step up" in summary
        ex = (await app_client.get(f"/sam/approval-policies/explain/{rid}", headers=plat)).json()
        keys = {d["policy"] for d in ex["decisions"]}
        assert "approval.wire_triple" in keys and any(d["rule"] == "huge_wire" and d["facts"]["iso_key"] == "PMNT.ICDT.DMCT" for d in ex["decisions"])
        assert (await app_client.get(f"/sam/approval-policies/explain/{rid_off}", headers=plat)).json()["decisions"] == []
    finally:
        await app_client.post(f"/sam/companies/{u.company_id}/approval-overlay", headers=plat, json={"on": False})
        async with write_session() as s:
            await s.execute(delete(ApprovalRequest).where(ApprovalRequest.id.in_(made or ["-"])))


async def test_the_simulator_replays_the_last_90_days_without_changing_anything(app_client):
    plat = await login(app_client, None, "platform1", staff=True)
    body = next(d["body"] for d in store.load_files() if d["key"] == "approval.wire_dual")
    before = None
    async with read_session() as s:
        before = len((await s.scalars(select(ApprovalRequest.id))).all())
    r = (await app_client.post("/sam/approval-policies/simulate", headers=plat, json={"body": body, "days": 90})).json()
    assert r["payments"] > 0 and r["days"] == 90 and sum(r["decisions"].values()) == r["payments"]
    assert (await app_client.post("/sam/approval-policies/simulate", headers=plat, json={"body": {"rules": []}})).status_code == 422
    async with read_session() as s:
        assert len((await s.scalars(select(ApprovalRequest.id))).all()) == before
    t = (await app_client.get("/sam/taxonomy", headers=plat)).json()
    assert any(x["rail"] == "wire_intl" and x["key"] == "PMNT.ICDT.XBCT" for x in t["rails"])
    conv = (await app_client.get("/sam/approval-policies/convert-rules", headers=plat)).json()["items"]
    assert conv and all("policy" in c for c in conv)


async def test_company_admins_tighten_their_own_policy_inside_the_bounds(app_client):
    h = await login(app_client, "northwind", "admin1")
    good = {"combine": "strictest", "rules": [{"id": "big_ach", "priority": 10, "when": {"all": [{"fact": "iso_family", "op": "eq", "value": "ach"}, {"fact": "amount_base", "op": "gte", "value": 500000}]},
                                               "then": {"decision": "require_approval", "obligations": [{"type": "approvals", "count": 2}], "reason": "Large ACH."}}], "default": {"decision": "allow"}}
    tests = [{"name": "large ACH", "given": {"iso_family": "ach", "amount_base": Decimal("600000").__float__()}, "expect": {"decision": "require_approval", "matched_rule": "big_ach"}},
             {"name": "small ACH", "given": {"iso_family": "ach", "amount_base": 10}, "expect": {"decision": "allow"}}]
    cid = (await _user("admin1")).company_id
    try:
        ok = await h_post(app_client, "/approval-policy/test", h, {"body": good, "tests": tests})
        assert ok["problems"] == [] and all(r["passed"] for r in ok["results"])
        loosen = {**good, "rules": [{**good["rules"][0], "then": {"decision": "allow"}}]}
        assert (await app_client.put("/approval-policy", headers=h, json={"body": loosen, "tests": tests})).status_code == 422
        too_many = {**good, "rules": [{**good["rules"][0], "then": {"decision": "require_approval", "obligations": [{"type": "approvals", "count": 9}]}}]}
        assert "between 1 and 5" in (await app_client.put("/approval-policy", headers=h, json={"body": too_many, "tests": tests})).text
        assert "at least one test" in (await app_client.put("/approval-policy", headers=h, json={"body": good, "tests": []})).text
        wrong = [{**tests[0], "expect": {"decision": "allow"}}]
        assert "Test failed" in (await app_client.put("/approval-policy", headers=h, json={"body": good, "tests": wrong})).text
        deny_default = {**good, "default": {"decision": "deny"}}
        assert (await app_client.put("/approval-policy", headers=h, json={"body": deny_default, "tests": tests})).status_code == 422
        assert (await app_client.put("/approval-policy", headers=h, json={"body": good, "tests": tests})).json()["version"] >= 1
        mine = (await app_client.get("/approval-policy", headers=h)).json()
        assert mine["policy"]["body"]["rules"][0]["id"] == "big_ach" and mine["bounds"]["max_approvers"] == 5 and mine["bank_policies"]
        sim = (await app_client.post("/approval-policy/simulate", headers=h, json={"body": good})).json()
        assert sim["payments"] >= 0
        async with write_session() as s:
            res = await ap.evaluate_all(s, F(amount_base=Decimal("700000")), "t", log=False, company_id=cid)
        assert res["approvals"] == 2 and any(p["policy"] == "company.policy" for p in res["policies"])
    finally:
        async with write_session() as s:
            co = await s.get(Company, cid)
            co.settings_json = {k: v for k, v in (co.settings_json or {}).items() if k != "approval_policy"}
    v = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/approval-policy", headers=v)).status_code == 403


async def h_post(c, url, h, body):
    return (await c.post(url, headers=h, json=body)).json()


async def test_a_fraud_lock_wins_over_every_allow_and_explain_names_the_case(app_client):
    fr = await login(app_client, None, "fraud1", staff=True)
    aud = await login(app_client, None, "aud1", staff=True)
    u = await _user("treasurer1")
    lid = None
    try:
        async with read_session() as s:
            assert (await ents.load(s, u)).has("payments.view")
        assert (await app_client.post("/sam/fraud-locks", headers=aud, json={"scope": "user", "user_id": u.id, "reason": "x"})).status_code == 403
        for bad in ({"scope": "planet", "reason": "x"}, {"scope": "user", "reason": "x"}, {"scope": "user", "user_id": u.id, "reason": " "}, {"scope": "user", "user_id": u.id, "reason": "x", "hours": 0}):
            assert (await app_client.post("/sam/fraud-locks", headers=fr, json=bad)).status_code == 422
        r = await app_client.post("/sam/fraud-locks", headers=fr, json={"scope": "user", "user_id": u.id, "reason": "Account takeover suspected", "case_ref": "F-123", "hours": 4})
        assert r.status_code == 200
        lid = r.json()["id"]
        async with read_session() as s:
            assert not (await ents.load(s, u)).has("payments.view")
            ex = await ent_admin.explain(s, u, "payments.view")
        assert ex["decision"]["allowed"] is False and any("Locked by fraud: case F-123" in st["detail"] for st in ex["steps"])
        assert any(i["id"] == lid and i["status"] == "active" for i in (await app_client.get("/sam/fraud-locks", headers=fr)).json()["items"])
        assert (await app_client.post(f"/sam/fraud-locks/{lid}/release", headers=fr, json={"reason": " "})).status_code == 422
        assert (await app_client.post(f"/sam/fraud-locks/{lid}/release", headers=fr, json={"reason": "Customer verified"})).json()["status"] == "released"
        lid = None
        async with read_session() as s:
            assert (await ents.load(s, u)).has("payments.view")
        # a lock that has run out stops applying
        r2 = await app_client.post("/sam/fraud-locks", headers=fr, json={"scope": "permission", "permission": "payments.view", "company_id": u.company_id, "reason": "Pattern", "case_ref": "F-9", "hours": 1})
        lid = r2.json()["id"]
        async with write_session() as s:
            row = await s.get(FraudLock, lid)
            from datetime import timedelta

            from app.core.types import utcnow
            row.expires_at = utcnow() - timedelta(minutes=1)
        ents.invalidate()
        async with read_session() as s:
            assert (await ents.load(s, u)).has("payments.view")
    finally:
        async with write_session() as s:
            await s.execute(delete(FraudLock))
        ents.invalidate()
