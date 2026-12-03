"""Request context, authentication dependency, permission dependency `require(...)`, tenant scoping helpers."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.db import get_db, write_session
from app.core.errors import AppError
from app.core.security import decode_jwt
from app.core.types import utcnow
from app.entitlements import service as ents
from app.entitlements.service import Entitlements
from app.models.identity import Company, User, UserCompanyAccess, UserSession

IDLE_TIMEOUT = timedelta(minutes=15)
ABSOLUTE_TIMEOUT = timedelta(hours=12)
IMPERSONATION_TTL = timedelta(minutes=30)
_touched: dict[str, float] = {}


@dataclass
class Ctx:
    """Request context and TenantContext (SPEC 4.4): repositories take it and add company_id to every query."""
    user: User
    user_id: str
    company_id: str | None
    company_ids: list[str]
    session_id: str
    ip: str | None
    user_agent: str | None
    device_id: str | None
    ent: Entitlements
    impersonated_by: str | None = None
    session_risk: int = 0
    trace_id: str = ""
    company: Company | None = None
    settings: dict = field(default_factory=dict)

    @property
    def actor_type(self) -> str:
        return "bank" if self.user.user_type == "bank" else "client"

    @property
    def is_bank(self) -> bool:
        return self.user.user_type == "bank"

    def has(self, perm: str) -> bool:
        return self.ent.has(perm)

    def need(self, perm: str, account_id: str | None = None) -> None:
        if not ents.can_on_account(self.ent, perm, account_id):
            svc = None
            from app.entitlements.catalog import PERM_SERVICE
            svc = PERM_SERVICE.get(perm)
            if svc and svc not in self.ent.services and not self.is_bank:
                raise AppError("SERVICE_NOT_ENABLED", details={"service": svc, "permission": perm})
            raise AppError("FORBIDDEN", details={"permission": perm, "account_id": account_id})

    def scope(self, col):  # noqa: ANN001
        """Tenant condition for any model's company_id column."""
        return col.in_(self.company_ids)

    def setting(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)


async def _hierarchy_ids(s: AsyncSession, root: str) -> list[str]:
    ids = [root]
    frontier = [root]
    while frontier:
        kids = (await s.scalars(select(Company.id).where(Company.parent_company_id.in_(frontier)))).all()
        frontier = [k for k in kids if k not in ids]
        ids.extend(frontier)
    return ids


async def _touch_session(session_id: str) -> None:
    async with write_session() as s:
        row = await s.get(UserSession, session_id)
        if row:
            row.last_seen_at = utcnow()


async def get_ctx(request: Request, db: AsyncSession = Depends(get_db, scope="function")) -> Ctx:
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else request.query_params.get("access_token")
    if not token:
        raise AppError("UNAUTHENTICATED")
    claims = decode_jwt(token)
    if claims.get("typ") != "access":
        raise AppError("UNAUTHENTICATED")
    sess = await db.get(UserSession, claims["sid"])
    now = utcnow()
    if sess is None or sess.revoked_at is not None or not sess.mfa_passed:
        raise AppError("SESSION_EXPIRED")
    if now - sess.last_seen_at > IDLE_TIMEOUT or now - sess.created_at > ABSOLUTE_TIMEOUT or (sess.expires_at and now > sess.expires_at):
        raise AppError("SESSION_EXPIRED", "You were signed out after a period of inactivity. Sign in again.")
    user = await db.get(User, sess.user_id)
    if user is None or user.status not in ("active",):
        raise AppError("SESSION_EXPIRED")
    ent = await ents.load(db, user)
    company_id = sess.active_company_id or user.company_id
    company_ids: list[str] = []
    company = None
    if company_id:
        company = await db.get(Company, company_id)
        allowed = {user.company_id} if user.company_id else set()
        extra = (await db.scalars(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == user.id))).all()
        allowed |= set(extra)
        if user.user_type == "client" and company_id not in allowed and not sess.impersonated_by:
            # parent-company users may switch into descendants
            if user.company_id and company_id not in await _hierarchy_ids(db, user.company_id):
                raise AppError("FORBIDDEN")
        company_ids = await _hierarchy_ids(db, company_id) if (company and company.parent_company_id is None and user.user_type == "client"
                                                                 and company_id == user.company_id) else [company_id]
    if sess.impersonated_by and request.method not in ("GET", "HEAD", "OPTIONS") and not request.url.path.endswith("/search"):
        raise AppError("FORBIDDEN", "You are viewing as another user. This session is read-only.")
    if request.method not in ("GET", "HEAD", "OPTIONS") and not request.url.path.endswith("/search") and not request.url.path.endswith("/session/heartbeat"):
        from app.session_intel.service import NOTICES, is_restricted  # SAM-172: a restricted session can look but not change anything

        if await is_restricted(db, sess.id):
            raise AppError("FORBIDDEN", NOTICES["restrict"])
    ctx = Ctx(user=user, user_id=user.id, company_id=company_id, company_ids=company_ids, session_id=sess.id,
              ip=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
              device_id=sess.device_id, ent=ent, impersonated_by=sess.impersonated_by, session_risk=sess.risk_score,
              trace_id=getattr(request.state, "trace_id", ""), company=company,
              settings=(company.settings_json if company else {}) or {})
    request.state.ctx = ctx
    # Keep the session alive. Writers update in-transaction; readers throttle a background touch.
    if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path.endswith("/search"):
        last = _touched.get(sess.id, 0)
        loop_time = asyncio.get_running_loop().time()
        if loop_time - last > 20:
            _touched[sess.id] = loop_time
            asyncio.create_task(_touch_session(sess.id))
    else:
        sess.last_seen_at = now
    return ctx


async def build_ctx(s: AsyncSession, user_id: str, company_id: str | None = None) -> Ctx:
    """Rebuild a request context outside an HTTP request (background jobs, exports, schedules, assistant)."""
    user = await s.get(User, user_id)
    if user is None:
        raise AppError("NOT_FOUND")
    cid = company_id or user.company_id
    company = await s.get(Company, cid) if cid else None
    ids = []
    if cid:
        ids = await _hierarchy_ids(s, cid) if (company and company.parent_company_id is None and cid == user.company_id) else [cid]
    ent = await ents.load(s, user)
    return Ctx(user=user, user_id=user.id, company_id=cid, company_ids=ids, session_id="job", ip=None, user_agent="job", device_id=None, ent=ent, company=company,
               settings=(company.settings_json if company else {}) or {})


class Require:
    """Dependency declaring the permission an endpoint needs. A test asserts every router endpoint carries one."""

    def __init__(self, perm: str | None, account_param: str | None = None, bank: bool = False, any_of: list[str] | None = None, allow_bank: bool = False):
        self.allow_bank = allow_bank
        self.perm = perm
        self.account_param = account_param
        self.bank = bank
        self.any_of = any_of

    async def __call__(self, request: Request, ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if self.bank:
            if not ctx.is_bank:
                raise AppError("FORBIDDEN")
        elif ctx.is_bank and not ctx.impersonated_by and not self.allow_bank:
            raise AppError("FORBIDDEN", "Bank staff use the Back Office console.")
        if self.any_of:
            if not any(ctx.has(p) for p in self.any_of):
                raise AppError("FORBIDDEN", details={"permission": self.any_of})
        elif self.perm:
            acct = None
            if self.account_param:
                acct = request.path_params.get(self.account_param) or request.query_params.get(self.account_param)
            ctx.need(self.perm, acct)
        return ctx


def require(perm: str | None = None, account_param: str | None = None, any_of: list[str] | None = None) -> Require:
    """require("payments.wire.initiate", account_param="account_id")"""
    return Require(perm, account_param, False, any_of)


def require_bo(perm: str | None = None) -> Require:
    return Require(perm, None, True)


def authenticated() -> Require:
    """Any signed-in user, client or bank staff (own profile, entitlements, help, catalogues). It grants no business data: those endpoints use require() or require_bo()."""
    return Require(None, allow_bank=True)


# ---- tenant helpers ------------------------------------------------------------------------------------------
async def get_scoped(s: AsyncSession, ctx: Ctx, model, obj_id: str):  # noqa: ANN001
    """Fetch by primary key, only if the row belongs to one of the user's companies."""
    obj = await s.get(model, obj_id)
    if obj is None or (hasattr(obj, "company_id") and obj.company_id not in ctx.company_ids):
        raise AppError("NOT_FOUND")
    return obj


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def bank_today():
    return clock.today()
