"""Open API for clients under /open/* (INT-02): OAuth2 client credentials with scopes, per-client rate limiting and IP allow-list.
Requests run as the user who created the API client, so tenant isolation and entitlements still apply."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, build_ctx
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow
from app.domain.accounts import service as asvc
from app.domain.payments import service as pay
from app.domain.payments import search as psearch
from app.domain.pospay import router as pp
from app.domain.transactions import service as tsvc
from app.models.payments import Payment
from app.models.platform import ApiClient

router = APIRouter(prefix="/open", tags=["open-api"])
TOKEN_TTL = timedelta(minutes=30)
_hits: dict[str, deque] = defaultdict(deque)


def _rate_check(client: ApiClient) -> None:
    now = time.monotonic()
    q = _hits[client.id]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= client.rate_limit_per_min:
        raise AppError("RATE_LIMITED", f"Rate limit of {client.rate_limit_per_min} requests per minute reached.", {"retry_after": int(60 - (now - q[0])) + 1})
    q.append(now)


@router.post("/oauth/token")
async def token(request: Request, grant_type: str = Form(...), client_id: str = Form(...), client_secret: str = Form(...), scope: str = Form(""), db: AsyncSession = Depends(get_db, scope="function")):
    """OAuth2 client credentials. Scopes requested must be a subset of the scopes granted to the client."""
    if grant_type != "client_credentials":
        raise AppError("VALIDATION_ERROR", "Only grant_type=client_credentials is supported.")
    c = await db.scalar(select(ApiClient).where(ApiClient.client_id == client_id))
    if c is None or c.status != "active" or security.sha256(client_secret) != c.secret_hash:
        raise AppError("UNAUTHENTICATED", "Invalid client credentials.")
    ip = request.client.host if request.client else None
    if c.ip_allow_json and ip not in c.ip_allow_json:
        raise AppError("FORBIDDEN", "This address is not on the client's allow-list.")
    want = [x for x in scope.split() if x] or list(c.scopes_json)
    bad = [x for x in want if x not in c.scopes_json]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Scope {bad[0]} is not granted to this client.")
    c.last_used_at = utcnow()
    return {"access_token": security.make_jwt({"typ": "client", "cid": c.id, "scopes": want}, TOKEN_TTL), "token_type": "Bearer", "expires_in": int(TOKEN_TTL.total_seconds()), "scope": " ".join(want)}


class Principal:
    def __init__(self, client: ApiClient, scopes: list[str], ctx: Ctx) -> None:
        self.client, self.scopes, self.ctx = client, scopes, ctx


def scoped(scope: str):  # noqa: ANN201
    async def dep(request: Request, db: AsyncSession = Depends(get_db, scope="function")) -> Principal:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise AppError("UNAUTHENTICATED")
        claims = security.decode_jwt(auth[7:])
        if claims.get("typ") != "client":
            raise AppError("UNAUTHENTICATED")
        c = await db.get(ApiClient, claims["cid"])
        if c is None or c.status != "active":
            raise AppError("UNAUTHENTICATED", "This client is no longer active.")
        if c.ip_allow_json and request.client and request.client.host not in c.ip_allow_json:
            raise AppError("FORBIDDEN", "This address is not on the client's allow-list.")
        if scope not in claims.get("scopes", []):
            raise AppError("FORBIDDEN", f"This token does not have the {scope} scope.", {"required_scope": scope})
        _rate_check(c)
        c.last_used_at = utcnow()
        ctx = await build_ctx(db, c.created_by, c.company_id)
        ctx.ip = request.client.host if request.client else None
        return Principal(c, claims["scopes"], ctx)
    return dep


@router.get("/balances")
async def balances(p: Principal = Depends(scoped("balances.read")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("accounts.view")
    res = await asvc.search(db, p.ctx, {"filters": {"statuses": ["open"]}, "limit": 500, "balance_columns": ["current_ledger", "current_available", "opening_available", "collected"]})
    return {"items": [{"account_id": a["id"], "name": a.get("nickname"), "number_masked": a.get("number_masked"), "currency": a["currency"], "balances": a["balances"]} for a in res["items"]]}


class TxnQ(BaseModel):
    account_ids: list[str] = []
    date_from: str | None = None
    date_to: str | None = None
    limit: int = 200
    cursor: str | None = None


@router.post("/transactions/search")
async def transactions(body: TxnQ, p: Principal = Depends(scoped("transactions.read")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("transactions.view")
    f: dict = {}
    if body.account_ids:
        f["account_ids"] = body.account_ids
    if body.date_from or body.date_to:
        f["date"] = {k: v for k, v in (("from", body.date_from), ("to", body.date_to)) if v}
    return await tsvc.search(db, p.ctx, {"filters": f, "limit": min(body.limit, 500), "cursor": body.cursor})


class PayIn(BaseModel):
    rail: str
    payment_type: str
    payment_subtype: str
    debit_account_id: str
    payee_id: str | None = None
    amount: str
    currency: str | None = None
    value_date: str | None = None
    remittance_text: str | None = None
    customer_reference: str | None = None
    submit: bool = True


@router.post("/payments")
async def create_payment(body: PayIn, p: Principal = Depends(scoped("payments.write")), db: AsyncSession = Depends(get_db, scope="function")):
    """Creates the payment and submits it into the same approval workflow as the portal."""
    p.ctx.need("payments.view")
    data = body.model_dump(exclude_none=True, exclude={"submit"})
    pm, warns = await pay.create(db, p.ctx, data)
    pm.api_client = p.client.client_id
    if body.submit:
        await pay.submit(db, p.ctx, pm, None, None)
    await audit(db, p.ctx, "open_api.payment_created", "payment", pm.id, after={"client": p.client.client_id, "reference": pm.reference})
    return {"id": pm.id, "reference": pm.reference, "status": pm.status, "warnings": warns}


@router.get("/payments/{pid}")
async def get_payment(pid: str, p: Principal = Depends(scoped("payments.read")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("payments.view")
    pm = await db.get(Payment, pid)
    if pm is None or pm.company_id not in p.ctx.company_ids:
        raise AppError("NOT_FOUND", "Payment not found.")
    return {"id": pm.id, "reference": pm.reference, "status": pm.status, "status_reason": pm.status_reason, "amount": format(pm.amount, "f"), "currency": pm.currency, "value_date": pm.value_date, "rail": pm.rail,
            "uetr": pm.uetr, "return_code": pm.return_code}


@router.post("/payments/search")
async def search_payments(body: dict, p: Principal = Depends(scoped("payments.read")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("payments.view")
    return await psearch.search(db, p.ctx, {"filters": body.get("filters", {}), "limit": min(int(body.get("limit", 100)), 500), "cursor": body.get("cursor")})


@router.post("/positive-pay/issues")
async def issues(body: list[pp.IssueIn], p: Principal = Depends(scoped("positive_pay.write")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("pospay.issue")
    return await pp.create_issues(body, p.ctx, db)


@router.get("/positive-pay/exceptions")
async def exceptions(p: Principal = Depends(scoped("positive_pay.read")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("pospay.view")
    return await pp.list_exceptions(status="open", kind=None, review=None, account_id=None, date_from=None, date_to=None, due_today=False, limit=200, offset=0, ctx=p.ctx, db=db)


@router.post("/positive-pay/decisions")
async def decisions(body: pp.DecideIn, request: Request, p: Principal = Depends(scoped("positive_pay.write")), db: AsyncSession = Depends(get_db, scope="function")):
    p.ctx.need("pospay.decision")
    return await pp.decide_exceptions(body, request, p.ctx, db)


_ = to_dict
