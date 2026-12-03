"""Policy storage, seeding from YAML, activation and the decision log (SAM-133, 135, 136).

Seed policies live under backend/app/policies/<kind>/*.yaml with their own test cases. At startup every file is validated; a new file becomes version 1 and is activated if its tests pass,
and a changed file becomes a new draft version (never silently active). A policy cannot be activated unless its tests pass."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.bank_admin import Policy, PolicyDecision, PolicyVersion
from app.policy import core

ROOT = Path(__file__).resolve().parents[1] / "policies"
KINDS = ("approval", "session", "admin_change", "alert")


def load_files() -> list[dict]:
    out = []
    for f in sorted(ROOT.glob("*/*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        d["_file"] = str(f.relative_to(ROOT))
        out.append(d)
    return out


def validate_files() -> list[str]:
    bad: list[str] = []
    keys: set[str] = set()
    for d in load_files():
        k = d.get("key", d["_file"])
        if k in keys:
            bad.append(f"Policy key {k} appears in two files.")
        keys.add(k)
        if d.get("kind") not in KINDS:
            bad.append(f"{d['_file']}: kind must be one of {', '.join(KINDS)}.")
        if not d.get("tests"):
            bad.append(f"{d['_file']}: a policy ships with test cases.")
        bad += [f"{d['_file']}: {p}" for p in core.validate_body(d.get("body", {}))]
        if not bad:
            fails = [r["name"] for r in core.run_tests(d["body"], d.get("tests", [])) if not r["passed"]]
            bad += [f"{d['_file']}: test failed: {n}" for n in fails]
    return bad


async def seed(s: AsyncSession) -> int:
    n = 0
    for d in load_files():
        p = await s.scalar(select(Policy).where(Policy.key == d["key"]))
        if p is None:
            p = Policy(id=uuid7(), kind=d["kind"], key=d["key"], name=d.get("name", d["key"]), description=d.get("description"))
            s.add(p)
            await s.flush()
        top = await s.scalar(select(PolicyVersion).where(PolicyVersion.policy_id == p.id).order_by(PolicyVersion.n.desc()).limit(1))
        if top is not None and top.body_json == d["body"] and top.tests_json == d.get("tests", []):
            continue
        n_new = (top.n + 1) if top else 1
        ok = all(r["passed"] for r in core.run_tests(d["body"], d.get("tests", [])))
        v = PolicyVersion(id=uuid7(), policy_id=p.id, n=n_new, body_json=d["body"], tests_json=d.get("tests", []), tests_passed=ok, state="draft", note=f"From {d['_file']}")
        s.add(v)
        if top is None and ok:  # a brand-new policy that passes its own tests starts active; a changed one waits for a person to activate it
            v.state = "active"
            p.active_version = v.n
        n += 1
    return n


async def get_version(s: AsyncSession, policy_id: str, n: int | None = None) -> PolicyVersion:
    p = await s.get(Policy, policy_id)
    if p is None:
        raise AppError("NOT_FOUND", "Policy not found.")
    n = n or p.active_version
    v = await s.scalar(select(PolicyVersion).where(PolicyVersion.policy_id == policy_id, PolicyVersion.n == n)) if n else None
    if v is None:
        raise AppError("NOT_FOUND", "That policy has no active version yet. Open the editor, run the tests and activate a version.")
    return v


async def new_version(s: AsyncSession, policy_id: str, body: dict, tests: list[dict], note: str | None = None) -> PolicyVersion:
    bad = core.validate_body(body)
    if bad:
        raise AppError("VALIDATION_ERROR", "The policy cannot be saved. " + " ".join(bad[:3]))
    top = await s.scalar(select(func.max(PolicyVersion.n)).where(PolicyVersion.policy_id == policy_id)) or 0
    ok = all(r["passed"] for r in core.run_tests(body, tests)) if tests else False
    v = PolicyVersion(id=uuid7(), policy_id=policy_id, n=top + 1, body_json=body, tests_json=tests, tests_passed=ok, state="draft", note=note)
    s.add(v)
    return v


async def activate(s: AsyncSession, policy_id: str, n: int) -> PolicyVersion:
    v = await get_version(s, policy_id, n)
    results = core.run_tests(v.body_json, v.tests_json)
    if not results or not all(r["passed"] for r in results):
        raise AppError("VALIDATION_ERROR", "This version cannot be activated until all its tests pass." + ("" if results else " It has no tests yet."), {"results": results})
    p = await s.get(Policy, policy_id)
    for old in (await s.scalars(select(PolicyVersion).where(PolicyVersion.policy_id == policy_id, PolicyVersion.state == "active"))).all():
        old.state = "superseded"
    v.state, v.tests_passed = "active", True
    p.active_version = v.n
    return v


async def decide(s: AsyncSession, policy_key: str, facts: dict, subject_type: str, subject_id: str, log: bool = True) -> core.Decision:
    """Evaluate the active version of a policy and write the decision log (SAM-136) so the support desk and copilot can explain it later."""
    p = await s.scalar(select(Policy).where(Policy.key == policy_key))
    if p is None or p.active_version is None:
        raise AppError("NOT_FOUND", f"No active policy named {policy_key}.")
    v = await get_version(s, p.id)
    d = core.evaluate(v.body_json, facts)
    if log:
        s.add(PolicyDecision(id=uuid7(), policy_id=p.id, policy_version=v.n, subject_type=subject_type, subject_id=str(subject_id), facts_hash=core.facts_hash(facts), facts_json=facts, decision=d.decision,
                             obligations_json=d.obligations, matched_rule=d.matched_rule, at=utcnow()))
    return d


def explain(decision_row: Any) -> str:
    return f"Policy version {decision_row.policy_version} decided {decision_row.decision.replace('_', ' ')}" + (f" because of rule {decision_row.matched_rule}." if decision_row.matched_rule else " because no rule matched.")
