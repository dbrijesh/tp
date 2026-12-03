"""Approval requirements as policy (SPEC_BANK_ADMIN 6.2, ENT-34..45).

How it fits with company approval rules (ENT-37): a company's own rules still say who approves. For a company that has switched the policy overlay on, the bank's approval policies are evaluated on top
and the strictest result wins: policies can add approvers, a role, a step-up, a callback or a hold, and can never loosen what the company's rules already ask for. Every evaluation is logged with its facts (ENT-43)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.bank_admin import Policy, PolicyDecision
from app.models.payments import Payee, Payment
from app.models.policy31 import FraudLock
from app.models.platform import AuditEvent
from app.policy import core, store

OVERLAY_TYPES = ("payment", "batch", "import", "transfer")
CHANNEL = {"api": "api", "import": "file", "batch": "file", "recurring": "portal", "template": "portal", "template_group": "portal"}


@lru_cache(maxsize=1)
def taxonomy() -> dict:
    return yaml.safe_load((Path(__file__).resolve().parent / "taxonomy.yaml").read_text(encoding="utf-8"))


def iso(rail: str | None, payment_type: str | None = None) -> dict:
    """ENT-40: the canonical key for a rail, or for a payment type that overrides it. An unmapped rail fails, so a new rail cannot slip in without a key."""
    t = taxonomy()
    hit = (t["types"] or {}).get(payment_type or "") or t["rails"].get(rail or "")
    if hit is None:
        raise AppError("VALIDATION_ERROR", f"The payment rail {rail!r} has no ISO 20022 key. Add it to the taxonomy before it is used.")
    return hit


def jsonable(d: dict) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in d.items()}


# ---- facts (ENT-35) -------------------------------------------------------------------------------------------
async def build_facts(s: AsyncSession, ctx, base: dict, object_type: str, object_id: str | None, company_id: str) -> dict:
    now = utcnow()
    rail = base.get("rail")
    amt = Decimal(str(base.get("base_amount") or base.get("amount") or 0))
    f: dict = {"amount_base": amt, "rail": rail, "currency": base.get("currency"), "payment_type": base.get("payment_type"), "country": base.get("country"), "from_template": bool(base.get("from_template")),
               "new_payee": bool(base.get("new_payee")), "entry_mode": base.get("entry_mode"), "object_type": object_type, "weekday": now.weekday(), "hour": now.hour,
               "channel": CHANNEL.get(base.get("entry_mode") or "", "portal") if object_type != "batch" else "file", "session_risk": int(getattr(ctx, "session_risk", 0) or 0),
               "payee_age_days": 9999, "payee_bank_changed_days": 9999}
    if rail:
        try:
            k = iso(rail, base.get("payment_type"))
            f["iso_key"], f["iso_family"] = k["key"], k["family"]
        except AppError:
            f["iso_key"] = f["iso_family"] = None
    f["payee_country_risk"] = "high" if base.get("country") in taxonomy()["high_risk_countries"] else "normal"
    if object_type == "payment" and object_id:
        p = await s.get(Payment, object_id)
        if p is not None and p.payee_id:
            py = await s.get(Payee, p.payee_id)
            if py is not None:
                f["payee_age_days"] = max((now - py.created_at).days, 0)
            last = await s.scalar(select(func.max(AuditEvent.occurred_at)).where(AuditEvent.action == "payee.edit_requested", AuditEvent.object_id == p.payee_id))
            if last is not None:
                f["payee_bank_changed_days"] = max((now - last).days, 0)
    f["admin_changes_24h"] = int(await s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.company_id == company_id, AuditEvent.occurred_at >= now - timedelta(hours=24),
                                                                                                      AuditEvent.action.like("entitlement.%"))) or 0)
    return f


async def overlay_enabled(s: AsyncSession, company_id: str) -> bool:
    from app.models.identity import Company

    co = await s.get(Company, company_id)
    return bool(co and (co.settings_json or {}).get("approval_policy_overlay"))


async def evaluate_all(s: AsyncSession, facts: dict, subject_id: str, log: bool = True, company_id: str | None = None) -> dict:
    """Run every active approval policy and keep the strictest outcome: the most approvers, every role, every step-up, callback and hold."""
    approvals, roles, extra, reasons, rows = 1, [], [], [], []
    deny = None
    for p in (await s.scalars(select(Policy).where(Policy.kind == "approval", Policy.active_version.is_not(None)).order_by(Policy.key))).all():
        v = await store.get_version(s, p.id)
        d = core.evaluate(v.body_json, facts)
        if log:
            s.add(PolicyDecision(id=uuid7(), policy_id=p.id, policy_version=v.n, subject_type="approval_request", subject_id=str(subject_id), facts_hash=core.facts_hash(jsonable(facts)), facts_json=jsonable(facts),
                                 decision=d.decision, obligations_json=d.obligations, matched_rule=d.matched_rule, at=utcnow()))
        approvals = _fold(d, p.key, v.n, rows, reasons, roles, extra, approvals)
        if d.decision == "deny" and deny is None:
            deny = (p.key, d.reasons)
    cp = await company_policy(s, company_id) if company_id else None
    if cp:  # the company's own policy can only add to what the bank asks for
        d = core.evaluate(cp["body"], facts)
        if log:
            s.add(PolicyDecision(id=uuid7(), policy_id=company_id, policy_version=cp["version"], subject_type="approval_request", subject_id=str(subject_id), facts_hash=core.facts_hash(jsonable(facts)),
                                 facts_json=jsonable(facts), decision=d.decision, obligations_json=d.obligations, matched_rule=d.matched_rule, at=utcnow()))
        approvals = _fold(d, "company.policy", cp["version"], rows, reasons, roles, extra, approvals)
    if deny:
        raise AppError("POLICY_DENIED", (deny[1] or ["A bank policy does not allow this."])[0])
    return {"approvals": approvals if rows else 0, "roles": roles, "obligations": extra, "reasons": reasons, "policies": rows}


def _fold(d, key: str, version: int, rows: list, reasons: list, roles: list, extra: list, approvals: int) -> int:  # noqa: ANN001
    if d.decision not in ("require_approval", "step_up", "hold"):
        return approvals
    rows.append({"policy": key, "version": version, "rule": d.matched_rule, "reasons": d.reasons})
    reasons += d.reasons
    for o in d.obligations:
        if o["type"] == "approvals":
            approvals = max(approvals, int(o["count"]))
        elif o["type"] == "role":
            if o["role"] not in roles:
                roles.append(o["role"])
        elif o not in extra:
            extra.append(o)
    return approvals


MAX_APPROVERS = 5  # the bound on a company's own policy
OBLIGATIONS_ALLOWED = ("approvals", "role", "step_up", "callback", "hold_minutes")


async def company_policy(s: AsyncSession, company_id: str) -> dict | None:
    from app.models.identity import Company

    co = await s.get(Company, company_id)
    cp = (co.settings_json or {}).get("approval_policy") if co else None
    return {"body": cp["body"], "version": int(cp.get("version", 1))} if cp and cp.get("body") else None


def check_company_policy(body: dict, tests: list[dict]) -> list[str]:
    """ENT-38: a company may tighten, never loosen. Its policy may only ask for approvals, a role, a step-up, a callback or a hold, up to five approvers, and it must pass its own tests."""
    bad = core.validate_body(body)
    for r in body.get("rules", []):
        if r.get("then", {}).get("decision") not in ("require_approval", "step_up", "hold"):
            bad.append(f"Rule {r.get('id')}: a company policy can only ask for more, so use require_approval, step_up or hold.")
        for o in r.get("then", {}).get("obligations", []):
            if o.get("type") not in OBLIGATIONS_ALLOWED:
                bad.append(f"Rule {r.get('id')}: {o.get('type')} is not something a company policy can ask for.")
            if o.get("type") == "approvals" and not 1 <= int(o.get("count", 0)) <= MAX_APPROVERS:
                bad.append(f"Rule {r.get('id')}: ask for between 1 and {MAX_APPROVERS} approvers.")
    if body.get("default", {"decision": "allow"}).get("decision") != "allow":
        bad.append("The default must be allow: a company policy only adds requirements for the cases it names.")
    if not tests:
        bad.append("Add at least one test case before you save.")
    bad += [f"Test failed: {r['name']}" for r in core.run_tests(body, tests) if not r["passed"]] if not bad else []
    return bad


async def overlay(s: AsyncSession, ctx, company_id: str, object_type: str, base_facts: dict, object_id: str | None, request_id: str, existing_k: int) -> dict | None:
    """The extra levels the bank's policies ask for on top of the company's own rule, or None when the overlay is off or nothing is added."""
    raised = await raised_by_bank(s, company_id) if object_type in OVERLAY_TYPES else None  # SAM-323: the fraud module can ask for more approvers for a few days
    if object_type not in OVERLAY_TYPES or not await overlay_enabled(s, company_id):
        if not raised:
            return None
        return {"approvals": existing_k + raised[0], "roles": [], "obligations": [], "reasons": [raised[1]], "policies": [{"policy": "fraud.raise_approvals", "version": 0, "rule": None, "reasons": [raised[1]]}], "facts": {}, "extra_k": raised[0]}
    facts = await build_facts(s, ctx, base_facts, object_type, object_id, company_id)
    res = await evaluate_all(s, facts, request_id, company_id=company_id)
    res["facts"] = jsonable(facts)
    res["extra_k"] = max(res["approvals"] - existing_k, 0) + (raised[0] if raised else 0)
    if raised:
        res["approvals"] += raised[0]
        res["reasons"] = [*res["reasons"], raised[1]]
    return res


async def raised_by_bank(s: AsyncSession, company_id: str) -> tuple[int, str] | None:
    """(extra approvers, reason) while a fraud signal's raise is in force for this company."""
    from app.models.identity import Company

    co = await s.get(Company, company_id)
    r = (co.settings_json or {}).get("approval_raise") if co else None
    if r and str(r.get("until", "")) >= utcnow().date().isoformat():
        return int(r.get("extra", 1)), f"The bank asked for an extra approver until {r['until']}."
    return None


# ---- migration of company rules (ENT-37) -----------------------------------------------------------------------
def rule_to_policy(rule) -> dict:  # noqa: ANN001
    """An old company rule as a policy body. The `when` uses the same facts the old matcher read, so the two match exactly the same payments."""
    c = rule.conditions_json or {}
    all_: list[dict] = []
    for key, fact in (("rails", "rail"), ("payment_types", "payment_type"), ("payment_subtypes", "payment_subtype"), ("currencies", "currency"), ("debit_account_ids", "debit_account_id"),
                      ("countries", "country"), ("initiators", "initiator_id"), ("entry_modes", "entry_mode")):
        if c.get(key):
            all_.append({"fact": fact, "op": "in", "value": list(c[key])})
    if c.get("amount_min") not in (None, ""):
        all_.append({"fact": "amount_base", "op": "gte", "value": Decimal(str(c["amount_min"]))})
    if c.get("amount_max") not in (None, ""):
        all_.append({"fact": "amount_base", "op": "lte", "value": Decimal(str(c["amount_max"]))})
    if c.get("group_ids"):
        all_.append({"any": [{"fact": "group_ids", "op": "contains", "value": g} for g in c["group_ids"]]})
    if c.get("payee") in ("new", "existing"):
        all_.append({"fact": "new_payee", "op": "eq", "value": c["payee"] == "new"})
    if c.get("source") in ("template", "free_form"):
        all_.append({"fact": "from_template", "op": "eq", "value": c["source"] == "template"})
    levels = rule.levels_json or []
    total = sum(int(lv.get("k", 1)) for lv in levels)
    obl: list[dict] = [{"type": "approvals", "count": total}] if total else []
    for lv in levels:
        for r in lv.get("roles") or []:
            obl.append({"type": "role", "role": r})
    decision = "require_approval" if total else "allow"
    return {"combine": "first_match", "rules": [{"id": f"rule_{rule.priority}", "priority": 1000 - int(rule.priority), "when": {"all": all_} if all_ else None, "then": {"decision": decision, "obligations": obl, "reason": rule.name or "Company approval rule"}}],
            "default": {"decision": "allow"}}


def policy_facts_for_rule(facts: dict) -> dict:
    """The old matcher's facts, with the amount under the name policies use."""
    return {**facts, "amount_base": Decimal(str(facts.get("base_amount") or facts.get("amount") or 0))}


# ---- simulator (ENT-38) ---------------------------------------------------------------------------------------
async def simulate(s: AsyncSession, body: dict, days: int = 90, company_id: str | None = None, limit: int = 5000) -> dict:
    """What a policy body would have decided for the payments of the last N days. Reads only."""
    errs = core.validate_body(body)
    if errs:
        raise AppError("VALIDATION_ERROR", errs[0])
    since = utcnow() - timedelta(days=days)
    q = select(Payment).where(Payment.created_at >= since, Payment.status.notin_(("draft", "deleted"))).order_by(Payment.created_at.desc()).limit(limit)
    if company_id:
        q = q.where(Payment.company_id == company_id)
    counts: dict[str, int] = {}
    approvals: dict[int, int] = {}
    sample: list[dict] = []
    n = 0
    for p in (await s.scalars(q)).all():
        try:
            k = iso(p.rail, p.payment_type)
        except AppError:
            k = {"key": None, "family": None}
        facts = {"amount_base": Decimal(str(p.base_amount or p.amount)), "rail": p.rail, "iso_key": k["key"], "iso_family": k["family"], "currency": p.currency, "country": p.country, "payment_type": p.payment_type,
                 "from_template": p.entry_mode in ("template", "template_group", "recurring"), "entry_mode": p.entry_mode, "payee_age_days": 9999, "payee_bank_changed_days": 9999, "session_risk": 0,
                 "channel": CHANNEL.get(p.entry_mode or "", "portal")}
        d = core.evaluate(body, facts)
        n += 1
        counts[d.decision] = counts.get(d.decision, 0) + 1
        c = max([int(o["count"]) for o in d.obligations if o["type"] == "approvals"] or [0])
        if c:
            approvals[c] = approvals.get(c, 0) + 1
        if d.decision != "allow" and len(sample) < 10:
            sample.append({"reference": p.reference, "amount": str(p.amount), "rail": p.rail, "decision": d.decision, "rule": d.matched_rule, "reasons": d.reasons})
    return {"days": days, "payments": n, "decisions": counts, "by_approvers": {str(k): v for k, v in sorted(approvals.items())}, "sample": sample}


async def explain(s: AsyncSession, request_id: str) -> dict:
    """ENT-43: which policy and version decided an approval requirement, and the facts it used."""
    rows = (await s.scalars(select(PolicyDecision).where(PolicyDecision.subject_type == "approval_request", PolicyDecision.subject_id == request_id).order_by(PolicyDecision.at))).all()
    pols = {p.id: p for p in (await s.scalars(select(Policy).where(Policy.id.in_([r.policy_id for r in rows] or ["-"])))).all()}
    return {"request_id": request_id, "decisions": [{"policy": pols[r.policy_id].key if r.policy_id in pols else r.policy_id, "name": pols[r.policy_id].name if r.policy_id in pols else None, "version": r.policy_version, "decision": r.decision,
                                                    "rule": r.matched_rule, "obligations": r.obligations_json, "facts": r.facts_json} for r in rows]}


# ---- fraud lock (ENT-41) --------------------------------------------------------------------------------------
LOCKED_BRANCHES = ("payments.*", "transfers.*")


async def active_locks(s: AsyncSession, user) -> list[FraudLock]:  # noqa: ANN001
    now = utcnow()
    rows = (await s.scalars(select(FraudLock).where(FraudLock.status == "active"))).all()
    out = []
    for lk in rows:
        if lk.expires_at is not None and lk.expires_at <= now:
            continue
        if lk.scope == "user" and lk.user_id == user.id or lk.scope == "company" and user.company_id and lk.company_id == user.company_id:
            out.append(lk)
        elif lk.scope == "permission" and (lk.user_id in (None, user.id)) and (lk.company_id in (None, user.company_id)):
            out.append(lk)
    return out


async def fraud_denies(s: AsyncSession, user) -> list[str]:  # noqa: ANN001
    pats: list[str] = []
    for lk in await active_locks(s, user):
        pats += [lk.permission] if lk.scope == "permission" else list(LOCKED_BRANCHES)
    return pats


async def fraud_blockers(s: AsyncSession, user, perm: str) -> list[tuple[str, str]]:  # noqa: ANN001
    from app.entitlements import engine

    out = []
    for lk in await active_locks(s, user):
        pats = [lk.permission] if lk.scope == "permission" else list(LOCKED_BRANCHES)
        if any(engine.covers(p, perm) for p in pats):
            out.append(("0. Fraud lock", f"Locked by fraud: case {lk.case_ref or 'no case number'}. {lk.reason}"))
    return out
