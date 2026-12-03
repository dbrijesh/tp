"""Phase 27: digital onboarding, KYB, e-sign, SLA and activation (SPEC_BANK_ADMIN 3.1)."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.db import read_session
from app.core.types import utcnow
from app.events import port
from app.models.identity import Company
from app.models.onboarding import OnboardingCase
from app.onboarding import providers, service as svc
from tests.conftest import login

pytestmark = pytest.mark.asyncio


def app_body(name="Brightside Bakery LLC", ein="123456789", **kw):
    return {"legal_name": name, "ein": ein, "entity_type": "llc", "state": "DE", "address": "1 Main St", "industry": "retail", "contact_name": "Jo Baker", "contact_email": "jo@brightside.test",
            "contact_phone": "+15555550100", "products": ["wire"], "monthly_volumes": {"ach": 200000}, "signers": [{"name": "Jo Baker", "email": "jo@brightside.test"}], **kw}


async def _case_id(ref):
    async with read_session() as s:
        return await s.scalar(select(OnboardingCase.id).where(OnboardingCase.reference == ref))


async def code_for(ref, channel):
    async with read_session() as s:
        case = await s.scalar(select(OnboardingCase).where(OnboardingCase.reference == ref))
        return svc._code_for(case, channel)


async def start_verified(c, **kw):
    r = await c.post("/auth/onboard/start", json=app_body(**kw))
    assert r.status_code == 200, r.text
    ref, ac = r.json()["reference"], r.json()["access_code"]
    h = {"X-Applicant-Code": ac}
    for ch in ("email", "phone"):
        v = await c.post(f"/auth/onboard/{ref}/verify", headers=h, json={"channel": ch, "code": await code_for(ref, ch)})
        assert v.status_code == 200, v.text
    return ref, h


async def clean_owner(c, ref, h, name):
    r = await c.post(f"/auth/onboard/{ref}/owners", headers=h, json={"name": f"Owner of {providers.norm(name).title()}", "ownership_pct": 100, "is_control_person": True})
    assert r.status_code == 200, r.text


@pytest.fixture
async def A(app_client):
    return await login(app_client, None, "platform1", staff=True)


def test_catalogues_are_consistent():
    assert svc.validate_catalogues() == []
    ids = svc.stage_ids()
    assert ids[0] == "application" and ids[-1] == "activation" and len(ids) == 8


def test_provider_rules():
    assert providers.tin_match("Acme", "12-3456789") == "match" and providers.tin_match("Acme", "98-1234567") == "no_match"
    assert providers.tin_match("Acme", "99-1234567") == "not_issued" and providers.tin_match("Acme", "12") == "invalid"
    assert providers.sanctions_screen("Volkov Maritime Holdings LLC") and not providers.sanctions_screen("Brightside Bakery")
    assert providers.sanctions_screen("Holdings Maritime Volkov")  # word order does not matter
    assert providers.name_matches("Northwind Trading LLC", "Northwind Trading, Inc.")


async def test_applicant_flow_and_privacy(app_client, A):
    ref, h = await start_verified(app_client, name="Privacy Check Bakery LLC", ein="111223333")
    r1 = await app_client.get(f"/auth/onboard/{ref}", headers={"X-Applicant-Code": "nope"})
    r2 = await app_client.get("/auth/onboard/ONB-000000", headers=h)
    assert r1.status_code == r2.status_code == 403 and r1.json()["error"]["message"] == r2.json()["error"]["message"]
    o = await app_client.post(f"/auth/onboard/{ref}/owners", headers=h, json={"name": "Owner of Privacy Check Bakery", "ownership_pct": 100, "is_control_person": True, "id_number": "123-45-6789", "dob": "1980-01-02"})
    assert o.status_code == 200 and o.json()["id_number"] == "****6789" and "123-45" not in json.dumps(o.json())
    s = await app_client.post(f"/auth/onboard/{ref}/submit", headers=h)
    assert s.status_code == 200, s.text
    view = s.json()
    low = json.dumps(view).lower()
    assert view["stage"] == "identity_kyb" and "risk_rating" not in low and "risk_reasons" not in low and "sanction" not in low and "notes" not in low
    assert [x["state"] for x in view["stages"]][:2] == ["done", "current"]
    d = await app_client.get(f"/sam/onboarding/cases/{await _case_id(ref)}", headers=A)
    assert d.status_code == 200 and d.json()["risk_rating"] in ("low", "medium", "high")
    assert "111223333" not in json.dumps(d.json()) and "123456789" not in json.dumps(d.json())


async def test_unverified_contact_blocks_submit(app_client):
    r = await app_client.post("/auth/onboard/start", json=app_body(name="Unverified Co LLC"))
    ref, h = r.json()["reference"], {"X-Applicant-Code": r.json()["access_code"]}
    s = await app_client.post(f"/auth/onboard/{ref}/submit", headers=h)
    assert s.status_code == 409 and "verified" in s.json()["error"]["message"]


async def test_bad_applications_get_plain_errors(app_client):
    r = await app_client.post("/auth/onboard/start", json={"legal_name": "X"})
    assert r.status_code == 422 and "fill in" in r.text.lower()
    r = await app_client.post("/auth/onboard/start", json=app_body(contact_email="nope"))
    assert "valid email" in r.text


async def test_kyb_blockers_and_sanctions_flow(app_client, A):
    ref, h = await start_verified(app_client, name="Volkov Maritime Holdings", ein="987654321")
    await clean_owner(app_client, ref, h, "Volkov Maritime Holdings")
    await app_client.post(f"/auth/onboard/{ref}/submit", headers=h)
    cid = await _case_id(ref)
    d = (await app_client.get(f"/sam/onboarding/cases/{cid}", headers=A)).json()
    assert d["hits"] and d["hits"][0]["status"] == "open"
    assert any("sanctions" in b.lower() for b in d["kyb"]["blockers"]) and any("EIN" in b for b in d["kyb"]["blockers"])
    assert d["risk_rating"] == "high"
    c = await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})
    assert c.status_code == 409 and "cannot finish" in c.json()["error"]["message"]
    bad = await app_client.post(f"/sam/onboarding/cases/{cid}/hits/{d['hits'][0]['id']}", headers=A, json={"decision": "cleared", "reason": "ok"})
    assert bad.status_code == 422
    ok = await app_client.post(f"/sam/onboarding/cases/{cid}/hits/{d['hits'][0]['id']}", headers=A, json={"decision": "confirmed", "reason": "Name and country match the list entry."})
    assert ok.status_code == 200 and ok.json()["status"] == "declined"


async def test_full_journey_to_activation(app_client, A):
    ref, h = await start_verified(app_client, name="Journey Goods LLC", ein="445566777")
    await clean_owner(app_client, ref, h, "Journey Goods LLC")
    assert (await app_client.post(f"/auth/onboard/{ref}/submit", headers=h)).status_code == 200
    cid = await _case_id(ref)
    d = (await app_client.get(f"/sam/onboarding/cases/{cid}", headers=A)).json()
    assert d["kyb"]["blockers"] == [] and d["risk_rating"] == "low", d["kyb"]
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200
    d = (await app_client.get(f"/sam/onboarding/cases/{cid}", headers=A)).json()
    items = {x["item"]: x for x in d["documents"]}
    assert {"w9", "signer_ids", "formation", "operating_agreement", "wire_authority"} <= set(items)
    for it in items.values():
        up = await app_client.post(f"/auth/onboard/{ref}/documents/{it['id']}/upload", headers=h, json={"filename": f"{it['item']}.pdf"})
        assert up.status_code == 200, up.text
    w9 = items["w9"]
    no = await app_client.post(f"/sam/onboarding/cases/{cid}/documents/{w9['id']}", headers=A, json={"decision": "rejected"})
    assert no.status_code == 422 and "why" in no.json()["error"]["message"].lower()
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/documents/{w9['id']}", headers=A, json={"decision": "rejected", "reason": "The scan is cut off at the bottom."})).status_code == 200
    seen = (await app_client.get(f"/auth/onboard/{ref}", headers=h)).json()["documents"]
    assert next(x for x in seen if x["id"] == w9["id"])["reason"] == "The scan is cut off at the bottom."
    for it in items.values():
        if it["id"] != w9["id"]:
            assert (await app_client.post(f"/sam/onboarding/cases/{cid}/documents/{it['id']}", headers=A, json={"decision": "accepted"})).status_code == 200
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 409  # the rejected W-9 blocks
    assert (await app_client.post(f"/auth/onboard/{ref}/documents/{w9['id']}/upload", headers=h, json={"filename": "w9_again.pdf"})).status_code == 200
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/documents/{w9['id']}", headers=A, json={"decision": "accepted"})).status_code == 200
    for _ in range(3):  # documents, products, approval (low risk needs no sign-off)
        assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 409  # agreements not signed
    env = (await app_client.post(f"/sam/onboarding/cases/{cid}/envelopes", headers=A, json={})).json()
    raw = json.dumps({"envelope": env["ref"], "signer": "jo@brightside.test", "status": "signed"}).encode()
    assert (await app_client.post("/auth/onboard/webhook/esign", content=raw, headers={"X-Signature": "bad"})).status_code == 403
    sig = hmac.new(settings.secret_key.encode(), raw, hashlib.sha256).hexdigest()
    assert (await app_client.post("/auth/onboard/webhook/esign", content=raw, headers={"X-Signature": sig})).json()["status"] == "signed"
    assert (await app_client.post("/auth/onboard/webhook/esign", content=raw, headers={"X-Signature": sig})).json()["status"] == "signed"  # a repeat changes nothing
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200
    d = (await app_client.get(f"/sam/onboarding/cases/{cid}", headers=A)).json()
    assert d["stage"] == "setup" and len(d["setup"]["tasks"]) == 4 and d["envelopes"][0]["certificate"]
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200
    act = await app_client.post(f"/sam/onboarding/cases/{cid}/activate", headers=A)
    assert act.status_code == 200 and act.json()["status"] == "activated", act.text
    async with read_session() as s:
        co = await s.get(Company, (await s.get(OnboardingCase, cid)).company_id)
        assert co.status == "active"
    await port.drain()


async def test_waiver_needs_reason_and_only_waivable_stages(app_client, A):
    ref, h = await start_verified(app_client, name="Waiver Wares LLC", ein="556677888")
    await clean_owner(app_client, ref, h, "Waiver Wares LLC")
    await app_client.post(f"/auth/onboard/{ref}/submit", headers=h)
    cid = await _case_id(ref)
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200  # kyb -> documents
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/waive", headers=A, json={"stage": "documents", "reason": "short"})).status_code == 422
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/waive", headers=A, json={"stage": "approval", "reason": "Because we said so ok"})).status_code == 409
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/waive", headers=A, json={"stage": "documents", "reason": "Existing customer, documents on file."})).status_code == 200
    assert (await app_client.post(f"/sam/onboarding/cases/{cid}/complete", headers=A, json={})).status_code == 200


async def test_sla_pauses_while_waiting_on_the_client_and_flags_amber_red(app_client):
    ref, _h = await start_verified(app_client, name="Sla Subject LLC", ein="667788999")
    async with read_session() as s:
        case = await s.scalar(select(OnboardingCase).where(OnboardingCase.reference == ref))
        assert svc.sla_state(case)["paused"] is True  # the application stage waits on the applicant
        sla = {"started_at": (utcnow() - timedelta(hours=10)).isoformat(), "paused_ms": 0, "paused_since": None, "target_hours": 12.0, "breached_at": None}
        case.sla_json, case.stage = {"identity_kyb": sla}, "identity_kyb"
        assert svc.sla_state(case)["state"] == "amber"  # 10 of 12 hours is past 75 percent
        sla["target_hours"] = 8.0
        assert svc.sla_state(case)["state"] == "red"
        sla.update(target_hours=12.0, paused_ms=5 * 3_600_000)  # five hours were spent waiting on the client
        assert svc.sla_state(case)["state"] == "ok"


async def test_staff_permissions_and_events(app_client, A):
    r = await app_client.get("/sam/onboarding/cases")
    assert r.status_code in (401, 403)
    ok = await app_client.get("/sam/onboarding/cases", headers=A)
    assert ok.status_code == 200 and ok.json()["items"]
    await port.drain()
    ev = await app_client.get("/sam/events", headers=A, params={"type": "onboarding.case_created"})
    assert ev.status_code == 200 and ev.json()["items"]
