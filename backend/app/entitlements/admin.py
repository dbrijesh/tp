"""Entitlement administration logic: effective rights, explain, simulate, who-can, SoD, change basket, recertification (SPEC_ENHANCEMENTS 6.3-6.6)."""
from __future__ import annotations

from copy import deepcopy
from fnmatch import fnmatch
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.entitlements import engine
from app.entitlements import service as ents
from app.entitlements.catalog import PERM_SERVICE
from app.models.ent2 import EntitlementChange, Grant, PermissionUsage, RecertCampaign, RecertItem, SodRule, SodViolation
from app.models.entitlements import CompanyService, Role, UserRole
from app.models.identity import User

SOD_FILE = Path(__file__).with_name("sod_rules.yaml")


@lru_cache(maxsize=1)
def sod_rules() -> list[dict]:
    rules = yaml.safe_load(SOD_FILE.read_text(encoding="utf-8"))["rules"]
    for r in rules:
        if r["severity"] not in ("block", "warn") or not r["left"] or not r["right"]:
            raise RuntimeError(f"sod_rules.yaml: rule {r.get('code')} is invalid.")
    return rules


async def seed_sod_rules(s: AsyncSession) -> int:
    n = 0
    for r in sod_rules():
        row = await s.get(SodRule, r["code"])
        if row is None:
            s.add(SodRule(code=r["code"], name=r["name"], description=r["description"], severity=r["severity"], audience=r["audience"], left_json=r["left"], right_json=r["right"]))
            n += 1
    return n


def effective_codes(idx: engine.Index) -> set[str]:
    out = set(idx.legacy)
    tree = engine.permission_tree()
    for c in tree:
        if engine.can(idx, c).allowed:
            out.add(c)
    for a in idx.allows:  # grants written against a legacy code (e.g. payees.edit) count as that code
        base = a.pattern[:-2] if a.pattern.endswith(".*") else a.pattern
        if base not in tree and not any(d.pattern == a.pattern and not d.conditions for d in idx.denies):
            out.add(base)
    return {c for c in out if not any(engine.covers(d.pattern, c) and not d.conditions and not d.data_scope.get("accounts") for d in idx.denies)}


def sod_conflicts(codes: set[str], audience: str = "client") -> list[dict]:
    out = []
    for r in sod_rules():
        if r["audience"] != audience:
            continue
        left = sorted(c for c in codes if any(fnmatch(c, p) for p in r["left"]))
        right = sorted(c for c in codes if any(fnmatch(c, p) for p in r["right"]))
        if left and right:
            out.append({"rule": r["code"], "name": r["name"], "severity": r["severity"], "description": r["description"], "left": left[:5], "right": right[:5]})
    return out


async def user_index(s: AsyncSession, user: User) -> engine.Index:
    ents.invalidate(user.id)
    ent = await ents.load(s, user)
    return ent.idx or engine.compile_grants([], ent.perms)


async def explain(s: AsyncSession, user: User, perm: str, resource: dict | None = None, context: dict | None = None) -> dict:
    """ENT-13: why access is allowed or denied, naming the layer (SPEC 7.0), the grant and the condition."""
    steps: list[dict] = []
    ent = await ents.load(s, user)
    layers: list[tuple[str, str]] = []
    svc = PERM_SERVICE.get(perm)
    if svc and user.user_type == "client":
        enabled = await s.scalar(select(CompanyService.enabled).where(CompanyService.company_id == user.company_id, CompanyService.service_code == svc))
        steps.append({"layer": "5. Company", "result": "ok" if enabled else "blocked", "detail": f"Service '{svc}' is {'enabled' if enabled else 'not enabled'} for the company."})
        if not enabled:
            layers.append(("5. Company", f"The company does not have the '{svc}' service."))
    from app.sam.layers import layer_blockers  # layers 1-4: institution, product, class of service, holding company
    for layer, why in await layer_blockers(s, user, perm):
        steps.append({"layer": layer, "result": "blocked", "detail": why})
        layers.append((layer, why))
    from app.approvalpol import service as apol

    for layer, why in await apol.fraud_blockers(s, user, perm):  # ENT-41: shows as "Locked by fraud: case ..."
        steps.append({"layer": layer, "result": "blocked", "detail": why})
        layers.append((layer, why))
    idx = ent.idx or engine.compile_grants([], ent.perms)
    d = engine.can(idx, perm, resource, context, layers)
    if d.denied_by and d.denied_by not in {x[0] for x in layers}:
        g = await s.get(Grant, d.denied_by)
        steps.append({"layer": "7. User grants", "result": "blocked", "detail": d.explanation, "grant_id": d.denied_by, "subject": g.subject_type if g else None})
    elif d.allowed:
        names = []
        for gid in d.effect_source:
            if gid == "legacy":
                rn = (await s.execute(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id))).scalars().all()
                names.append("role: " + ", ".join(rn) if rn else "role")
                steps.append({"layer": "6. Roles", "result": "ok", "detail": "Allowed by " + (", ".join(rn) or "a role") + "."})
            else:
                steps.append({"layer": "7. User grants", "result": "ok", "detail": "Allowed by a grant.", "grant_id": gid})
    else:
        steps.append({"layer": "6/7. Roles and grants", "result": "blocked", "detail": d.explanation})
    return {"permission": perm, "user_id": user.id, "decision": d.as_dict(), "steps": steps}


async def simulate(s: AsyncSession, user: User, items: list[dict]) -> dict:
    """ENT-14: effective difference of a basket for one user, plus SoD."""
    before = await user_index(s, user)
    after = engine.Index(version=before.version, allows=list(before.allows), denies=list(before.denies), legacy=set(before.legacy))
    for it in items:
        if it["op"] == "add_grant":
            g = it["grant"]
            c = engine.CompiledGrant(f"sim-{uuid7()[:8]}", g["permission_code"], g.get("effect", "allow"), g.get("data_scope", {}), g.get("field_scope", {}), g.get("conditions", {}), g.get("obligations", []), "user")
            (after.denies if c.effect == "deny" else after.allows).append(c)
        elif it["op"] == "revoke_grant":
            after.allows = [a for a in after.allows if a.id != it["grant_id"]]
            after.denies = [a for a in after.denies if a.id != it["grant_id"]]
        elif it["op"] == "remove_permission":
            after.legacy.discard(it["permission_code"])
    diff = engine.diff_effective(before, after, list(engine.permission_tree()))
    legacy_lost = sorted(before.legacy - after.legacy)
    legacy_gain = sorted(after.legacy - before.legacy)
    codes_after = effective_codes(after)
    # legacy-code effect of a deny (it removes matching legacy permissions)
    for d in after.denies:
        for pat in [d.pattern, *engine.to_legacy(d.pattern)]:
            hit = [c for c in before.legacy if fnmatch(c, pat) or fnmatch(c, pat + ".*")]
            legacy_lost += [h for h in hit if h not in legacy_lost]
    sod = sod_conflicts(codes_after, "bank" if user.user_type == "bank" else "client")
    gains = diff["gains"] + legacy_gain
    loses = diff["loses"] + legacy_lost
    return {"gains": gains[:200], "loses": loses[:200], "gain_count": len(gains), "lose_count": len(loses), "sod": sod,
            "summary": f"{user.display_name} gains {len(gains)} and loses {len(loses)} permissions." + (" Separation-of-duties conflicts found." if sod else "")}


async def who_can(s: AsyncSession, company_id: str, perm: str, account_id: str | None = None) -> list[dict]:
    users = (await s.scalars(select(User).where(User.company_id == company_id, User.status == "active"))).all()
    out = []
    for u in users:
        ent = await ents.load(s, u)
        if not ents.can_on_account(ent, perm, account_id):
            continue
        d = engine.can(ent.idx, perm, {"account_id": account_id}) if ent.idx else None
        via = "role" if (d and "legacy" in d.effect_source) or (ent.has(perm) and not (d and d.allowed)) else "grant"
        out.append({"user_id": u.id, "login_id": u.login_id, "display_name": u.display_name, "via": via, "grants": (d.effect_source if d else [])})
    return out


async def sod_scan(s: AsyncSession, company_id: str | None, audience: str = "client") -> int:
    """Nightly scan (R-ADM-11): refresh open violations for every user."""
    q = select(User).where(User.status == "active", User.user_type == ("bank" if audience == "bank" else "client"))
    if company_id:
        q = q.where(User.company_id == company_id)
    n = 0
    for u in (await s.scalars(q)).all():
        idx = await user_index(s, u)
        found = {c["rule"]: c for c in sod_conflicts(effective_codes(idx), audience)}
        existing = {v.rule_code: v for v in (await s.scalars(select(SodViolation).where(SodViolation.user_id == u.id))).all()}
        for code, c in found.items():
            if code not in existing:
                s.add(SodViolation(id=uuid7(), company_id=u.company_id, user_id=u.id, rule_code=code, severity=c["severity"], detail_json=c))
                n += 1
        for code, v in existing.items():
            if code not in found and v.status == "open":
                v.status = "resolved"
    return n


# ---- change basket (ENT-25, ENT-17) -------------------------------------------------------------------------------------
async def create_change(s: AsyncSession, ctx, target: User | None, items: list[dict], summary: str | None = None) -> EntitlementChange:
    sim = await simulate(s, target, items) if target else {}
    blocks = [c for c in sim.get("sod", []) if c["severity"] == "block"]
    ch = EntitlementChange(id=uuid7(), company_id=ctx.company_id, target_user_id=target.id if target else None, items_json=items, simulate_json=sim,
                           sod_json=sim.get("sod", []), status="draft", requested_by=ctx.user_id, approvals_json=[], created_by=ctx.user_id,
                           summary=(summary or sim.get("summary") or "Entitlement change")[:300])
    ch.diff_json = {"blocked_by_sod": [b["rule"] for b in blocks]}
    s.add(ch)
    await audit(s, ctx, "ent.change.created", "entitlement_change", ch.id, after={"items": len(items), "sod": [c["rule"] for c in sim.get("sod", [])]})
    await s.flush()
    return ch


async def submit_change(s: AsyncSession, ctx, ch: EntitlementChange, justification: str | None = None) -> EntitlementChange:
    if ch.status not in ("draft",):
        raise AppError("INVALID_TRANSITION")
    blocks = [c for c in ch.sod_json if c["severity"] == "block"]
    if blocks and not justification:
        raise AppError("VALIDATION_ERROR", f"This change breaks a separation-of-duties rule: {blocks[0]['name']}. Give a justification, or remove the conflicting access.", {"rules": [b["rule"] for b in blocks]})
    if blocks:
        ch.diff_json = {**ch.diff_json, "sod_justification": justification}
    ch.status = "pending"
    await audit(s, ctx, "ent.change.submitted", "entitlement_change", ch.id)
    return ch


async def apply_change(s: AsyncSession, ctx, ch: EntitlementChange, approver_id: str) -> None:
    for it in ch.items_json:
        if it["op"] == "add_grant":
            g = it["grant"]
            s.add(Grant(id=uuid7(), company_id=ch.company_id, subject_type=g.get("subject_type", "user"), subject_id=g.get("subject_id") or ch.target_user_id,
                        permission_code=g["permission_code"], effect=g.get("effect", "allow"), data_scope=g.get("data_scope", {}), field_scope=g.get("field_scope", {}),
                        conditions=g.get("conditions", {}), obligations=g.get("obligations", []), valid_from=g.get("valid_from"), valid_to=g.get("valid_to"),
                        granted_by=ch.requested_by, approved_by=approver_id, reason=g.get("reason"), status="active"))
        elif it["op"] == "revoke_grant":
            row = await s.get(Grant, it["grant_id"])
            if row and (row.company_id == ch.company_id):
                row.status = "revoked"
    engine.bump_version()
    ents.invalidate()
    ch.status = "applied"


async def decide_change(s: AsyncSession, ctx, ch: EntitlementChange, approve: bool, reason: str | None) -> EntitlementChange:
    if ch.status != "pending":
        raise AppError("ALREADY_ACTIONED")
    if ch.requested_by == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A second administrator must approve this change.")
    ch.approvals_json = [*ch.approvals_json, {"user_id": ctx.user_id, "approve": approve, "reason": reason, "at": utcnow().isoformat()}]
    if not approve:
        ch.status = "rejected"
        await audit(s, ctx, "ent.change.rejected", "entitlement_change", ch.id, reason=reason)
        return ch
    await apply_change(s, ctx, ch, ctx.user_id)
    await audit(s, ctx, "ent.change.applied", "entitlement_change", ch.id, after={"summary": ch.summary})
    return ch


# ---- usage and expiry (ENT-18, ENT-20, BJ-13) ------------------------------------------------------------------------------------
async def record_usage(s: AsyncSession, user_id: str, perm: str) -> None:
    row = await s.get(PermissionUsage, (user_id, perm))
    if row is None:
        s.add(PermissionUsage(user_id=user_id, permission_code=perm, last_used_at=utcnow(), use_count=1))
    else:
        row.last_used_at = utcnow()
        row.use_count += 1


async def expire_grants(s: AsyncSession) -> int:
    today = clock.today().isoformat()
    rows = (await s.scalars(select(Grant).where(Grant.status == "active", Grant.valid_to.is_not(None), Grant.valid_to < today))).all()
    for g in rows:
        g.status = "expired"
    if rows:
        engine.bump_version()
        ents.invalidate()
    return len(rows)


# ---- recertification (ENT-19) ------------------------------------------------------------------------------------------------
async def open_campaign(s: AsyncSession, ctx, name: str, due_on: str | None, audience: str = "client") -> RecertCampaign:
    camp = RecertCampaign(id=uuid7(), company_id=ctx.company_id, name=name, audience=audience, due_on=due_on, created_by=ctx.user_id)
    s.add(camp)
    users = (await s.scalars(select(User).where(User.company_id == ctx.company_id, User.status == "active"))).all()
    now = utcnow()
    for u in users:
        roles = (await s.execute(select(Role.id, Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id))).all()
        for rid, rname in roles:
            s.add(RecertItem(id=uuid7(), campaign_id=camp.id, user_id=u.id, subject_desc=f"Role: {rname}", role_id=rid))
        grants = (await s.scalars(select(Grant).where(Grant.subject_type == "user", Grant.subject_id == u.id, Grant.status == "active"))).all()
        for g in grants:
            last = await s.scalar(select(PermissionUsage.last_used_at).where(PermissionUsage.user_id == u.id, PermissionUsage.permission_code == g.permission_code))
            risk = None
            if last is None or (now - last).days > 90:
                risk = "Not used in 90 days"
            elif g.effect == "allow" and g.permission_code.endswith((".approve", ".release")):
                risk = "Approval right"
            s.add(RecertItem(id=uuid7(), campaign_id=camp.id, user_id=u.id, subject_desc=f"{g.effect.title()} {g.permission_code}", permission_code=g.permission_code,
                             grant_id=g.id, last_used_at=last, risk_flag=risk))
    await audit(s, ctx, "ent.recert.opened", "recert_campaign", camp.id, after={"name": name})
    await s.flush()
    return camp


async def decide_item(s: AsyncSession, ctx, item: RecertItem, decision: str) -> RecertItem:
    if decision not in ("certify", "revoke"):
        raise AppError("VALIDATION_ERROR", "Choose certify or revoke.")
    if item.user_id == ctx.user_id:
        raise AppError("SELF_APPROVAL", "You cannot certify your own access.")
    item.decision, item.decided_by, item.decided_at = decision, ctx.user_id, utcnow()
    if decision == "revoke":
        if item.grant_id:
            g = await s.get(Grant, item.grant_id)
            if g:
                g.status = "revoked"
        if item.role_id:
            row = await s.get(UserRole, (item.user_id, item.role_id))
            if row:
                await s.delete(row)
        engine.bump_version()
        ents.invalidate(item.user_id)
    await audit(s, ctx, f"ent.recert.{decision}", "recert_item", item.id, after={"user_id": item.user_id, "what": item.subject_desc})
    return item


async def campaign_results(s: AsyncSession, campaign_id: str) -> dict:
    rows = (await s.execute(select(RecertItem.decision, func.count()).where(RecertItem.campaign_id == campaign_id).group_by(RecertItem.decision))).all()
    d = {(k or "pending"): n for k, n in rows}
    return {"certified": d.get("certify", 0), "revoked": d.get("revoke", 0), "pending": d.get("pending", 0), "total": sum(d.values())}


def clone_items(items: list[dict]) -> list[dict]:
    return deepcopy(items)
