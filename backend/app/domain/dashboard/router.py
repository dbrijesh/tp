"""Dashboards, widgets, treasury monitor (DASH-01..07). SPEC 9.1: CRUD /dashboards, /dashboards/{id}/widgets, GET /widgets/{type}/data."""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, delete, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.http import conv, to_dict
from app.core.types import from_minor, uuid7
from app.domain.accounts import service as asvc
from app.domain.dashboard import templates, widgets
from app.models.accounts import Account, Transaction
from app.models.entitlements import Role, UserRole
from app.models.identity import User
from app.models.ops import PPException
from app.models.payments import Payment
from app.simulators import core_banking
from app.simulators.fx import rates
from app.models.platform import Dashboard, DashboardWidget

router = APIRouter(tags=["dashboard"])


async def _roles(s: AsyncSession, user_id: str) -> list[str]:
    return list((await s.scalars(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id))).all())


def _dash(d: Dashboard, ws: list[DashboardWidget], owner: str | None = None) -> dict:
    return {**to_dict(d), "owner_name": owner, "read_only": bool(d.shared_from),
            "widgets": [{"id": w.id, "widget_type": w.widget_type, "settings": w.settings_json, "position": w.position_json} for w in ws]}


async def ensure_default(s: AsyncSession, ctx: Ctx) -> None:
    """DASH-06: each user gets a role-based default dashboard the first time they open the app."""
    have = await s.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.owner_user_id == ctx.user_id))
    if have:
        return
    name, tpl = templates.template_for(await _roles(s, ctx.user_id))
    d = Dashboard(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, name=f"{name} overview", is_default=True, created_by=ctx.user_id)
    s.add(d)
    for t in tpl:
        if t["widget_type"] in widgets.WIDGETS and (widgets.WIDGETS[t["widget_type"]][0] is None or ctx.has(widgets.WIDGETS[t["widget_type"]][0])):
            s.add(DashboardWidget(id=uuid7(), dashboard_id=d.id, widget_type=t["widget_type"], settings_json=t["settings"], position_json=t["position"]))
    await s.flush()


@router.get("/widget-types")
async def widget_types(ctx: Ctx = Depends(require("dashboard.view"))):
    """Widget gallery: each widget with the permission it needs and whether the user holds it."""
    return {"items": [{"key": k, "label": l, "available": (widgets.WIDGETS[k][0] is None or ctx.has(widgets.WIDGETS[k][0])), "permission": widgets.WIDGETS[k][0]}
                      for k, l in R.WIDGET_TYPES if k in widgets.WIDGETS]}


@router.get("/dashboards")
async def list_dashboards(ctx: Ctx = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    await ensure_default(db, ctx)
    rows = (await db.scalars(select(Dashboard).where(Dashboard.owner_user_id == ctx.user_id).order_by(Dashboard.is_default.desc(), Dashboard.name))).all()
    ws = (await db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id.in_([r.id for r in rows])))).all()
    by: dict[str, list] = {}
    for w in ws:
        by.setdefault(w.dashboard_id, []).append(w)
    return {"items": [_dash(d, by.get(d.id, [])) for d in rows]}


class DashIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    is_default: bool = False
    template: str | None = None
    copy_from: str | None = None


@router.post("/dashboards")
async def create_dashboard(body: DashIn, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """DASH-01: create several dashboards, name them, set one as default."""
    d = Dashboard(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, name=body.name, is_default=False, created_by=ctx.user_id)
    db.add(d)
    await db.flush()
    src: list[dict] = []
    if body.copy_from:
        o = await db.get(Dashboard, body.copy_from)
        if o and (o.owner_user_id == ctx.user_id):
            src = [{"widget_type": w.widget_type, "settings": w.settings_json, "position": w.position_json}
                   for w in (await db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id == o.id))).all()]
    elif body.template and body.template in templates.TEMPLATES:
        src = templates.TEMPLATES[body.template]
    for t in src:
        db.add(DashboardWidget(id=uuid7(), dashboard_id=d.id, widget_type=t["widget_type"], settings_json=t["settings"], position_json=t["position"]))
    if body.is_default:
        await db.execute(Dashboard.__table__.update().where(Dashboard.owner_user_id == ctx.user_id).values(is_default=False))
        d.is_default = True
    return {"id": d.id, "name": d.name}


class DashPatch(BaseModel):
    name: str | None = None
    is_default: bool | None = None


async def _own(db: AsyncSession, ctx: Ctx, did: str) -> Dashboard:
    d = await db.get(Dashboard, did)
    if d is None or d.owner_user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    return d


@router.patch("/dashboards/{did}")
async def patch_dashboard(did: str, body: DashPatch, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await _own(db, ctx, did)
    if body.name:
        d.name = body.name
    if body.is_default:
        await db.execute(Dashboard.__table__.update().where(Dashboard.owner_user_id == ctx.user_id).values(is_default=False))
        d.is_default = True
    return to_dict(d)


@router.delete("/dashboards/{did}")
async def delete_dashboard(did: str, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await _own(db, ctx, did)
    n = await db.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.owner_user_id == ctx.user_id))
    if n <= 1:
        raise AppError("VALIDATION_ERROR", "Keep at least one dashboard.")
    await db.execute(delete(DashboardWidget).where(DashboardWidget.dashboard_id == d.id))
    await db.delete(d)
    if d.is_default:
        nxt = await db.scalar(select(Dashboard).where(Dashboard.owner_user_id == ctx.user_id, Dashboard.id != d.id).limit(1))
        if nxt:
            nxt.is_default = True
    return {"ok": True}


class WidgetIn(BaseModel):
    id: str | None = None
    widget_type: str
    settings: dict = {}
    position: dict


class LayoutIn(BaseModel):
    widgets: list[WidgetIn]


@router.put("/dashboards/{did}/widgets")
async def save_layout(did: str, body: LayoutIn, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """DASH-02: drag, drop and resize on a 12-column grid; layout saved server-side per user."""
    d = await _own(db, ctx, did)
    if d.shared_from:
        raise AppError("FORBIDDEN", "This is a read-only shared dashboard. Duplicate it to make changes.")
    for w in body.widgets:
        if w.widget_type == "chart_spec":  # a chart an assistant proposed: a declarative spec, checked before it is stored
            from app.agents import charts as _charts
            bad = _charts.validate(w.settings)
            if bad:
                raise AppError("VALIDATION_ERROR", bad[0])
        elif w.widget_type not in widgets.WIDGETS:
            raise AppError("VALIDATION_ERROR", f"Unknown widget {w.widget_type}")
        p = w.position
        if not (0 <= int(p.get("x", 0)) < 12 and 1 <= int(p.get("w", 1)) <= 12 and int(p.get("x", 0)) + int(p.get("w", 1)) <= 12):
            raise AppError("VALIDATION_ERROR", "Widgets must fit the 12-column grid.")
    await db.execute(delete(DashboardWidget).where(DashboardWidget.dashboard_id == d.id))
    out = []
    for w in body.widgets:
        row = DashboardWidget(id=w.id or uuid7(), dashboard_id=d.id, widget_type=w.widget_type, settings_json=w.settings, position_json=w.position)
        db.add(row)
        out.append(row)
    d.layout_json = {"saved": True}
    await db.flush()
    return {"widgets": [{"id": r.id, "widget_type": r.widget_type, "settings": r.settings_json, "position": r.position_json} for r in out]}


class ShareIn(BaseModel):
    user_ids: list[str]


@router.post("/dashboards/{did}/share")
async def share_dashboard(did: str, body: ShareIn, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """DASH-01: share with other users in the company as a read-only copy."""
    d = await _own(db, ctx, did)
    ws = (await db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id == d.id))).all()
    users = (await db.scalars(select(User).where(User.id.in_(body.user_ids), User.company_id.in_(ctx.company_ids), User.status == "active"))).all()
    for u in users:
        old = await db.scalar(select(Dashboard).where(Dashboard.owner_user_id == u.id, Dashboard.shared_from == d.id))
        if old:
            await db.execute(delete(DashboardWidget).where(DashboardWidget.dashboard_id == old.id))
            copy = old
        else:
            copy = Dashboard(id=uuid7(), company_id=u.company_id, owner_user_id=u.id, name=f"{d.name} (shared by {ctx.user.display_name})", shared=True, shared_from=d.id, is_default=False)
            db.add(copy)
            await db.flush()
        for w in ws:
            db.add(DashboardWidget(id=uuid7(), dashboard_id=copy.id, widget_type=w.widget_type, settings_json=w.settings_json, position_json=w.position_json))
    d.shared = True
    await audit(db, ctx, "dashboard.shared", "dashboard", d.id, after={"users": len(users)})
    return {"shared_with": len(users)}


@router.get("/company-users")
async def company_users(ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids), User.status == "active", User.id != ctx.user_id).order_by(User.display_name))).all()
    return {"items": [{"id": u.id, "display_name": u.display_name, "login_id": u.login_id} for u in rows]}


@router.get("/widgets/{wtype}/data")
async def widget_data(wtype: str, settings: str | None = Query(None, description="JSON-encoded widget settings"), ctx: Ctx = Depends(require("dashboard.view")),
                      db: AsyncSession = Depends(get_db, scope="function")):
    st = json.loads(settings) if settings else {}
    return await widgets.data(db, ctx, wtype, st)


@router.post("/widgets/refresh")
async def refresh_widgets(ctx: Ctx = Depends(require("accounts.refresh")), db: AsyncSession = Depends(get_db, scope="function")):
    """DASH-07: dashboard refresh re-pulls from the core simulator (note 10)."""
    res = await core_banking.refresh(db, None, ctx.company_ids, generate=False)
    return {"refreshed": len(res), "at": clock.now().isoformat()}


# ------------------------------------------------ treasury monitor (DASH-05) ------------------------------------------------------
@router.get("/monitor")
async def monitor(large_value: int = 250000, ctx: Ctx = Depends(require("monitor.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Full-screen live view: global cash position, movements since opening, large-value stream, exceptions, cut-off clocks."""
    cash = await widgets.cash_position(db, ctx, {})
    today = clock.today().isoformat()
    amt = type_coerce(Transaction.base_amount, BigInteger)
    ids_q = asvc.base_query(ctx, {}).with_only_columns(Account.id)
    mov = (await db.execute(select(Transaction.dc, func.count(), func.sum(amt)).where(Transaction.account_id.in_(ids_q), Transaction.posted_date == today,
                                                                                        Transaction.status.in_(("posted", "float", "returned"))).group_by(Transaction.dc))).all()
    inflow = outflow = Decimal(0)
    n_in = n_out = 0
    for dc, n, tot in mov:
        v = from_minor(tot) or Decimal(0)
        if dc == "C":
            inflow, n_in = v, n
        else:
            outflow, n_out = v, n
    big = (await db.execute(select(Transaction, Account.nickname).join(Account, Account.id == Transaction.account_id).where(
        Transaction.account_id.in_(ids_q), Transaction.posted_date >= (clock.today() - timedelta(days=3)).isoformat(), Transaction.base_amount >= Decimal(large_value),
        Transaction.status.in_(("posted", "float", "pending"))).order_by(Transaction.posted_at.desc()).limit(25))).all()
    pp = await db.scalar(select(func.count()).select_from(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open"))
    held = await db.scalar(select(func.count()).select_from(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status == "ON_HOLD"))
    pend_app = await db.scalar(select(func.count()).select_from(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status == "PENDING_APPROVAL"))
    overdrawn = (await asvc.search(db, ctx, {"filters": {"overdrawn": True}, "limit": 1}))["total"]
    cut = await widgets.cutoff_clock(db, ctx, {})
    return conv({"as_of": clock.now().isoformat(), "business_date": today, "cash": cash, "movements": {"inflow": inflow, "outflow": outflow, "net": inflow - outflow,
                                                                                                         "inflow_count": n_in, "outflow_count": n_out},
                 "large_value": [{"id": t.id, "at": t.posted_at, "account": nick, "dc": t.dc, "amount": t.amount, "currency": t.currency, "description": t.description,
                                  "counterparty": t.counterparty_name, "status": t.status, "base_amount": t.base_amount} for t, nick in big],
                 "exceptions": {"positive_pay_open": pp or 0, "held_payments": held or 0, "pending_approvals": pend_app or 0, "overdrawn_accounts": overdrawn},
                 "cutoffs": cut["items"], "fx": [{"pair": p, "rate": rates.rate(*p.split("/"))} for p in ("EUR/USD", "GBP/USD", "USD/JPY")], "large_value_threshold": large_value})


_ = (calendars,)
