"""Effective entitlement computation, account-level authority, limits (SPEC 6.2, 6.3)."""
from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
from datetime import date
from decimal import Decimal

from cachetools import TTLCache
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.errors import AppError
from app.entitlements import engine
from app.entitlements.catalog import PERM_SERVICE, STAFF_ROLES, candidates
from app.models.entitlements import CompanyService, LimitDef, LimitUsage, RolePermission, UserGrant, UserRole
from app.models.identity import User

_cache: TTLCache = TTLCache(maxsize=2048, ttl=20)


@dataclass
class Entitlements:
    perms: set[str] = field(default_factory=set)
    services: set[str] = field(default_factory=set)
    restrictions: dict[str, set[str]] = field(default_factory=dict)  # restriction-key -> allowed account ids
    role_ids: list[str] = field(default_factory=list)
    idx: "engine.Index | None" = None  # compiled grants (allow/deny with scope and conditions), SPEC_ENHANCEMENTS 6.3
    _tree_cache: dict[str, bool] = field(default_factory=dict)
    company_scope: list[str] | None = None  # ENT-31: staff attribute scope (region, segment); None means all companies
    deny_legacy: list[tuple[str, frozenset[str] | None]] = field(default_factory=list)  # (legacy permission glob, accounts it is denied on | None = everywhere)

    def denied(self, perm: str, account_id: str | None = None) -> bool:
        """Explicit deny always wins (ENT-06). Honoured by every `ctx.need()` / `ctx.has()` call."""
        for pat, accts in self.deny_legacy:
            if perm == pat or fnmatch(perm, pat):
                if accts is None or (account_id is not None and account_id in accts):
                    return True
        return False

    def has(self, perm: str) -> bool:
        if self.denied(perm):
            return False
        if perm in self.perms:
            return True
        if any(c in self.perms for c in candidates(perm)):
            return True
        if perm in engine.permission_tree():  # new-tree code: a legacy role permission of the same meaning counts, so existing roles keep working
            hit = self._tree_cache.get(perm)
            if hit is None:
                hit = any(fnmatch(p, lp) or p == lp for lp in engine.to_legacy(perm) for p in self.perms)
                hit = hit or bool(self.idx and engine.can(self.idx, perm).allowed)
                self._tree_cache[perm] = hit
            return hit
        return False


def restriction_key(perm: str) -> str | None:
    if perm.startswith("accounts.") or perm.startswith("transactions.") or perm.startswith("statements") or perm.startswith("reports.special."):
        return "accounts.view"
    if perm.startswith("transfers.") and perm.endswith(".initiate"):
        return "transfers.initiate"
    if perm.startswith("payments.") and perm.endswith(".initiate"):
        return "payments.initiate"
    if perm.startswith("pospay.decision") or perm.startswith("achfilter.decision"):
        return "pospay.decision"
    return None


def invalidate(user_id: str | None = None) -> None:
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)


async def load(s: AsyncSession, user: User) -> Entitlements:
    if user.id in _cache:
        return _cache[user.id]
    ent = Entitlements()
    if user.user_type == "bank":
        ent.perms = set(STAFF_ROLES.get(user.staff_role or "", []))
        from app.entitlements import governance

        if await governance.active_break_glass(s, user.id):  # ENT-29: emergency role for 2 hours; the short cache TTL makes expiry bite quickly
            ent.perms |= set(STAFF_ROLES["platform_admin"])
        from app.identity2 import service as ident

        for r in await ident.active_elevations(s, user.id):  # SAM-206: a time-boxed role on top of the person's own; the cache is dropped when it ends
            ent.perms |= set(STAFF_ROLES.get(r.role, []))
        ent.company_scope = await ident.company_scope_for(s, await ident.staff_attr(s, user.id))
        ent.services = set(PERM_SERVICE.values())
        _cache[user.id] = ent
        return ent
    role_ids = (await s.scalars(select(UserRole.role_id).where(UserRole.user_id == user.id))).all()
    ent.role_ids = list(role_ids)
    perms: set[str] = set()
    if role_ids:
        perms |= set((await s.scalars(select(RolePermission.permission_code).where(RolePermission.role_id.in_(role_ids)))).all())
    grants = (await s.scalars(select(UserGrant).where(UserGrant.user_id == user.id))).all()
    for g in grants:
        if g.account_id is None:
            perms.add(g.permission_code)
        else:
            ent.restrictions.setdefault(g.permission_code, set()).add(g.account_id)
            perms.add(g.permission_code)
    enabled = set((await s.scalars(select(CompanyService.service_code).where(
        CompanyService.company_id == user.company_id, CompanyService.enabled.is_(True)))).all())
    ent.services = enabled
    # A user can never receive more than the company has (SPEC 6.2).
    ent.perms = {p for p in perms if PERM_SERVICE.get(p) is None or PERM_SERVICE.get(p) in enabled}
    await _apply_grants(s, user, ent)
    from app.sam import admin as sam_admin  # layers 1-4: a managed company only gets what it is enrolled in

    for pat in await sam_admin.managed_denies(s, user):
        for g in [pat, *engine.to_legacy(pat)]:
            ent.deny_legacy.append((g, None))
    from app.approvalpol import service as apol  # ENT-41: a fraud lock is a deny that wins over every allow

    for pat in await apol.fraud_denies(s, user):
        for g in [pat, *engine.to_legacy(pat)]:
            ent.deny_legacy.append((g, None))
    _cache[user.id] = ent
    return ent


async def _apply_grants(s: AsyncSession, user: User, ent: Entitlements) -> None:
    """Fold ent_grant rows (user, role and group grants) into the entitlement object: explicit denies become legacy-code denies."""
    rows = await engine.load_grants(s, user.id, ent.role_ids)
    ent.idx = engine.compile_grants(rows, legacy=ent.perms)
    for d in ent.idx.denies:
        if d.conditions:
            continue  # conditional denies are evaluated per request by engine.can(), not folded
        accts = frozenset(d.data_scope.get("accounts") or []) or None
        if any(d.data_scope.get(k) for k in ("entities", "currencies", "sec_codes", "countries", "recipients")):
            continue
        for pat in [d.pattern, *engine.to_legacy(d.pattern)]:  # new-tree and legacy-code patterns both work as globs
            ent.deny_legacy.append((pat, accts))
            if "*" not in pat:
                ent.deny_legacy.append((pat + ".*", accts))  # a bare branch covers everything below it


def can_on_account(ent: Entitlements, perm: str, account_id: str | None) -> bool:
    if ent.denied(perm, account_id):
        return False
    if not ent.has(perm):
        return False
    key = restriction_key(perm)
    if account_id and key and key in ent.restrictions:
        return account_id in ent.restrictions[key]
    return True


def allowed_accounts(ent: Entitlements, perm: str = "accounts.view") -> set[str] | None:
    """None = unrestricted."""
    key = restriction_key(perm)
    if key and key in ent.restrictions:
        return ent.restrictions[key]
    return None


# ---- Limits (6.3) ----------------------------------------------------------------------------------------------
def _period_keys(d: date) -> dict[str, str]:
    iso = d.isocalendar()
    return {"daily": f"D:{d.isoformat()}", "weekly": f"W:{iso.year}-W{iso.week:02d}", "monthly": f"M:{d.strftime('%Y-%m')}"}


def _rail_match(def_rail: str, rail: str) -> bool:
    return def_rail in ("*", rail) or (def_rail == "ach" and rail.startswith("ach"))


async def limit_status(s: AsyncSession, company_id: str, user_id: str | None, rail: str, sec_code: str | None, currency: str,
                       account_id: str | None, on: date | None = None) -> list[dict]:
    """All applicable limit rows with used and remaining amounts."""
    on = on or clock.today()
    defs = (await s.scalars(select(LimitDef).where(LimitDef.company_id == company_id))).all()
    keys = _period_keys(on)
    out = []
    for d in defs:
        if not _rail_match(d.rail, rail):
            continue
        if d.sec_code and d.sec_code != sec_code:
            continue
        if d.currency and d.currency != currency:
            continue
        if d.scope == "user" and d.scope_id != user_id:
            continue
        if d.scope == "account" and d.scope_id != account_id:
            continue
        used = {}
        for name, key in keys.items():
            row = await s.get(LimitUsage, (d.id, key))
            used[name] = row.used_amount if row else Decimal(0)
        out.append({"id": d.id, "scope": d.scope, "rail": d.rail, "sec_code": d.sec_code, "currency": d.currency,
                    "per_txn": d.per_txn, "daily": d.daily, "weekly": d.weekly, "monthly": d.monthly, "used": used,
                    "remaining_daily": (d.daily - used["daily"]) if d.daily is not None else None,
                    "remaining_weekly": (d.weekly - used["weekly"]) if d.weekly is not None else None,
                    "remaining_monthly": (d.monthly - used["monthly"]) if d.monthly is not None else None})
    return out


async def check_limits(s: AsyncSession, company_id: str, user_id: str | None, rail: str, sec_code: str | None, currency: str,
                       account_id: str | None, amount: Decimal, stage: str = "initiate", on: date | None = None) -> None:
    """Raises LIMIT_EXCEEDED. Called at initiation, approval and release (SPEC 6.3)."""
    for row in await limit_status(s, company_id, user_id, rail, sec_code, currency, account_id, on):
        label = {"company": "Your company", "user": "Your user", "account": "This account"}[row["scope"]]
        if row["per_txn"] is not None and amount > row["per_txn"]:
            raise AppError("LIMIT_EXCEEDED", f"{label} per-transaction limit is {row['per_txn']:,.2f}. This amount is {amount:,.2f}.",
                           {"limit": str(row["per_txn"]), "type": "per_txn", "scope": row["scope"], "stage": stage})
        for name in ("daily", "weekly", "monthly"):
            lim = row[name]
            if lim is not None and row["used"][name] + amount > lim:
                rem = max(lim - row["used"][name], Decimal(0))
                raise AppError("LIMIT_EXCEEDED", f"{label} {name} limit is {lim:,.2f}; {rem:,.2f} remains. This amount is {amount:,.2f}.",
                               {"limit": str(lim), "remaining": str(rem), "type": name, "scope": row["scope"], "stage": stage})


async def consume_limits(s: AsyncSession, company_id: str, user_id: str | None, rail: str, sec_code: str | None, currency: str,
                         account_id: str | None, amount: Decimal, on: date | None = None) -> None:
    on = on or clock.today()
    keys = _period_keys(on)
    for row in await limit_status(s, company_id, user_id, rail, sec_code, currency, account_id, on):
        for name, key in keys.items():
            usage = await s.get(LimitUsage, (row["id"], key))
            if usage is None:
                s.add(LimitUsage(limit_def_id=row["id"], period_key=key, used_amount=amount))
            else:
                usage.used_amount = usage.used_amount + amount
