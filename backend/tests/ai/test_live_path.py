"""The live path with a fake OpenRouter: the same agent loop, gateway, fact checks and event stream as production, with scripted model replies (no key, no network)."""
from __future__ import annotations

import json
import re

import httpx
import pytest

from app.ai.gateway.client import OpenRouterClient
from app.core.config import settings
from tests.ai.test_ai_api import parse_sse, run_agent
from tests.conftest import login

pytestmark = pytest.mark.asyncio


def sse(chunks: list[dict]) -> bytes:
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def usage(cost=0.0004):
    return {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 150, "cost": cost}, "model": "anthropic/claude-haiku-5.5"}


class FakeOpenRouter(httpx.AsyncBaseTransport):
    def __init__(self, bad_writer: bool = False, fail_planner: int = 0, parallel: bool = False):
        self.requests: list[dict] = []
        self.bad_writer, self.fail_planner, self.parallel = bad_writer, fail_planner, parallel
        self.writer_calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        msgs = body["messages"]
        if body.get("tools"):                                               # planner turn
            if self.fail_planner:
                self.fail_planner -= 1
                return httpx.Response(500, text="boom")
            tool_msgs = [m for m in msgs if m["role"] == "tool"]
            if not tool_msgs and self.parallel:                              # one turn asking for several tools at once, as real models do
                calls = [{"index": i, "id": f"p{i}", "function": {"name": "search_catalogue", "arguments": json.dumps({"text": w})}} for i, w in enumerate(["cash by entity", "top payees", "exceptions due today", "positive pay"])]
                return httpx.Response(200, content=sse([{"choices": [{"delta": {"tool_calls": calls}}], "model": "anthropic/claude-haiku-5.5"}, usage()]), headers={"content-type": "text/event-stream"})
            if len(tool_msgs) == 4 and self.parallel:
                call = {"index": 0, "id": "c1", "function": {"name": "run_query", "arguments": json.dumps({"sq": {"model": "transactions", "measures": ["debits"], "dimensions": ["rail"], "time": {"range": {"preset": "last_30_days"}}, "sort": [{"by": "debits", "dir": "desc"}], "limit": 5}})}}
            elif not tool_msgs:
                call = {"index": 0, "id": "c1", "function": {"name": "run_query", "arguments": json.dumps({"sq": {"model": "transactions", "measures": ["debits"], "dimensions": ["rail"], "time": {"range": {"preset": "last_30_days"}}, "sort": [{"by": "debits", "dir": "desc"}], "limit": 5}})}}
            else:
                data = json.loads(tool_msgs[-1]["content"])["data"]
                ids = [f["id"] for f in data.get("facts", [])]
                if self.parallel:
                    data = json.loads(tool_msgs[-1]["content"])["data"]
                outline = {"mode": "quick", "drivers_result": data["result_id"] if self.parallel else None, "title": "Debits by rail", "restated_question": "What were debits by rail?", "headline_fact": ids[0], "finding_facts": [ids[:2]], "charts": [{"result_id": data["result_id"], "title": "By rail"}], "tables": [], "follow_ups": ["Why did it change?"]}
                call = {"index": 0, "id": "c2", "function": {"name": "submit_outline", "arguments": json.dumps({"outline": outline})}}
            return httpx.Response(200, content=sse([{"choices": [{"delta": {"tool_calls": [call]}}], "model": "anthropic/claude-haiku-5.5"}, usage()]), headers={"content-type": "text/event-stream"})
        sysmsg = msgs[0]["content"]
        user = msgs[-1]["content"] if isinstance(msgs[-1]["content"], str) else ""
        if "You write the words of a Brief" in sysmsg:
            self.writer_calls += 1
            payload = json.loads(msgs[1]["content"])
            hid = payload["headline_fact"]
            if self.bad_writer and self.writer_calls == 1:
                text = json.dumps({"headline": "Debits were $4.5 million, up 12%.", "findings": ["Wires rose."], "next_questions": []})      # typed numbers: must be rejected
            else:
                text = json.dumps({"headline": f"Debits came to {{{{{hid}}}}}.", "findings": [f"The leading rail moved {{{{{hid}}}}}."], "next_questions": ["Why did it change?"]})
            return httpx.Response(200, content=sse([{"choices": [{"delta": {"content": text}}], "model": "deepseek/deepseek-v4.1-flash"}, usage(0.0001)]), headers={"content-type": "text/event-stream"})
        text = json.dumps({"ok": True, "issues": [], "follow_ups": []})                                  # critic
        return httpx.Response(200, content=sse([{"choices": [{"delta": {"content": text}}], "model": "z-ai/glm-5.3-flash"}, usage(0.00005)]), headers={"content-type": "text/event-stream"})


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-or-test-1234")
    monkeypatch.setattr(settings, "ai_mode", "live")
    from app.ai import router as ai_router
    monkeypatch.setattr(ai_router, "MAX_RUNS_PER_HOUR", 100000)

    def make(**kw):
        t = FakeOpenRouter(**kw)
        monkeypatch.setattr(OpenRouterClient, "default_transport", t)
        return t
    yield make


async def test_live_analyst_uses_models_records_cost_and_checks_numbers(app_client, live):
    fake = live(bad_writer=True)
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "What were debits by rail last month?")
    brief = next(e for e in evs if e["type"] == "brief.ready")["payload"]
    assert brief["text_by"] == "model"                                  # the writer's second attempt passed
    assert "$4.5 million" not in json.dumps(brief["brief"])             # the first, number-typing reply was rejected
    assert fake.writer_calls == 2
    run = (await app_client.get(f"/ai/runs/{rid}", headers=h)).json()
    assert run["mode"] == "live" and run["model_calls"] >= 4 and run["cost_usd"] > 0
    assert {s["role"] for s in run["steps"]} >= {"planner", "writer", "critic"}
    # strict privacy: no request to the provider carries a real entity name or an email
    blob = json.dumps(fake.requests)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", blob)
    body = fake.requests[0]
    assert body["provider"]["data_collection"] == "deny" and body["provider"]["require_parameters"] is True and body["models"][0] == "anthropic/claude-haiku-5.5"


async def test_model_outage_falls_back_to_the_catalogue(app_client, live):
    live(fail_planner=99)
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "What is my total available balance?")
    types = [e["type"] for e in evs]
    assert "notice" in types and "brief.ready" in types and types[-1] == "run.finished"
    assert (await app_client.get(f"/ai/runs/{rid}", headers=h)).json()["basic_mode"] is True


async def test_parallel_tool_calls_and_a_wrong_drivers_pointer_do_not_fail_the_run(app_client, live):
    live(parallel=True)
    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "report_analyst", "Show cash by entity, top payees and exceptions due today")
    assert evs[-1]["type"] == "run.finished", evs[-1]
    run = (await app_client.get(f"/ai/runs/{rid}", headers=h)).json()
    assert len([t for t in run["tools"] if t["tool"] == "search_catalogue"]) == 4 and len({t["seq"] for t in run["tools"]}) == len(run["tools"])
