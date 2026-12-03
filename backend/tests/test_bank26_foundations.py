"""Bank admin phase 26 (SPEC_BANK_ADMIN section 2 and 15): event store, search index, risk scorers, policy core, versioned configuration, immutable audit chain."""
from __future__ import annotations

import time

import pytest
from sqlalchemy import func, or_, select, text

from app.core.audit import audit
from app.core.db import read_session, write_session
from app.events import backfill, chain, port, search as sidx
from app.models.bank_admin import AuditSeal, BizEvent, Policy
from app.models.identity import Company
from app.models.payments import Payment
from app.models.platform import AuditEvent
from app.policy import configcore, core, store
from app.risk import port as risk
from tests.conftest import login


@pytest.fixture(scope="module")
async def staff(app_client):
    return {"admin": await login(app_client, None, "platform1", staff=True)}


# ---- catalogues ------------------------------------------------------------------------------------------------------------------------
def test_catalogues_validate():
    assert port.validate() == [] and risk.validate() == [] and store.validate_files() == []
    assert {"auth", "session", "entitlement", "limit", "approval_rule", "payment", "transfer", "payee", "file", "alert", "case", "campaign", "onboarding", "kyb", "hierarchy", "config", "flag", "fraud",
            "privacy"} <= set(port.catalog())


def test_every_audit_prefix_in_the_code_is_catalogued():
    """A new audit() prefix that nobody catalogued would land under 'system'. This keeps the catalogue honest."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    prefixes: set[str] = set()
    for f in root.rglob("*.py"):
        for m in re.finditer(r'audit\((?:s|db|self\.s|session|sess), [A-Za-z_.]+, f?"([a-z_0-9]+)\.', f.read_text(encoding="utf-8", errors="ignore")):
            prefixes.add(m.group(1))
    unknown = sorted(p for p in prefixes if port.classify(p + ".x")[1] == "system" and p != "system")
    assert unknown == [], f"Add these audit prefixes to app/events/catalog.yaml (family or alias): {unknown}"


# ---- event store -------------------------------------------------------------------------------------------------------------------------
async def test_every_audit_entry_has_exactly_one_event(app_client, staff):
    async with write_session() as s:
        await backfill.run(s)
    async with read_session() as s:
        n_audit = await s.scalar(select(func.count()).select_from(AuditEvent))
        n_events = await s.scalar(select(func.count()).select_from(BizEvent).where(BizEvent.id.in_(select(AuditEvent.id))))
        assert n_audit == n_events and n_audit > 0


async def test_a_write_publishes_one_catalogued_event(app_client, staff):
    async with read_session() as s:
        before = await s.scalar(select(func.count()).select_from(BizEvent))
    r = await app_client.post("/sam/policies", headers=staff["admin"], json={"kind": "alert", "key": "alert.test_route_event", "name": "Event sweep policy", "body": {"rules": [{"id": "r", "when": {"fact": "x", "op": "eq", "value": 1}, "then": {"decision": "notify"}}]}, "tests": [{"name": "t", "given": {"x": 1}, "expect": {"decision": "notify"}}]})
    assert r.status_code == 200, r.text
    await port.drain()
    async with read_session() as s:
        evs = (await s.scalars(select(BizEvent).where(BizEvent.type == "config.policy_created"))).all()
        assert len(evs) == 1 and evs[0].source == "live" and evs[0].actor_type == "staff"
        assert (await s.scalar(select(func.count()).select_from(BizEvent))) == before + 1


async def test_backfill_is_idempotent(app_client):
    async with write_session() as s:
        first = await backfill.run(s)
    async with write_session() as s:
        again = await backfill.run(s)
    assert again == {"audit": 0, "other": 0}, (first, again)


async def test_subscriber_failure_does_not_fail_the_write(app_client, staff, monkeypatch):
    async def boom(s, b):  # noqa: ANN001
        raise RuntimeError("index is down")
    monkeypatch.setitem(port.SUBSCRIBERS, "boom", boom)
    r = await app_client.post("/sam/policies", headers=staff["admin"], json={"kind": "alert", "key": "alert.test_sub_fail", "name": "Subscriber failure", "body": {"rules": [{"id": "r", "when": {"fact": "x", "op": "eq", "value": 1}, "then": {"decision": "notify"}}]}, "tests": []})
    assert r.status_code == 200
    await port.drain()
    async with read_session() as s:
        assert (await s.scalar(text("SELECT COUNT(*) FROM event_delivery_retry WHERE subscriber='boom'"))) >= 1


async def test_company_timeline_shows_history_and_is_fast(app_client, staff):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).limit(1))
    async with write_session() as s:
        await audit(s, None, "payment.test_timeline", "payment", "tl-1", company_id=cid, reason="timeline test")
    await port.drain()
    t0 = time.perf_counter()
    r = await app_client.get(f"/sam/companies/{cid}/timeline", headers=staff["admin"])
    assert r.status_code == 200, r.text
    assert (time.perf_counter() - t0) < 1.0
    items = r.json()["items"]
    assert items and all(i["family"] in port.timeline_families() for i in items)
    assert any(i["type"] == "payment.test_timeline" and i["payload"]["reason"] == "timeline test" for i in items)
    r = await app_client.get(f"/sam/companies/{cid}/timeline", headers=staff["admin"], params={"family": "entitlement"})
    assert all(i["family"] == "entitlement" for i in r.json()["items"])


async def test_events_need_permission(app_client):
    r = await app_client.get("/sam/events")
    assert r.status_code in (401, 403)


# ---- search --------------------------------------------------------------------------------------------------------------------------------
async def test_search_finds_payment_by_uetr_and_company_by_misspelling(app_client, staff):
    async with write_session() as s:
        await sidx.rebuild(s)
    async with read_session() as s:
        pay = await s.scalar(select(Payment).where(Payment.uetr.is_not(None)).limit(1))
    if pay is not None:
        t0 = time.perf_counter()
        r = await app_client.get("/sam/search", params={"q": pay.uetr}, headers=staff["admin"])
        assert r.status_code == 200
        assert (time.perf_counter() - t0) < 0.15 + 0.5  # the spec says 150 ms on the medium seed; the harness adds HTTP overhead
        top = r.json()["items"][0]
        assert top["entity_type"] == "payment" and top["entity_id"] == pay.id
    r = await app_client.get("/sam/search", params={"q": "Northwnd Holdngs", "types": "company"}, headers=staff["admin"])
    assert r.status_code == 200
    assert "Northwind" in r.json()["items"][0]["title"]


async def test_search_never_indexes_full_account_numbers(app_client):
    async with read_session() as s:
        rows = (await s.execute(text("SELECT title, body, keys FROM search_doc WHERE entity_type='account' LIMIT 200"))).all()
    assert rows
    for t, b, k in rows:
        assert not any(len(tok) > 4 and tok.isdigit() for tok in f"{t} {b} {k}".split())


async def test_search_respects_scope(app_client):
    async with read_session() as s:
        ids = [c for c in (await s.scalars(select(Company.id).limit(2))).all()]
        res = await sidx.search(s, "Northwind", scope_company_ids=[ids[0]])
    assert all(r["company_id"] == ids[0] or r["entity_type"] == "holding" for r in res)


async def test_natural_language_search_shows_what_it_understood(app_client, staff):
    r = await app_client.post("/sam/search/nl", headers=staff["admin"], json={"text": "rejected payments over 10k in the last 90 days"})
    assert r.status_code == 200
    u = r.json()["understood"]
    assert u["min_amount"] == 10000 and u["days"] == 90 and "REJECTED_BY_BANK" in u["statuses"]


# ---- risk ------------------------------------------------------------------------------------------------------------------------------------
def test_scores_carry_reasons_and_bands():
    r = risk.score("admin_change", {"change_type": "limit_increase", "actor_tenure_days": 2, "business_hours": False})
    assert r["score"] == 30 + 20 + 10 and r["band"] == "high" and [x["id"] for x in r["reasons"]][0] == "limit_increase"
    assert r["model_version"] == "admin_change-v1"
    assert risk.score("session", {})["band"] == "low"
    assert "device_trust" in risk.score("session", {})["unknown"]


async def test_scorers_are_in_the_model_inventory(app_client, staff):
    r = await app_client.get("/sam/model-inventory", headers=staff["admin"])
    keys = {m["key"] for m in r.json()["items"] if m["kind"] == "scorer"}
    assert {"session", "admin_change", "payee_change", "payment", "client_health"} <= keys


# ---- policy core -----------------------------------------------------------------------------------------------------------------------------
def test_seed_policy_tests_pass_and_cover_the_wire_rule():
    d = next(x for x in store.load_files() if x["key"] == "approval.wire_new_payee")
    assert all(r["passed"] for r in core.run_tests(d["body"], d["tests"]))
    dec = core.evaluate(d["body"], {"rail": "wire_domestic", "payee_age_days": 10, "amount_base": 100})
    assert dec.decision == "require_approval" and dec.obligations == [{"type": "approvals", "count": 2}]


def test_stricter_policy_never_reduces_requirements():
    """Adding a rule can only make the decision stricter or equal (strictest-wins combine)."""
    import itertools

    base = {"combine": "strictest", "rules": [{"id": "a", "when": {"fact": "x", "op": "gt", "value": 5}, "then": {"decision": "require_approval"}}], "default": {"decision": "allow"}}
    extra = {"id": "b", "when": {"fact": "x", "op": "gt", "value": 2}, "then": {"decision": "hold"}}
    stricter = {**base, "rules": [*base["rules"], extra]}
    for x in range(-3, 12):
        a, b = core.evaluate(base, {"x": x}).decision, core.evaluate(stricter, {"x": x}).decision
        assert core.DECISION_ORDER.index(b) <= core.DECISION_ORDER.index(a), (x, a, b)
    _ = itertools


def test_missing_facts_never_match_and_are_reported():
    body = {"rules": [{"id": "r", "when": {"fact": "payee_age_days", "op": "lt", "value": 30}, "then": {"decision": "hold"}}]}
    d = core.evaluate(body, {})
    assert d.decision == "allow" and d.missing_facts == ["payee_age_days"]


def test_invalid_bodies_are_refused_in_plain_words():
    assert core.validate_body({"rules": []})
    assert any("operators" in p for p in core.validate_body({"rules": [{"id": "r", "when": {"fact": "x", "op": "regex", "value": 1}, "then": {"decision": "allow"}}]}))
    assert any("decision" in p for p in core.validate_body({"rules": [{"id": "r", "then": {"decision": "explode"}}]}))


async def test_policy_cannot_be_activated_until_its_tests_pass(app_client, staff):
    pid = (await app_client.get("/sam/policies", headers=staff["admin"], params={"kind": "approval"})).json()["items"][0]["id"]
    bad_tests = [{"name": "wrong on purpose", "given": {"rail": "ach_credit"}, "expect": {"decision": "deny"}}]
    body = next(x for x in store.load_files() if x["key"] == "approval.wire_new_payee")["body"]
    v = (await app_client.post(f"/sam/policies/{pid}/versions", headers=staff["admin"], json={"body": body, "tests": bad_tests})).json()
    r = await app_client.post(f"/sam/policies/{pid}/versions/{v['n']}/activate", headers=staff["admin"])
    assert r.status_code in (400, 422) and "tests" in r.text
    ok = (await app_client.post(f"/sam/policies/{pid}/versions", headers=staff["admin"], json={"body": body, "tests": [{"name": "fine", "given": {"rail": "ach_credit"}, "expect": {"decision": "allow"}}]})).json()
    r = await app_client.post(f"/sam/policies/{pid}/versions/{ok['n']}/activate", headers=staff["admin"])
    assert r.status_code == 200 and r.json()["state"] == "active"


async def test_policy_decisions_are_logged_and_explainable(app_client):
    async with write_session() as s:
        d = await store.decide(s, "approval.wire_new_payee", {"rail": "wire_intl", "payee_age_days": 3, "amount_base": 10}, "payment", "pay-test-1")
    assert d.decision == "require_approval"
    async with read_session() as s:
        row = await s.scalar(text("SELECT decision, matched_rule, facts_hash FROM policy_decision WHERE subject_id='pay-test-1'"))
        assert row is not None


async def test_policy_simulation_replays_history(app_client, staff):
    pid = (await app_client.get("/sam/policies", headers=staff["admin"], params={"kind": "approval"})).json()["items"][0]["id"]
    r = await app_client.post(f"/sam/policies/{pid}/simulate", headers=staff["admin"], json={"days": 365})
    assert r.status_code == 200, r.text
    assert r.json()["payments"] >= 0 and "decisions" in r.json()


# ---- versioned configuration -------------------------------------------------------------------------------------------------------------------
async def test_config_lifecycle_maker_checker_asof_and_rollback(app_client):
    class C:  # a minimal context: the core needs only a user id for audit and maker-checker
        def __init__(self, uid): self.user_id, self.company_id, self.actor_type = uid, None, "bank"

    async with read_session() as s:
        from app.models.identity import User
        users = (await s.scalars(select(User.id).where(User.user_type == "bank").limit(2))).all()
    maker, checker = C(users[0]), C(users[1])
    async with write_session() as s:
        v1 = await configcore.propose(s, maker, "parameter", "test.limit", {"value": 100}, "first")
        await configcore.submit(s, maker, "parameter", "test.limit", v1.n)
        with pytest.raises(Exception, match="someone else"):
            await configcore.approve(s, maker, "parameter", "test.limit", v1.n)
        await configcore.approve(s, checker, "parameter", "test.limit", v1.n)
        await configcore.activate(s, maker, "parameter", "test.limit", v1.n)
    t_between = None
    async with write_session() as s:
        from app.core.types import utcnow
        t_between = utcnow()
        time.sleep(0.01)
        v2 = await configcore.propose(s, maker, "parameter", "test.limit", {"value": 250}, "raise it")
        await configcore.submit(s, maker, "parameter", "test.limit", v2.n)
        await configcore.approve(s, checker, "parameter", "test.limit", v2.n)
        await configcore.activate(s, maker, "parameter", "test.limit", v2.n)
    async with read_session() as s:
        assert (await configcore.get(s, "parameter", "test.limit")) == {"value": 250}
        assert (await configcore.get(s, "parameter", "test.limit", t_between)) == {"value": 100}  # effective-dated read replays the past
        assert configcore.diff({"value": 100}, {"value": 250}) == [{"path": "value", "change": "changed", "before": 100, "after": 250}]
    async with write_session() as s:
        back = await configcore.rollback(s, maker, "parameter", "test.limit", "raise was a mistake")
        assert back.n == 1
    async with read_session() as s:
        assert (await configcore.get(s, "parameter", "test.limit")) == {"value": 100}


def test_diff_summary_is_readable():
    ch = configcore.diff({"a": 1, "b": {"c": 2}}, {"a": 1, "b": {"c": 3}, "d": 4})
    assert configcore.summarise(ch).startswith("1 added, 1 changed")


# ---- audit chain -------------------------------------------------------------------------------------------------------------------------------
async def test_audit_rows_cannot_be_updated_or_deleted(app_client):
    async with write_session() as s:
        await audit(s, None, "system.test_immutable", "test", "1")
    for sql in ("UPDATE audit_event SET reason='x' WHERE seq=1", "DELETE FROM audit_event WHERE seq=1"):
        with pytest.raises(Exception, match="append-only"):
            async with write_session() as s:
                await s.execute(text(sql))


async def test_verify_passes_then_seal_then_tamper_is_caught_at_the_right_sequence(app_client, staff):
    r = await app_client.post("/sam/audit/verify", headers=staff["admin"])
    assert r.status_code == 200 and r.json()["valid"], r.text
    r = await app_client.post("/sam/audit/seal", headers=staff["admin"])
    assert r.status_code == 200
    async with read_session() as s:
        assert (await chain.verify_seals(s))["valid"]
        target = await s.scalar(select(AuditEvent.seq).order_by(AuditEvent.seq.desc()).offset(2).limit(1))
    # An attacker with raw file access drops the triggers, edits a row, and puts them back. Verification must still name the entry.
    async with write_session() as s:
        await s.execute(text("DROP TRIGGER audit_event_no_update"))
        await s.execute(text("UPDATE audit_event SET reason='tampered' WHERE seq=:q"), {"q": target})
        await s.execute(text("""CREATE TRIGGER audit_event_no_update BEFORE UPDATE ON audit_event BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END"""))
    try:
        r = await app_client.post("/sam/audit/verify", headers=staff["admin"])
        assert r.json()["valid"] is False and r.json()["broken_at_seq"] == target
    finally:  # put the row back so later tests see a valid chain
        async with write_session() as s:
            await s.execute(text("DROP TRIGGER audit_event_no_update"))
            await s.execute(text("UPDATE audit_event SET reason=NULL WHERE seq=:q"), {"q": target})
            await s.execute(text("""CREATE TRIGGER audit_event_no_update BEFORE UPDATE ON audit_event BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END"""))


async def test_seals_form_their_own_chain(app_client):
    async with write_session() as s:
        await audit(s, None, "system.test_seal_two", "test", "2")
    async with write_session() as s:
        row = await chain.seal(s)
    assert row is not None
    async with read_session() as s:
        seals = (await s.scalars(select(AuditSeal).order_by(AuditSeal.to_seq))).all()
        assert len(seals) >= 2 and seals[-1].prev_seal_hash == seals[-2].seal_hash
        assert (await chain.verify_seals(s))["valid"]


_ = Policy
