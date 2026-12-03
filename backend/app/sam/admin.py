"""SAM administration logic (SPEC_ENHANCEMENTS 7.3..7.8): product catalogue and enrollment checks, Class of Service versions with impact preview,
effective values with their source layer, company overrides, company lifecycle, holding company tree, and the maker-checker appliers that make approved changes real."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import uuid7
from app.entitlements import service as ents
from app.models.accounts import Account
from app.models.entitlements import CompanyService
from app.models.fileops import ConfigChange
from app.models.identity import Company, User
from app.models.sam import BlockedBank, CompanyOverride, CosVersion, HoldingCompany, ProductEnrollment
from app.sam.config import applier

DIR = Path(__file__).parent
# product -> legacy add-on service switches kept in company_service (SPEC 6.2)
PRODUCT_SERVICES = {"CHKPP": ["positive_pay"], "ACHPP": ["ach_filter"], "LBX": ["lockbox"], "RDC": ["rdc"], "SWP": ["sweeps"]}
# permission code prefix -> products that switch it on. A managed company needs one of them.
PERM_PRODUCTS = [("payments.ach", ["ACHO"]), ("payments.wire.international", ["WIREI"]), ("payments.wire", ["WIRED", "WIREI"]), ("payments.instant", ["INST"]), ("transfers", ["XFER"]),
                 ("fraud.ach", ["ACHPP"]), ("fraud.stops", ["STOP"]), ("fraud.arps", ["CHKPP"]), ("fraud.issues", ["CHKPP"]), ("fraud.teller", ["CHKPP"]), ("cards", ["CARD"]), ("loans", ["LOAN"]),
                 ("liquidity", ["SWP"]), ("receivables.lockbox", ["LBX"]), ("receivables.rdc", ["RDC"]), ("receivables.virtual", ["VA"]), ("reports.special", ["SPECRPT"]), ("reports.designer", ["RPT"]), ("reports.schedule", ["RPT"]),
                 ("reports.burst", ["RPT"]), ("ai", ["AI"])]
MONEY_BLOCKED_WHEN_SUSPENDED = ("payments.", "transfers.", "fraud.stops", "cards.issue", "loans.drawdown")
LIFECYCLE = {"prospect": ["onboarding", "closed"], "onboarding": ["active", "closed"], "active": ["suspended", "dormant", "closed"], "suspended": ["active", "closed"], "dormant": ["active", "closed"], "closed": []}


@lru_cache(maxsize=1)
def products() -> dict[str, dict]:
    doc = yaml.safe_load((DIR / "products.yaml").read_text(encoding="utf-8"))
    out = {p["code"]: p for p in doc["products"]}
    for p in out.values():
        p["parameters"] = [x for x in doc.get("parameters", []) if x["product"] == p["code"]]
    return out


@lru_cache(maxsize=1)
def cos_seed() -> dict[str, dict]:
    return {c["code"]: c for c in yaml.safe_load((DIR / "cos.yaml").read_text(encoding="utf-8"))["classes"]}


def validate_catalogue() -> list[str]:
    bad: list[str] = []
    prods = products()
    for p in prods.values():
        for r in p.get("requires", []):
            if r not in prods:
                bad.append(f"product {p['code']} requires unknown {r}")
    for c in cos_seed().values():
        for x in [*c["included"], *c["available"]]:
            if x not in prods:
                bad.append(f"CoS {c['code']} names unknown product {x}")
        for x in c["included"]:
            for r in prods.get(x, {}).get("requires", []):
                if r not in c["included"] and r not in c["available"]:
                    bad.append(f"CoS {c['code']} includes {x} but not its prerequisite {r}")
    return bad


async def seed(s: AsyncSession) -> dict:
    n = 0
    for code, c in cos_seed().items():
        if await s.scalar(select(CosVersion.id).where(CosVersion.code == code, CosVersion.version == 1)) is None:
            s.add(CosVersion(id=uuid7(), code=code, version=1, name=c["name"], definition_json={k: v for k, v in c.items() if k not in ("code", "name")}, effective_from="2020-01-01", status="active"))
            n += 1
    return {"cos": n}


# ---- Class of Service ------------------------------------------------------------------------------------------------------------------
async def current_cos(s: AsyncSession, code: str, on: str | None = None) -> CosVersion | None:
    on = on or clock.today().isoformat()
    return await s.scalar(select(CosVersion).where(CosVersion.code == code, CosVersion.status == "active", CosVersion.effective_from <= on).order_by(CosVersion.version.desc()).limit(1))


def _dec(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except InvalidOperation as e:
        raise AppError("VALIDATION_ERROR", f"'{v}' is not an amount.") from e


async def effective_values(s: AsyncSession, company: Company) -> dict:
    """SAM-69: every value with the layer it came from: product default, CoS, holding company, company override."""
    out: dict[str, dict] = {}
    cv = await current_cos(s, company.cos_code) if company.cos_code else None
    d = cv.definition_json if cv else {}
    for k, v in (d.get("limits") or {}).items():
        out[f"limit.{k}"] = {"value": v, "source": "cos", "cos_value": v, "bound": v, "overridable_upward": k in (d.get("overridable_upward") or [])}
    for k, v in (d.get("settings") or {}).items():
        out[f"setting.{k}"] = {"value": v, "source": "cos", "cos_value": v}
    h = await s.get(HoldingCompany, company.holding_company_id) if company.holding_company_id else None
    for k, v in ((h.policies_json if h else {}) or {}).items():
        out[f"setting.{k}"] = {**out.get(f"setting.{k}", {}), "value": v, "source": "holding_company"}
    for o in (await s.scalars(select(CompanyOverride).where(CompanyOverride.company_id == company.id, CompanyOverride.status == "active"))).all():
        base = out.get(o.key, {})
        out[o.key] = {**base, "value": o.value, "source": "company_override", "cos_value": base.get("cos_value", o.cos_value), "credit_approved": o.credit_approved}
    for e in (await s.scalars(select(ProductEnrollment).where(ProductEnrollment.company_id == company.id, ProductEnrollment.status == "active"))).all():
        for p in products()[e.product_code]["parameters"]:
            k = f"param.{e.product_code}.{p['key']}"
            out[k] = {"value": (e.params_json or {}).get(p["key"], p["default"]), "source": "company_override" if p["key"] in (e.params_json or {}) else "product_default", "cos_value": p["default"]}
    return out


async def impact(s: AsyncSession, code: str, new_def: dict) -> dict:
    """SAM-70: what a CoS change would do before it is submitted."""
    cur = await current_cos(s, code)
    if cur is None:
        raise AppError("NOT_FOUND", "Class of Service not found.")
    old = cur.definition_json
    comps = (await s.scalars(select(Company).where(Company.cos_code == code))).all()
    lost = sorted((set(old.get("included", [])) | set(old.get("available", []))) - (set(new_def.get("included", [])) | set(new_def.get("available", []))))
    gained = sorted((set(new_def.get("included", [])) | set(new_def.get("available", []))) - (set(old.get("included", [])) | set(old.get("available", []))))
    limit_changes = {k: {"from": old.get("limits", {}).get(k), "to": v} for k, v in (new_def.get("limits") or {}).items() if str(old.get("limits", {}).get(k)) != str(v)}
    conflicts, per_company = [], []
    for c in comps:
        enrolled = {e.product_code for e in (await s.scalars(select(ProductEnrollment).where(ProductEnrollment.company_id == c.id, ProductEnrollment.status == "active"))).all()}
        loses = sorted(enrolled & set(lost))
        users = await s.scalar(select(func.count()).select_from(User).where(User.company_id == c.id)) or 0
        for o in (await s.scalars(select(CompanyOverride).where(CompanyOverride.company_id == c.id, CompanyOverride.status == "active", CompanyOverride.key.like("limit.%")))).all():
            k = o.key.split(".", 1)[1]
            if k in (new_def.get("limits") or {}) and _dec(o.value) > _dec(new_def["limits"][k]) and k not in (new_def.get("overridable_upward") or []):
                conflicts.append({"company_id": c.id, "company": c.name, "key": o.key, "override": o.value, "new_bound": new_def["limits"][k], "handling": "clamp to new bound"})
        per_company.append({"company_id": c.id, "company": c.name, "users": users, "loses_enrolled_products": loses})
    return {"code": code, "companies": len(comps), "users": sum(p["users"] for p in per_company), "products_gained": gained, "products_lost": lost, "limit_changes": limit_changes,
            "conflicts": conflicts, "affected": per_company, "enrolled_products_lost": sum(len(p["loses_enrolled_products"]) for p in per_company)}


@applier("cos")
async def _apply_cos(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    code = ch.object_key
    cur = await current_cos(s, code, "9999-12-31")
    if back:
        if cur and cur.version > 1:
            cur.status = "retired"
        await _clamp_overrides(s, code)
        return
    new = ch.after_json
    ver = (cur.version if cur else 0) + 1
    s.add(CosVersion(id=uuid7(), code=code, version=ver, name=new.get("name") or (cur.name if cur else code), definition_json=new["definition"], effective_from=clock.today().isoformat(), status="active"))
    await s.flush()
    for c in (await s.scalars(select(Company).where(Company.cos_code == code))).all():
        c.cos_version = ver
    await _clamp_overrides(s, code)
    ents.invalidate()


applier("cos_limit")(_apply_cos)


async def _clamp_overrides(s: AsyncSession, code: str) -> None:
    cv = await current_cos(s, code)
    if cv is None:
        return
    lim, up = cv.definition_json.get("limits") or {}, cv.definition_json.get("overridable_upward") or []
    for c in (await s.scalars(select(Company).where(Company.cos_code == code))).all():
        for o in (await s.scalars(select(CompanyOverride).where(CompanyOverride.company_id == c.id, CompanyOverride.status == "active", CompanyOverride.key.like("limit.%")))).all():
            k = o.key.split(".", 1)[1]
            if k in lim and k not in up and _dec(o.value) > _dec(lim[k]):
                o.value, o.cos_value = str(lim[k]), str(lim[k])


@applier("cos_assign")
async def _apply_cos_assign(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    c = await s.get(Company, ch.object_key)
    tgt = ch.before_json if back else ch.after_json
    c.cos_code = tgt.get("cos_code")
    cv = await current_cos(s, c.cos_code) if c.cos_code else None
    c.cos_version = cv.version if cv else None
    ents.invalidate()


# ---- enrollment --------------------------------------------------------------------------------------------------------------------------
async def enrolled_codes(s: AsyncSession, company_id: str) -> set[str]:
    return set((await s.scalars(select(ProductEnrollment.product_code).where(ProductEnrollment.company_id == company_id, ProductEnrollment.status == "active"))).all())


async def check_enrollment(s: AsyncSession, company: Company, code: str) -> dict:
    """SAM-58/59: dependency and eligibility check that explains any block in plain words."""
    p = products().get(code)
    if p is None:
        raise AppError("NOT_FOUND", "Product not found.")
    blockers: list[str] = []
    needs: list[str] = []
    have = await enrolled_codes(s, company.id)
    if code in have:
        blockers.append(f"{p['name']} is already active for this company.")
    if p["state"] in ("draft", "retired", "retiring"):
        blockers.append(f"{p['name']} is {p['state']} and cannot be enrolled.")
    for r in p.get("requires", []):
        if r not in have:
            blockers.append(f"{p['name']} needs {products()[r]['name']} first.")
    cv = await current_cos(s, company.cos_code) if company.cos_code else None
    if cv is None:
        blockers.append("Assign a Class of Service to the company first.")
    elif code not in cv.definition_json.get("included", []) and code not in cv.definition_json.get("available", []):
        blockers.append(f"{p['name']} is not part of the {cv.name} Class of Service.")
    if company.status in ("suspended", "closed"):
        blockers.append(f"The company is {company.status}.")
    if p.get("account_types"):
        n = await s.scalar(select(func.count()).select_from(Account).where(Account.company_id == company.id, Account.account_type.in_(p["account_types"]))) or 0
        if not n:
            blockers.append(f"{p['name']} needs an account of type {', '.join(p['account_types'])}.")
    if p.get("credit_approval"):
        needs.append("credit approval")
    if p.get("agreement"):
        needs.append("signed agreement")
    return {"product": code, "ok": not blockers, "blockers": blockers, "needs": needs, "state": p["state"]}


async def _sync_services(s: AsyncSession, company_id: str, code: str, on: bool) -> None:
    for svc in PRODUCT_SERVICES.get(code, []):
        row = await s.scalar(select(CompanyService).where(CompanyService.company_id == company_id, CompanyService.service_code == svc))
        if row is None:
            s.add(CompanyService(id=uuid7(), company_id=company_id, service_code=svc, enabled=on))
        else:
            row.enabled = on


@applier("enrollment")
async def _apply_enrollment(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    cid, code = ch.object_key.split(":")
    enroll = (ch.after_json.get("action") == "enroll") != back
    row = await s.scalar(select(ProductEnrollment).where(ProductEnrollment.company_id == cid, ProductEnrollment.product_code == code, ProductEnrollment.status == "active"))
    if enroll and row is None:
        s.add(ProductEnrollment(id=uuid7(), company_id=cid, product_code=code, features_json=ch.after_json.get("features") or products()[code]["features"], params_json=ch.after_json.get("params") or {},
                                credit_approved=bool(ch.after_json.get("credit_approved")), enrolled_on=clock.today().isoformat()))
    elif not enroll and row is not None:
        row.status, row.ended_on = "ended", clock.today().isoformat()
    await _sync_services(s, cid, code, enroll)
    co = await s.get(Company, cid)
    co.settings_json = {**(co.settings_json or {}), "sam_managed": True}
    ents.invalidate()


# ---- company lifecycle and overrides ---------------------------------------------------------------------------------------------------
@applier("company_status")
async def _apply_status(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    c = await s.get(Company, ch.object_key)
    tgt = ch.before_json if back else ch.after_json
    c.status, c.status_reason = tgt["status"], tgt.get("reason")
    ents.invalidate()


@applier("company_override")
async def _apply_override(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    cid, key = ch.object_key.split("|")
    tgt = ch.before_json if back else ch.after_json
    for o in (await s.scalars(select(CompanyOverride).where(CompanyOverride.company_id == cid, CompanyOverride.key == key, CompanyOverride.status == "active"))).all():
        o.status = "removed"
    if tgt.get("value") is not None:
        s.add(CompanyOverride(id=uuid7(), company_id=cid, key=key, value=str(tgt["value"]), cos_value=tgt.get("cos_value"), credit_approved=bool(tgt.get("credit_approved")), reason=tgt.get("reason")))


async def check_override(s: AsyncSession, company: Company, key: str, value: str, credit_approved: bool) -> dict:
    """SAM-53: a value within the CoS bound is fine; above it needs the CoS to allow raising it and a credit approval."""
    eff = await effective_values(s, company)
    base = eff.get(key)
    if base is None or not key.startswith("limit."):
        raise AppError("VALIDATION_ERROR", "Only limits from the Class of Service can be overridden here.")
    bound = _dec(base["bound"]) if "bound" in base else _dec(base["cos_value"])
    v = _dec(value)
    if v < 0:
        raise AppError("VALIDATION_ERROR", "A limit cannot be negative.")
    if v > bound:
        if not base.get("overridable_upward"):
            raise AppError("VALIDATION_ERROR", f"The Class of Service caps this limit at {bound:,.0f}. It cannot be raised for one company.")
        if not credit_approved:
            raise AppError("CREDIT_APPROVAL_REQUIRED", f"Raising this limit above {bound:,.0f} needs credit approval. Confirm the approval and try again.")
    return {"key": key, "value": str(v), "cos_value": str(bound), "above_bound": v > bound}


def can_move(frm: str, to: str) -> None:
    if to not in LIFECYCLE.get(frm, []):
        raise AppError("INVALID_TRANSITION", f"A {frm} company cannot go to {to}. Allowed: {', '.join(LIFECYCLE.get(frm, [])) or 'none'}.")


# ---- holding company -----------------------------------------------------------------------------------------------------------------------
async def holding_tree(s: AsyncSession, hid: str, depth: int = 0) -> dict:
    h = await s.get(HoldingCompany, hid)
    if depth > 20:
        raise AppError("VALIDATION_ERROR", "The structure is too deep.")
    subs = (await s.scalars(select(HoldingCompany).where(HoldingCompany.parent_holding_id == hid).order_by(HoldingCompany.name))).all()
    comps = (await s.scalars(select(Company).where(Company.holding_company_id == hid).order_by(Company.name))).all()
    return {"id": h.id, "code": h.code, "name": h.name, "status": h.status, "companies": [{"id": c.id, "name": c.name, "status": c.status, "cos": c.cos_code} for c in comps],
            "children": [await holding_tree(s, x.id, depth + 1) for x in subs]}


async def holding_ancestors(s: AsyncSession, hid: str) -> list[str]:
    out, cur = [], hid
    while cur and len(out) < 25:
        out.append(cur)
        cur = (await s.get(HoldingCompany, cur)).parent_holding_id
    return out


@applier("holding_move")
async def _apply_move(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    c = await s.get(Company, ch.object_key)
    tgt = ch.before_json if back else ch.after_json
    c.holding_company_id = tgt.get("holding_company_id")
    ents.invalidate()


# ---- blocked banks (Phase 20 exit) -------------------------------------------------------------------------------------------------------
async def assert_bank_allowed(s: AsyncSession, ident: str) -> None:
    b = await s.scalar(select(BlockedBank).where(BlockedBank.identifier == ident.upper(), BlockedBank.status == "blocked"))
    if b is not None:
        raise AppError("BANK_BLOCKED", "This bank cannot be used for payments. Contact your bank if you think this is a mistake.")


# ---- layers 1-4 into the entitlement engine ----------------------------------------------------------------------------------------------
async def managed_denies(s: AsyncSession, user: User) -> list[str]:
    """Permission globs a managed company cannot use: products it is not enrolled in, and money movement while suspended or closed."""
    if not user.company_id:
        return []
    co = await s.get(Company, user.company_id)
    if co is None or not (co.settings_json or {}).get("sam_managed"):
        return []
    have = await enrolled_codes(s, co.id)
    out = [pat + ".*" for pat, prods in PERM_PRODUCTS if not set(prods) & have]
    if co.status in ("suspended", "closed", "prospect", "onboarding"):
        out += [p + "*" for p in MONEY_BLOCKED_WHEN_SUSPENDED]
    return out


async def layer_blocker_list(s: AsyncSession, user: User, perm: str) -> list[tuple[str, str]]:
    from fnmatch import fnmatch

    out: list[tuple[str, str]] = []
    if not user.company_id:
        return out
    co = await s.get(Company, user.company_id)
    if co is None or not (co.settings_json or {}).get("sam_managed"):
        return out
    have = await enrolled_codes(s, co.id)
    for pat, prods in PERM_PRODUCTS:
        if (perm == pat or perm.startswith(pat + ".")) and not set(prods) & have:
            out.append(("product", f"The company is not enrolled in {', '.join(products()[x]['name'] for x in prods)}."))
            cv = await current_cos(s, co.cos_code) if co.cos_code else None
            if cv and not set(prods) & (set(cv.definition_json.get("included", [])) | set(cv.definition_json.get("available", []))):
                out.append(("class_of_service", f"The {cv.name} Class of Service does not offer {products()[prods[0]]['name']}."))
            break
    if co.status in ("suspended", "closed", "prospect", "onboarding") and any(fnmatch(perm, p + "*") for p in MONEY_BLOCKED_WHEN_SUSPENDED):
        out.append(("company", f"The company is {co.status}, so money movement is blocked."))
    if co.holding_company_id:
        h = await s.get(HoldingCompany, co.holding_company_id)
        if h and h.status != "active" and any(fnmatch(perm, p + "*") for p in MONEY_BLOCKED_WHEN_SUSPENDED):
            out.append(("holding_company", f"The holding company {h.name} is {h.status}."))
    return out
