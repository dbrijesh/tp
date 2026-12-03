"""Dev-only tools (SPEC 9.1 DEV): token viewer, mailbox, SMS outbox, webhook echo, simulator control. Only when ENV=dev."""
from __future__ import annotations

import importlib
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.config import settings
from app.core.db import get_db
from app.domain.integrations.webhooks import ECHO_LOG
from app.models.comms import DevOutbox
from app.models.identity import Company, MfaFactor, User


def dev_only() -> None:
    if settings.env != "dev":
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/dev", tags=["dev"], dependencies=[Depends(dev_only)])


@router.get("/token-viewer")
async def token_viewer(q: str | None = None, db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated hardware token: current 6-digit code per user (AUTH-02). Off when MFA is not required."""
    if not settings.mfa_required:
        raise HTTPException(status_code=404)
    rows = (await db.execute(select(User, Company.name, Company.short_code).outerjoin(Company, Company.id == User.company_id)
                             .where(User.status.in_(("active", "pending_activation"))).order_by(Company.name, User.login_id))).all()
    out = []
    for u, cname, ccode in rows:
        if q and q.lower() not in f"{u.login_id} {u.display_name} {cname or ''} {ccode or ''}".lower():
            continue
        f = await db.scalar(select(MfaFactor).where(MfaFactor.user_id == u.id, MfaFactor.type.in_(("totp", "hw_token"))).limit(1))
        if not f or not f.secret_enc:
            continue
        secret = security.decrypt(f.secret_enc)
        out.append({"company": cname or "Bank staff", "company_id": ccode, "login_id": u.login_id, "display_name": u.display_name,
                    "code": security.totp_now(secret), "seconds_left": 30 - int(time.time()) % 30})
    return {"items": out}


def _outbox(channels: tuple[str, ...]):  # noqa: ANN202
    async def handler(to: str | None = None, limit: int = 100, db: AsyncSession = Depends(get_db, scope="function")):
        stmt = select(DevOutbox).where(DevOutbox.channel.in_(channels))
        if to:
            stmt = stmt.where(DevOutbox.to_addr.ilike(f"%{to}%"))
        rows = (await db.scalars(stmt.order_by(DevOutbox.at.desc()).limit(limit))).all()
        total = await db.scalar(select(func.count()).select_from(DevOutbox).where(DevOutbox.channel.in_(channels)))
        return {"total": total, "items": [{"id": r.id, "channel": r.channel, "to": r.to_addr, "subject": r.subject, "body": r.body, "at": r.at,
                                           "eml_file": r.eml_file, "alert_id": r.alert_id} for r in rows]}

    return handler


router.add_api_route("/mailbox", _outbox(("email",)), methods=["GET"])
router.add_api_route("/sms-outbox", _outbox(("sms", "push", "voice")), methods=["GET"])


@router.post("/webhook-echo")
async def webhook_echo(request: Request):
    body = (await request.body()).decode()
    ECHO_LOG.appendleft({"at": time.time(), "headers": {k: v for k, v in request.headers.items() if k.lower().startswith("x-")}, "body": body})
    return {"ok": True}


@router.get("/webhook-echo")
async def webhook_echo_list():
    return {"items": list(ECHO_LOG)}


# Simulator control panel is mounted when the simulators package is available (Phase 2+).
try:
    _sim = importlib.import_module("app.simulators.control")
    router.include_router(_sim.router)
except ModuleNotFoundError as e:  # pragma: no cover
    if not (e.name and "app.simulators.control".startswith(e.name)):
        raise
