"""Agent evaluations (SPEC_ENHANCEMENTS AGT-P11). Each agent has a golden set in tests/agents/<AGT-xx>/cases.yaml run with the offline provider.
A case lists what the agent must do (tools called, text it must contain or must not contain, proposals made). Scores are stored per prompt version in
tests/agents/<AGT-xx>/baseline.json, and a prompt change that lowers the score fails the build."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from app.agents import platform as P
from app.core.deps import Ctx

ROOT = Path(__file__).resolve().parents[2] / "tests" / "agents"


def agents_with_cases() -> list[str]:
    return sorted(p.name for p in ROOT.glob("AGT-*") if (p / "cases.yaml").exists())


def cases(code: str) -> list[dict]:
    return (yaml.safe_load((ROOT / code / "cases.yaml").read_text(encoding="utf-8")) or {}).get("cases", [])


def check(case: dict, res: dict) -> list[str]:
    """Returns what went wrong; empty means the case passed."""
    fails: list[str] = []
    ans = (res.get("answer") or "").lower()
    for w in case.get("must_contain", []):
        if str(w).lower() not in ans:
            fails.append(f"answer lacks '{w}'")
    for w in case.get("must_not_contain", []):
        if str(w).lower() in ans:
            fails.append(f"answer has '{w}'")
    used = (res.get("data") or {}).get("tools", [])
    for t in case.get("tools", []):
        if t not in used:
            fails.append(f"tool {t} not called")
    for t in case.get("no_tools", []):
        if t in used:
            fails.append(f"tool {t} must not be called")
    kinds = [p["kind"] for p in res.get("proposals", [])]
    for k in case.get("proposals", []):
        if k not in kinds:
            fails.append(f"no {k} proposal")
    if case.get("no_proposals") and kinds:
        fails.append("proposals were made")
    if case.get("flagged") is True and not res.get("flags"):
        fails.append("input not flagged")
    if case.get("flagged") is False and res.get("flags"):
        fails.append(f"unexpected flags: {res['flags']}")
    if case.get("outcome") and res.get("outcome") != case["outcome"]:
        fails.append(f"outcome {res.get('outcome')} not {case['outcome']}")
    return fails


async def run_set(s, ctx: Ctx, code: str) -> dict:  # noqa: ANN001
    results = []
    for c in cases(code):
        try:
            res = await P.run_agent(s, ctx, code, c["input"], c.get("context"), trigger="eval")
        except Exception as e:  # noqa: BLE001
            res = {"answer": f"ERROR {e}", "outcome": "failed", "proposals": [], "flags": [], "data": {}}
        fails = check(c, res)
        results.append({"id": c["id"], "passed": not fails, "fails": fails})
    score = round(100 * sum(r["passed"] for r in results) / max(1, len(results)))
    return {"agent": code, "prompt_version": str(P.registry()[code]["prompt_version"]), "score": score, "cases": results}


def baseline(code: str) -> dict:
    f = ROOT / code / "baseline.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def regression(code: str, result: dict) -> str | None:
    """None if the score holds up against the best earlier score for this or an older prompt version."""
    best = max(baseline(code).values(), default=0)
    if result["score"] < best:
        return f"{code} scored {result['score']} on prompt {result['prompt_version']}; the best earlier score is {best}."
    return None


async def cleanup(s, triggers: tuple[str, ...] = ("eval",)) -> None:  # noqa: ANN001
    """Remove the runs an evaluation made, with everything that hangs off them, so test data does not pile up."""
    from sqlalchemy import delete, select

    from app.models.enh22 import AgentFeedback, AgentProposal, AgentRun, AgentToolCall
    ids = select(AgentRun.id).where(AgentRun.trigger.in_(triggers))
    await s.execute(delete(AgentFeedback).where(AgentFeedback.run_id.in_(ids)))
    await s.execute(delete(AgentProposal).where(AgentProposal.run_id.in_(ids)))
    await s.execute(delete(AgentToolCall).where(AgentToolCall.run_id.in_(ids)))
    await s.execute(delete(AgentRun).where(AgentRun.trigger.in_(triggers)))
