"""Back Office: platform configuration (BO-07, BO-19, BO-20), system health (BO-21) and global audit search (BO-22)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit, verify_chain
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.events import manager
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.models.accounts import Account
from app.models.identity import Bank, Company, User
from app.models.payments import BankDirectory, FeeSchedule
from app.models.platform import AuditEvent, BusinessCalendar, Cutoff, FileExchangeItem, Holiday, Job, ReferenceCode

router = APIRouter(prefix="/bo", tags=["backoffice-platform"])
D = Decimal


# ===================================================================== cut-offs, calendars (BO-07)
@router.get("/config/cutoffs")
async def cutoffs(ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Cutoff).order_by(Cutoff.rail, Cutoff.product))).all()
    return {"items": [to_dict(c) for c in rows], "calendars": [c.code for c in (await db.scalars(select(BusinessCalendar))).all()]}


class CutoffIn(BaseModel):
    rail: str = Field(min_length=2, max_length=24)
    product: str = "*"
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    tz: str = "America/New_York"
    calendar_code: str = "USD-FED"
    label: str | None = None


@router.put("/config/cutoffs")
async def set_cutoff(body: CutoffIn, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    from zoneinfo import ZoneInfo

    try:
        ZoneInfo(body.tz)
    except Exception:  # noqa: BLE001
        raise AppError("VALIDATION_ERROR", "Unknown time zone.") from None
    if await db.get(BusinessCalendar, body.calendar_code) is None:
        raise AppError("VALIDATION_ERROR", "Unknown business calendar.")
    row = await db.scalar(select(Cutoff).where(Cutoff.rail == body.rail, Cutoff.product == body.product))
    before = to_dict(row) if row else None
    if row is None:
        row = Cutoff(id=uuid7(), rail=body.rail, product=body.product, time=body.time, tz=body.tz, calendar_code=body.calendar_code, label=body.label)
        db.add(row)
    else:
        row.time, row.tz, row.calendar_code = body.time, body.tz, body.calendar_code
        row.label = body.label or row.label
    await db.flush()
    await calendars.load(db)
    await audit(db, ctx, "bo.cutoff_set", "cutoff", row.id, before=before, after=body.model_dump())
    return to_dict(row)


@router.get("/config/calendars/{code}/holidays")
async def holidays(code: str, year: int | None = None, ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Holiday).where(Holiday.calendar_code == code)
    if year:
        stmt = stmt.where(Holiday.date >= f"{year}-01-01", Holiday.date <= f"{year}-12-31")
    return {"items": [{"date": h.date, "name": h.name} for h in (await db.scalars(stmt.order_by(Holiday.date))).all()]}


class HolidayIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    name: str = Field(min_length=2, max_length=80)


@router.post("/config/calendars/{code}/holidays")
async def add_holiday(code: str, body: HolidayIn, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        datetime.strptime(body.date, "%Y-%m-%d")
    except ValueError:
        raise AppError("VALIDATION_ERROR", "That is not a real date.") from None
    if await db.get(BusinessCalendar, code) is None:
        raise AppError("NOT_FOUND", "Calendar not found.")
    if await db.get(Holiday, (code, body.date)):
        raise AppError("CONFLICT", "That holiday exists.")
    db.add(Holiday(calendar_code=code, date=body.date, name=body.name))
    await db.flush()
    await calendars.load(db)
    await audit(db, ctx, "bo.holiday_added", "holiday", None, after={"calendar": code, **body.model_dump()})
    return {"ok": True}


@router.delete("/config/calendars/{code}/holidays/{date}")
async def del_holiday(code: str, date: str, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    h = await db.get(Holiday, (code, date))
    if h is None:
        raise AppError("NOT_FOUND", "Holiday not found.")
    await db.delete(h)
    await db.flush()
    await calendars.load(db)
    await audit(db, ctx, "bo.holiday_removed", "holiday", None, after={"calendar": code, "date": date})
    return {"ok": True}


# ===================================================================== fees, FX spreads, network limits (BO-07)
@router.get("/config/fees")
async def fees(tier: str | None = None, ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FeeSchedule)
    if tier:
        stmt = stmt.where(FeeSchedule.tier == tier)
    return {"items": [to_dict(f) for f in (await db.scalars(stmt.order_by(FeeSchedule.rail, FeeSchedule.tier))).all()]}


class FeeIn(BaseModel):
    fee: str


@router.put("/config/fees/{fid}")
async def set_fee(fid: str, body: FeeIn, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    f = await db.get(FeeSchedule, fid)
    if f is None:
        raise AppError("NOT_FOUND", "Fee not found.")
    try:
        v = D(body.fee)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a fee amount.") from None
    if v < 0 or v > 1000:
        raise AppError("VALIDATION_ERROR", "A fee must be between 0 and 1,000.")
    before = f.fee
    f.fee = v
    await audit(db, ctx, "bo.fee_changed", "fee_schedule", f.id, before={"fee": str(before)}, after={"fee": str(v), "rail": f.rail, "tier": f.tier})
    return to_dict(f)


async def _cfg_get(db: AsyncSession, name: str) -> dict:
    rows = (await db.scalars(select(ReferenceCode).where(ReferenceCode.kind == "config", ReferenceCode.code.like(f"{name}:%")))).all()
    return {r.code.split(":", 1)[1]: r.extra_json.get("value") for r in rows}


async def _cfg_set(db: AsyncSession, name: str, key: str, value) -> None:  # noqa: ANN001
    row = await db.get(ReferenceCode, ("config", f"{name}:{key}"))
    if row is None:
        db.add(ReferenceCode(kind="config", code=f"{name}:{key}", name=f"{name} {key}", group=name, extra_json={"value": value}))
    else:
        row.extra_json = {"value": value}


async def load_overrides(db: AsyncSession) -> None:
    """Applies saved FX spreads and network limits to the in-memory tables (called at start-up and after each change)."""
    from app.domain.payments import rules
    from app.simulators import fx

    for tier, bps in (await _cfg_get(db, "fx_spread")).items():
        fx.SPREAD_BPS[tier] = int(bps)
    for net, lim in (await _cfg_get(db, "network_limit")).items():
        rules.NETWORK_LIMITS[net] = D(str(lim))


@router.get("/config/fx-spreads")
async def fx_spreads(ctx: Ctx = Depends(require_bo("bo.ops.view"))):
    from app.simulators import fx

    return {"items": [{"tier": t, "spread_bps": b} for t, b in fx.SPREAD_BPS.items()]}


class SpreadIn(BaseModel):
    spread_bps: int = Field(ge=1, le=500)


@router.put("/config/fx-spreads/{tier}")
async def set_spread(tier: str, body: SpreadIn, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.simulators import fx

    if tier not in fx.SPREAD_BPS:
        raise AppError("NOT_FOUND", "Unknown tier.")
    before = fx.SPREAD_BPS[tier]
    await _cfg_set(db, "fx_spread", tier, body.spread_bps)
    fx.SPREAD_BPS[tier] = body.spread_bps
    await audit(db, ctx, "bo.fx_spread_changed", "config", None, before={"tier": tier, "bps": before}, after={"tier": tier, "bps": body.spread_bps})
    return {"tier": tier, "spread_bps": body.spread_bps}


@router.get("/config/network-limits")
async def network_limits(ctx: Ctx = Depends(require_bo("bo.ops.view"))):
    from app.domain.payments import rules

    return {"items": [{"network": n, "limit": format(v, "f")} for n, v in rules.NETWORK_LIMITS.items()]}


class LimitIn(BaseModel):
    limit: str


@router.put("/config/network-limits/{network}")
async def set_network_limit(network: str, body: LimitIn, ctx: Ctx = Depends(require_bo("bo.ops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.domain.payments import rules

    if network not in rules.NETWORK_LIMITS:
        raise AppError("NOT_FOUND", "Unknown network.")
    try:
        v = D(body.limit)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a limit amount.") from None
    if v <= 0 or v > D(100_000_000):
        raise AppError("VALIDATION_ERROR", "A network limit must be between 1 and 100,000,000.")
    before = rules.NETWORK_LIMITS[network]
    await _cfg_set(db, "network_limit", network, str(v))
    rules.NETWORK_LIMITS[network] = v
    await audit(db, ctx, "bo.network_limit_changed", "config", None, before={"network": network, "limit": str(before)}, after={"network": network, "limit": str(v)})
    return {"network": network, "limit": format(v, "f")}


# ===================================================================== brand (BO-19)
class BrandIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    logo_url: str | None = Field(default=None, max_length=300)
    primary_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    login_message: str | None = Field(default=None, max_length=600)


@router.get("/config/brand")
async def get_brand(ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await db.scalar(select(Bank))
    return to_dict(b, exclude={"created_by"})


@router.put("/config/brand")
async def set_brand(body: BrandIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.logo_url and not re.match(r"^(https?://|/)", body.logo_url):
        raise AppError("VALIDATION_ERROR", "The logo must be an http(s) address or a path starting with /.")
    b = await db.scalar(select(Bank))
    before = {"name": b.name, "primary_color": b.primary_color}
    b.name, b.logo_url, b.primary_color, b.login_message = body.name, body.logo_url, body.primary_color.upper(), body.login_message
    await audit(db, ctx, "bo.brand_changed", "bank", b.id, before=before, after=body.model_dump())
    return to_dict(b, exclude={"created_by"})


# ===================================================================== reference data (BO-20)
DB_KINDS = ["country", "currency", "purpose", "tax_type", "tax_sub", "mcc", "state", "iso_reason", "ach_return", "noc", "sec", "bai2"]


@router.get("/reference")
async def reference_kinds(ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    n = dict((await db.execute(select(ReferenceCode.kind, func.count()).group_by(ReferenceCode.kind))).all())
    n["bank_directory"] = (await db.scalar(select(func.count()).select_from(BankDirectory))) or 0
    n.setdefault("bai2", len(R.BAI2_CODES))
    n.setdefault("sec", len(R.SEC_CODES))
    return {"kinds": [{"kind": k, "count": n.get(k, 0)} for k in [*DB_KINDS, "bank_directory"]]}


@router.get("/reference/{kind}")
async def reference_list(kind: str, q: str | None = None, limit: int = Query(200, le=1000), offset: int = 0, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if kind == "bank_directory":
        stmt = select(BankDirectory)
        if q:
            stmt = stmt.where(or_(BankDirectory.name.ilike(f"%{q}%"), BankDirectory.identifier.like(f"{q}%")))
        rows = (await db.scalars(stmt.order_by(BankDirectory.name).limit(limit).offset(offset))).all()
        return {"items": [to_dict(r) for r in rows]}
    if kind not in DB_KINDS:
        raise AppError("NOT_FOUND", "Unknown reference table.")
    stmt = select(ReferenceCode).where(ReferenceCode.kind == kind)
    if q:
        stmt = stmt.where(or_(ReferenceCode.code.ilike(f"{q}%"), ReferenceCode.name.ilike(f"%{q}%")))
    rows = (await db.scalars(stmt.order_by(ReferenceCode.code).limit(limit).offset(offset))).all()
    items = [{"kind": r.kind, "code": r.code, "name": r.name, "group": r.group, "extra": r.extra_json} for r in rows]
    if not items and kind == "bai2":
        items = [{"kind": "bai2", "code": c, "name": d, "group": g, "extra": {"dc": dc}} for c, (g, d, dc) in R.BAI2_CODES.items() if not q or q.lower() in d.lower() or c.startswith(q)]
    if not items and kind == "sec":
        items = [{"kind": "sec", "code": c, "name": d, "group": None, "extra": {}} for c, d in R.SEC_CODES]
    return {"items": items}


class RefIn(BaseModel):
    code: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=200)
    group: str | None = None
    extra: dict = {}


@router.put("/reference/{kind}")
async def reference_upsert(kind: str, body: RefIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if kind not in DB_KINDS:
        raise AppError("NOT_FOUND", "Unknown reference table.")
    row = await db.get(ReferenceCode, (kind, body.code))
    before = {"name": row.name} if row else None
    if row is None:
        db.add(ReferenceCode(kind=kind, code=body.code, name=body.name, group=body.group, extra_json=body.extra))
    else:
        row.name, row.group, row.extra_json = body.name, body.group, body.extra
    await audit(db, ctx, "bo.reference_changed", "reference_code", f"{kind}:{body.code}", before=before, after=body.model_dump())
    return {"kind": kind, "code": body.code}


@router.delete("/reference/{kind}/{code}")
async def reference_delete(kind: str, code: str, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.get(ReferenceCode, (kind, code))
    if row is None:
        raise AppError("NOT_FOUND", "Code not found.")
    await db.delete(row)
    await audit(db, ctx, "bo.reference_deleted", "reference_code", f"{kind}:{code}")
    return {"ok": True}


class BankIn(BaseModel):
    identifier: str = Field(min_length=8, max_length=34)
    type: str = Field(pattern="^(aba|bic)$")
    name: str = Field(min_length=2, max_length=120)
    city: str | None = None
    country: str = Field(default="US", min_length=2, max_length=2)
    ach_participant: bool = False
    wire_participant: bool = False
    rtp_participant: bool = False
    fednow_participant: bool = False


@router.put("/reference/bank_directory/entry")
async def bank_upsert(body: BankIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.formats import validators as V

    if body.type == "aba" and not V.aba_valid(body.identifier):
        raise AppError("VALIDATION_ERROR", "That routing number fails the check-digit test.")
    if body.type == "bic" and not V.bic_valid(body.identifier):
        raise AppError("VALIDATION_ERROR", "A BIC must be 8 or 11 letters and digits.")
    row = await db.get(BankDirectory, (body.identifier, body.type))
    if row is None:
        db.add(BankDirectory(**body.model_dump()))
    else:
        for k, v in body.model_dump().items():
            setattr(row, k, v)
    await audit(db, ctx, "bo.bank_directory_changed", "bank_directory", body.identifier, after=body.model_dump())
    return {"ok": True}


# ===================================================================== health (BO-21)
@router.get("/health")
async def health(ctx: Ctx = Depends(require_bo("bo.health.view")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.main import METRICS
    from app.workers import scheduler

    jobs = dict((await db.execute(select(Job.status, func.count()).group_by(Job.status))).all())
    reqs = METRICS.get("http_requests_total", 0)
    latest = await db.scalar(select(func.max(Account.last_refreshed_at)))
    feed = await db.scalar(select(func.max(FileExchangeItem.created_at)).where(FileExchangeItem.direction == "out"))
    now = clock.now()
    return {"api": {"requests": int(reqs), "avg_latency_ms": round(1000 * METRICS.get("http_request_seconds_sum", 0) / reqs, 1) if reqs else None, "errors_5xx": int(METRICS.get("http_5xx_total", 0))},
            "jobs": {"queued": jobs.get("queued", 0), "running": jobs.get("running", 0), "failed": jobs.get("failed", 0), "done": jobs.get("done", 0)},
            "scheduler": scheduler.job_status(), "simulator": {"clock_now": now.isoformat(timespec="seconds"), "clock_frozen": clock._frozen is not None, "clock_offset_seconds": int(clock._offset.total_seconds())},
            "last_balance_load": latest, "last_outbound_file": feed.isoformat(timespec="seconds") if feed else None, "websocket_connections": manager.count if isinstance(manager.count, int) else manager.count(),
            "database": {"users": await db.scalar(select(func.count()).select_from(User)), "companies": await db.scalar(select(func.count()).select_from(Company))}}


@router.get("/health/jobs")
async def failed_jobs(status: str = "failed", limit: int = Query(50, le=200), ctx: Ctx = Depends(require_bo("bo.health.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Job).where(Job.status == status).order_by(Job.created_at.desc()).limit(limit))).all()
    return {"items": [to_dict(j, exclude={"payload_json"}) for j in rows]}


# ===================================================================== global audit (BO-22)
class AuditQ(BaseModel):
    company_id: str | None = None
    actor_user_id: str | None = None
    action: str | None = None
    object_type: str | None = None
    object_id: str | None = None
    outcome: str | None = None
    actor_type: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    limit: int = Field(default=100, le=500)
    before_seq: int | None = None


@router.post("/audit/search")
async def audit_search(body: AuditQ, ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(AuditEvent)
    for col, v in ((AuditEvent.company_id, body.company_id), (AuditEvent.actor_user_id, body.actor_user_id), (AuditEvent.object_type, body.object_type), (AuditEvent.object_id, body.object_id),
                   (AuditEvent.outcome, body.outcome), (AuditEvent.actor_type, body.actor_type)):
        if v:
            stmt = stmt.where(col == v)
    if body.action:
        stmt = stmt.where(AuditEvent.action.like(body.action.replace("*", "%")))
    if body.date_from:
        stmt = stmt.where(AuditEvent.occurred_at >= datetime.fromisoformat(body.date_from))
    if body.date_to:
        stmt = stmt.where(AuditEvent.occurred_at < datetime.fromisoformat(body.date_to) + timedelta(days=1))
    if body.before_seq:
        stmt = stmt.where(AuditEvent.seq < body.before_seq)
    rows = (await db.scalars(stmt.order_by(AuditEvent.seq.desc()).limit(body.limit + 1))).all()
    more = len(rows) > body.limit
    rows = rows[:body.limit]
    names = {c.id: c.name for c in (await db.scalars(select(Company).where(Company.id.in_({r.company_id for r in rows if r.company_id})))).all()} if rows else {}
    return {"items": [{"seq": e.seq, "at": e.occurred_at.isoformat(timespec="seconds"), "company": names.get(e.company_id), "company_id": e.company_id, "actor_user_id": e.actor_user_id, "actor_type": e.actor_type,
                       "impersonated_by": e.impersonated_by, "action": e.action, "object_type": e.object_type, "object_id": e.object_id, "outcome": e.outcome, "reason": e.reason, "ip": e.ip, "before": e.before_json, "after": e.after_json, "hash": e.hash[:12]}
                      for e in rows], "next_before_seq": rows[-1].seq if more and rows else None}


@router.get("/audit/verify")
async def audit_verify(limit: int | None = None, ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Re-computes the hash chain and reports the first break, if any."""
    return await verify_chain(db, limit)


_ = (utcnow, clock)
