"""Alerts centre, subscriptions, contact points, mandatory alerts, guide and delivery log (ALRT-01..08)."""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, require, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as svc
from app.models.comms import Alert, AlertSubscription, AlertType, ContactPoint, NotificationDelivery
from app.models.entitlements import UserRole
from app.models.identity import User
from app.simulators import notifications

router = APIRouter(tags=["alerts"])
CHANNELS = ["in_app", "email", "sms", "push", "voice", "webhook"]


def _alert(a: Alert) -> dict:
    d = to_dict(a, exclude={"dedupe_key"})
    d["read"] = a.read_at is not None
    d["archived"] = a.archived_at is not None
    return d


# =========================================================== centre (ALRT-05)
class AlertQuery(BaseModel):
    types: list[str] = []
    severities: list[str] = []
    state: str = Field(default="all", pattern="^(all|unread|read|archived)$")
    date_from: str | None = None
    date_to: str | None = None
    q: str | None = None
    limit: int = Field(default=50, le=200)
    offset: int = 0


@router.post("/alerts/search")
async def search(body: AlertQuery, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Alert).where(Alert.user_id == ctx.user_id)
    if body.types:
        stmt = stmt.where(Alert.type_code.in_(body.types))
    if body.severities:
        stmt = stmt.where(Alert.severity.in_(body.severities))
    if body.state == "unread":
        stmt = stmt.where(Alert.read_at.is_(None), Alert.archived_at.is_(None))
    elif body.state == "read":
        stmt = stmt.where(Alert.read_at.is_not(None), Alert.archived_at.is_(None))
    elif body.state == "archived":
        stmt = stmt.where(Alert.archived_at.is_not(None))
    else:
        stmt = stmt.where(Alert.archived_at.is_(None))
    if body.date_from:
        stmt = stmt.where(Alert.created_at >= datetime.fromisoformat(body.date_from))
    if body.date_to:
        stmt = stmt.where(Alert.created_at < datetime.fromisoformat(body.date_to) + timedelta(days=1))
    if body.q:
        stmt = stmt.where(Alert.title.ilike(f"%{body.q}%"))
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(Alert.created_at.desc()).limit(body.limit).offset(body.offset))).all()
    types = {t.code: t for t in (await db.scalars(select(AlertType))).all()}
    return {"total": total, "items": [{**_alert(a), "type_name": types[a.type_code].name if a.type_code in types else a.type_code, "category": types[a.type_code].category if a.type_code in types else None} for a in rows]}


@router.get("/alerts/unread-count")
async def unread(ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    n = await db.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None), Alert.archived_at.is_(None)))
    crit = await db.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None), Alert.archived_at.is_(None), Alert.severity == "critical"))
    return {"unread": n or 0, "critical": crit or 0}


class BulkIn(BaseModel):
    ids: list[str] = []
    all: bool = False


@router.post("/alerts/mark-read")
async def mark_read(body: BulkIn, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = update(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None)).values(read_at=utcnow())
    if not body.all:
        stmt = stmt.where(Alert.id.in_(body.ids or ["-"]))
    r = await db.execute(stmt)
    return {"updated": r.rowcount}


@router.post("/alerts/mark-unread")
async def mark_unread(body: BulkIn, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.execute(update(Alert).where(Alert.user_id == ctx.user_id, Alert.id.in_(body.ids or ["-"])).values(read_at=None))
    return {"updated": r.rowcount}


@router.post("/alerts/archive")
async def archive(body: BulkIn, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = update(Alert).where(Alert.user_id == ctx.user_id, Alert.archived_at.is_(None)).values(archived_at=utcnow(), read_at=func.coalesce(Alert.read_at, utcnow()))
    if not body.all:
        stmt = stmt.where(Alert.id.in_(body.ids or ["-"]))
    r = await db.execute(stmt)
    return {"updated": r.rowcount}


@router.post("/alerts/unarchive")
async def unarchive(body: BulkIn, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.execute(update(Alert).where(Alert.user_id == ctx.user_id, Alert.id.in_(body.ids or ["-"])).values(archived_at=None))
    return {"updated": r.rowcount}


@router.get("/alerts/{aid}")
async def get_alert(aid: str, ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    a = await db.get(Alert, aid)
    if a is None or a.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Alert not found.")
    if a.read_at is None:
        a.read_at = utcnow()
    dels = (await db.scalars(select(NotificationDelivery).where(NotificationDelivery.alert_id == aid).order_by(NotificationDelivery.at))).all()
    return {**_alert(a), "deliveries": [{"channel": d.channel, "status": d.status, "error": d.error, "at": d.at.isoformat(), "destination": _mask(d.destination)} for d in dels]}


def _mask(dest: str | None) -> str | None:
    """ALRT-07: the delivery log shows where it went without exposing the full address or number."""
    if not dest:
        return None
    if "@" in dest:
        u, _, d = dest.partition("@")
        return f"{u[:1]}***@{d}"
    if dest.startswith("push:"):
        return dest
    return f"•••{dest[-4:]}" if len(dest) > 4 and dest[-4:].isdigit() else dest


# =========================================================== catalogue & subscriptions (ALRT-01/02/04)
@router.get("/alert-types")
async def catalogue(ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    types = (await db.scalars(select(AlertType).order_by(AlertType.category, AlertType.name))).all()
    subs = {s.alert_type_code: s for s in (await db.scalars(select(AlertSubscription).where(AlertSubscription.user_id == ctx.user_id))).all()}
    out: dict[str, list] = {}
    for t in types:
        s = subs.get(t.code)
        out.setdefault(t.category, []).append({"code": t.code, "name": t.name, "description": t.description, "severity": t.severity, "params_schema": t.params_json, "mandatory": t.mandatory,
                                                "recommended": t.recommended, "academy_lesson": t.academy_lesson,
                                                "subscription": ({"id": s.id, "enabled": s.enabled, "channels": s.channels_json, "params": s.params_json, "quiet_hours": s.quiet_hours_json, "mandatory": s.mandatory} if s else None)})
    return {"categories": [{"category": k, "types": v} for k, v in out.items()], "channels": CHANNELS}


class SubIn(BaseModel):
    enabled: bool = True
    channels: list[str] = ["in_app"]
    params: dict = {}
    quiet_hours: dict | None = None


@router.put("/alert-subscriptions/{code}")
async def set_subscription(code: str, body: SubIn, ctx: Ctx = Depends(require("alerts.subscribe")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await db.get(AlertType, code)
    if t is None:
        raise AppError("NOT_FOUND", "Unknown alert type.")
    bad = [c for c in body.channels if c not in CHANNELS]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown channel {bad[0]}.")
    if not body.channels:
        raise AppError("VALIDATION_ERROR", "Choose at least one delivery method.")
    s = await db.scalar(select(AlertSubscription).where(AlertSubscription.user_id == ctx.user_id, AlertSubscription.alert_type_code == code))
    if (t.mandatory or t.severity == "critical" and t.category == "Security") and not body.enabled:
        raise AppError("VALIDATION_ERROR", "This is a critical security alert and cannot be switched off.")
    if s is not None and s.mandatory and not body.enabled:
        raise AppError("VALIDATION_ERROR", "Your company administrator made this alert mandatory.")
    for k, spec in (t.params_json or {}).items():
        if k in body.params and body.params[k] not in (None, "") and spec.get("type") == "number":
            try:
                float(body.params[k])
            except (TypeError, ValueError):
                raise AppError("VALIDATION_ERROR", f"{spec.get('label', k)} must be a number.") from None
    if body.quiet_hours and (not body.quiet_hours.get("start") or not body.quiet_hours.get("end")):
        raise AppError("VALIDATION_ERROR", "Quiet hours need a start and an end time.")
    if s is None:
        s = AlertSubscription(id=uuid7(), user_id=ctx.user_id, company_id=ctx.company_id, alert_type_code=code, created_by=ctx.user_id)
        db.add(s)
    s.enabled, s.channels_json, s.params_json, s.quiet_hours_json = body.enabled, body.channels, body.params, body.quiet_hours
    await audit(db, ctx, "alerts.subscription_set", "alert_subscription", s.id, after={"type": code, "channels": body.channels, "enabled": body.enabled})
    return {"id": s.id, "enabled": s.enabled, "channels": s.channels_json, "params": s.params_json, "quiet_hours": s.quiet_hours_json, "mandatory": s.mandatory}


class MandatoryIn(BaseModel):
    type_code: str
    role_id: str | None = None  # null = every user
    channels: list[str] = ["in_app", "email"]
    params: dict = {}


@router.post("/admin/mandatory-alerts")
async def make_mandatory(body: MandatoryIn, ctx: Ctx = Depends(require("admin.settings.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """ALRT-04: company admins set mandatory alerts for all users or a role."""
    if await db.get(AlertType, body.type_code) is None:
        raise AppError("NOT_FOUND", "Unknown alert type.")
    q = select(User).where(User.company_id.in_(ctx.company_ids), User.status == "active")
    if body.role_id:
        q = q.join(UserRole, UserRole.user_id == User.id).where(UserRole.role_id == body.role_id)
    users = (await db.scalars(q)).all()
    n = 0
    for u in users:
        s = await db.scalar(select(AlertSubscription).where(AlertSubscription.user_id == u.id, AlertSubscription.alert_type_code == body.type_code))
        if s is None:
            s = AlertSubscription(id=uuid7(), user_id=u.id, company_id=u.company_id, alert_type_code=body.type_code, created_by=ctx.user_id)
            db.add(s)
        s.enabled, s.mandatory = True, True
        s.channels_json = list(dict.fromkeys([*(s.channels_json or []), *body.channels]))
        s.params_json = {**(s.params_json or {}), **body.params}
        n += 1
    await audit(db, ctx, "alerts.mandatory_set", "alert_type", None, after={"type": body.type_code, "users": n, "role": body.role_id})
    return {"users": n}


@router.delete("/admin/mandatory-alerts/{code}")
async def remove_mandatory(code: str, ctx: Ctx = Depends(require("admin.settings.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await db.get(AlertType, code)
    if t is not None and t.mandatory:
        raise AppError("VALIDATION_ERROR", "This alert is mandatory for every company.")
    r = await db.execute(update(AlertSubscription).where(AlertSubscription.company_id.in_(ctx.company_ids), AlertSubscription.alert_type_code == code).values(mandatory=False))
    await audit(db, ctx, "alerts.mandatory_removed", "alert_type", None, after={"type": code})
    return {"updated": r.rowcount}


# =========================================================== guide (ALRT-06)
@router.get("/alert-guide")
async def guide(ctx: Ctx = Depends(require("alerts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    types = (await db.scalars(select(AlertType).order_by(AlertType.category, AlertType.name))).all()
    return {"items": [{"code": t.code, "category": t.category, "name": t.name, "what_triggers_it": t.description, "severity": t.severity, "recommended_setting": t.recommended or "Leave on for the users who act on it.",
                       "can_switch_off": not t.mandatory and not (t.severity == "critical" and t.category == "Security"), "settings": list((t.params_json or {}).keys()), "academy_link": f"/academy/lessons/{t.academy_lesson}" if t.academy_lesson else "/academy/courses/alerts"} for t in types]}


# =========================================================== contact points (ALRT-03)
class ContactIn(BaseModel):
    type: str = Field(pattern="^(email|sms|voice|push|webhook)$")
    value: str = Field(min_length=3, max_length=300)


@router.get("/contact-points")
async def list_contacts(ctx: Ctx = Depends(require("alerts.contacts")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ContactPoint).where(ContactPoint.user_id == ctx.user_id).order_by(ContactPoint.type, ContactPoint.created_at))).all()
    return {"items": [{"id": c.id, "type": c.type, "value": c.value, "verified": c.verified_at is not None, "opted_in": c.opted_in} for c in rows], "profile": {"email": ctx.user.email, "mobile": ctx.user.mobile}}


@router.post("/contact-points")
async def add_contact(body: ContactIn, ctx: Ctx = Depends(require("alerts.contacts")), db: AsyncSession = Depends(get_db, scope="function")):
    """Each contact is verified by a code (shown in /dev/mailbox or /dev/sms-outbox). Adding one alerts the existing contacts."""
    v = body.value.strip()
    if body.type == "email" and not ("@" in v and "." in v.split("@")[-1]):
        raise AppError("VALIDATION_ERROR", "Enter a valid email address.")
    if body.type in ("sms", "voice") and not (v.lstrip("+").replace(" ", "").replace("-", "").isdigit() and 8 <= len(v.lstrip("+").replace(" ", "").replace("-", "")) <= 15):
        raise AppError("VALIDATION_ERROR", "Enter a valid phone number with country code, for example +15551234567.")
    if body.type == "webhook" and not v.startswith(("http://", "https://")):
        raise AppError("VALIDATION_ERROR", "A webhook contact must be an http(s) URL.")
    if await db.scalar(select(ContactPoint.id).where(ContactPoint.user_id == ctx.user_id, ContactPoint.type == body.type, ContactPoint.value == v)):
        raise AppError("CONFLICT", "That contact is already registered.")
    code = f"{random.randint(0, 999999):06d}"
    c = ContactPoint(id=uuid7(), user_id=ctx.user_id, type=body.type, value=v, verify_code=code, opted_in=True, created_by=ctx.user_id)
    db.add(c)
    ch = {"email": "email", "sms": "sms", "voice": "voice"}.get(body.type)
    if ch:
        await notifications.send(db, ch, v, f"Your Demo Bank verification code is {code}", subject="Verify your contact" if ch == "email" else None, user_id=ctx.user_id, company_id=ctx.company_id)
    else:
        c.verified_at = utcnow()
    old = await db.scalar(select(func.count()).select_from(ContactPoint).where(ContactPoint.user_id == ctx.user_id, ContactPoint.type == body.type, ContactPoint.verified_at.is_not(None)))
    if old:
        await svc.emit(db, "sec.contact_changed", ctx.company_id, user_id=ctx.user_id, title=f"A new {body.type} contact was added to your profile",
                       body="If you did not do this, contact your administrator immediately.", severity="critical")
    await audit(db, ctx, "alerts.contact_added", "contact_point", c.id, after={"type": body.type})
    return {"id": c.id, "type": c.type, "value": c.value, "verified": c.verified_at is not None}


class VerifyIn(BaseModel):
    code: str = Field(min_length=4, max_length=8)


@router.post("/contact-points/{cid}/verify")
async def verify_contact(cid: str, body: VerifyIn, ctx: Ctx = Depends(require("alerts.contacts")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(ContactPoint, cid)
    if c is None or c.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Contact not found.")
    if c.verified_at:
        return {"verified": True}
    if c.verify_code != body.code.strip():
        raise AppError("VALIDATION_ERROR", "That code is not right. Check the latest message and try again.")
    c.verified_at, c.verify_code = utcnow(), None
    await audit(db, ctx, "alerts.contact_verified", "contact_point", c.id)
    return {"verified": True}


@router.post("/contact-points/{cid}/resend")
async def resend_code(cid: str, ctx: Ctx = Depends(require("alerts.contacts")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(ContactPoint, cid)
    if c is None or c.user_id != ctx.user_id or c.verified_at:
        raise AppError("NOT_FOUND", "Contact not found.")
    c.verify_code = f"{random.randint(0, 999999):06d}"
    if c.type in ("email", "sms", "voice"):
        await notifications.send(db, c.type, c.value, f"Your Demo Bank verification code is {c.verify_code}", subject="Verify your contact" if c.type == "email" else None, user_id=ctx.user_id, company_id=ctx.company_id)
    return {"sent": True}


@router.delete("/contact-points/{cid}")
async def delete_contact(cid: str, ctx: Ctx = Depends(require("alerts.contacts")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(ContactPoint, cid)
    if c is None or c.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Contact not found.")
    await svc.emit(db, "sec.contact_changed", ctx.company_id, user_id=ctx.user_id, title=f"A {c.type} contact was removed from your profile", body="If you did not do this, contact your administrator.", severity="critical")
    await db.delete(c)
    await audit(db, ctx, "alerts.contact_removed", "contact_point", cid)
    return {"ok": True}


# =========================================================== Back Office delivery log (ALRT-07)
@router.get("/bo/alerts/deliveries")
async def bo_deliveries(status: str | None = None, channel: str | None = None, limit: int = Query(200, le=1000), ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(NotificationDelivery, Alert.title, Alert.type_code, Alert.company_id).join(Alert, Alert.id == NotificationDelivery.alert_id)
    if status:
        stmt = stmt.where(NotificationDelivery.status == status)
    if channel:
        stmt = stmt.where(NotificationDelivery.channel == channel)
    rows = (await db.execute(stmt.order_by(NotificationDelivery.at.desc()).limit(limit))).all()
    return {"items": [{"channel": d.channel, "status": d.status, "error": d.error, "at": d.at.isoformat(), "destination": _mask(d.destination), "alert": t, "type": tc, "company_id": cid} for d, t, tc, cid in rows]}


_ = clock
