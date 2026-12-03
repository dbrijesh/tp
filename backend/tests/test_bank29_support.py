"""Phase 29: support desk, entitlement explorer, signed access reviews, copilot and model governance (SPEC_BANK_ADMIN 4.3, 7.1)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

import app.agents.impl  # noqa: F401
from app.agents import evals
from app.core.db import read_session, write_session
from app.core.deps import build_ctx
from app.core.types import utcnow
from app.models.identity import Company, User
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def P(app_client):
    return await login(app_client, None, "platform1", staff=True)


async def _user(login_id: str, company: str = "northwind"):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == company))
        return await s.scalar(select(User).where(User.login_id == login_id, User.company_id == cid))


async def test_why_cant_viewer_approve_a_wire_gives_failed_checks_and_a_draft_fix(app_client, P):
    r = await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Sam Ellis approve a wire for $50,000?", "context": {"company": "northwind"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "trace" in body["data"], (body["answer"], body["data"])
    tr = body["data"]["trace"]
    names = {c["name"]: c["result"] for c in tr["checks"]}
    assert names["Permission granted"] == "failed" and names["User is active"] == "passed"
    assert tr["fix"]["kind"] == "entitlement_change" and "payments.wire.approve" in tr["fix"]["smallest_change"] and "administrator" in tr["fix"]["who_can_change"]
    assert [p["kind"] for p in body["proposals"]] == ["entitlement_change"]
    # nothing was applied: accepting the proposal makes a draft that the client must submit and approve
    u = await _user("viewer1")
    async with read_session() as s:
        from app.entitlements import service as ents

        assert "payments.wire.approve" not in (await ents.load(s, u)).perms
    acc = await app_client.post(f"/agents/proposals/{body['proposals'][0]['id']}/accept", headers=P, json={})
    assert acc.status_code == 200, acc.text
    async with read_session() as s:
        from app.models.ent2 import EntitlementChange, Grant

        ch = await s.scalar(select(EntitlementChange).where(EntitlementChange.target_user_id == u.id).order_by(EntitlementChange.created_at.desc()))
        assert ch.status == "draft" and ch.diff_json.get("drafted_by_staff")
        assert not (await s.scalars(select(Grant).where(Grant.subject_id == u.id, Grant.permission_code == "payments.wire.approve"))).all()


async def test_approver_passes_and_unknown_users_are_explained(app_client, P):
    ok = (await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Riley Chen approve a wire?", "context": {"company": "northwind"}})).json()
    assert ok["data"]["trace"]["allowed"] is True and not ok["proposals"]
    none = (await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Zaphod Beeblebrox approve a wire?", "context": {"company": "northwind"}})).json()
    assert "could not find" in none["answer"].lower()


async def test_limit_and_approval_rule_checks(app_client, P):
    over = (await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Riley Chen approve a wire for $900,000,000,000?", "context": {"company": "northwind"}})).json()
    names = {c["name"]: c for c in over["data"]["trace"]["checks"]}
    assert names["Per-payment limit"]["result"] == "failed" and "limit" in names["Per-payment limit"]["detail"]
    assert names["Named in an approval rule"]["result"] == "passed"
    viewer = (await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Sam Ellis approve a wire?", "context": {"company": "northwind"}})).json()
    assert {c["name"]: c["result"] for c in viewer["data"]["trace"]["checks"]}["Named in an approval rule"] == "failed"


async def test_explorer_user_permission_resource_and_point_in_time(app_client, P):
    u = await _user("viewer1")
    now = (await app_client.get(f"/sam/support/explorer/user/{u.id}", headers=P)).json()
    assert now["items"] and now["user"]["login"] == "viewer1" and {i["source"] for i in now["items"]} <= {"role", "grant"}
    # a grant made today did not exist 30 days ago
    async with write_session() as s:
        from app.models.ent2 import Grant

        s.add(Grant(company_id=u.company_id, subject_type="user", subject_id=u.id, permission_code="payments.wire.view", effect="allow", reason="explorer test", status="active"))
    assert any(i["source"] == "grant" and i["detail"] == "explorer test" for i in (await app_client.get(f"/sam/support/explorer/user/{u.id}", headers=P)).json()["items"])
    old = (utcnow() - timedelta(days=30)).date().isoformat()
    then = (await app_client.get(f"/sam/support/explorer/user/{u.id}", headers=P, params={"as_of": old})).json()
    assert not any(i.get("detail") == "explorer test" for i in then["items"]) and then["as_of"] == old and then["role_note"]
    assert (await app_client.get(f"/sam/support/explorer/user/{u.id}", headers=P, params={"as_of": "2999-01-01"})).status_code == 422
    async with write_session() as s:
        for g in (await s.scalars(select(Grant).where(Grant.reason == "explorer test"))).all():
            g.status = "revoked"
    who = (await app_client.get("/sam/support/explorer/permission", headers=P, params={"company_id": u.company_id, "permission": "payments.wire.approve"})).json()
    assert who["items"] and "riley" in {i["display_name"].split()[0].lower() for i in who["items"]}
    assert not any(i["login_id"] == "viewer1" for i in who["items"])
    async with read_session() as s:
        from app.models.accounts import Account

        aid = await s.scalar(select(Account.id).where(Account.company_id == u.company_id).limit(1))
    res = (await app_client.get(f"/sam/support/explorer/resource/{aid}", headers=P)).json()
    assert "accounts.view" in res["permissions"]


async def test_access_review_export_is_signed_and_verifiable(app_client, P):
    u = await _user("viewer1")
    ex = (await app_client.post("/sam/support/reviews", headers=P, json={"company_id": u.company_id})).json()
    assert ex["rows"] > 10 and len(ex["hash"]) == 64
    csv_text = (await app_client.get(f"/sam/support/reviews/{ex['id']}/download", headers=P)).text
    assert csv_text.startswith("# Access review") and "Sam Ellis" in csv_text
    ok = (await app_client.post(f"/sam/support/reviews/{ex['id']}/verify", headers=P, json={"csv": csv_text})).json()
    assert ok["valid"] and ok["copy_matches"] and ok["signature_valid"]
    bad = (await app_client.post(f"/sam/support/reviews/{ex['id']}/verify", headers=P, json={"csv": csv_text.replace("allow", "deny", 1)})).json()
    assert not bad["valid"] and bad["copy_matches"] is False
    pdf = await app_client.get(f"/sam/support/reviews/{ex['id']}/download", headers=P, params={"format": "pdf"})
    assert pdf.content[:4] == b"%PDF" and pdf.headers["x-content-hash"] == ex["hash"]
    async with write_session() as s:  # a tampered stored copy is caught
        from app.models.support import AccessReviewExport

        r = await s.get(AccessReviewExport, ex["id"])
        r.content_csv += "x"
    assert not (await app_client.post(f"/sam/support/reviews/{ex['id']}/verify", headers=P, json={})).json()["valid"]
    assert (await app_client.post("/sam/support/reviews", headers=P, json={"company_id": "nope"})).status_code == 404


async def test_unified_queue_and_knowledge_gaps(app_client, P):
    q = (await app_client.get("/sam/support/queue", headers=P)).json()
    assert q["items"] and set(q["counts"]) <= {"message", "call_request", "service_request", "onboarding_task", "certification_item"}
    first = next(iter(q["counts"]))
    only = (await app_client.get("/sam/support/queue", headers=P, params={"kind": first})).json()
    assert only["items"] and all(i["kind"] == first for i in only["items"])
    await app_client.post("/agents/AGT-29/run", headers=P, json={"text": "Why can't Zaphod approve a wire?", "context": {"company": "northwind"}})
    gaps = (await app_client.get("/sam/support/gaps", headers=P)).json()
    assert any(g["topic"] == "entitlement" and g["suggested_article"] for g in gaps["items"])


async def test_copilot_search_explain_summarise_with_evidence_and_log(app_client, P):
    s = (await app_client.post("/agents/AGT-28/run", headers=P, json={"text": "find Northwind"})).json()
    assert s["data"]["intent"] == "search" and s["data"]["tools"] == ["copilot_search"] and s["sources"]
    e = (await app_client.post("/agents/AGT-28/run", headers=P, json={"text": "Why can't Sam Ellis approve a wire at Northwind?"})).json()
    assert e["data"]["route"] == "AGT-29" and "access_trace" in e["data"]["tools"] and "Smallest change" in e["answer"] and e["data"]["reasoning"]
    m = (await app_client.post("/agents/AGT-28/run", headers=P, json={"text": "summarise Northwind for my call"})).json()
    assert "Northwind" in m["answer"] and m["sources"][0]["kind"] == "company"
    recs = (await app_client.get("/sam/copilot/recommendations", headers=P)).json()["items"]
    assert len(recs) >= 3 and all(r["decision"] == "pending" for r in recs[:3])
    rid = m["data"]["recommendation_id"]
    assert (await app_client.post(f"/sam/copilot/recommendations/{rid}/decision", headers=P, json={"decision": "maybe"})).status_code == 422
    assert (await app_client.post(f"/sam/copilot/recommendations/{rid}/decision", headers=P, json={"decision": "accepted", "outcome": "Used on the call"})).json()["decision"] == "accepted"
    assert (await app_client.post(f"/sam/copilot/recommendations/{rid}/decision", headers=P, json={"decision": "rejected"})).status_code == 409


async def test_copilot_uses_the_staff_members_rights_and_scope(app_client):
    f = await login(app_client, None, "fraud1", staff=True)  # no bo.support.explain: the access tool is refused in words
    r = (await app_client.post("/agents/AGT-28/run", headers=f, json={"text": "Why can't Sam Ellis approve a wire at Northwind?"})).json()
    assert "do not have access" in r["answer"].lower() or "permission" in r["answer"].lower() or r["data"].get("answered") is False
    async with read_session() as s:
        ops = await s.scalar(select(User.id).where(User.login_id == "ops1", User.user_type == "bank"))
    P = await login(app_client, None, "platform1", staff=True)
    assert (await app_client.put(f"/sam/access/attributes/{ops}", headers=P, json={"region": "LATAM"})).status_code == 200
    try:
        o = await login(app_client, None, "ops1", staff=True)
        r2 = (await app_client.post("/agents/AGT-28/run", headers=o, json={"text": "summarise Northwind"})).json()
        assert "could not find" in r2["answer"].lower() or "Northwind" not in r2["answer"]
    finally:
        await app_client.put(f"/sam/access/attributes/{ops}", headers=P, json={"region": None})


async def test_model_governance_lists_every_agent_and_scorer_and_prompt_changes_use_the_config_core(app_client, P):
    a = await login(app_client, None, "aud1", staff=True)
    g = (await app_client.get("/sam/copilot/model-governance", headers=a)).json()
    assert {r["kind"] for r in g["items"]} == {"agent", "scorer"} and g["agents"] >= 29 and g["scorers"] >= 5
    row = next(r for r in g["items"] if r["key"] == "AGT-29")
    assert row["prompt_version"] == "1.0" and row["limits"]["proposals_only"] and "access_trace" in row["data_used"] and row["next_review"]
    ok = await app_client.post("/sam/config/propose", headers=P, json={"kind": "model_change", "key": "AGT-29", "body": {"agent": "AGT-29", "prompt_version": "1.1", "note": "Shorter answers"}, "comment": "Tighten wording"})
    assert ok.status_code == 200, ok.text
    assert (await app_client.post("/sam/config/propose", headers=P, json={"kind": "model_change", "key": "AGT-29", "body": {"surprise": 1}})).status_code == 422


async def test_golden_sets_for_the_new_agents(app_client):
    async with read_session() as r:
        uid = await r.scalar(select(User.id).where(User.login_id == "platform1"))
    async with write_session() as s:
        ctx = await build_ctx(s, uid)
        for code in ("AGT-28", "AGT-29"):
            res = await evals.run_set(s, ctx, code)
            failed = [x for x in res["cases"] if not x["passed"]]
            assert not failed, f"{code}: {failed}"
    async with write_session() as s:
        await evals.cleanup(s)


async def test_support_routes_need_permission(app_client):
    for u in ("/sam/support/queue", "/sam/support/gaps", "/sam/copilot/model-governance"):
        assert (await app_client.get(u)).status_code in (401, 403)
    h = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/sam/support/queue", headers=h)).status_code in (401, 403)
