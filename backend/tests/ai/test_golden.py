"""Runs the golden set through the offline provider (spec 14, EV-01): every case must finish, never type a number, and meet its own expectations. Prints a score."""
from __future__ import annotations

import re

import pytest

from app.ai.facts import lint_numbers
from tests.ai.golden.cases import all_cases
from tests.ai.test_ai_api import run_agent
from tests.conftest import login

pytestmark = pytest.mark.asyncio


def test_golden_set_is_big_enough():
    cases = all_cases()
    assert len(cases) >= 80 and len({c["id"] for c in cases}) == len(cases)


async def test_golden_set_offline(app_client, monkeypatch):
    from app.ai import router as ai_router
    monkeypatch.setattr(ai_router, "MAX_RUNS_PER_HOUR", 100000)
    h = await login(app_client, "northwind", "treasurer1")
    failed: list[str] = []
    cases = all_cases()
    for c in cases:
        try:
            sid, rid, evs = await run_agent(app_client, h, c["agent"], c["text"])
        except Exception as e:  # noqa: BLE001
            failed.append(f"{c['id']}: {e}")
            continue
        types = [e["type"] for e in evs]
        why = []
        if types[-1] != "run.finished":
            why.append(f"ended with {types[-1]}")
        if c["agent"] == "report_analyst":
            b = next((e["payload"] for e in evs if e["type"] == "brief.ready"), None)
            if not b:
                why.append("no brief")
            else:
                br = b["brief"]
                texts = [br["headline"], *[f["text"] for f in br["key_findings"]]]
                if any(lint_numbers(t) for t in texts):
                    why.append("typed number")
                if c["expect"].get("mode") and br["mode"] != c["expect"]["mode"]:
                    why.append(f"mode {br['mode']}")
                if c["expect"].get("drivers") and not any(bl["type"] == "driver_bars" for s in br["sections"] for bl in s["blocks"]):
                    why.append("no drivers")
                if not re.search(r"\{\{F\d+", " ".join(texts)):
                    why.append("no fact tokens")
        else:
            d = next((e["payload"] for e in evs if e["type"] == "dashboard.ready"), None)
            if not d:
                why.append("no dashboard")
            else:
                if len(d["spec"]["widgets"]) < c["expect"]["widgets_min"]:
                    why.append("too few widgets")
                if d["failed"]:
                    why.append(f"widgets failed {d['failed']}")
                if any((w.get("chart") or {}).get("mark") in ("pie", "donut") for w in d["spec"]["widgets"]):
                    why.append("pie chart")
        if why:
            failed.append(f"{c['id']} ({c['text'][:50]}): {', '.join(why)}")
    score = 100 * (len(cases) - len(failed)) / len(cases)
    print(f"golden offline score: {score:.1f}% ({len(cases) - len(failed)}/{len(cases)})")
    assert not failed, "\n".join(failed[:30])
