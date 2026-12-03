"""SAM administration API (SPEC_ENHANCEMENTS 7.3..7.10): products and enrollment, Class of Service, company lifecycle and overrides, holding companies, blocked banks.
Every change that alters rights, limits or status goes through the maker-checker in app.sam.config and is applied only when a different person approves it."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.models.accounts import Account
from app.models.fileops import ConfigChange
from app.models.identity import Company, User
from app.models.sam import BlockedBank, CompanyOverride, HoldingCompany, ProductEnrollment, Personnel, SystemParam, TxnCodeMap
from app.sam import admin
from app.sam import params
from app.sam import personnel as pers
from app.sam import config as cfg

router = APIRouter(tags=["sam-admin"])
SAM_AREAS = ("cos", "cos_limit", "cos_assign", "enrollment", "company_status", "company_override", "holding_move", "txn_mapping", "staff_limit", "system_param")


async def _company(db: AsyncSession, cid: str) -> Company:
    c = await db.get(Company, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Company not found.")
    return c


# ---- change approval (maker-checker) -----------------------------------------------------------------------------------------------------
class Decide(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


@router.get("/sam/changes")
async def changes(status: str | None = None, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(ConfigChange).where(ConfigChange.area.in_(SAM_AREAS)).order_by(ConfigChange.created_at.desc()).limit(200)
    if status:
        q = q.where(ConfigChange.status == status)
    return {"items": [to_dict(r) for r in (await db.scalars(q)).all()]}


async def _change(db: AsyncSession, cid: str) -> ConfigChange:
    ch = await db.get(ConfigChange, cid)
    if ch is None or ch.area not in SAM_AREAS:
        raise AppError("NOT_FOUND", "Change not found.")
    return ch


@router.post("/sam/changes/{cid}/approve")
async def approve(cid: str, body: Decide, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await cfg.decide(db, ctx, await _change(db, cid), True, body.reason))


@router.post("/sam/changes/{cid}/reject")
async def reject(cid: str, body: Decide, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await cfg.decide(db, ctx, await _change(db, cid), False, body.reason))


@router.post("/sam/changes/{cid}/rollback")
async def rollback(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await cfg.rollback(db, ctx, await _change(db, cid)))


# ---- products -------------------------------------------------------------------------------------------------------------------------------
@router.get("/sam/products")
async def list_products(ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    counts = dict((await db.execute(select(ProductEnrollment.product_code, func.count()).where(ProductEnrollment.status == "active").group_by(ProductEnrollment.product_code))).all())
    return {"items": [{**p, "companies_enrolled": counts.get(c, 0)} for c, p in admin.products().items()]}


@router.get("/sam/companies/{cid}/enrollments")
async def enrollments(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    await _company(db, cid)
    rows = (await db.scalars(select(ProductEnrollment).where(ProductEnrollment.company_id == cid).order_by(ProductEnrollment.product_code))).all()
    return {"items": [to_dict(r) for r in rows]}


class ProductIn(BaseModel):
    product: str
    action: str = Field(default="enroll", pattern="^(enroll|end)$")
    features: list[str] | None = None
    params: dict = Field(default_factory=dict)
    credit_approved: bool = False
    agreement_signed: bool = False
    effective_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/sam/companies/{cid}/enrollments/check")
async def check(cid: str, body: ProductIn, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await admin.check_enrollment(db, await _company(db, cid), body.product)


@router.post("/sam/companies/{cid}/enrollments")
async def enroll(cid: str, body: ProductIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    p = admin.products().get(body.product)
    if p is None:
        raise AppError("NOT_FOUND", "Product not found.")
    if body.action == "enroll":
        chk = await admin.check_enrollment(db, co, body.product)
        if not chk["ok"]:
            raise AppError("VALIDATION_ERROR", chk["blockers"][0], {"blockers": chk["blockers"]})
        if p.get("credit_approval") and not body.credit_approved:
            raise AppError("CREDIT_APPROVAL_REQUIRED", f"{p['name']} needs credit approval. Record the approval and try again.")
        if p.get("agreement") and not body.agreement_signed:
            raise AppError("VALIDATION_ERROR", f"{p['name']} needs a signed agreement on file.")
        bad = [f for f in (body.features or []) if f not in p["features"]]
        if bad:
            raise AppError("VALIDATION_ERROR", f"'{bad[0]}' is not a feature of {p['name']}.")
        for k, v in body.params.items():
            spec = next((x for x in p["parameters"] if x["key"] == k), None)
            if spec is None:
                raise AppError("VALIDATION_ERROR", f"'{k}' is not a setting of {p['name']}.")
            a = spec["allowed"]
            if len(a) == 2 and not isinstance(a[0], str) or (len(a) == 2 and isinstance(a[0], str) and a[0].replace(".", "").isdigit()):
                if not (float(a[0]) <= float(str(v)) <= float(a[1])):
                    raise AppError("VALIDATION_ERROR", f"{k} must be between {a[0]} and {a[1]}.")
            elif v not in a and str(v) not in [str(x) for x in a]:
                raise AppError("VALIDATION_ERROR", f"{k} must be one of {', '.join(str(x) for x in a)}.")
    else:
        if body.product not in await admin.enrolled_codes(db, cid):
            raise AppError("VALIDATION_ERROR", "The company is not enrolled in this product.")
        users = [pc for pc in await admin.enrolled_codes(db, cid) if body.product in admin.products()[pc].get("requires", [])]
        if users:
            raise AppError("VALIDATION_ERROR", f"End {admin.products()[users[0]]['name']} first: it needs {p['name']}.")
    after = {"action": body.action, "features": body.features, "params": body.params, "credit_approved": body.credit_approved}
    ch = await cfg.propose(db, ctx, "enrollment", "company_product", f"{cid}:{body.product}", f"{'Enrol' if body.action == 'enroll' else 'End'} {co.name} {'in' if body.action == 'enroll' else 'from'} {p['name']}",
                           {"action": "end" if body.action == "enroll" else "enroll"}, after, effective_at=body.effective_at)
    return to_dict(ch)


# ---- Class of Service ------------------------------------------------------------------------------------------------------------------------
@router.get("/sam/cos")
async def list_cos(ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    counts = dict((await db.execute(select(Company.cos_code, func.count()).group_by(Company.cos_code))).all())
    out = []
    for code in admin.cos_seed():
        cv = await admin.current_cos(db, code)
        if cv:
            out.append({"code": code, "name": cv.name, "version": cv.version, "effective_from": cv.effective_from, "companies": counts.get(code, 0), "definition": cv.definition_json})
    return {"items": out}


class CosIn(BaseModel):
    definition: dict
    effective_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


def _check_def(d: dict) -> None:
    prods = admin.products()
    for k in ("included", "available", "limits", "settings"):
        if k not in d:
            raise AppError("VALIDATION_ERROR", f"The definition needs '{k}'.")
    for x in [*d["included"], *d["available"]]:
        if x not in prods:
            raise AppError("VALIDATION_ERROR", f"'{x}' is not a product.")
    for x in d["included"]:
        for r in prods[x].get("requires", []):
            if r not in d["included"] and r not in d["available"]:
                raise AppError("VALIDATION_ERROR", f"{prods[x]['name']} is included but its prerequisite {prods[r]['name']} is not offered.")
    for k, v in d["limits"].items():
        if admin._dec(v) < 0:
            raise AppError("VALIDATION_ERROR", f"Limit {k} cannot be negative.")


@router.post("/sam/cos/{code}/impact")
async def cos_impact(code: str, body: CosIn, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    _check_def(body.definition)
    return await admin.impact(db, code, body.definition)


@router.post("/sam/cos/{code}/propose")
async def cos_propose(code: str, body: CosIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    _check_def(body.definition)
    cur = await admin.current_cos(db, code)
    if cur is None:
        raise AppError("NOT_FOUND", "Class of Service not found.")
    imp = await admin.impact(db, code, body.definition)
    area = "cos_limit" if imp["limit_changes"] else "cos"
    ch = await cfg.propose(db, ctx, area, "class_of_service", code, f"Change {cur.name}: {imp['companies']} companies, {imp['users']} users", {"definition": cur.definition_json, "name": cur.name},
                           {"definition": body.definition, "name": cur.name, "impact": {k: imp[k] for k in ("companies", "users", "products_gained", "products_lost", "limit_changes")}}, effective_at=body.effective_at)
    return {**to_dict(ch), "impact": imp}


class AssignIn(BaseModel):
    cos_code: str


@router.post("/sam/companies/{cid}/cos")
async def assign_cos(cid: str, body: AssignIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    if await admin.current_cos(db, body.cos_code) is None:
        raise AppError("NOT_FOUND", "Class of Service not found.")
    ch = await cfg.propose(db, ctx, "cos_assign", "company", cid, f"Move {co.name} to {body.cos_code}", {"cos_code": co.cos_code}, {"cos_code": body.cos_code})
    return to_dict(ch)


@router.get("/sam/companies/{cid}/effective")
async def effective(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    return {"company_id": cid, "cos": co.cos_code, "cos_version": co.cos_version, "values": await admin.effective_values(db, co)}


class OverrideIn(BaseModel):
    key: str
    value: str | None = None   # None removes the override
    credit_approved: bool = False
    reason: str | None = Field(default=None, max_length=300)


@router.post("/sam/companies/{cid}/overrides")
async def override(cid: str, body: OverrideIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    if body.value is None:
        old = await db.scalar(select(CompanyOverride).where(CompanyOverride.company_id == cid, CompanyOverride.key == body.key, CompanyOverride.status == "active"))
        if old is None:
            raise AppError("NOT_FOUND", "There is no override to remove.")
        before, after = {"value": old.value, "cos_value": old.cos_value}, {"value": None}
    else:
        after = {**await admin.check_override(db, co, body.key, body.value, body.credit_approved), "credit_approved": body.credit_approved, "reason": body.reason}
        before = {"value": None}
    ch = await cfg.propose(db, ctx, "company_override", "company", f"{cid}|{body.key}", f"Override {body.key} for {co.name}", before, after)
    return to_dict(ch)


# ---- company lifecycle and 360 ------------------------------------------------------------------------------------------------------------------
class StatusIn(BaseModel):
    to: str
    reason: str = Field(min_length=3, max_length=300)


@router.post("/sam/companies/{cid}/status")
async def set_status(cid: str, body: StatusIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    admin.can_move(co.status, body.to)
    ch = await cfg.propose(db, ctx, "company_status", "company", cid, f"{co.name}: {co.status} to {body.to}", {"status": co.status, "reason": co.status_reason}, {"status": body.to, "reason": body.reason})
    return to_dict(ch)


@router.get("/sam/companies/{cid}")
async def company_360(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await _company(db, cid)
    h = await db.get(HoldingCompany, co.holding_company_id) if co.holding_company_id else None
    return {"company": to_dict(co, exclude={"settings_json"}), "holding_company": {"id": h.id, "name": h.name, "status": h.status} if h else None,
            "products": sorted(await admin.enrolled_codes(db, cid)), "accounts": await db.scalar(select(func.count()).select_from(Account).where(Account.company_id == cid)) or 0,
            "users": await db.scalar(select(func.count()).select_from(User).where(User.company_id == cid)) or 0, "lifecycle_next": admin.LIFECYCLE.get(co.status, []),
            "pending_changes": [to_dict(x) for x in (await db.scalars(select(ConfigChange).where(ConfigChange.status == "pending", ConfigChange.object_key.like(f"{cid}%")))).all()]}


# ---- holding companies -----------------------------------------------------------------------------------------------------------------------------
class HoldingIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9_]{2,24}$")
    name: str = Field(min_length=2, max_length=160)
    parent_holding_id: str | None = None
    cif: str | None = None
    country: str = Field(default="US", min_length=2, max_length=2)
    segment: str = "corporate"
    risk_rating: str = Field(default="medium", pattern="^(low|medium|high)$")
    default_cos: str | None = None
    policies: dict = Field(default_factory=dict)
    limits: dict = Field(default_factory=dict)


@router.post("/sam/holding-companies")
async def add_holding(body: HoldingIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if await db.scalar(select(HoldingCompany.id).where(HoldingCompany.code == body.code)):
        raise AppError("CONFLICT", "A holding company with this code already exists.")
    if body.parent_holding_id:
        if await db.get(HoldingCompany, body.parent_holding_id) is None:
            raise AppError("NOT_FOUND", "Parent holding company not found.")
    if body.default_cos and await admin.current_cos(db, body.default_cos) is None:
        raise AppError("NOT_FOUND", "Class of Service not found.")
    h = HoldingCompany(id=uuid7(), code=body.code, name=body.name, parent_holding_id=body.parent_holding_id, cif=body.cif, country=body.country.upper(), segment=body.segment, risk_rating=body.risk_rating,
                       default_cos=body.default_cos, policies_json=body.policies, limits_json=body.limits, created_by=ctx.user_id)
    db.add(h)
    await audit(db, ctx, "holding.created", "holding_company", h.id, after={"code": h.code, "name": h.name})
    return to_dict(h)


@router.get("/sam/holding-companies")
async def list_holding(ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    counts = dict((await db.execute(select(Company.holding_company_id, func.count()).where(Company.holding_company_id.is_not(None)).group_by(Company.holding_company_id))).all())
    rows = (await db.scalars(select(HoldingCompany).order_by(HoldingCompany.name))).all()
    return {"items": [{**to_dict(r), "member_companies": counts.get(r.id, 0)} for r in rows]}


@router.get("/sam/holding-companies/{hid}")
async def holding_360(hid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    h = await db.get(HoldingCompany, hid)
    if h is None:
        raise AppError("NOT_FOUND", "Holding company not found.")
    tree = await admin.holding_tree(db, hid)
    ids = _company_ids(tree)
    accts = await db.scalar(select(func.count()).select_from(Account).where(Account.company_id.in_(ids))) if ids else 0
    return {"holding": to_dict(h), "tree": tree, "companies": len(ids), "accounts": accts or 0}


def _company_ids(t: dict) -> list[str]:
    return [c["id"] for c in t["companies"]] + [i for ch in t["children"] for i in _company_ids(ch)]


class MemberIn(BaseModel):
    company_id: str


@router.post("/sam/holding-companies/{hid}/members")
async def add_member(hid: str, body: MemberIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """A company belongs to at most one holding company. Moving one shows what changes before it is submitted."""
    h = await db.get(HoldingCompany, hid)
    if h is None:
        raise AppError("NOT_FOUND", "Holding company not found.")
    co = await _company(db, body.company_id)
    if co.holding_company_id == hid:
        raise AppError("CONFLICT", "The company is already in this holding company.")
    old = await db.get(HoldingCompany, co.holding_company_id) if co.holding_company_id else None
    ch = await cfg.propose(db, ctx, "holding_move", "company", co.id, f"Move {co.name} to {h.name}", {"holding_company_id": co.holding_company_id}, {"holding_company_id": hid})
    return {**to_dict(ch), "impact": {"from": old.name if old else None, "to": h.name, "policies_inherited": sorted(h.policies_json), "aggregate_limits": h.limits_json, "company_status": co.status}}


# ---- blocked banks ------------------------------------------------------------------------------------------------------------------------------------
class BlockIn(BaseModel):
    identifier: str = Field(min_length=4, max_length=34)
    identifier_type: str = Field(pattern="^(aba|bic)$")
    reason: str = Field(min_length=3, max_length=300)


@router.get("/sam/blocked-banks")
async def blocked(ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"items": [to_dict(r) for r in (await db.scalars(select(BlockedBank).order_by(BlockedBank.created_at.desc()))).all()]}


@router.post("/sam/blocked-banks")
async def block_bank(body: BlockIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    ident = body.identifier.upper()
    row = await db.scalar(select(BlockedBank).where(BlockedBank.identifier == ident))
    if row is None:
        row = BlockedBank(id=uuid7(), identifier=ident, identifier_type=body.identifier_type, reason=body.reason, created_by=ctx.user_id)
        db.add(row)
    else:
        row.status, row.reason = "blocked", body.reason
    await audit(db, ctx, "bank.blocked", "blocked_bank", ident, after={"reason": body.reason})
    return to_dict(row)


@router.post("/sam/blocked-banks/{identifier}/release")
async def release_bank(identifier: str, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(BlockedBank).where(BlockedBank.identifier == identifier.upper()))
    if row is None:
        raise AppError("NOT_FOUND", "That bank is not on the blocked list.")
    row.status = "released"
    await audit(db, ctx, "bank.released", "blocked_bank", row.identifier)
    return to_dict(row)


# ---- transaction types and groups (SAM-76) ------------------------------------------------------------------------------------------------------
class TxnTypeIn(BaseModel):
    host_code: str = Field(min_length=1, max_length=24, pattern=r"^[A-Za-z0-9_.\-]+$")
    master_type: str = Field(min_length=2, max_length=40)
    bai2_code: str = Field(pattern=r"^\d{3,4}$")
    iso_code: str | None = Field(default=None, max_length=24)
    groups: list[str] = Field(default_factory=list, max_length=12)
    split_by_context: bool = False


def _txn_view(r: TxnCodeMap) -> dict:
    return {"host_code": r.host_code, "master_type": r.master_type, "bai2_code": r.bai2_code, "iso_code": r.iso_code, "groups": r.groups_json or [], "split_by_context": r.split_by_context, "status": r.status}


@router.get("/sam/txn-types")
async def txn_types(q: str | None = None, group: str | None = None, status: str | None = None, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(TxnCodeMap).order_by(TxnCodeMap.host_code))).all()
    items = [_txn_view(r) for r in rows if (not status or r.status == status) and (not group or group in (r.groups_json or []))
             and (not q or q.lower() in f"{r.host_code} {r.master_type} {r.bai2_code}".lower())]
    pending = (await db.scalars(select(ConfigChange).where(ConfigChange.area == "txn_mapping", ConfigChange.status == "pending"))).all()
    groups = sorted({g for r in rows for g in (r.groups_json or [])})
    return {"items": items, "groups": groups, "pending": [{"id": c.id, "host_code": c.object_key, "summary": c.summary} for c in pending]}


@router.post("/sam/txn-types")
async def txn_type_save(body: TxnTypeIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(TxnCodeMap).where(TxnCodeMap.host_code == body.host_code))
    after = {"host_code": body.host_code, "master_type": body.master_type, "bai2_code": body.bai2_code, "iso_code": body.iso_code, "groups": sorted(set(body.groups)), "split_by_context": body.split_by_context}
    before = {k: v for k, v in _txn_view(row).items() if k != "host_code"} if row else {}
    if before:
        before["groups"] = sorted(before["groups"])
    ch = await cfg.propose(db, ctx, "txn_mapping", "txn_code", body.host_code, f"{'Change' if row else 'Add'} host code {body.host_code}: {body.master_type}", before, after)
    return to_dict(ch)


@router.post("/sam/txn-types/{host_code}/retire")
async def txn_type_retire(host_code: str, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(TxnCodeMap).where(TxnCodeMap.host_code == host_code))
    if row is None or row.status != "active":
        raise AppError("NOT_FOUND", "That host code is not in use.")
    before = {k: v for k, v in _txn_view(row).items() if k != "host_code"}
    ch = await cfg.propose(db, ctx, "txn_mapping", "txn_code", host_code, f"Retire host code {host_code}", before, {"action": "retire", "master_type": row.master_type, "bai2_code": row.bai2_code})
    return to_dict(ch)


# ---- personnel (SAM-94..99) ---------------------------------------------------------------------------------------------------------------------
class FeedRow(BaseModel):
    employee_id: str = Field(min_length=1, max_length=24)
    name: str = Field(min_length=1, max_length=120)
    login_id: str | None = None
    title: str | None = None
    department: str | None = None
    team: str | None = None
    region: str | None = None
    branch: str | None = None
    manager_employee_id: str | None = None
    email: str | None = None
    phone: str | None = None
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sso_id: str | None = None
    status: str = Field(default="active", pattern="^(active|on_leave|terminated)$")
    reassign_to: str | None = None


class FeedIn(BaseModel):
    rows: list[FeedRow] = Field(max_length=500)


class LeaveIn(BaseModel):
    reassign_to: str | None = None


class LimitsIn(BaseModel):
    limits: dict[str, str]


@router.get("/sam/personnel")
async def personnel_list(q: str | None = None, team: str | None = None, status: str | None = None, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Personnel).order_by(Personnel.name))).all()
    items = [pers.view(p) for p in rows if (not team or p.team == team) and (not status or p.status == status) and (not q or q.lower() in f"{p.name} {p.employee_id} {p.title or ''} {p.email or ''}".lower())]
    return {"items": items, "teams": sorted({p.team for p in rows if p.team}), "limit_keys": pers.LIMIT_KEYS}


@router.get("/sam/personnel/{eid}")
async def personnel_one(eid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await pers.by_employee(db, eid)
    team = (await db.scalars(select(Personnel).where(Personnel.manager_employee_id == eid).order_by(Personnel.name))).all()
    return {**pers.view(p), "reports": [{"employee_id": t.employee_id, "name": t.name, "status": t.status} for t in team], "portfolio": await pers.portfolio(db, p)}


@router.post("/sam/personnel/sync")
async def personnel_sync(body: FeedIn, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pers.sync(db, ctx, [r.model_dump() for r in body.rows])


@router.post("/sam/personnel/{eid}/leave")
async def personnel_leave(eid: str, body: LeaveIn, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return await pers.leave(db, ctx, await pers.by_employee(db, eid), body.reassign_to)


@router.post("/sam/personnel/{eid}/limits")
async def personnel_limits(eid: str, body: LimitsIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await pers.by_employee(db, eid)
    bad = [k for k in body.limits if k not in pers.LIMIT_KEYS]
    if bad:
        raise AppError("VALIDATION_ERROR", f"'{bad[0]}' is not a limit that can be set.")
    after = {"limits": {k: pers.to_units(k, v) for k, v in body.limits.items()}}
    ch = await cfg.propose(db, ctx, "staff_limit", "personnel", eid, f"Change approval limits for {p.name}", {"limits": dict(p.limits_json or {})}, after)
    return to_dict(ch)


# ---- system management (SAM-103, SAM-118, SAM-116, SAM-120) ------------------------------------------------------------------------------------------
class ParamIn(BaseModel):
    value: str = Field(max_length=500)


@router.get("/sam/system/params")
async def system_params(ctx: Ctx = Depends(require_bo("bo.health.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = {r.key: r for r in (await db.scalars(select(SystemParam))).all()}
    pending = {c.object_key: c.id for c in (await db.scalars(select(ConfigChange).where(ConfigChange.area == "system_param", ConfigChange.status == "pending"))).all()}
    return {"items": [{**{k: v for k, v in spec.items() if k != "default"}, "default": spec["default"], "value": params.get(k), "changed": k in rows, "pending_change": pending.get(k)} for k, spec in params.catalogue().items()]}


@router.post("/sam/system/params/{key}")
async def system_param_set(key: str, body: ParamIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    new = params.validate(key, body.value)
    row = await db.scalar(select(SystemParam).where(SystemParam.key == key))
    old = row.value_json["v"] if row else None
    if new == params.get(key):
        raise AppError("VALIDATION_ERROR", "That is already the current value.")
    spec = params.catalogue()[key]
    ch = await cfg.propose(db, ctx, "system_param", "system_param", key, f"Set {key} to {new}" + (" (needs a restart)" if spec["restart"] else ""), {"value": old}, {"value": new})
    return to_dict(ch)


@router.get("/sam/system/info")
async def system_info(ctx: Ctx = Depends(require_bo("bo.health.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Version, migration level and database size. Row counts are for the tables staff ask about most."""
    from sqlalchemy import text

    from app.core.config import settings

    level = await db.scalar(text("select version_num from alembic_version"))
    counts = {}
    for t in ("user", "company", "payment", "transaction", "audit_event", "config_change", "agent_run"):
        try:
            counts[t] = await db.scalar(text(f'select count(*) from "{t}"'))
        except Exception:  # noqa: BLE001  (a table this build does not have)
            continue
    size = None
    path = settings.database_url.split("///", 1)[-1] if "sqlite" in settings.database_url else None
    if path and os.path.exists(path):
        size = os.path.getsize(path)
    return {"version": settings.release_version, "env": settings.env, "migration": level, "database_bytes": size, "row_counts": counts}


@router.post("/sam/system/cache/clear")
async def system_cache_clear(ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-118: drop the in-process caches so the next request reads fresh rights and settings."""
    from app.entitlements import service as ents

    ents.invalidate()
    await params.load(db)
    await audit(db, ctx, "system.cache_cleared", "system", None)
    return {"cleared": ["rights", "settings"]}
