"""Policy evaluation core (SAM-133..136). A small Python evaluator over versioned documents. No external engine.

A policy body looks like this:

    rules:
      - id: new_payee_wire
        priority: 100
        when: {all: [{fact: rail, op: in, value: [wire_domestic, wire_intl]}, {fact: payee_age_days, op: lt, value: 30}]}
        then: {decision: require_approval, obligations: [{type: approvals, count: 2}], reason: "Wire to a payee added in the last 30 days."}
    combine: strictest        # or first_match (highest priority wins)
    default: {decision: allow}

Conditions are data, never code: `all`, `any`, `not`, or a leaf `{fact, op, value}`. Operators: eq ne gt gte lt lte in not_in contains between exists.
A rule that needs a fact the caller did not supply does not match, and the decision records which facts were missing so a policy author can see why."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

DECISION_ORDER = ["deny", "hold", "step_up", "require_approval", "notify", "allow"]  # strictest first
OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "between", "exists"}


class PolicyError(ValueError):
    pass


def validate_body(body: dict) -> list[str]:
    """Problems with a policy body, in plain words. An empty list means it can be stored."""
    bad: list[str] = []
    if not isinstance(body, dict) or not isinstance(body.get("rules"), list) or not body["rules"]:
        return ["A policy needs a list of rules."]
    if body.get("combine", "strictest") not in ("strictest", "first_match"):
        bad.append("combine must be strictest or first_match.")
    ids: set[str] = set()
    for i, r in enumerate(body["rules"]):
        rid = r.get("id") or f"#{i + 1}"
        if rid in ids:
            bad.append(f"Rule id {rid} is used twice.")
        ids.add(rid)
        if not isinstance(r.get("then"), dict) or r["then"].get("decision") not in DECISION_ORDER:
            bad.append(f"Rule {rid}: then.decision must be one of {', '.join(DECISION_ORDER)}.")
        bad += [f"Rule {rid}: {p}" for p in _check_cond(r.get("when"))]
    d = body.get("default", {"decision": "allow"})
    if d.get("decision") not in DECISION_ORDER:
        bad.append("default.decision is not a known decision.")
    return bad


def _check_cond(c: Any) -> list[str]:
    if c is None:
        return []
    if not isinstance(c, dict):
        return ["a condition must be an object."]
    for k in ("all", "any"):
        if k in c:
            return [p for sub in c[k] for p in _check_cond(sub)] if isinstance(c[k], list) else [f"{k} must be a list."]
    if "not" in c:
        return _check_cond(c["not"])
    if "fact" not in c or c.get("op") not in OPS:
        return [f"a condition needs a fact and one of the operators {', '.join(sorted(OPS))}."]
    if c["op"] != "exists" and "value" not in c:
        return [f"the condition on {c['fact']} needs a value."]
    return []


def _leaf(c: dict, facts: dict, missing: set[str]) -> bool:
    f, op, v = c["fact"], c["op"], c.get("value")
    if op == "exists":
        return (f in facts and facts[f] is not None) == bool(v if v is not None else True)
    if f not in facts or facts[f] is None:
        missing.add(f)
        return False
    x = facts[f]
    try:
        if op == "eq":
            return x == v
        if op == "ne":
            return x != v
        if op == "gt":
            return x > v
        if op == "gte":
            return x >= v
        if op == "lt":
            return x < v
        if op == "lte":
            return x <= v
        if op == "in":
            return x in v
        if op == "not_in":
            return x not in v
        if op == "contains":
            return v in x
        if op == "between":
            return v[0] <= x <= v[1]
    except TypeError:
        return False
    return False


def matches(c: dict | None, facts: dict, missing: set[str] | None = None) -> bool:
    missing = missing if missing is not None else set()
    if not c:
        return True
    if "all" in c:
        return all(matches(s, facts, missing) for s in c["all"])
    if "any" in c:
        return any(matches(s, facts, missing) for s in c["any"])
    if "not" in c:
        return not matches(c["not"], facts, missing)
    return _leaf(c, facts, missing)


@dataclass
class Decision:
    decision: str
    matched_rules: list[str] = field(default_factory=list)
    obligations: list[dict] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)

    @property
    def matched_rule(self) -> str | None:
        return self.matched_rules[0] if self.matched_rules else None

    def as_dict(self) -> dict:
        return {"decision": self.decision, "matched_rule": self.matched_rule, "matched_rules": self.matched_rules, "obligations": self.obligations, "reasons": self.reasons, "missing_facts": self.missing_facts}


def evaluate(body: dict, facts: dict) -> Decision:
    """SAM-133. Deterministic: the same body and facts always give the same decision."""
    missing: set[str] = set()
    hits = [r for r in sorted(body["rules"], key=lambda r: -int(r.get("priority", 0))) if matches(r.get("when"), facts, missing)]
    default = body.get("default", {"decision": "allow"})
    if not hits:
        return Decision(default["decision"], [], list(default.get("obligations", [])), [default["reason"]] if default.get("reason") else [], sorted(missing))
    if body.get("combine", "strictest") == "first_match":
        win = hits[:1]
    else:
        best = min(DECISION_ORDER.index(h["then"]["decision"]) for h in hits)
        win = [h for h in hits if DECISION_ORDER.index(h["then"]["decision"]) == best]
    obligations: list[dict] = []
    for h in win:
        for o in h["then"].get("obligations", []):
            if o not in obligations:
                obligations.append(o)
    return Decision(win[0]["then"]["decision"], [h.get("id", "") for h in win], obligations, [h["then"]["reason"] for h in win if h["then"].get("reason")], sorted(missing))


def facts_hash(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def run_tests(body: dict, tests: list[dict]) -> list[dict]:
    """SAM-135: each test is `given facts -> expected decision` (and optionally the matched rule and obligation count). Returns one result per test."""
    out = []
    for t in tests:
        d = evaluate(body, t.get("given", {}))
        exp = t.get("expect", {})
        ok = d.decision == exp.get("decision")
        if "matched_rule" in exp:
            ok = ok and d.matched_rule == exp["matched_rule"]
        if "obligation_count" in exp:
            ok = ok and len(d.obligations) == exp["obligation_count"]
        out.append({"name": t.get("name", ""), "passed": ok, "expected": exp, "got": d.as_dict()})
    return out
