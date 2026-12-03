"""Enterprise hierarchy API (SPEC_BANK_ADMIN 3.4). Changes that remove access are previewed, approved by a second person, then run as one job with a certificate."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.hierarchy import service as hs
from app.models.hierarchy import HierarchyChange, HierarchyNode

router = APIRouter(tags=["sam-hierarchy"])


def _change(c: HierarchyChange) -> dict:
    return {"id": c.id, "kind": c.kind, "node_id": c.node_id, "target_parent_id": c.target_parent_id, "status": c.status, "effective_on": c.effective_on, "plan": c.plan_json,
            "certificate": c.certificate_json, "requested_by": c.requested_by, "approved_by": c.approved_by, "reason": c.reason, "created_at": c.created_at.isoformat()}


@router.get("/sam/hierarchy/tree")
async def tree(root: str | None = None, ctx: Ctx = Depends(require_bo("bo.hierarchy.view")), db: AsyncSession = Depends(get_db_read)):
    return {"roots": await hs.tree(db, root)}


@router.get("/sam/hierarchy/nodes/{nid}")
async def node(nid: str, ctx: Ctx = Depends(require_bo("bo.hierarchy.view")), db: AsyncSession = Depends(get_db_read)):
    n = await db.get(HierarchyNode, nid)
    if not n:
        raise AppError("NOT_FOUND", "Node not found.")
    return {**hs._brief(n), "path": [hs._brief(a) for a in reversed(await hs.ancestors(db, nid))], "settings": await hs.settings_view(db, nid), "impact": await hs.impact(db, nid)}


@router.post("/sam/hierarchy/sync")
async def sync(ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"created": await hs.sync_from_companies(db)}


@router.post("/sam/hierarchy/nodes")
async def create_node(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    n = await hs.create_node(db, ctx, body.get("name", ""), body.get("type", ""), body.get("parent_id"), body.get("company_id"))
    return hs._brief(n)


@router.put("/sam/hierarchy/nodes/{nid}/settings")
async def set_setting(nid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Set a value at this node. Lower nodes inherit it. The nearest node above decides how far this node may differ (locked, tighten, loosen up to a bound)."""
    try:
        v = float(body.get("value"))
    except (TypeError, ValueError):
        raise AppError("VALIDATION_ERROR", "The value must be a number.") from None
    return await hs.set_setting(db, ctx, nid, body.get("key", ""), v, body.get("mode", "free"), body.get("bound"), body.get("stricter", "lower"), body.get("reason"))


@router.get("/sam/hierarchy/changes")
async def changes(ctx: Ctx = Depends(require_bo("bo.hierarchy.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_change(c) for c in (await db.scalars(select(HierarchyChange).order_by(HierarchyChange.created_at.desc()).limit(100))).all()]}


@router.post("/sam/hierarchy/changes")
async def propose(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return _change(await hs.propose(db, ctx, body.get("kind", ""), body.get("node_id", ""), body.get("target_parent_id"), body.get("effective_on"), body.get("reason")))


@router.post("/sam/hierarchy/changes/{cid}/approve")
async def approve(cid: str, ctx: Ctx = Depends(require_bo("bo.hierarchy.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _change(await hs.approve(db, ctx, cid))


@router.post("/sam/hierarchy/changes/{cid}/run")
async def run(cid: str, ctx: Ctx = Depends(require_bo("bo.hierarchy.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _change(await hs.execute(db, ctx, cid))


@router.post("/sam/hierarchy/dormancy/run")
async def dormancy(body: dict = Body(default={}), ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """BJ-37 on demand."""
    ids = await hs.mark_dormant(db, ctx, int(body.get("days") or 180))
    return {"dormant": len(ids), "ids": ids}


@router.post("/sam/hierarchy/nodes/{nid}/reactivate")
async def reactivate(nid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.hierarchy.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return hs._brief(await hs.reactivate(db, ctx, nid, body.get("reason", "")))


@router.post("/sam/hierarchy/import")
async def import_csv(body: dict = Body(...), commit: bool = False, ctx: Ctx = Depends(require_bo("bo.hierarchy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Validate a CSV (name, type, parent) and show what it would create. Add ?commit=true to create it."""
    return await hs.import_csv(db, ctx, body.get("csv", ""), commit)
