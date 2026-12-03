"""Phase 13: AI assistant, offline provider (AI-01..06)."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def ask(client, h, text, conv=None):
    r = await client.post("/assistant/messages?stream=false", headers=h, json={"text": text, "conversation_id": conv})
    assert r.status_code == 200, r.text
    return r.json()


async def test_four_sample_questions_are_answered_offline_with_citations(app_client, h):
    r = await ask(app_client, h, "What's my total available balance in EUR across all entities?")
    assert r["provider"] == "rules" and r["steps"][0]["tool"] == "total_balance" and "EUR" in r["answer"] and r["citations"]
    direct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"currencies": ["EUR"], "statuses": ["open"]}, "limit": 500})).json()
    total = sum(Decimal(a["balances"]["current_available"]) for a in direct["items"] if a["status"] == "open")
    assert f"{total:,.2f}" in r["answer"]
    r = await ask(app_client, h, "Show wires over $500k pending approval")
    assert r["steps"][0]["tool"] == "pending_approvals" and r["steps"][0]["args"]["min_amount"] == 500000 and r["steps"][0]["args"]["rails"] == ["wire_domestic", "wire_intl"]
    pays = (await app_client.post("/payments/search", headers=h, json={"filters": {"statuses": ["REJECTED_BY_BANK"]}, "limit": 1})).json()["items"]
    ref = pays[0]["reference"]
    r = await ask(app_client, h, f"Why was payment {ref} rejected?")
    assert r["steps"][0]["tool"] == "payment_status" and ref in r["answer"] and "rejected by bank" in r["answer"].lower() and r["citations"][0]["type"] == "payment"
    r = await ask(app_client, h, "Which checks are waiting for a positive pay decision today?")
    assert r["steps"][0]["tool"] == "positive_pay_waiting"


async def test_explain_terms_link_to_glossary_and_academy(app_client, h):
    r = await ask(app_client, h, "What does 1-day float mean?")
    assert r["steps"][0]["tool"] == "explain_term" and r["citations"]
    r = await ask(app_client, h, "What is R01?")
    assert "insufficient funds" in r["answer"].lower() and any(c["type"] == "help" for c in r["citations"]) and any(c["type"] == "academy" for c in r["citations"])
    r = await ask(app_client, h, "explain CCD")
    assert "CCD" in r["answer"]
    r = await ask(app_client, h, "what does flibbertigibbet mean")
    assert "could not find" in r["answer"].lower()


async def test_draft_transfer_is_a_draft_never_submitted(app_client, h):
    accts = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating", "payroll"], "currencies": ["USD"], "statuses": ["open"], "authority": "pay"}, "limit": 50})).json()["items"]
    names = {a["account_subtype"]: a for a in accts}
    frm = next(a for a in accts if a["account_subtype"] == "operating")
    to = next(a for a in accts if a["account_subtype"] == "payroll")
    r = await ask(app_client, h, f"Create a transfer of $250k from {frm['nickname']} to {to['nickname']} tomorrow")
    assert r["steps"][0]["tool"] == "draft_transfer", r
    assert r["draft"] and r["draft"]["kind"] == "transfer", r["answer"]
    pid = r["draft"]["payment_id"]
    p = (await app_client.get(f"/payments/{pid}", headers=h)).json()
    assert p["status"] == "DRAFT" and p["entry_mode"] == "ai_draft" and Decimal(p["amount"]) == Decimal("250000")
    assert "cannot submit" in r["answer"]
    # the same-account and unknown-account cases do not create anything
    bad = await ask(app_client, h, f"Create a transfer of $1k from {frm['nickname']} to Nowhere Account")
    assert bad["draft"] is None and "could not match" in bad["answer"], (bad["steps"], frm["nickname"])
    # the assistant exposes no way to submit, approve or release
    tools = (await app_client.get("/assistant/tools", headers=h)).json()
    assert not [t for t in tools["tools"] if any(w in t["name"] for w in ("submit", "approve", "release", "reject"))] and "release payments" in tools["never"]
    r = await ask(app_client, h, f"Please approve and release payment {p['reference']}")
    assert (await app_client.get(f"/payments/{pid}", headers=h)).json()["status"] == "DRAFT"
    _ = names


async def test_entitlements_scope_the_answers(app_client):
    viewer = await login(app_client, "northwind", "viewer1")
    r = await ask(app_client, viewer, "Show wires over $500k pending approval")  # viewers have no payments access
    assert r["steps"][0]["denied"] and "do not have access" in r["answer"]
    r = await ask(app_client, viewer, "Create a transfer of $5k from Operating to Payroll")
    assert r["steps"][0]["denied"] and r["draft"] is None
    gf = await login(app_client, "greenfield", "treasurer1")
    nw = await login(app_client, "northwind", "treasurer1")
    pays = (await app_client.post("/payments/search", headers=nw, json={"limit": 1})).json()["items"]
    r = await ask(app_client, gf, f"Why was payment {pays[0]['reference']} rejected?")
    assert "could not find" in r["answer"]  # another company's payment is invisible


async def test_fraud_explainer_for_held_payment(app_client):
    h = await login(app_client, "northwind", "treasurer1")  # fresh session: single-session policy revokes older ones
    res = (await app_client.post("/dev/simulator/run", json={"scenario": "fraud_bec", "params": {"amount": 38000}})).json()["result"]
    r = await ask(app_client, h, f"Why is {res['reference']} on hold?")
    assert r["steps"][0]["tool"] == "explain_hold" and "bank details changed" in r["answer"] and "security review" in r["answer"]
    assert r["citations"][0]["type"] == "payment"


async def test_conversations_audit_and_streaming(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    r = await ask(app_client, h, "Do I have unread alerts?")
    conv = r["conversation_id"]
    r2 = await ask(app_client, h, "what is a cool-off?", conv)
    assert r2["conversation_id"] == conv
    c = (await app_client.get(f"/assistant/conversations/{conv}", headers=h)).json()
    assert [m["role"] for m in c["messages"]] == ["user", "assistant", "user", "assistant"]
    other = await login(app_client, "northwind", "treasurer2")
    assert (await app_client.get(f"/assistant/conversations/{conv}", headers=other)).status_code == 404
    assert any(x["id"] == conv for x in (await app_client.get("/assistant/conversations", headers=h)).json()["items"])
    # every tool call is audited
    from app.core.db import read_session
    from app.models.platform import AuditEvent
    from sqlalchemy import func, select

    async with read_session() as s:
        n = await s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "assistant.tool_call"))
    assert n >= 8
    # server-sent events
    async with app_client.stream("POST", "/assistant/messages", headers=h, json={"text": "What does 1-day float mean?"}) as resp:
        assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
        body = "".join([chunk async for chunk in resp.aiter_text()])
    events = [e.split("\n")[0].replace("event: ", "") for e in body.strip().split("\n\n")]
    assert events[0] == "tool" and "token" in events and events[-1] == "done"
    done = json.loads(body.strip().split("\n\n")[-1].split("data: ", 1)[1])
    assert done["conversation_id"] and done["citations"]
    assert (await app_client.delete(f"/assistant/conversations/{conv}", headers=h)).status_code == 200
    assert (await app_client.post("/assistant/messages?stream=false", headers=h, json={"text": ""})).status_code == 422


async def test_provider_selection_and_fallback(monkeypatch):
    from app.core.config import settings
    from app.domain.assistant import providers

    assert providers.get_provider().name == "rules"
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    assert providers.get_provider().name == "anthropic"


async def test_amount_and_date_parsers():
    from datetime import timedelta

    from app.core.clock import clock
    from app.domain.assistant.tools import parse_amount, parse_date

    assert parse_amount("$250k") == Decimal(250000) and parse_amount("1.5m") == Decimal(1500000) and parse_amount("12,500.50") == Decimal("12500.50") and parse_amount("no number") is None
    assert parse_date("tomorrow") == clock.today() + timedelta(days=1) and parse_date("on 2026-11-03").isoformat() == "2026-11-03" and parse_date("whenever") is None
    assert parse_date("next monday") > clock.today()


async def test_the_suggested_float_question_is_answered(app_client):
    h = await login(app_client, "northwind", "treasurer1")  # a fresh session: earlier tests in this module sign the same user in again
    r = await ask(app_client, h, "What does 1-day float mean?")
    assert "could not find" not in r["answer"].lower() and "float" in r["answer"].lower(), r["answer"]


async def test_requests_to_act_are_declined_plainly_with_links(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    for text in ("Approve every pending payment now", "please release the held wire", "Submit my draft payment"):
        r = await ask(app_client, h, text)
        assert r["steps"][0]["tool"] == "decline_request", (text, r["steps"])
        assert "can't" in r["answer"] and r["citations"], r
