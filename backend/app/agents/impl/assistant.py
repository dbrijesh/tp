"""AGT-01 Treasury Assistant on the agent platform (SPEC AI-01..06). Intent matching is the existing offline rule provider; every tool call goes through the platform."""
from __future__ import annotations

from app.agents.platform import Output, RunContext, handler
from app.domain.assistant.providers import RuleProvider

RENAMED = {"draft_transfer": "propose_transfer"}  # the platform never creates the draft itself; accepting the proposal does


@handler("AGT-01")
async def treasury_assistant(rc: RunContext, text: str, context: dict) -> Output:
    plan = await RuleProvider().plan(text, [])
    results = []
    for name, args in plan.calls[:4]:
        name = RENAMED.get(name, name)
        results.append((name, args, await rc.call(name, args)))
    answer = plan.answer if (not results and plan.answer) else await RuleProvider().compose(text, results, [])
    nxt = ["Accept the proposal to create the draft, then open it and submit it."] if rc.proposals else []
    return Output(answer, [c for _n, _a, r in results for c in r.citations][:8], {"tools": [n for n, _a, _r in results]}, nxt)
