"""Phase 15 (SPEC_ENHANCEMENTS 6): permission tree, evaluation engine, explicit deny wins everywhere, explain/simulate, SoD, recertification."""
from __future__ import annotations

import time
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.entitlements import admin as eadm
from app.entitlements import engine
from tests.conftest import login


# ---- pure engine ------------------------------------------------------------------------------------------------
def _idx(allows=(), denies=(), legacy=()):
    def g(i, pat, eff, scope=None, cond=None):
        return engine.CompiledGrant(i, pat, eff, scope or {}, {}, cond or {}, [], "user")
    idx = engine.Index(version=1, legacy=set(legacy))
    idx.allows = [g(f"a{n}", *a) if isinstance(a, tuple) else g(f"a{n}", a, "allow") for n, a in enumerate(allows)]
    idx.denies = [g(f"d{n}", *d) if isinstance(d, tuple) else g(f"d{n}", d, "deny") for n, d in enumerate(denies)]
    return idx


def test_permission_tree_is_valid_and_large():
    tree = engine.permission_tree()
    assert len(tree) >= 450
    assert "payments.ach.tax.federal.initiate" in tree and "reports.designer.view" in tree
    assert all(p.code.count(".") >= 2 for p in tree.values())


def test_explicit_deny_beats_allow():
    idx = _idx(allows=["payments.wire.*"], denies=["payments.wire.international.*"])
    assert engine.can(idx, "payments.wire.domestic.initiate").allowed
    d = engine.can(idx, "payments.wire.international.usd.initiate")
    assert not d.allowed and d.denied_by == "d0"


CODES = sorted(engine.permission_tree())[:200]


@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow], max_examples=60)
@given(st.lists(st.sampled_from(CODES), min_size=1, max_size=6), st.sampled_from(CODES))
def test_property_deny_always_wins(allowed, denied):
    idx = _idx(allows=allowed + [denied], denies=[denied])
    assert not engine.can(idx, denied).allowed


def test_conditions_amount_time_ip_template():
    idx = _idx(allows=[("payments.ach.ccd.initiate", "allow", {}, {"per_item": "1000", "daily": "5000", "template_only": True, "ip_allow": ["10.0.0.0/8"]})])
    ctx = {"ip": "10.1.2.3", "daily_used": "4500"}
    assert engine.can(idx, "payments.ach.ccd.initiate", {"amount": "400", "from_template": True}, ctx).allowed
    assert not engine.can(idx, "payments.ach.ccd.initiate", {"amount": "1500", "from_template": True}, ctx).allowed  # per item
    assert not engine.can(idx, "payments.ach.ccd.initiate", {"amount": "600", "from_template": True}, ctx).allowed  # daily: 500 left
    assert not engine.can(idx, "payments.ach.ccd.initiate", {"amount": "10", "from_template": False}, ctx).allowed  # template only
    assert not engine.can(idx, "payments.ach.ccd.initiate", {"amount": "10", "from_template": True}, {**ctx, "ip": "8.8.8.8"}).allowed
    d = engine.can(idx, "payments.ach.ccd.initiate", {"amount": "100", "from_template": True}, ctx)
    assert d.remaining_limits["daily"] == str(Decimal(500))


def test_data_scope_and_pushdown():
    idx = _idx(allows=[("accounts.detail.view", "allow", {"accounts": ["A1", "A2"]}, None)], denies=[("accounts.detail.view", "deny", {"accounts": ["A2"]}, None)])
    assert engine.can(idx, "accounts.detail.view", {"account_id": "A1"}).allowed
    assert not engine.can(idx, "accounts.detail.view", {"account_id": "A2"}).allowed
    assert not engine.can(idx, "accounts.detail.view", {"account_id": "A9"}).allowed
    assert engine.scope_accounts(idx, "accounts.detail.view") == {"A1", "A2"}
    assert engine.denied_accounts(idx, "accounts.detail.view") == {"A2"}


def test_check_performance_under_one_ms():
    idx = _idx(allows=[f"payments.ach.{x}" for x in ("ccd", "ppd", "ctx")] + ["transfers.*", "reports.*"], denies=["payments.wire.international.*"], legacy={f"p{i}.x" for i in range(200)})
    t = time.perf_counter()
    for _ in range(2000):
        engine.can(idx, "payments.ach.ccd.initiate", {"amount": "5"})
    assert (time.perf_counter() - t) / 2000 < 0.001


def test_sod_rules_loaded_and_detect():
    assert len(eadm.sod_rules()) == 25
    hits = eadm.sod_conflicts({"payees.edit", "payments.ach.approve"})
    assert hits and hits[0]["rule"] == "SOD-01" and hits[0]["severity"] == "block"
    assert not eadm.sod_conflicts({"accounts.view"})


# ---- through the API --------------------------------------------------------------------------------------------
async def test_deny_removes_access_everywhere_and_needs_second_admin(app_client):
    c = app_client
    a1 = await login(c, "northwind", "admin1")
    a2 = await login(c, "northwind", "admin2")
    ini = await login(c, "northwind", "init2")
    me = (await c.get("/me", headers=ini)).json()
    uid = me["user"]["id"]
    assert (await c.post("/payments/search", headers=ini, json={})).status_code == 200
    caps = (await c.get("/me/capabilities", headers=ini)).json()["capabilities"]
    assert any(k.startswith("payments.") for k in caps)

    r = await c.post("/grants", headers=a1, json={"subject_type": "user", "subject_id": uid, "permission_code": "payments.view", "effect": "deny", "reason": "test"})
    assert r.status_code == 200, r.text
    ch = r.json()
    assert ch["status"] == "pending"
    # a pending change changes nothing yet
    ini = await login(c, "northwind", "init2")
    assert (await c.post("/payments/search", headers=ini, json={})).status_code == 200
    # the requester cannot approve their own change
    assert (await c.post(f"/entitlement-changes/{ch['change_id']}/approve", headers=a1, json={})).status_code == 403
    ok = await c.post(f"/entitlement-changes/{ch['change_id']}/approve", headers=a2, json={})
    assert ok.status_code == 200 and ok.json()["status"] == "applied"

    ini = await login(c, "northwind", "init2")
    assert (await c.post("/payments/search", headers=ini, json={})).status_code == 403  # deny wins even though the role allows it
    caps = (await c.get("/me/capabilities", headers=ini)).json()["capabilities"]
    assert "payments.view" not in caps
    exp = (await c.post("/entitlements/explain", headers=a1, json={"user_id": uid, "permission": "payments.view"})).json()
    assert exp["decision"]["allowed"] is False and any(s["result"] == "blocked" for s in exp["steps"])
    who = (await c.get("/entitlements/who-can", params={"perm": "payments.view"}, headers=a1)).json()["items"]
    assert uid not in {w["user_id"] for w in who}


async def test_simulate_shows_gains_and_sod(app_client):
    c = app_client
    a1 = await login(c, "northwind", "admin1")
    uid = (await c.get("/me", headers=await login(c, "northwind", "init1"))).json()["user"]["id"]
    sim = (await c.post("/entitlements/simulate", headers=a1, json={"user_id": uid, "items": [
        {"op": "add_grant", "grant": {"permission_code": "payments.ach.tax.federal.release", "effect": "allow"}}]})).json()
    assert "payments.ach.tax.federal.release" in sim["gains"]
    assert any(s["rule"] == "SOD-04" for s in sim["sod"])  # initiate + release on the same user
    assert sim["summary"]


async def test_block_sod_needs_justification(app_client):
    c = app_client
    a1 = await login(c, "northwind", "admin1")
    uid = (await c.get("/me", headers=await login(c, "northwind", "appr1"))).json()["user"]["id"]
    r = await c.post("/entitlement-changes", headers=a1, json={"target_user_id": uid, "items": [
        {"op": "add_grant", "grant": {"permission_code": "payees.edit", "effect": "allow", "subject_type": "user", "subject_id": uid}}]})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert any(s["rule"] == "SOD-01" and s["severity"] == "block" for s in r.json()["sod_json"])
    bad = await c.post(f"/entitlement-changes/{cid}/submit", headers=a1)
    assert bad.status_code == 422 and "separation" in bad.text.lower()
    good = await c.post(f"/entitlement-changes/{cid}/submit", params={"justification": "Covering leave, reviewed by CFO"}, headers=a1)
    assert good.status_code == 200 and good.json()["status"] == "pending"


async def test_recertification_flow(app_client):
    c = app_client
    a1 = await login(c, "northwind", "admin1")
    r = await c.post("/recert-campaigns", headers=a1, json={"name": "Q4 access review", "due_on": "2026-12-31"})
    assert r.status_code == 200, r.text
    camp = r.json()
    assert camp["results"]["total"] > 0 and camp["results"]["pending"] == camp["results"]["total"]
    items = (await c.get(f"/recert-campaigns/{camp['id']}/items", headers=a1)).json()["items"]
    mine = (await c.get("/me", headers=a1)).json()["user"]["id"]
    other = next(i for i in items if i["user_id"] != mine)
    done = await c.patch(f"/recert-items/{other['id']}", headers=a1, json={"decision": "certify"})
    assert done.status_code == 200 and done.json()["decision"] == "certify"
    own = next((i for i in items if i["user_id"] == mine), None)
    if own:
        assert (await c.patch(f"/recert-items/{own['id']}", headers=a1, json={"decision": "certify"})).status_code == 403
    res = (await c.get("/recert-campaigns", headers=a1)).json()["items"][0]["results"]
    assert res["certified"] == 1
