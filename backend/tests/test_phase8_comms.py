"""Phase 8: alerts, contact points, messages, CRM routing, service requests, bulletins (ALRT-*, MSG-*)."""
from __future__ import annotations

import re

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def u(app_client):
    d = {n: await login(app_client, "northwind", n) for n in ("treasurer1", "admin1", "viewer1")}
    d["ops1"] = await login(app_client, None, "ops1", staff=True)
    d["spec1"] = None
    return d


async def test_alert_centre_filters_read_archive(app_client, u):
    h = u["treasurer1"]
    cnt = (await app_client.get("/alerts/unread-count", headers=h)).json()
    assert cnt["unread"] >= 1
    r = (await app_client.post("/alerts/search", headers=h, json={"state": "unread", "limit": 5})).json()
    assert r["items"] and all(not a["read"] for a in r["items"])
    ids = [a["id"] for a in r["items"][:2]]
    assert (await app_client.post("/alerts/mark-read", headers=h, json={"ids": ids})).json()["updated"] == 2
    d = (await app_client.get(f"/alerts/{ids[0]}", headers=h)).json()
    assert d["deliveries"] and d["deliveries"][0]["channel"]
    assert (await app_client.post("/alerts/archive", headers=h, json={"ids": ids})).json()["updated"] == 2
    arch = (await app_client.post("/alerts/search", headers=h, json={"state": "archived"})).json()
    assert {a["id"] for a in arch["items"]} >= set(ids)
    crit = (await app_client.post("/alerts/search", headers=h, json={"severities": ["critical"]})).json()
    assert all(a["severity"] == "critical" for a in crit["items"])
    # another user's alert is not visible
    other = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get(f"/alerts/{ids[0]}", headers=other)).status_code == 404


async def test_subscriptions_channels_mandatory_and_guide(app_client, u):
    h = u["treasurer1"]
    cat = (await app_client.get("/alert-types", headers=h)).json()
    flat = [{**t, "category": c["category"]} for c in cat["categories"] for t in c["types"]]
    assert {"in_app", "email", "sms", "push", "voice", "webhook"} == set(cat["channels"])
    crit = next(t for t in flat if t["category"] == "Security" and t["severity"] == "critical")
    r = await app_client.put(f"/alert-subscriptions/{crit['code']}", headers=h, json={"enabled": False, "channels": ["in_app"]})
    assert r.status_code == 422 and "cannot be switched off" in r.text
    opt = next(t for t in flat if t["severity"] != "critical" and not t["mandatory"])
    r = await app_client.put(f"/alert-subscriptions/{opt['code']}", headers=h, json={"enabled": True, "channels": ["in_app", "sms", "voice"], "quiet_hours": {"start": "22:00", "end": "06:00"}})
    assert r.status_code == 200 and "voice" in r.json()["channels"]
    assert (await app_client.put(f"/alert-subscriptions/{opt['code']}", headers=h, json={"channels": ["pigeon"]})).status_code == 422
    assert (await app_client.put(f"/alert-subscriptions/{opt['code']}", headers=h, json={"channels": []})).status_code == 422
    g = (await app_client.get("/alert-guide", headers=h)).json()["items"]
    assert len(g) == len(flat) and all(x["recommended_setting"] and x["academy_link"] for x in g)
    # admin makes an alert mandatory for everyone; a user cannot then switch it off
    adm = u["admin1"]
    assert (await app_client.post("/admin/mandatory-alerts", headers=adm, json={"type_code": opt["code"]})).json()["users"] > 3
    r = await app_client.put(f"/alert-subscriptions/{opt['code']}", headers=h, json={"enabled": False, "channels": ["in_app"]})
    assert r.status_code == 422 and "mandatory" in r.text
    assert (await app_client.post("/admin/mandatory-alerts", headers=h, json={"type_code": opt["code"]})).status_code == 403


async def test_contact_point_verification_and_change_alert(app_client, u):
    h = u["treasurer1"]
    r = await app_client.post("/contact-points", headers=h, json={"type": "sms", "value": "+15557654321"})
    assert r.status_code == 200 and not r.json()["verified"], r.text
    cid = r.json()["id"]
    assert (await app_client.post(f"/contact-points/{cid}/verify", headers=h, json={"code": "000000"})).status_code in (422, 400)
    items = (await app_client.get("/dev/sms-outbox?to=5557654321")).json()["items"]
    code = re.search(r"(\d{6})", items[0]["body"])[1]
    assert (await app_client.post(f"/contact-points/{cid}/verify", headers=h, json={"code": code})).json()["verified"]
    assert (await app_client.post("/contact-points", headers=h, json={"type": "email", "value": "not-an-email"})).status_code == 422
    assert (await app_client.post("/contact-points", headers=h, json={"type": "sms", "value": "+15557654321"})).status_code == 409
    lst = (await app_client.get("/contact-points", headers=h)).json()["items"]
    assert any(c["id"] == cid and c["verified"] for c in lst)
    assert (await app_client.delete(f"/contact-points/{cid}", headers=h)).status_code == 200


async def test_message_to_crm_case_specialist_reply_and_rating(app_client, u):
    h = u["treasurer1"]
    # attachments: type, size and virus scan
    bad = await app_client.post("/attachments", headers=h, files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 422
    virus = await app_client.post("/attachments", headers=h, files={"file": ("a.pdf", b"X5O!P%@AP EICAR-STANDARD-ANTIVIRUS-TEST-FILE!", "application/pdf")})
    assert virus.status_code == 422 and "virus" in virus.text
    big = await app_client.post("/attachments", headers=h, files={"file": ("a.csv", b"a,b\n" * 3_000_000, "text/csv")})
    assert big.status_code == 422
    att = (await app_client.post("/attachments", headers=h, files={"file": ("invoice.pdf", b"%PDF-1.4 test", "application/pdf")})).json()
    r = await app_client.post("/messages", headers=h, json={"topic": "payments", "subject": "Where is my wire?", "body": "Wire not received", "attachments": [att], "related": {"type": "payment", "id": "x"}})
    assert r.status_code == 200, r.text
    tid, case = r.json()["id"], r.json()["crm_case_id"]
    assert case.startswith("CS-")
    dl = await app_client.get("/attachments/download", headers=h, params={"key": att["key"], "name": "invoice.pdf", "expires_at": att["expires_at"]})
    assert dl.status_code == 200 and dl.content.startswith(b"%PDF")
    # specialist sees it in the right queue and answers
    ops = u["ops1"]
    spec = await login(app_client, None, "spec1", staff=True)
    cases = (await app_client.get("/bo/crm/cases?queue=Payments%20Support&status=open", headers=spec)).json()
    assert any(c["case_number"] == case for c in cases["items"])
    assert (await app_client.get("/bo/crm/cases", headers=u["treasurer1"])).status_code == 403
    r = await app_client.post(f"/bo/crm/cases/{case}/reply", headers=spec, json={"body": "Internal: check hub", "internal": True})
    assert r.status_code == 200
    r = await app_client.post(f"/bo/crm/cases/{case}/reply", headers=spec, json={"body": "Your wire was released at 10:02 ET."})
    assert r.json()["status"] == "waiting_on_client"
    th = (await app_client.get(f"/messages/{tid}", headers=h)).json()
    bodies = [m["body"] for m in th["messages"]]
    assert "Your wire was released at 10:02 ET." in bodies and "Internal: check hub" not in bodies and th["status"] == "waiting_on_client"
    assert (await app_client.get("/messages/counts", headers=h)).json()["unread"] >= 0
    # client replies -> back to in progress; rating only after resolution
    assert (await app_client.post(f"/messages/{tid}/reply", headers=h, json={"body": "Thanks!"})).status_code == 200
    assert (await app_client.get(f"/messages/{tid}", headers=h)).json()["status"] == "in_progress"
    assert (await app_client.post(f"/messages/{tid}/rating", headers=h, json={"rating": 5})).status_code == 409
    assert (await app_client.patch(f"/bo/crm/cases/{case}", headers=spec, json={"status": "resolved"})).status_code == 200
    assert (await app_client.post(f"/messages/{tid}/rating", headers=h, json={"rating": 5, "comment": "Fast"})).json()["rating"] == 5
    assert (await app_client.patch(f"/bo/crm/cases/{case}", headers=spec, json={"status": "closed"})).status_code == 200
    assert (await app_client.post(f"/messages/{tid}/reply", headers=h, json={"body": "one more"})).status_code == 409
    _ = ops


async def test_drafts_call_request_folders(app_client, u):
    h = u["treasurer1"]
    d = (await app_client.post("/messages", headers=h, json={"topic": "other", "subject": "Draft one", "body": "wip", "draft": True})).json()
    assert d["folder"] == "draft" and not d["crm_case_id"]
    assert any(t["id"] == d["id"] for t in (await app_client.get("/messages?folder=drafts", headers=h)).json()["items"])
    sent = (await app_client.put(f"/messages/{d['id']}/draft", headers=h, json={"topic": "other", "subject": "Draft one", "body": "final", "draft": False})).json()
    assert sent["crm_case_id"]
    d2 = (await app_client.post("/messages", headers=h, json={"topic": "other", "subject": "Draft two", "body": "wip", "draft": True})).json()
    assert (await app_client.delete(f"/messages/{d2['id']}", headers=h)).status_code == 200
    assert (await app_client.post("/messages", headers=h, json={"topic": "nonsense", "subject": "x", "body": "y"})).status_code == 422
    c = await app_client.post("/call-requests", headers=h, json={"phone": "+1 555 010 0199", "preferred_window": "13:00-15:00", "time_zone": "America/Chicago", "topic": "fraud", "note": "urgent"})
    assert c.status_code == 200 and c.json()["case"].startswith("CS-")
    assert (await app_client.post("/call-requests", headers=h, json={"phone": "123", "preferred_window": "any time", "time_zone": "UTC"})).status_code == 422
    t = (await app_client.post("/messages/%s/archive" % sent["id"], headers=h)).json()
    assert t["archived"] and any(x["id"] == sent["id"] for x in (await app_client.get("/messages?folder=archived", headers=h)).json()["items"])


async def test_service_request_catalog_validation_tracker_and_status_sync(app_client, u):
    h = u["treasurer1"]
    cat = (await app_client.get("/service-requests/catalog", headers=h)).json()["types"]
    assert len(cat) >= 15 and all(t["sla_hours"] and t["fields"] for t in cat)
    assert (await app_client.post("/service-requests", headers=h, json={"request_type": "order_checks", "form": {"quantity": "999"}})).status_code == 422
    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"]}, "limit": 1})).json()["items"][0]
    r = await app_client.post("/service-requests", headers=h, json={"request_type": "order_checks", "form": {"account_id": acct["id"], "quantity": 3}})
    assert r.status_code == 200, r.text
    sr = r.json()
    assert sr["reference"].startswith("SR-") and sr["crm_case_id"] and sr["sla_due_at"] and sr["tracker"][0]["done"]
    spec = await login(app_client, None, "spec1", staff=True)
    assert (await app_client.patch(f"/bo/crm/cases/{sr['crm_case_id']}", headers=spec, json={"status": "in_progress"})).status_code == 200
    got = (await app_client.get(f"/service-requests/{sr['id']}", headers=h)).json()
    assert got["status"] == "in_progress" and got["tracker"][2]["done"]
    alerts = (await app_client.post("/alerts/search", headers=h, json={"types": ["msg.request_status"]})).json()["items"]
    assert any(sr["reference"] in a["title"] for a in alerts)
    assert (await app_client.get("/service-requests?status=open", headers=h)).json()["items"]


async def test_bulletins_targeting_banner_and_read_tracking(app_client, u):
    spec = await login(app_client, None, "spec1", staff=True)
    h = u["treasurer1"]
    b = (await app_client.get("/bulletins", headers=h)).json()
    titles = [x["title"] for x in b["items"]]
    assert "Scheduled maintenance this weekend" in titles and "Public-sector reporting update" not in titles  # targeted by segment
    assert b["banners"]
    bid = b["banners"][0]["id"]
    assert (await app_client.post(f"/bulletins/{bid}/read", headers=h)).status_code == 200
    assert not [x for x in (await app_client.get("/bulletins", headers=h)).json()["banners"] if x["id"] == bid]
    r = await app_client.post("/bo/bulletins", headers=spec, json={"title": "Targeted", "body_md": "Hello Harbor", "priority": "important", "segments": ["healthcare"]})
    assert r.status_code == 200
    assert "Targeted" not in [x["title"] for x in (await app_client.get("/bulletins", headers=h)).json()["items"]]
    hh = await login(app_client, "harbor", "treasurer1")
    assert "Targeted" in [x["title"] for x in (await app_client.get("/bulletins", headers=hh)).json()["items"]]
    assert (await app_client.post("/bo/bulletins", headers=spec, json={"title": "Bad", "body_md": "x", "start_at": "2026-10-05T00:00:00", "end_at": "2026-10-04T00:00:00"})).status_code == 422
    assert (await app_client.post("/bo/bulletins", headers=h, json={"title": "Nope", "body_md": "xxx"})).status_code == 403
    assert (await app_client.get("/bo/bulletins", headers=spec)).json()["items"][0]["read_count"] >= 0
    assert (await app_client.delete(f"/bo/bulletins/{r.json()['id']}", headers=spec)).status_code == 200
    assert "Targeted" not in [x["title"] for x in (await app_client.get("/bulletins", headers=hh)).json()["items"]]


async def test_bo_delivery_log(app_client, u):
    d = (await app_client.get("/bo/alerts/deliveries?status=failed", headers=u["ops1"])).json()["items"]
    assert d and all(x["status"] == "failed" for x in d)
