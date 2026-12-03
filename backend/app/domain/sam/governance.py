"""SAM governance API (SPEC_ENHANCEMENTS ENT-19, ENT-28, ENT-29, SAM-101): staff access reviews, unmask with reason, break-glass."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.entitlements import admin as eadm
from app.entitlements import governance as gov
from app.models.ent2 import RecertCampaign, RecertItem
from app.models.enh21 import BreakGlass, UnmaskGrant
from app.models.identity import User

router = APIRouter(tags=["sam-governance"])


# ---- staff access reviews ------------------------------------------------------------------------------------------------------------------
class CampaignIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    due_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    dormant_days: int = Field(default=60, ge=1, le=365)


async def _camp(db: AsyncSession, cid: str) -> RecertCampaign:
    c = await db.get(RecertCampaign, cid)
    if c is None or c.audience != "bank":
        raise AppError("NOT_FOUND", "Access review not found.")
    return c


@router.get("/sam/access-reviews")
async def reviews(ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(RecertCampaign).where(RecertCampaign.audience == "bank").order_by(RecertCampaign.created_at.desc()))).all()
    return {"items": [{**to_dict(c), "results": await eadm.campaign_results(db, c.id)} for c in rows]}


@router.post("/sam/access-reviews")
async def open_review(body: CampaignIn, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await gov.open_staff_campaign(db, ctx, body.name, body.due_on, body.dormant_days)
    return {**to_dict(c), "results": await eadm.campaign_results(db, c.id)}


@router.get("/sam/access-reviews/{cid}/items")
async def review_items(cid: str, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await _camp(db, cid)
    rows = (await db.execute(select(RecertItem, User.display_name).join(User, User.id == RecertItem.user_id).where(RecertItem.campaign_id == c.id)
                             .order_by(RecertItem.risk_flag.is_(None), User.display_name))).all()
    return {"items": [{**to_dict(i), "user_name": n} for i, n in rows]}


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(certify|revoke)$")


@router.patch("/sam/access-review-items/{iid}")
async def decide(iid: str, body: DecisionIn, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    item = await db.get(RecertItem, iid)
    if item is None:
        raise AppError("NOT_FOUND", "Line not found.")
    await _camp(db, item.campaign_id)
    return to_dict(await gov.decide_staff_item(db, ctx, item, body.decision))


@router.post("/sam/access-reviews/{cid}/escalate")
async def escalate(cid: str, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    await _camp(db, cid)
    return {"escalated": await gov.escalate_overdue(db)}


@router.post("/sam/access-reviews/{cid}/close")
async def close(cid: str, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await gov.close_campaign(db, ctx, await _camp(db, cid))
    return {**to_dict(c), "results": await eadm.campaign_results(db, c.id)}


# ---- unmask --------------------------------------------------------------------------------------------------------------------------------------
class UnmaskIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)
    case_no: str | None = Field(default=None, max_length=40)


@router.post("/sam/accounts/{aid}/unmask")
async def unmask(aid: str, body: UnmaskIn, ctx: Ctx = Depends(require_bo("bo.research.unmask")), db: AsyncSession = Depends(get_db, scope="function")):
    return await gov.unmask_account(db, ctx, aid, body.reason, body.case_no)


@router.get("/sam/accounts/{aid}/number")
async def number(aid: str, ctx: Ctx = Depends(require_bo("bo.clients.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Masked unless this person unmasked it in the last 30 minutes."""
    return await gov.unmasked_value(db, ctx, aid)


@router.get("/sam/unmask-log")
async def unmask_log(ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """R-SAM-19: who looked at what, why, and until when."""
    rows = (await db.scalars(select(UnmaskGrant).order_by(UnmaskGrant.created_at.desc()).limit(200))).all()
    return {"items": [to_dict(r) for r in rows]}


# ---- break-glass ---------------------------------------------------------------------------------------------------------------------------------
class GlassIn(BaseModel):
    reason: str = Field(min_length=10, max_length=300)


@router.post("/sam/break-glass")
async def ask(body: GlassIn, ctx: Ctx = Depends(require_bo()), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await gov.request_break_glass(db, ctx, body.reason))


@router.get("/sam/break-glass")
async def list_glass(ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"items": [to_dict(r) for r in (await db.scalars(select(BreakGlass).order_by(BreakGlass.created_at.desc()).limit(100))).all()]}


async def _bg(db: AsyncSession, gid: str) -> BreakGlass:
    bg = await db.get(BreakGlass, gid)
    if bg is None:
        raise AppError("NOT_FOUND", "Emergency access request not found.")
    return bg


@router.post("/sam/break-glass/{gid}/approve")
async def approve_glass(gid: str, ctx: Ctx = Depends(require_bo("bo.breakglass.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await gov.decide_break_glass(db, ctx, await _bg(db, gid), True))


@router.post("/sam/break-glass/{gid}/reject")
async def reject_glass(gid: str, ctx: Ctx = Depends(require_bo("bo.breakglass.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await gov.decide_break_glass(db, ctx, await _bg(db, gid), False))


@router.post("/sam/break-glass/{gid}/end")
async def end_glass(gid: str, ctx: Ctx = Depends(require_bo()), db: AsyncSession = Depends(get_db, scope="function")):
    bg = await _bg(db, gid)
    if bg.staff_user_id != ctx.user_id and ctx.user.staff_role != "platform_admin":
        raise AppError("FORBIDDEN")
    return to_dict(await gov.end_break_glass(db, ctx, bg))


@router.get("/sam/break-glass/{gid}/activity")
async def glass_activity(gid: str, ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """What the person did under emergency access, for the review."""
    bg = await _bg(db, gid)
    return {"break_glass": to_dict(bg), "activity": await gov.break_glass_activity(db, bg)}
