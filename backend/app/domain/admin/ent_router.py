"""Fine-grained entitlement endpoints (SPEC_ENHANCEMENTS 6, 11.1 ENTITLE)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, authenticated, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.entitlements import admin as eadm
from app.entitlements import engine
from app.models.ent2 import EntitlementChange, EntitlementTemplate, Grant, RecertCampaign, RecertItem, SodViolation, UserGroup, UserGroupMember
from app.models.identity import User

router = APIRouter(tags=["entitlements"])
me_caps = APIRouter(tags=["me"])


async def _user(db: AsyncSession, ctx: Ctx, user_id: str) -> User:
    u = await db.get(User, user_id)
    if u is None or (u.company_id not in ctx.company_ids):
        raise AppError("NOT_FOUND", "User not found.")
    return u


@me_caps.get("/me/capabilities")
async def my_capabilities(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """ENT-12: compact map of what this user may do (permission -> scope summary and limits). The backend stays the authority."""
    idx = ctx.ent.idx or engine.compile_grants([], ctx.ent.perms)
    caps = engine.capability_map(idx)
    for p in ctx.ent.perms:  # legacy codes too, so the UI can use either vocabulary
        caps.setdefault(p, True)
    caps = {k: v for k, v in caps.items() if not ctx.ent.denied(k)}
    return {"user_id": ctx.user_id, "version": idx.version, "capabilities": caps}


@router.get("/entitlements/permissions")
async def permissions(module: str | None = None, q: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view"))):
    items = [{"code": p.code, "description": p.description, "module": p.module, "action": p.action, "grantable": p.grantable, "sensitive": p.sensitive}
             for p in engine.permission_tree().values() if p.grantable and (not module or p.module == module) and (not q or q.lower() in p.code.lower())]
    return {"items": items[:1500], "total": len(items)}


class CheckBody(BaseModel):
    user_id: str | None = None
    permission: str
    resource: dict = Field(default_factory=dict)
    context: dict = Field(default_factory=dict)


@router.post("/entitlements/check")
async def check(body: CheckBody, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await _user(db, ctx, body.user_id) if body.user_id else ctx.user
    idx = await eadm.user_index(db, u)
    return engine.can(idx, body.permission, body.resource, body.context).as_dict()


@router.post("/entitlements/explain")
async def explain(body: CheckBody, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await _user(db, ctx, body.user_id) if body.user_id else ctx.user
    return await eadm.explain(db, u, body.permission, body.resource, body.context)


class SimBody(BaseModel):
    user_id: str
    items: list[dict]


@router.post("/entitlements/simulate")
async def simulate(body: SimBody, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await eadm.simulate(db, await _user(db, ctx, body.user_id), body.items)


@router.get("/entitlements/who-can")
async def who_can(perm: str, account_id: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"permission": perm, "account_id": account_id, "items": await eadm.who_can(db, ctx.company_id, perm, account_id)}


# ---- grants -----------------------------------------------------------------------------------------------------
class GrantBody(BaseModel):
    subject_type: str = "user"
    subject_id: str
    permission_code: str
    effect: str = Field("allow", pattern="^(allow|deny)$")
    data_scope: dict = Field(default_factory=dict)
    field_scope: dict = Field(default_factory=dict)
    conditions: dict = Field(default_factory=dict)
    obligations: list = Field(default_factory=list)
    valid_from: str | None = None
    valid_to: str | None = None
    reason: str | None = None


@router.get("/grants")
async def list_grants(subject_id: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Grant).where(Grant.company_id.in_(ctx.company_ids))
    if subject_id:
        stmt = stmt.where(Grant.subject_id == subject_id)
    return {"items": [to_dict(g) for g in (await db.scalars(stmt.order_by(Grant.created_at.desc()).limit(500))).all()]}


@router.post("/grants")
async def add_grant(body: GrantBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """ENT-17: grants and denies go through the change basket and a second administrator unless dual administration is off."""
    tree = engine.permission_tree()
    base = body.permission_code[:-2] if body.permission_code.endswith(".*") else body.permission_code
    from app.entitlements.catalog import ALL_PERM_CODES  # legacy codes (roles) are valid grant targets too
    if base not in tree and base not in ALL_PERM_CODES and not any(c.startswith(base + ".") for c in (*tree, *ALL_PERM_CODES)):
        raise AppError("VALIDATION_ERROR", f"Unknown permission: {body.permission_code}")
    if body.effect == "allow":
        meta = tree.get(base)
        if meta and not meta.grantable:
            raise AppError("FORBIDDEN", "This permission cannot be granted by a company administrator.")
        if not ctx.user.can_grant and not ctx.ent.has(base):
            raise AppError("FORBIDDEN", f"You cannot grant '{body.permission_code}' because you do not hold it.")
    target = await _user(db, ctx, body.subject_id) if body.subject_type == "user" else None
    ch = await eadm.create_change(db, ctx, target, [{"op": "add_grant", "grant": body.model_dump()}])
    await eadm.submit_change(db, ctx, ch, body.reason)
    if not ctx.setting("dual_administration", True):
        await eadm.apply_change(db, ctx, ch, ctx.user_id)
    return {"change_id": ch.id, "status": ch.status, "simulate": ch.simulate_json}


@router.delete("/grants/{grant_id}")
async def revoke_grant(grant_id: str, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, Grant, grant_id)
    target = await db.get(User, g.subject_id) if g.subject_type == "user" else None
    ch = await eadm.create_change(db, ctx, target, [{"op": "revoke_grant", "grant_id": grant_id}], f"Revoke {g.permission_code}")
    await eadm.submit_change(db, ctx, ch)
    if not ctx.setting("dual_administration", True):
        await eadm.apply_change(db, ctx, ch, ctx.user_id)
    return {"change_id": ch.id, "status": ch.status}


# ---- change basket ----------------------------------------------------------------------------------------------
class ChangeBody(BaseModel):
    target_user_id: str | None = None
    items: list[dict]
    summary: str | None = None


@router.get("/entitlement-changes")
async def list_changes(status: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(EntitlementChange).where(EntitlementChange.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(EntitlementChange.status == status)
    return {"items": [to_dict(c) for c in (await db.scalars(stmt.order_by(EntitlementChange.created_at.desc()).limit(200))).all()]}


@router.post("/entitlement-changes")
async def create_change(body: ChangeBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    target = await _user(db, ctx, body.target_user_id) if body.target_user_id else None
    return to_dict(await eadm.create_change(db, ctx, target, body.items, body.summary))


@router.post("/entitlement-changes/{cid}/submit")
async def submit_change(cid: str, justification: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await get_scoped(db, ctx, EntitlementChange, cid)
    await eadm.submit_change(db, ctx, ch, justification)
    return to_dict(ch)


class DecideBody(BaseModel):
    reason: str | None = None


@router.post("/entitlement-changes/{cid}/approve")
async def approve_change(cid: str, body: DecideBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await get_scoped(db, ctx, EntitlementChange, cid)
    return to_dict(await eadm.decide_change(db, ctx, ch, True, body.reason))


@router.post("/entitlement-changes/{cid}/reject")
async def reject_change(cid: str, body: DecideBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await get_scoped(db, ctx, EntitlementChange, cid)
    return to_dict(await eadm.decide_change(db, ctx, ch, False, body.reason))


# ---- groups and templates -------------------------------------------------------------------------------------------
class GroupBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = None
    member_ids: list[str] = Field(default_factory=list)


@router.get("/user-groups")
async def list_groups(ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    out = []
    for g in (await db.scalars(select(UserGroup).where(UserGroup.company_id.in_(ctx.company_ids)).order_by(UserGroup.name))).all():
        members = (await db.scalars(select(UserGroupMember.user_id).where(UserGroupMember.group_id == g.id))).all()
        out.append({**to_dict(g), "member_ids": list(members)})
    return {"items": out}


@router.post("/user-groups")
async def create_group(body: GroupBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    g = UserGroup(id=uuid7(), company_id=ctx.company_id, name=body.name, description=body.description, created_by=ctx.user_id)
    db.add(g)
    await db.flush()
    for uid in dict.fromkeys(body.member_ids):
        await _user(db, ctx, uid)
        db.add(UserGroupMember(group_id=g.id, user_id=uid))
    await audit(db, ctx, "ent.group.created", "user_group", g.id, after={"name": g.name, "members": len(body.member_ids)})
    engine.bump_version()
    return to_dict(g)


@router.get("/entitlement-templates")
async def list_templates(ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(EntitlementTemplate).where((EntitlementTemplate.company_id.in_(ctx.company_ids)) | (EntitlementTemplate.company_id.is_(None)),
                                                               EntitlementTemplate.audience == "client").order_by(EntitlementTemplate.name))).all()
    return {"items": [to_dict(t) for t in rows]}


class TemplateBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = None
    grants: list[dict]


@router.post("/entitlement-templates")
async def create_template(body: TemplateBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    t = EntitlementTemplate(id=uuid7(), company_id=ctx.company_id, name=body.name, description=body.description, grants_json=body.grants, created_by=ctx.user_id)
    db.add(t)
    await audit(db, ctx, "ent.template.created", "entitlement_template", t.id, after={"name": t.name})
    return to_dict(t)


@router.post("/entitlement-templates/{tid}/apply")
async def apply_template(tid: str, user_ids: list[str], ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """ENT-22: apply a template to one or many users (one change per user, each simulated and SoD-checked)."""
    t = await db.get(EntitlementTemplate, tid)
    if t is None or (t.company_id and t.company_id not in ctx.company_ids):
        raise AppError("NOT_FOUND")
    out = []
    for uid in user_ids:
        u = await _user(db, ctx, uid)
        ch = await eadm.create_change(db, ctx, u, [{"op": "add_grant", "grant": {**g, "subject_type": "user", "subject_id": uid}} for g in t.grants_json], f"Apply template {t.name} to {u.display_name}")
        out.append({"user_id": uid, "change_id": ch.id, "sod": ch.sod_json})
    return {"items": out}


# ---- SoD and recertification -------------------------------------------------------------------------------------------
@router.get("/sod/violations")
async def sod_violations(status: str | None = None, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(SodViolation, User.display_name).join(User, User.id == SodViolation.user_id).where(SodViolation.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(SodViolation.status == status)
    rows = (await db.execute(stmt.order_by(SodViolation.created_at.desc()).limit(500))).all()
    return {"items": [{**to_dict(v), "user_name": n} for v, n in rows]}


@router.post("/sod/scan")
async def sod_scan(ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"new_violations": await eadm.sod_scan(db, ctx.company_id)}


@router.get("/sod/rules")
async def sod_rules(ctx: Ctx = Depends(require("admin.entitlements.view"))):
    return {"items": [r for r in eadm.sod_rules() if r["audience"] == "client"]}


class CampaignBody(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    due_on: str | None = None


@router.get("/recert-campaigns")
async def list_campaigns(ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(RecertCampaign).where(RecertCampaign.company_id.in_(ctx.company_ids)).order_by(RecertCampaign.created_at.desc()))).all()
    return {"items": [{**to_dict(c), "results": await eadm.campaign_results(db, c.id)} for c in rows]}


@router.post("/recert-campaigns")
async def open_campaign(body: CampaignBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await eadm.open_campaign(db, ctx, body.name, body.due_on)
    return {**to_dict(c), "results": await eadm.campaign_results(db, c.id)}


@router.get("/recert-campaigns/{cid}/items")
async def campaign_items(cid: str, ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, RecertCampaign, cid)
    rows = (await db.execute(select(RecertItem, User.display_name).join(User, User.id == RecertItem.user_id).where(RecertItem.campaign_id == c.id))).all()
    return {"items": [{**to_dict(i), "user_name": n} for i, n in rows]}


class ItemBody(BaseModel):
    decision: str


@router.patch("/recert-items/{iid}")
async def decide_item(iid: str, body: ItemBody, ctx: Ctx = Depends(require("admin.entitlements.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    item = await db.get(RecertItem, iid)
    camp = await db.get(RecertCampaign, item.campaign_id) if item else None
    if item is None or camp is None or camp.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    return to_dict(await eadm.decide_item(db, ctx, item, body.decision))


@router.get("/entitlements/usage")
async def usage(days: int = Query(90, ge=1, le=730), ctx: Ctx = Depends(require("admin.entitlements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ENT-20: rights not used in N days (dormant rights)."""
    from datetime import timedelta

    from app.core.types import utcnow
    from app.models.ent2 import PermissionUsage
    cutoff = utcnow() - timedelta(days=days)
    rows = (await db.execute(select(PermissionUsage, User.display_name).join(User, User.id == PermissionUsage.user_id)
                             .where(User.company_id.in_(ctx.company_ids), PermissionUsage.last_used_at < cutoff).limit(500))).all()
    return {"items": [{"user_id": p.user_id, "user_name": n, "permission": p.permission_code, "last_used_at": p.last_used_at.isoformat()} for p, n in rows]}
