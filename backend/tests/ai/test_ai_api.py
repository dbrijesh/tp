"""Agents API, end to end with no model key (offline provider): runs stream events, numbers come from facts, scope holds, refresh and export work."""
from __future__ import annotations

import json
import re

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


def parse_sse(text: str) -> list[dict]:
    out = []
    for block in text.split("\n\n"):
        ev = re.search(r"^event: (.+)$", block, re.M)
        data = re.search(r"^data: (.+)$", block, re.M)
        if ev and data:
            out.append({"type": ev.group(1), "payload": json.loads(data.group(1))})
    return out


async def run_agent(client, h, agent: str, text: str, context: dict | None = None):
    sid = (await client.post("/ai/sessions", json={"agent": agent}, headers=h)).json()["id"]
    r = await client.post(f"/ai/sessions/{sid}/messages", json={"text": text, "context": context or {}}, headers=h)
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    ev = await client.get(f"/ai/runs/{rid}/events", headers=h, timeout=120)
    assert ev.status_code == 200, ev.text
    return sid, rid, parse_sse(ev.text)


async def test_status_has_no_secrets(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    r = await app_client.get("/ai/status", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert d["mode"] in ("offline", "live", "record", "replay")
    assert "sk-" not in json.dumps(d) and "api_key" not in d


async def test_analyst_offline_answers_with_fact_tokens(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "Why did outflows change in the last 30 days?")
    types = [e["type"] for e in evs]
    assert types[0] == "run.started" and types[-1] == "run.finished", types
    brief = next(e for e in evs if e["type"] == "brief.ready")["payload"]["brief"]
    texts = [brief["headline"], *[f["text"] for f in brief["key_findings"]]]
    from app.ai.facts import lint_numbers
    assert all(not lint_numbers(t) for t in texts), texts          # no number was typed by anyone
    ids = set(re.findall(r"\{\{(F\d+)", " ".join(texts)))
    f = await app_client.get(f"/ai/sessions/{sid}/facts", params={"ids": ",".join(ids)}, headers=h)
    assert set(f.json()["facts"]) == ids
    one = await app_client.get(f"/ai/sessions/{sid}/facts/{sorted(ids)[0]}", headers=h)
    assert one.status_code == 200 and one.json().get("query")      # provenance: the query behind the number


async def test_studio_offline_builds_dashboard_and_refreshes(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "dashboard_studio", "Build an APAC liquidity dashboard: cash by entity, anything below target, FX exposure and a 90 day trend")
    types = [e["type"] for e in evs]
    assert "canvas.placeholders" in types and types.count("widget.ready") >= 5 and types[-1] == "run.finished"
    ready = next(e for e in evs if e["type"] == "dashboard.ready")["payload"]
    spec = ready["spec"]
    assert {w["chart"]["mark"] for w in spec["widgets"] if w.get("chart")} & {"treemap", "bullet"}
    assert "pie" not in json.dumps(spec)
    saved = await app_client.post("/ai/dashboards", json={"title": spec["title"], "spec": spec, "run_id": rid}, headers=h)
    assert saved.status_code == 200, saved.text
    did = saved.json()["id"]
    ref = await app_client.get(f"/ai/dashboards/{did}/refresh", headers=h, timeout=120)
    assert ref.status_code == 200, ref.text
    assert all(w.get("error") is None for w in ref.json()["widgets"])
    run = await app_client.get(f"/ai/runs/{rid}", headers=h)
    assert run.json()["model_calls"] >= 1 and run.json()["cost_usd"] == 0
    # a colleague cannot open it
    h2 = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get(f"/ai/dashboards/{did}", headers=h2)).status_code == 404


async def test_runs_are_private_to_their_owner(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, _ = await run_agent(app_client, h, "report_analyst", "What is my total available balance?")
    other = await login(app_client, "riverton", "treasurer1")
    for url in (f"/ai/runs/{rid}", f"/ai/runs/{rid}/events", f"/ai/sessions/{sid}", f"/ai/sessions/{sid}/facts"):
        assert (await app_client.get(url, headers=other)).status_code == 404, url


async def test_export_pdf_and_xlsx(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "Show payments by rail for last month")
    bid = next(e for e in evs if e["type"] == "brief.ready")["payload"]["brief_id"]
    pdf = await app_client.get(f"/ai/briefs/{bid}/export", params={"format": "pdf"}, headers=h)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    xl = await app_client.get(f"/ai/briefs/{bid}/export", params={"format": "xlsx"}, headers=h)
    assert xl.status_code == 200 and xl.content[:2] == b"PK"


async def test_recipe_reruns_without_a_model(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "Show payments by rail for last month")
    bid = next(e for e in evs if e["type"] == "brief.ready")["payload"]["brief_id"]
    rec = await app_client.post("/ai/recipes", json={"brief_id": bid, "name": "Payments by rail"}, headers=h)
    assert rec.status_code == 200, rec.text
    run = await app_client.post(f"/ai/recipes/{rec.json()['id']}/run", json={"period": "last_quarter"}, headers=h)
    assert run.status_code == 200, run.text
    ev = await app_client.get(f"/ai/runs/{run.json()['run_id']}/events", headers=h, timeout=120)
    d = await app_client.get(f"/ai/runs/{run.json()['run_id']}", headers=h)
    assert d.json()["model_calls"] == 0 and parse_sse(ev.text)[-1]["type"] == "run.finished"


async def test_pack_runs(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    packs = (await app_client.get("/ai/packs", headers=h)).json()["items"]
    assert any(p["id"] == "PK-MONTH-END" for p in packs)
    r = await app_client.post("/ai/packs/PK-MONTH-END/run", json={}, headers=h)
    ev = await app_client.get(f"/ai/runs/{r.json()['run_id']}/events", headers=h, timeout=180)
    evs = parse_sse(ev.text)
    brief = next(e for e in evs if e["type"] == "brief.ready")["payload"]["brief"]
    assert len(brief["sections"]) >= 3


async def test_semantic_query_is_scoped_and_validated(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    bad = await app_client.post("/ai/semantic/query", json={"sq": {"model": "transactions", "measures": ["debit"]}}, headers=h)
    assert bad.status_code == 422 and "debits" in bad.text
    ok = await app_client.post("/ai/semantic/query", json={"sq": {"model": "balances", "measures": ["available"], "dimensions": ["currency"]}}, headers=h)
    assert ok.status_code == 200
    h2 = await login(app_client, "riverton", "treasurer1")
    other = await app_client.post("/ai/semantic/query", json={"sq": {"model": "balances", "measures": ["available"], "dimensions": ["entity"]}}, headers=h2)
    mine = await app_client.post("/ai/semantic/query", json={"sq": {"model": "balances", "measures": ["available"], "dimensions": ["entity"]}}, headers=h)
    assert not ({r["entity"] for r in other.json()["rows"]} & {r["entity"] for r in mine.json()["rows"]})


async def test_bank_staff_cannot_use_agents_but_can_see_overview(app_client):
    s = await login(app_client, None, "ops1", staff=True)
    assert (await app_client.post("/ai/sessions", json={"agent": "report_analyst"}, headers=s)).status_code in (401, 403)
    p = await login(app_client, None, "platform1", staff=True)
    ov = await app_client.get("/ai/admin/overview", headers=p)
    assert ov.status_code == 200 and "key_hint" in ov.json()
    assert "sk-or" not in ov.text
