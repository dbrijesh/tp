"""Session intelligence API (SPEC_BANK_ADMIN 3.3). Staff see live sessions with risk scores, end sessions one by one or in bulk, and (in dev) inject signals to demo the response.
The client page posts behaviour features to /auth/session/heartbeat every 30 seconds."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.domain.sam.foundations import staff_scope
from app.models.identity import UserSession
from app.models.session_intel import SessionAction, SessionBulkRequest
from app.session_intel import service as si

router = APIRouter(tags=["sam-sessions"])


def _req(r: SessionBulkRequest) -> dict:
    return {"id": r.id, "scope": r.scope, "params": r.params_json, "count": r.count, "status": r.status, "reason": r.reason, "requested_by": r.requested_by, "approved_by": r.approved_by, "created_at": r.created_at.isoformat()}


async def _session(db: AsyncSession, sid: str) -> UserSession:
    s = await db.get(UserSession, sid)
    if not s:
        raise AppError("NOT_FOUND", "Session not found.")
    return s


# ---- client: the behaviour feed (SAM-169) ----------------------------------------------------------------------------------------------------
@router.post("/auth/session/heartbeat")
async def heartbeat(body: dict = Body(default={}), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Every 30 seconds: typing cadence, pointer entropy, paste on sensitive fields, navigation speed, and the device fingerprint. The answer says whether the session is restricted or was ended, in plain words."""
    sess = await _session(db, ctx.session_id)
    r = await si.heartbeat(db, sess, body.get("features") or {}, body.get("fingerprint"), ctx.ip)
    return {"restricted": r["restricted"], "ended": r["ended"], "notice": r["notice"], "step_up": any(a["action"] == "step_up" for a in r["actions"])}


# ---- staff (SAM-166..168) -------------------------------------------------------------------------------------------------------------------
@router.get("/sam/sessions")
async def live(min_risk: int = 0, ctx: Ctx = Depends(require_bo("bo.sessions.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await si.live(db, staff_scope(ctx), min_risk)}


@router.get("/sam/sessions/bulk")
async def bulk_list(ctx: Ctx = Depends(require_bo("bo.sessions.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_req(r) for r in (await db.scalars(select(SessionBulkRequest).order_by(SessionBulkRequest.created_at.desc()).limit(50))).all()]}


@router.get("/sam/sessions/{sid}")
async def detail(sid: str, ctx: Ctx = Depends(require_bo("bo.sessions.view")), db: AsyncSession = Depends(get_db_read)):
    return await si.detail(db, sid)


@router.post("/sam/sessions/{sid}/terminate")
async def terminate(sid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sessions.terminate")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await si.terminate(db, ctx, await _session(db, sid), body.get("reason", ""), bool(body.get("lock")))
    return {"action": a.action, "notice": a.notice}


@router.post("/sam/sessions/bulk/preview")
async def bulk_preview(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sessions.terminate")), db: AsyncSession = Depends(get_db_read)):
    """SAM-168: how many sessions would end, and five of them, before anything happens."""
    return await si.bulk_preview(db, body.get("scope", ""), body.get("params") or {}, staff_scope(ctx))


@router.post("/sam/sessions/bulk")
async def bulk_create(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sessions.terminate")), db: AsyncSession = Depends(get_db, scope="function")):
    return _req(await si.bulk_request(db, ctx, body.get("scope", ""), body.get("params") or {}, body.get("reason", ""), staff_scope(ctx)))


@router.post("/sam/sessions/bulk/{rid}/approve")
async def bulk_approve(rid: str, ctx: Ctx = Depends(require_bo("bo.sessions.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _req(await si.bulk_approve(db, ctx, rid))


@router.post("/sam/sessions/bulk/{rid}/run")
async def bulk_run(rid: str, ctx: Ctx = Depends(require_bo("bo.sessions.terminate")), db: AsyncSession = Depends(get_db, scope="function")):
    return await si.bulk_run(db, ctx, rid, staff_scope(ctx))


@router.post("/sam/sessions/{sid}/signals")
async def inject(sid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sessions.inject")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-174: dev panel. Inject one signal into a live session and see the policy respond. Off outside dev."""
    if settings.env != "dev":
        raise AppError("NOT_FOUND", "Not available.")
    sig = body.get("signal", "")
    if sig not in si.SIGNALS:
        raise AppError("VALIDATION_ERROR", "Choose one of: " + ", ".join(si.SIGNALS) + ".")
    sess = await _session(db, sid)
    await si.record_signal(db, sess, sig, body.get("value") or {"injected": True}, "injected")
    return await si.evaluate(db, sess)
