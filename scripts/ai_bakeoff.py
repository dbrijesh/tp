"""Compare models on the golden set (spec 14, EV-03). Each candidate replaces one role (default: planner) in turn; every case runs through the real agents against the seeded database and is scored on:
finished, no typed numbers, expectations met, tool calls, seconds and cost. Needs OPENROUTER_API_KEY. This spends real money: start with --limit 10.
Usage: backend/.venv/Scripts/python scripts/ai_bakeoff.py --models anthropic/claude-haiku-5.5,deepseek/deepseek-v4.1-flash [--role planner] [--limit 10] [--agent report_analyst]"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "backend"))
os.chdir(os.path.join(ROOT, "backend"))

from sqlalchemy import select  # noqa: E402

from app.ai import config, runtime  # noqa: E402
from app.ai.agents import analyst, studio  # noqa: E402
from app.ai.facts import lint_numbers  # noqa: E402
from app.core.db import read_session, write_session  # noqa: E402
from app.core.types import uuid7  # noqa: E402
from app.models.ai import AiSession  # noqa: E402
from app.models.identity import Company, User  # noqa: E402
from tests.ai.golden.cases import all_cases  # noqa: E402


async def one(case: dict, uid: str, cid: str) -> dict:
    sid = uuid7()
    async with write_session() as s:
        s.add(AiSession(id=sid, agent=case["agent"], user_id=uid, company_id=cid, context_json={}, messages_json=[]))
    rid = await runtime.create_run(sid, uid, cid, case["agent"], case["text"])
    st = await runtime.start_state(sid, rid, case["agent"], {})
    evs: list[dict] = []
    orig = st.emit

    async def spy(t, p=None):  # noqa: ANN001
        evs.append({"type": t, "payload": p or {}})
        await orig(t, p)
    st.emit = spy  # type: ignore[method-assign]
    t0 = time.time()
    ok, why = True, []
    try:
        await (studio.run(st, case["text"]) if case["agent"] == "dashboard_studio" else analyst.run(st, case["text"]))
        await runtime.finish_run(st, "finished")
    except Exception as e:  # noqa: BLE001
        ok = False
        why.append(str(e)[:80])
        await runtime.finish_run(st, "failed", error=str(e)[:200])
    if ok and case["agent"] == "report_analyst":
        b = next((e["payload"] for e in evs if e["type"] == "brief.ready"), None)
        if not b:
            ok = False
            why.append("no brief")
        else:
            br = b["brief"]
            if any(lint_numbers(t) for t in [br["headline"], *[f["text"] for f in br["key_findings"]]]):
                ok = False
                why.append("typed number")
            if case["expect"].get("mode") and br["mode"] != case["expect"]["mode"]:
                why.append(f"mode {br['mode']} (wanted {case['expect']['mode']})")
            if case["expect"].get("drivers") and not any(x["type"] == "driver_bars" for s in br["sections"] for x in s["blocks"]):
                ok = False
                why.append("no drivers")
    if ok and case["agent"] == "dashboard_studio":
        d = next((e["payload"] for e in evs if e["type"] == "dashboard.ready"), None)
        if not d or len(d["spec"]["widgets"]) < case["expect"]["widgets_min"] or d["failed"]:
            ok = False
            why.append("dashboard incomplete")
    return {"id": case["id"], "ok": ok and not why, "why": why, "cost": st.cost_usd, "secs": time.time() - t0, "calls": st.model_calls, "tools": st.tool_calls, "basic": st.basic_mode}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--role", default="planner")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--agent", default=None)
    a = ap.parse_args()
    if not config.has_key():
        sys.exit("Set OPENROUTER_API_KEY first. Without it the agents answer offline and there is nothing to compare.")
    cases = [c for c in all_cases() if not a.agent or c["agent"] == a.agent][: a.limit]
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == "northwind"))
        uid = await s.scalar(select(User.id).where(User.company_id == cid, User.login_id == "treasurer1"))
    cfg = config.models()
    original = json.loads(json.dumps(cfg["roles"][a.role]))
    print(f"{'model':44} {'pass':>6} {'avg $':>9} {'avg s':>7} {'tools':>6} {'basic':>6}")
    for slug in a.models.split(","):
        cfg["roles"][a.role] = {**original, "model": slug.strip(), "fallbacks": []}
        res = [await one(c, uid, cid) for c in cases]
        n = len(res)
        print(f"{slug:44} {sum(r['ok'] for r in res):>3}/{n:<3} {sum(r['cost'] for r in res) / n:>9.4f} {sum(r['secs'] for r in res) / n:>7.1f} {sum(r['tools'] for r in res) / n:>6.1f} {sum(r['basic'] for r in res):>6}")
        for r in res:
            if not r["ok"]:
                print(f"    {r['id']}: {', '.join(r['why'])}")
    cfg["roles"][a.role] = original


asyncio.run(main())
