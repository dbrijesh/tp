"""Client engagement routes (SPEC_BANK_ADMIN 5.1). Staff make, review and watch campaigns; clients see banners and interstitials and tell us what they did with them."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.domain.sam.foundations import staff_scope
from app.engage import service as eg
from app.models.engage32 import Campaign, SavedAudience
from app.models.identity import User

router = APIRouter(tags=["engage"])


class CampaignIn(BaseModel):
    name: str
    purpose: str
    channels: list[str]
    content: dict
    audience: dict | None = None
    placement: list[str] | None = None
    freq: dict | None = None
    priority: int = 50
    goal_metric: str = "click"
    goal_product: str | None = None
    conversion_days: int = 14
    requires_ack: bool = False
    start_at: str | None = None
    end_at: str | None = None


def _out(c: Campaign) -> dict:
    return {"id": c.id, "name": c.name, "purpose": c.purpose, "marketing": eg.is_marketing(c.purpose), "channels": c.channels_json, "content": c.content_json, "audience": c.audience_json, "placement": c.placement_json,
            "freq": c.freq_json, "priority": c.priority, "goal_metric": c.goal_metric, "status": c.status, "revision": c.revision, "requires_ack": c.requires_ack, "start_at": c.start_at.isoformat(), "end_at": c.end_at.isoformat() if c.end_at else None,
            "submitted_by": c.submitted_by, "decided_by": c.decided_by, "decision_note": c.decision_note, "owner_id": c.owner_id}


async def _get(db: AsyncSession, cid: str) -> Campaign:
    c = await db.get(Campaign, cid)
    if c is None:
        raise AppError("NOT_FOUND", "That campaign does not exist.")
    return c


@router.get("/sam/campaigns")
async def campaigns(status: str | None = Query(None), ctx: Ctx = Depends(require_bo("bo.engage.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(Campaign).order_by(Campaign.created_at.desc()).limit(100)
    if status:
        q = q.where(Campaign.status == status)
    return {"items": [_out(c) for c in (await db.scalars(q)).all()], "config": {"purposes": {k: v.get("label") for k, v in eg.cfg()["purposes"].items()}, "channels": eg.cfg()["channels"], "limits": eg.cfg()["limits"],
                                                                                   "variables": eg.cfg()["variables"], "disclaimers": eg.cfg()["disclaimers"]}, "marketing_paused": await eg.marketing_paused(db)}


@router.get("/sam/campaigns/{cid}")
async def campaign(cid: str, ctx: Ctx = Depends(require_bo("bo.engage.view")), db: AsyncSession = Depends(get_db_read)):
    c = await _get(db, cid)
    return {**_out(c), "performance": await eg.performance(db, cid)}


@router.post("/sam/campaigns")
async def create(body: CampaignIn, ctx: Ctx = Depends(require_bo("bo.engage.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await eg.create(db, ctx, body.model_dump())
    return _out(c)


@router.put("/sam/campaigns/{cid}")
async def edit(cid: str, body: CampaignIn, ctx: Ctx = Depends(require_bo("bo.engage.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return _out(await eg.update(db, ctx, await _get(db, cid), {**body.model_dump(), "end_at": body.end_at}))


class AudienceIn(BaseModel):
    audience: dict


@router.post("/sam/campaigns/audience/preview")
async def preview(body: AudienceIn, ctx: Ctx = Depends(require_bo("bo.engage.view")), db: AsyncSession = Depends(get_db_read)):
    return await eg.preview(db, body.audience, staff_scope(ctx))


@router.post("/sam/campaigns/{cid}/submit")
async def submit(cid: str, ctx: Ctx = Depends(require_bo("bo.engage.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return _out(await eg.submit(db, ctx, await _get(db, cid)))


class DecideIn(BaseModel):
    approve: bool
    note: str | None = None


@router.post("/sam/campaigns/{cid}/decision")
async def decide(cid: str, body: DecideIn, ctx: Ctx = Depends(require_bo("bo.engage.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await _get(db, cid)
    out = _out(await eg.decide(db, ctx, c, body.approve, body.note))
    out["review"] = {"audience": await eg.preview(db, c.audience_json, staff_scope(ctx)), "renderings": c.content_json}
    return out


@router.post("/sam/campaigns/{cid}/{action}")
async def state(cid: str, action: str, ctx: Ctx = Depends(require_bo("bo.engage.kill")), db: AsyncSession = Depends(get_db, scope="function")):
    if action not in ("pause", "resume"):
        raise AppError("NOT_FOUND", "That is not something you can do to a campaign.")
    return _out(await eg.set_state(db, ctx, await _get(db, cid), action))


class KillIn(BaseModel):
    on: bool
    reason: str


@router.post("/sam/marketing/pause")
async def kill(body: KillIn, ctx: Ctx = Depends(require_bo("bo.engage.kill")), db: AsyncSession = Depends(get_db, scope="function")):
    return await eg.kill_marketing(db, ctx, body.on, body.reason)


@router.post("/sam/engage/run")
async def run_now(ctx: Ctx = Depends(require_bo("bo.engage.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await eg.run(db)


class SavedIn(BaseModel):
    name: str
    audience: dict


@router.get("/sam/audiences")
async def audiences(ctx: Ctx = Depends(require_bo("bo.engage.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [{"id": a.id, "name": a.name, "rules": a.rules_json} for a in (await db.scalars(select(SavedAudience).order_by(SavedAudience.name))).all()]}


@router.post("/sam/audiences")
async def save_audience(body: SavedIn, ctx: Ctx = Depends(require_bo("bo.engage.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if not body.name.strip():
        raise AppError("VALIDATION_ERROR", "Give the audience a name.")
    if await db.scalar(select(SavedAudience.id).where(SavedAudience.name == body.name.strip())):
        raise AppError("CONFLICT", "An audience with that name exists.")
    await eg.preview(db, body.audience, staff_scope(ctx))  # validates the rules
    a = SavedAudience(name=body.name.strip(), rules_json=body.audience, owner_id=ctx.user_id)
    db.add(a)
    await db.flush()
    return {"id": a.id}


# ---- the portal -----------------------------------------------------------------------------------------------------
@router.get("/engage/active")
async def active(screen: str | None = Query(None), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    if ctx.is_bank:
        return {"items": []}
    return {"items": await eg.active_for(db, await db.get(User, ctx.user_id), screen)}


class EventIn(BaseModel):
    kind: str
    channel: str | None = None
    screen: str | None = None


@router.post("/engage/{cid}/event")
async def event(cid: str, body: EventIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    if ctx.is_bank:
        raise AppError("FORBIDDEN", "Only portal users can answer a campaign.")
    await eg.record_event(db, await db.get(User, ctx.user_id), cid, body.kind, body.channel, body.screen)
    return {"ok": True}
