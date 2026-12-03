"""Back Office: client onboarding (BO-01), client 360 (BO-02), maker-checker service/limit/reset changes (BO-03) and support tools (BO-04)."""
from __future__ import annotations

import random
import re
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.filestore import store
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.admin import service as admin
from app.domain.alerts import service as alerts
from app.entitlements import catalog as C
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.comms import CrmCase
from app.models.entitlements import CompanyService, LimitDef, Role
from app.models.fraud import FraudCase, RiskAssessment
from app.models.identity import Bank, Company, Device, LegalEntity, LoginEvent, User, UserSession
from app.models.platform import AuditEvent
from app.models.entitlements import PendingAdminChange
from app.seed.accounts import SUBTYPE_CATEGORY
from app.seed.world import settings_for

router = APIRouter(prefix="/bo", tags=["backoffice-clients"])
D = Decimal
KYC_CHECKLIST = [("incorporation", "Certificate of incorporation", True), ("beneficial_owners", "Beneficial ownership declaration", True), ("id_signers", "ID for authorised signers", True), ("proof_address", "Proof of address", True),
                 ("board_resolution", "Board resolution for banking", False), ("financials", "Latest financial statements", False)]
SEGMENTS = ["corporate", "mid_market", "small_business", "public", "healthcare"]
TIERS = ["standard", "preferred", "premier"]


# ===================================================================== clients list & 360
@router.get("/clients")
async def clients(q: str | None = None, status: str | None = None, segment: str | None = None, environment: str | None = None, limit: int = Query(100, le=500), offset: int = 0,
                  ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Company).where(Company.parent_company_id.is_(None))
    if q:
        stmt = stmt.where(or_(Company.name.ilike(f"%{q}%"), Company.short_code.ilike(f"%{q}%")))
    for col, v in ((Company.status, status), (Company.segment, segment), (Company.environment, environment)):
        if v:
            stmt = stmt.where(col == v)
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(Company.name).limit(limit).offset(offset))).all()
    ids = [c.id for c in rows]
    users = dict((await db.execute(select(User.company_id, func.count()).where(User.company_id.in_(ids), User.status != "deleted").group_by(User.company_id))).all()) if ids else {}
    accts = dict((await db.execute(select(Account.company_id, func.count()).where(Account.company_id.in_(ids), Account.is_external.is_(False)).group_by(Account.company_id))).all()) if ids else {}
    return {"total": total, "items": [{"id": c.id, "name": c.name, "short_code": c.short_code, "segment": c.segment, "tier": c.tier, "status": c.status, "environment": c.environment, "users": users.get(c.id, 0), "accounts": accts.get(c.id, 0)} for c in rows]}


@router.get("/clients/{cid}")
async def client_360(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(Company, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Client not found.")
    fam = [x.id for x in (await db.scalars(select(Company).where(or_(Company.id == cid, Company.parent_company_id == cid)))).all()]
    entities = (await db.scalars(select(LegalEntity).where(LegalEntity.company_id.in_(fam)))).all()
    accts = (await db.execute(select(Account, AccountBalance.current_ledger).join(AccountBalance, AccountBalance.account_id == Account.id).where(Account.company_id.in_(fam), Account.is_external.is_(False)).order_by(Account.nickname).limit(60))).all()
    n_acc = (await db.scalar(select(func.count()).select_from(Account).where(Account.company_id.in_(fam), Account.is_external.is_(False)))) or 0
    svcs = {s.service_code: s.enabled for s in (await db.scalars(select(CompanyService).where(CompanyService.company_id == cid))).all()}
    users = (await db.scalars(select(User).where(User.company_id.in_(fam), User.status != "deleted").order_by(User.display_name))).all()
    recent = (await db.scalars(select(AuditEvent).where(AuditEvent.company_id.in_(fam)).order_by(AuditEvent.seq.desc()).limit(25))).all()
    cases = (await db.scalars(select(CrmCase).where(CrmCase.company_id.in_(fam), CrmCase.status.notin_(("resolved", "closed"))).limit(20))).all()
    fraud = (await db.scalars(select(FraudCase).where(FraudCase.company_id.in_(fam), FraudCase.status.in_(("open", "investigating", "client_contacted"))).limit(20))).all()
    since = utcnow() - timedelta(days=90)
    risk = (await db.execute(select(func.strftime("%Y-%W", RiskAssessment.at), func.avg(RiskAssessment.score), func.max(RiskAssessment.score), func.count()).where(RiskAssessment.company_id.in_(fam), RiskAssessment.at >= since,
                                                                                                                                                       RiskAssessment.object_type == "payment").group_by(func.strftime("%Y-%W", RiskAssessment.at)).order_by(func.strftime("%Y-%W", RiskAssessment.at)))).all()
    fee_ids = [a.id for a, _ in accts]
    fees = (await db.scalar(select(func.coalesce(func.sum(Transaction.amount), 0)).where(Transaction.account_id.in_(fee_ids), Transaction.rail == "fee", Transaction.posted_date >= (clock.today() - timedelta(days=30)).isoformat()))) if fee_ids else 0
    onboarding = (c.settings_json or {}).get("onboarding")
    return {"profile": {"id": c.id, "name": c.name, "short_code": c.short_code, "segment": c.segment, "tier": c.tier, "status": c.status, "environment": c.environment, "base_currency": c.base_currency},
            "entities": [{"id": e.id, "name": e.name, "country": e.country, "tax_id": e.tax_id} for e in entities],
            "accounts": {"total": n_acc, "items": [{"id": a.id, "nickname": a.nickname, "subtype": a.account_subtype, "currency": a.currency, "last4": a.account_number_last4, "ledger": format(b, "f"), "status": a.status} for a, b in accts]},
            "services": svcs, "users": [{"id": u.id, "login": u.login_id, "name": u.display_name, "status": u.status, "last_login": u.last_login_at.isoformat() if u.last_login_at else None, "locked": bool(u.locked_until and u.locked_until > utcnow())} for u in users],
            "recent_activity": [{"at": e.occurred_at.isoformat(timespec="seconds"), "action": e.action, "actor_type": e.actor_type, "object": e.object_type} for e in recent],
            "open_cases": [{"case_number": x.case_number, "subject": x.subject, "status": x.status, "queue": x.queue} for x in cases], "fraud_cases": [{"case_number": x.case_number, "type": x.type, "severity": x.severity, "status": x.status} for x in fraud],
            "fraud_score_history": [{"week": w, "avg": round(float(a or 0)), "max": m, "payments": n} for w, a, m, n in risk], "fees_30d": format(D(fees or 0), "f"), "onboarding": onboarding}


# ===================================================================== onboarding (BO-01)
class EntityIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    tax_id: str | None = None
    country: str = Field(default="US", min_length=2, max_length=2)


class AdminIn(BaseModel):
    login_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9._\-]+$")
    display_name: str = Field(min_length=2, max_length=80)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    mobile: str | None = None


class AcctIn(BaseModel):
    entity_index: int = 0
    subtype: str
    currency: str = "USD"
    nickname: str = Field(min_length=2, max_length=80)
    opening_balance: str = "0"


class OnboardIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    short_code: str = Field(min_length=3, max_length=32, pattern=r"^[a-z0-9\-]+$")
    segment: str = "corporate"
    tier: str = "standard"
    environment: str = Field(default="prod", pattern="^(dev|uat|prod)$")
    entities: list[EntityIn] = Field(min_length=1)
    services: list[str] = []
    accounts: list[AcctIn] = []
    company_limits: list[dict] = []
    admins: list[AdminIn] = Field(min_length=2)


@router.post("/clients/onboard")
async def onboard(body: OnboardIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Creates the company in 'onboarding' status. It is activated by a second staff member once KYC is complete."""
    if body.segment not in SEGMENTS or body.tier not in TIERS:
        raise AppError("VALIDATION_ERROR", "Unknown segment or tier.")
    bad = [s for s in body.services if s not in {c for c, _, _ in C.SERVICES}]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown service {bad[0]}.")
    if await db.scalar(select(Company.id).where(Company.short_code == body.short_code)):
        raise AppError("CONFLICT", "That company code is already taken.")
    if len({a.login_id.lower() for a in body.admins}) != len(body.admins):
        raise AppError("VALIDATION_ERROR", "The two administrators need different user IDs.")
    for a in body.accounts:
        if a.subtype not in SUBTYPE_CATEGORY:
            raise AppError("VALIDATION_ERROR", f"Unknown account type {a.subtype}.")
        if a.entity_index >= len(body.entities):
            raise AppError("VALIDATION_ERROR", "An account points at a legal entity that is not in the list.")
    bank = await db.scalar(select(Bank))
    base = settings_for("generic")
    base["onboarding"] = {"created_by": ctx.user_id, "kyc": {"checklist": [{"key": k, "label": l, "required": r, "received": False} for k, l, r in KYC_CHECKLIST], "documents": []},
                          "admins": [a.model_dump() for a in body.admins], "company_limits": body.company_limits}
    co = Company(id=uuid7(), bank_id=bank.id, parent_company_id=None, name=body.name, short_code=body.short_code, segment=body.segment, tier=body.tier, status="onboarding", environment=body.environment, base_currency="USD",
                 settings_json=base, created_by=ctx.user_id)
    db.add(co)
    await db.flush()
    ents_ = []
    for e in body.entities:
        le = LegalEntity(id=uuid7(), company_id=co.id, name=e.name, tax_id=e.tax_id, country=e.country.upper(), created_by=ctx.user_id)
        db.add(le)
        ents_.append(le)
    for code, _n, _c in C.SERVICES:
        db.add(CompanyService(id=uuid7(), company_id=co.id, service_code=code, enabled=code in body.services))
    await db.flush()
    rng = random.Random(co.short_code)
    for a in body.accounts:
        num = f"{rng.randint(10**9, 10**10 - 1)}"
        db.add(Account(id=(aid := uuid7()), company_id=co.id, legal_entity_id=ents_[a.entity_index].id, bank_name=bank.name, is_external=False, account_number_enc=security.encrypt(num), account_number_last4=num[-4:], routing_number="021000021",
                       account_type=SUBTYPE_CATEGORY[a.subtype], account_subtype=a.subtype, role="primary", currency=a.currency, country="US", nickname=a.nickname, status="open", opened_at=clock.today().isoformat(),
                       overdraft_limit=D(0), services_json=[], tags_json=[], created_by=ctx.user_id))
        await db.flush()
        ob = D(a.opening_balance or 0)
        db.add(AccountBalance(account_id=aid, company_id=co.id, opening_ledger=ob, closing_ledger=ob, current_ledger=ob, current_available=ob, collected=ob, opening_available=ob, closing_available=ob, base_current_ledger=ob,
                              base_current_available=ob, as_of=utcnow().isoformat(), source="core"))
    await audit(db, ctx, "bo.client_onboarding_started", "company", co.id, after={"name": co.name, "short_code": co.short_code}, company_id=co.id)
    return {"id": co.id, "status": co.status, "kyc": base["onboarding"]["kyc"]["checklist"]}


@router.post("/clients/{cid}/kyc/{key}")
async def kyc_upload(cid: str, key: str, file: UploadFile = File(...), note: str | None = Form(None), ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    co = await db.get(Company, cid)
    ob = (co.settings_json or {}).get("onboarding") if co else None
    if co is None or ob is None or co.status != "onboarding":
        raise AppError("NOT_FOUND", "This client is not in onboarding.")
    item = next((i for i in ob["kyc"]["checklist"] if i["key"] == key), None)
    if item is None:
        raise AppError("NOT_FOUND", "Unknown checklist item.")
    data = await file.read()
    if not data or len(data) > 10_000_000:
        raise AppError("VALIDATION_ERROR", "Upload a file between 1 byte and 10 MB.")
    name = re.sub(r"[^A-Za-z0-9._\-]", "_", file.filename or "document")[:80]
    fkey = store.put(f"kyc/{cid}/{uuid7()}-{name}", data)
    ob = {**ob, "kyc": {"checklist": [{**i, "received": True if i["key"] == key else i["received"]} for i in ob["kyc"]["checklist"]], "documents": [*ob["kyc"]["documents"], {"key": key, "file": name, "file_key": fkey, "by": ctx.user_id,
                                                                                                                                                                       "at": utcnow().isoformat(), "note": note}]}}
    co.settings_json = {**co.settings_json, "onboarding": ob}
    await audit(db, ctx, "bo.kyc_uploaded", "company", cid, after={"item": key, "file": name}, company_id=cid)
    return {"checklist": ob["kyc"]["checklist"]}


@router.post("/clients/{cid}/activate")
async def activate(cid: str, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    """Checker step: KYC complete, a different person from the maker, then the administrators are invited."""
    co = await db.get(Company, cid)
    ob = (co.settings_json or {}).get("onboarding") if co else None
    if co is None or ob is None or co.status != "onboarding":
        raise AppError("INVALID_TRANSITION", "This client is not waiting for activation.")
    if ob["created_by"] == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A second member of staff must activate this client.")
    missing = [i["label"] for i in ob["kyc"]["checklist"] if i["required"] and not i["received"]]
    if missing:
        raise AppError("VALIDATION_ERROR", f"KYC is incomplete: {missing[0]} is still needed.", {"missing": missing})
    enabled = await db.scalar(select(func.count()).select_from(CompanyService).where(CompanyService.company_id == cid, CompanyService.enabled.is_(True)))
    if not enabled:
        raise AppError("VALIDATION_ERROR", "Enable at least one service before activating.")
    role = await db.scalar(select(Role).where(Role.name == "Company Administrator", Role.company_id.is_(None)))
    invited = []
    for a in ob["admins"]:
        r = await admin.HANDLERS["user_create"](db, cid, ctx.user_id, {"login_id": a["login_id"], "display_name": a["display_name"], "email": a["email"], "mobile": a.get("mobile"), "role_ids": [role.id] if role else []})
        invited.append(r["user_id"])
    for lim in ob.get("company_limits") or []:
        db.add(LimitDef(id=uuid7(), company_id=cid, scope="company", scope_id=None, rail=lim.get("rail", "*"), per_txn=D(str(lim["per_txn"])) if lim.get("per_txn") else None, daily=D(str(lim["daily"])) if lim.get("daily") else None))
    co.status = "active"
    co.settings_json = {**co.settings_json, "onboarding": {**ob, "activated_by": ctx.user_id, "activated_at": utcnow().isoformat()}}
    ents.invalidate()
    await audit(db, ctx, "bo.client_activated", "company", cid, after={"invited": len(invited)}, company_id=cid)
    return {"status": co.status, "invited_users": invited}


# ===================================================================== maker-checker bank changes (BO-03)
BO_HANDLERS: dict = {}


def bo_handler(name: str):  # noqa: ANN201
    def deco(fn):  # noqa: ANN001, ANN202
        BO_HANDLERS[name] = fn
        return fn
    return deco


@bo_handler("service_change")
async def _service_change(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    n = 0
    for code, on in p["services"].items():
        row = await s.scalar(select(CompanyService).where(CompanyService.company_id == cid, CompanyService.service_code == code))
        if row is None:
            s.add(CompanyService(id=uuid7(), company_id=cid, service_code=code, enabled=bool(on)))
        else:
            row.enabled = bool(on)
        n += 1
    ents.invalidate()
    return {"changed": n}


@bo_handler("company_limit")
async def _company_limit(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    row = await s.scalar(select(LimitDef).where(LimitDef.company_id == cid, LimitDef.scope == "company", LimitDef.rail == p.get("rail", "*")))
    if row is None:
        row = LimitDef(id=uuid7(), company_id=cid, scope="company", scope_id=None, rail=p.get("rail", "*"))
        s.add(row)
    for k in ("per_txn", "daily", "weekly", "monthly"):
        if p.get(k) not in (None, ""):
            setattr(row, k, D(str(p[k])))
    return {"limit_id": row.id}


@bo_handler("tier_change")
async def _tier_change(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    (await s.get(Company, cid)).tier = p["tier"]
    return {"tier": p["tier"]}


@bo_handler("status_change")
async def _status_change(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    co = await s.get(Company, cid)
    co.status = p["status"]
    if p["status"] == "suspended":
        for sess in (await s.scalars(select(UserSession).join(User, User.id == UserSession.user_id).where(User.company_id == cid, UserSession.revoked_at.is_(None)))).all():
            sess.revoked_at = utcnow()
    return {"status": co.status}


@bo_handler("admin_reset")
async def _admin_reset(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    name = {"password": "user_reset_password", "mfa": "user_reset_mfa"}[p["what"]]
    return await admin.HANDLERS[name](s, cid, by, {"user_id": p["user_id"]})


class ChangeIn(BaseModel):
    type: str
    payload: dict = {}
    reason: str = Field(min_length=5, max_length=200)


@router.post("/clients/{cid}/changes")
async def propose_change(cid: str, body: ChangeIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Service, limit, tier, status and administrator-reset changes are made by one staff member and approved by another."""
    if body.type not in BO_HANDLERS:
        raise AppError("VALIDATION_ERROR", f"Unknown change type {body.type}.")
    co = await db.get(Company, cid)
    if co is None:
        raise AppError("NOT_FOUND", "Client not found.")
    p = body.payload
    if body.type == "service_change" and not isinstance(p.get("services"), dict):
        raise AppError("VALIDATION_ERROR", "Give services as {code: true|false}.")
    if body.type == "tier_change" and p.get("tier") not in TIERS:
        raise AppError("VALIDATION_ERROR", "Unknown tier.")
    if body.type == "status_change" and p.get("status") not in ("active", "suspended", "closed"):
        raise AppError("VALIDATION_ERROR", "Status must be active, suspended or closed.")
    if body.type == "admin_reset":
        u = await db.get(User, p.get("user_id", ""))
        if u is None or u.company_id != cid or p.get("what") not in ("password", "mfa"):
            raise AppError("VALIDATION_ERROR", "Choose one of the client's users and password or mfa.")
    if body.type == "company_limit" and not any(p.get(k) for k in ("per_txn", "daily", "weekly", "monthly")):
        raise AppError("VALIDATION_ERROR", "Give at least one limit.")
    summary = f"{body.type.replace('_', ' ')} for {co.name}: {body.reason}"
    ch = PendingAdminChange(id=uuid7(), company_id=cid, change_type=f"bo.{body.type}", payload_json=p, diff_json={"reason": body.reason}, requested_by=ctx.user_id, status="pending", summary=summary[:300], approvals_json=[], created_by=ctx.user_id)
    db.add(ch)
    await audit(db, ctx, f"bo.{body.type}.requested", "pending_change", ch.id, after={"summary": summary}, company_id=cid)
    return {"change_id": ch.id, "status": "pending"}


@router.get("/changes")
async def changes(status: str | None = "pending", ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(PendingAdminChange, Company.name).join(Company, Company.id == PendingAdminChange.company_id).where(PendingAdminChange.change_type.like("bo.%"))
    if status and status != "all":
        stmt = stmt.where(PendingAdminChange.status == status)
    rows = (await db.execute(stmt.order_by(PendingAdminChange.created_at.desc()).limit(200))).all()
    return {"items": [to_dict(c, exclude={"created_by"}) | {"company": n, "can_decide": c.requested_by != ctx.user_id and c.status == "pending"} for c, n in rows]}


class DecideIn(BaseModel):
    approve: bool
    reason: str | None = Field(default=None, max_length=200)


@router.post("/changes/{chid}/decide")
async def decide_change(chid: str, body: DecideIn, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await db.get(PendingAdminChange, chid)
    if ch is None or not ch.change_type.startswith("bo."):
        raise AppError("NOT_FOUND", "Change not found.")
    if ch.status != "pending":
        raise AppError("ALREADY_ACTIONED", "That change was already decided.")
    if ch.requested_by == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A second member of staff must decide this change.")
    ch.approvals_json = [*ch.approvals_json, {"user_id": ctx.user_id, "approve": body.approve, "reason": body.reason, "at": utcnow().isoformat()}]
    if not body.approve:
        ch.status = "rejected"
        await audit(db, ctx, f"{ch.change_type}.rejected", "pending_change", ch.id, reason=body.reason, company_id=ch.company_id)
        return {"status": "rejected"}
    res = await BO_HANDLERS[ch.change_type[3:]](db, ch.company_id, ch.requested_by, ch.payload_json)
    ch.status = "applied"
    await audit(db, ctx, f"{ch.change_type}.approved", "pending_change", ch.id, after={"summary": ch.summary}, company_id=ch.company_id)
    await alerts.emit(db, "sec.admin_action", ch.company_id, title=f"The bank applied a change to your service: {ch.change_type[3:].replace('_', ' ')}", severity="warning")
    return {"status": "applied", "result": res}


# ===================================================================== support tools (BO-04)
class ViewAs(BaseModel):
    case: str = Field(min_length=3, max_length=40)


@router.post("/clients/{cid}/users/{uid}/view-as")
async def view_as(cid: str, uid: str, body: ViewAs, request: Request, ctx: Ctx = Depends(require_bo("bo.support.impersonate")), db: AsyncSession = Depends(get_db, scope="function")):
    """AUTH-09: a read-only, 30-minute session as the user, tied to a case number. The client is alerted and it is audited."""
    u = await db.get(User, uid)
    if u is None or u.company_id != cid or u.status != "active":
        raise AppError("NOT_FOUND", "Active user not found for that client.")
    sess, _refresh = await auth.create_session(db, u, request, "bo-view-as", {"city": "Back Office", "country": "US"}, False, impersonated_by=ctx.user_id, case=body.case, ttl=timedelta(minutes=30))
    await alerts.emit(db, "sec.impersonation", cid, title=f"Bank support viewed the portal as {u.display_name}", body=f"Case {body.case}. Read-only, 30 minutes.", user_id=u.id)
    await audit(db, ctx, "bo.view_as", "user", u.id, after={"case": body.case}, company_id=cid)
    return {"access_token": auth.access_token(u, sess), "expires_in": 1800, "read_only": True, "user": {"id": u.id, "name": u.display_name}}


@router.post("/clients/{cid}/users/{uid}/unlock")
async def bo_unlock(cid: str, uid: str, ctx: Ctx = Depends(require_bo("bo.support.reset")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await admin.HANDLERS["user_unlock"](db, cid, ctx.user_id, {"user_id": uid})
    await audit(db, ctx, "bo.unlock_user", "user", uid, company_id=cid)
    return r


@router.post("/clients/{cid}/users/{uid}/resend-invitation")
async def resend_invite(cid: str, uid: str, ctx: Ctx = Depends(require_bo("bo.support.reset")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.simulators import notifications

    u = await db.get(User, uid)
    if u is None or u.company_id != cid:
        raise AppError("NOT_FOUND", "User not found.")
    if u.status != "pending_activation":
        raise AppError("INVALID_TRANSITION", "This user has already activated.")
    token = security.new_token(24)
    u.activation_token = security.sha256(token)
    if not u.email:
        raise AppError("VALIDATION_ERROR", "This user has no email address.")
    await notifications.send(db, "email", u.email, f"Your one-time activation link:\nhttp://localhost:5173/activate?token={token}", subject="Activate your eTreasury access", user_id=u.id, company_id=cid)
    await audit(db, ctx, "bo.resend_invitation", "user", uid, company_id=cid)
    return {"sent_to": u.email}


@router.get("/clients/{cid}/users/{uid}/security")
async def user_security(cid: str, uid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Recent sign-ins and devices to help a support agent."""
    u = await db.get(User, uid)
    if u is None or u.company_id != cid:
        raise AppError("NOT_FOUND", "User not found.")
    ev = (await db.scalars(select(LoginEvent).where(LoginEvent.user_id == uid).order_by(LoginEvent.at.desc()).limit(20))).all()
    dev = (await db.scalars(select(Device).where(Device.user_id == uid).order_by(Device.last_seen.desc()).limit(10))).all()
    return {"locked_until": u.locked_until.isoformat() if u.locked_until else None, "failed_attempts": u.failed_attempts, "status": u.status,
            "logins": [{"at": e.at.isoformat(timespec="seconds"), "outcome": e.outcome, "ip": e.ip, "new_device": e.new_device} for e in ev], "devices": [{"label": d.label, "last_seen": d.last_seen.isoformat() if d.last_seen else None, "trusted": d.trusted} for d in dev]}
