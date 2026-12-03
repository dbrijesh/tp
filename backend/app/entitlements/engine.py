"""Fine-grained entitlement engine (SPEC_ENHANCEMENTS 6.3): can() -> Decision, explicit deny, conditions, obligations, explain, simulate, who-can.

The legacy role/permission model (service.py) stays the base. Grants in `ent_grant` add allows (with scope, limits, conditions) and
explicit denies. A deny always wins. Denies are folded into the legacy `Entitlements` object so `ctx.need()` honours them on every endpoint.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from fnmatch import fnmatch
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.models.ent2 import Grant, UserGroupMember

PERMISSIONS_FILE = Path(__file__).with_name("permissions.yaml")

# New-tree prefix -> legacy permission prefix (SPEC 6.2 codes). Lets a deny written against the new tree remove the legacy permission too.
LEGACY_ALIAS: list[tuple[str, str]] = [
    ("payments.wire.international", "payments.intl"), ("payments.wire", "payments.wire"), ("payments.ach.tax", "payments.ach.tax"),
    ("payments.ach.child_support", "payments.ach.child_support"), ("payments.ach.payroll", "payments.ach.payroll"), ("payments.ach.iat", "payments.ach.iat"),
    ("payments.ach", "payments.ach"), ("payments.instant", "payments.instant"), ("transfers", "transfers"), ("fraud.arps.exception", "pospay"),
    ("fraud.ach.exception", "achfilter"), ("fraud.stops", "stop"), ("accounts", "accounts"), ("transactions", "transactions"), ("reports", "reports"),
    ("recipients", "payees"), ("liquidity", "liquidity"), ("receivables", "receivables"), ("loans", "loans"), ("cards", "cards"),
]
ACTION_ALIAS = {"create": "initiate", "submit": "initiate", "view_masked": "view", "view_full": "reveal_number", "decide": "decision", "edit_own": "edit", "delete_own": "cancel", "delete": "cancel"}


@dataclass
class PermDef:
    code: str
    description: str
    module: str
    action: str
    grantable: bool
    sensitive: bool


@lru_cache(maxsize=1)
def permission_tree() -> dict[str, PermDef]:
    data = yaml.safe_load(PERMISSIONS_FILE.read_text(encoding="utf-8"))
    out: dict[str, PermDef] = {}
    for r in data["permissions"]:
        for k in ("code", "description", "module", "action"):
            if k not in r:
                raise RuntimeError(f"permissions.yaml: entry {r!r} is missing '{k}'.")
        if r["code"] in out:
            raise RuntimeError(f"permissions.yaml: duplicate code {r['code']}.")
        out[r["code"]] = PermDef(r["code"], r["description"], r["module"], r["action"], bool(r.get("grantable", True)), bool(r.get("sensitive", False)))
    return out


def covers(pattern: str, code: str) -> bool:
    """A grant on `payments.wire.international.*` (or the bare branch) covers every code below it; `*` globs also work."""
    if pattern == code:
        return True
    if pattern.endswith(".*"):
        return code.startswith(pattern[:-1]) or code == pattern[:-2]
    if "*" in pattern:
        return fnmatch(code, pattern)
    return code.startswith(pattern + ".")


def to_legacy(pattern: str) -> list[str]:
    """Legacy permission patterns equivalent to a new-tree pattern."""
    base = pattern[:-2] if pattern.endswith(".*") else pattern
    parts = base.split(".")
    act = parts[-1] if base in permission_tree() else None
    feature = ".".join(parts[:-1]) if act else base
    for new_prefix, old_prefix in LEGACY_ALIAS:
        if feature == new_prefix or feature.startswith(new_prefix + "."):
            if act is None:
                return [old_prefix + ".*"]
            a = ACTION_ALIAS.get(act, act)
            return [f"{old_prefix}.{a}", f"{old_prefix}.*.{a}"]
    return []


# ---- conditions (ENT-07) ------------------------------------------------------------------------------------------
@dataclass
class Decision:
    allowed: bool
    effect_source: list[str] = field(default_factory=list)  # grant ids (or "role:<name>" / "legacy")
    denied_by: str | None = None
    obligations: list[str] = field(default_factory=list)
    remaining_limits: dict[str, str] = field(default_factory=dict)
    explanation: str = ""
    layer: str | None = None  # which of the 7 layers decided (ENT-13)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _in_window(cond: dict, now: datetime) -> bool:
    w = cond.get("time_window")
    if not w:
        return True
    days = w.get("days")
    if days and now.isoweekday() not in days:
        return False
    return w.get("from", "00:00") <= now.strftime("%H:%M") <= w.get("to", "23:59")


def evaluate_conditions(cond: dict, resource: dict, context: dict) -> tuple[bool, str | None, list[str], dict[str, str]]:
    """Returns (ok, reason_if_blocked, obligations, remaining_limits). `context` carries ip, device_trusted, auth_strength, now, daily_used, count_today."""
    if not cond:
        return True, None, [], {}
    obligations: list[str] = []
    remaining: dict[str, str] = {}
    now = context.get("now") or clock.bank_now()
    amount = resource.get("amount")
    amount = Decimal(str(amount)) if amount is not None else None
    if not _in_window(cond, now):
        return False, "Outside the allowed days or hours.", obligations, remaining
    if cond.get("business_day_only") and now.weekday() >= 5:
        return False, "Only allowed on business days.", obligations, remaining
    if cond.get("before_cutoff_only") and context.get("after_cutoff"):
        return False, "Only allowed before the cut-off.", obligations, remaining
    ips = cond.get("ip_allow")
    if ips:
        ip = context.get("ip")
        try:
            ok = bool(ip) and any(ipaddress.ip_address(ip) in ipaddress.ip_network(n, strict=False) for n in ips)
        except ValueError:
            ok = False
        if not ok:
            return False, "Not allowed from this network address.", obligations, remaining
    if cond.get("trusted_device_only") and not context.get("device_trusted"):
        return False, "Only allowed from a trusted device.", obligations, remaining
    need = cond.get("min_auth_strength")
    if need:
        # SAM-197: passkeys are the strong factor now; a push approval with number matching sits between a code and a passkey.
        order = {"password": 0, "totp": 1, "hardware": 2, "push_number_match": 2, "passkey": 3}
        have = context.get("auth_strength", "totp")
        if need == "any_phishing_resistant":
            if have not in ("passkey", "hardware"):
                return False, "Needs a passkey or hardware token.", obligations, remaining
        elif order.get(have, 1) < order.get(need, 2):
            return False, f"Needs a stronger sign-in method ({need}).", obligations, remaining
    if cond.get("template_only") and not resource.get("from_template"):
        return False, "Payments must start from an approved template.", obligations, remaining
    lists = cond.get("recipient_groups")
    if lists and resource.get("recipient_group") not in lists:
        return False, "Only recipients in approved groups can be paid.", obligations, remaining
    if cond.get("approved_recipients_only") and resource.get("recipient_approved") is False:
        return False, "Only approved recipients can be paid.", obligations, remaining
    pairs = cond.get("account_pairs")
    if pairs and resource.get("from_account") is not None:
        if [resource.get("from_account"), resource.get("to_account")] not in [list(p) for p in pairs]:
            return False, "This pair of accounts is not allowed.", obligations, remaining
    mx = cond.get("max_items")
    if mx and (resource.get("items") or 0) > mx:
        return False, f"At most {mx} items per batch or import.", obligations, remaining
    if amount is not None:
        for key, label in (("per_item", "per item"), ("per_batch", "per batch")):
            lim = cond.get(key)
            if lim is not None and amount > Decimal(str(lim)):
                return False, f"Limit {label} is {Decimal(str(lim)):,.2f}.", obligations, remaining
        for key in ("daily", "weekly", "monthly"):
            lim = cond.get(key)
            if lim is not None:
                used = Decimal(str(context.get(f"{key}_used", 0)))
                rem = Decimal(str(lim)) - used
                remaining[key] = str(max(rem, Decimal(0)))
                if amount > rem:
                    return False, f"{key.capitalize()} limit {Decimal(str(lim)):,.2f} would be exceeded ({max(rem, Decimal(0)):,.2f} left).", obligations, remaining
    cap = cond.get("count_per_day")
    if cap is not None and (context.get("count_today", 0) + 1) > cap:
        return False, f"At most {cap} per day.", obligations, remaining
    return True, None, obligations, remaining


# ---- compiled index ---------------------------------------------------------------------------------------------
@dataclass
class CompiledGrant:
    id: str
    pattern: str
    effect: str
    data_scope: dict
    field_scope: dict
    conditions: dict
    obligations: list
    source: str  # "user" | "role" | "group"


@dataclass
class Index:
    version: int
    allows: list[CompiledGrant] = field(default_factory=list)
    denies: list[CompiledGrant] = field(default_factory=list)
    legacy: set[str] = field(default_factory=set)  # legacy permission codes from roles (SPEC 6.2)


_VERSION = {"n": 1}


def bump_version() -> None:
    _VERSION["n"] += 1


def _active(g: Grant, today: date) -> bool:
    if g.status != "active":
        return False
    if g.valid_from and g.valid_from > today.isoformat():
        return False
    return not (g.valid_to and g.valid_to < today.isoformat())


async def load_grants(s: AsyncSession, user_id: str, role_ids: list[str]) -> list[Grant]:
    groups = (await s.scalars(select(UserGroupMember.group_id).where(UserGroupMember.user_id == user_id))).all()
    conds = [(Grant.subject_type == "user") & (Grant.subject_id == user_id)]
    if role_ids:
        conds.append((Grant.subject_type == "role") & (Grant.subject_id.in_(role_ids)))
    if groups:
        conds.append((Grant.subject_type == "group") & (Grant.subject_id.in_(list(groups))))
    from sqlalchemy import or_
    rows = (await s.scalars(select(Grant).where(or_(*conds)))).all()
    today = clock.today()
    return [g for g in rows if _active(g, today)]


def compile_grants(rows: list[Grant], legacy: set[str] | None = None) -> Index:
    idx = Index(version=_VERSION["n"], legacy=set(legacy or ()))
    for g in rows:
        c = CompiledGrant(g.id, g.permission_code, g.effect, g.data_scope or {}, g.field_scope or {}, g.conditions or {}, g.obligations or [], g.subject_type)
        (idx.denies if g.effect == "deny" else idx.allows).append(c)
    return idx


def _scope_ok(scope: dict, resource: dict) -> bool:
    """Empty scope = everywhere. Each scope key restricts the matching resource attribute."""
    for key, attr in (("accounts", "account_id"), ("entities", "entity_id"), ("currencies", "currency"), ("sec_codes", "sec_code"), ("countries", "country"),
                      ("recipients", "recipient_id"), ("templates", "template_id"), ("reports", "report_id"), ("interfaces", "interface"), ("clients", "client_id")):
        vals = scope.get(key)
        if vals and resource.get(attr) is not None and resource[attr] not in vals:
            return False
        if vals and resource.get(attr) is None and key in ("accounts",):
            continue  # no account in the request: scope applies to listings (push-down), not to the check itself
    return True


def can(idx: Index, perm: str, resource: dict | None = None, context: dict | None = None, layers: list[tuple[str, str]] | None = None) -> Decision:
    """ENT-09. `layers` = blockers from the layers above the user (SPEC 7.0), as (layer, reason); any blocker denies."""
    resource, context = resource or {}, context or {}
    for layer, why in layers or []:
        return Decision(False, denied_by=layer, explanation=why, layer=layer)
    for d in idx.denies:  # explicit deny wins (ENT-06)
        if covers(d.pattern, perm) and _scope_ok(d.data_scope, resource):
            ok, _why, _o, _r = evaluate_conditions(d.conditions, resource, context) if d.conditions else (True, None, [], {})
            if ok:
                return Decision(False, denied_by=d.id, explanation=f"An explicit deny on {d.pattern} applies.", layer="user grants")
    sources: list[str] = []
    obligations: list[str] = []
    remaining: dict[str, str] = {}
    blocked: str | None = None
    for a in idx.allows:
        if not covers(a.pattern, perm) or not _scope_ok(a.data_scope, resource):
            continue
        ok, why, obl, rem = evaluate_conditions(a.conditions, resource, context)
        if ok:
            sources.append(a.id)
            obligations += list(a.obligations) + obl
            remaining.update(rem)
        else:
            blocked = why
    if sources:
        return Decision(True, sources, None, sorted(set(obligations)), remaining, "Allowed by a grant.", "user grants")
    legacy_hit = perm in idx.legacy or any(c in idx.legacy for c in _legacy_candidates(perm))
    if legacy_hit:
        return Decision(True, ["legacy"], None, [], {}, "Allowed by a role.", "roles")
    return Decision(False, explanation=blocked or "No grant or role gives this permission.", layer="user grants" if blocked else None)


def _legacy_candidates(perm: str) -> list[str]:
    from app.entitlements.catalog import candidates
    out = list(candidates(perm))
    for p in to_legacy(perm):
        out.append(p)
    return out


def scope_accounts(idx: Index, perm: str) -> set[str] | None:
    """ENT-11: the account IDs a list/report/export may touch for `perm`, or None for unrestricted. Denied accounts are removed by the caller."""
    scoped: set[str] = set()
    for a in idx.allows:
        if covers(a.pattern, perm):
            acc = a.data_scope.get("accounts")
            if not acc:
                return None
            scoped |= set(acc)
    if perm in idx.legacy or any(c in idx.legacy for c in _legacy_candidates(perm)):
        return None
    return scoped


def denied_accounts(idx: Index, perm: str) -> set[str]:
    out: set[str] = set()
    for d in idx.denies:
        if covers(d.pattern, perm) and not d.conditions:
            out |= set(d.data_scope.get("accounts") or [])
    return out


def globally_denied(idx: Index, perm: str) -> bool:
    return any(covers(d.pattern, perm) and not d.data_scope.get("accounts") and not d.conditions and not any(
        d.data_scope.get(k) for k in ("entities", "currencies", "sec_codes", "countries", "recipients")) for d in idx.denies)


def diff_effective(before: Index, after: Index, codes: list[str] | None = None) -> dict[str, list[str]]:
    """ENT-14: which permissions are gained or lost between two compiled indexes."""
    codes = codes or list(permission_tree())
    gained, lost = [], []
    for c in codes:
        b, a = can(before, c).allowed, can(after, c).allowed
        if a and not b:
            gained.append(c)
        elif b and not a:
            lost.append(c)
    return {"gains": gained, "loses": lost}


def capability_map(idx: Index, codes: list[str] | None = None) -> dict[str, Any]:
    """ENT-12: compact map for the UI. Only allowed codes are listed, with the scope summary and limits."""
    out: dict[str, Any] = {}
    for c in codes or permission_tree():
        d = can(idx, c)
        if not d.allowed:
            continue
        sc = scope_accounts(idx, c)
        entry: dict[str, Any] = {}
        if sc is not None:
            entry["accounts"] = len(sc)
        if d.remaining_limits:
            entry["limits"] = d.remaining_limits
        if d.obligations:
            entry["obligations"] = d.obligations
        out[c] = entry or True
    return out
