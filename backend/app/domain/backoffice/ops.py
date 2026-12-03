"""Back Office: payment operations queues and manual actions (BO-05, BO-06), hub monitor (BO-08) and positive pay operations (BO-09)."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, build_ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow
from app.domain.alerts import service as alerts
from app.domain.payments import service as pay
from app.domain.payments import statemachine as sm
from app.domain.pospay import service as pospay
from app.models.accounts import Account
from app.models.identity import Company
from app.models.ops import PPException
from app.models.payments import Payment, PaymentEvent
from app.simulators import payment_hub

router = APIRouter(prefix="/bo", tags=["backoffice-ops"])
D = Decimal
WIRES = ("wire_domestic", "wire_intl")
QUEUES: dict[str, tuple[str, callable]] = {
    "wire_release": ("Wires awaiting bank release", lambda: (Payment.status == "ON_HOLD") & (Payment.hold_type == "bank_release")),
    "format_rejects": ("Format rejects needing repair", lambda: Payment.status == "FORMAT_REJECTED"),
    "held_funds": ("Held for funds", lambda: (Payment.status == "ON_HOLD") & (Payment.hold_type == "funds")),
    "held_fraud": ("Held for fraud", lambda: (Payment.status == "ON_HOLD") & Payment.hold_type.in_(("fraud", "callback"))),
    "sanctions": ("Sanctions hits", lambda: (Payment.status == "ON_HOLD") & (Payment.hold_type == "sanctions")),
    "warehoused": ("Warehoused for a future date", lambda: (Payment.status == "ON_HOLD") & (Payment.hold_type == "warehouse")),
    "cool_off": ("Held for payee cool-off", lambda: (Payment.status == "ON_HOLD") & (Payment.hold_type == "cool_off")),
    "ach_release": ("ACH awaiting release", lambda: Payment.rail.in_(("ach_credit", "ach_debit")) & Payment.status.in_(("AWAITING_TRANSMISSION", "VALIDATING"))),
    "returns_nocs": ("Returns and NOCs to process", lambda: ((Payment.return_code.is_not(None)) | (Payment.noc_code.is_not(None))) & (Payment.value_date >= (clock.today() - timedelta(days=30)).isoformat())),
    "recalls": ("Recalls", lambda: func.json_extract(Payment.behaviour_json, "$.recall.status") == "requested"),
}


def _row(p: Payment, company: str | None) -> dict:
    return {"id": p.id, "reference": p.reference, "company": company, "company_id": p.company_id, "rail": p.rail, "status": p.status, "hold_type": p.hold_type, "amount": format(p.amount, "f"), "currency": p.currency, "payee_name": p.payee_name,
            "value_date": p.value_date, "status_reason": p.status_reason, "risk_score": p.risk_score, "return_code": p.return_code, "noc_code": p.noc_code, "updated_at": p.updated_at.isoformat(timespec="seconds")}


@router.get("/ops/queues")
async def queues(ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    out = []
    for key, (label, cond) in QUEUES.items():
        n = (await db.scalar(select(func.count()).select_from(Payment).where(cond()))) or 0
        oldest = await db.scalar(select(func.min(Payment.updated_at)).where(cond()))
        out.append({"key": key, "label": label, "count": n, "oldest": oldest.isoformat(timespec="seconds") if oldest else None})
    return {"items": out}


@router.get("/ops/queues/{key}")
async def queue_items(key: str, company_id: str | None = None, limit: int = Query(100, le=500), offset: int = 0, ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if key not in QUEUES:
        raise AppError("NOT_FOUND", "Unknown queue.")
    stmt = select(Payment, Company.name).join(Company, Company.id == Payment.company_id).where(QUEUES[key][1]())
    if company_id:
        stmt = stmt.where(Payment.company_id == company_id)
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.execute(stmt.order_by(Payment.updated_at).limit(limit).offset(offset))).all()
    return {"total": total, "label": QUEUES[key][0], "items": [_row(p, n) for p, n in rows]}


class ActionIn(BaseModel):
    action: str = Field(pattern="^(release|reject|repair|warehouse|force_complete|resend)$")
    reason: str = Field(min_length=3, max_length=200)
    changes: dict = {}
    date: str | None = None


@router.post("/ops/payments/{pid}/action")
async def action(pid: str, body: ActionIn, ctx: Ctx = Depends(require_bo("bo.ops.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """BO-06: release, reject, repair (client notified), warehouse to a date, force-complete (simulator only), re-send."""
    p = await db.get(Payment, pid)
    if p is None:
        raise AppError("NOT_FOUND", "Payment not found.")
    who = ctx.user.display_name
    a = body.action
    if a == "release":
        if p.status != "ON_HOLD" or p.hold_type not in ("bank_release", "funds", "cool_off", "warehouse"):
            raise AppError("INVALID_TRANSITION", "Only payments held for bank release, funds or cool-off can be released here. Fraud and sanctions holds have their own workspaces.")
        p.behaviour_json = {**(p.behaviour_json or {}), "bank_released": True, "bank_release_by": ctx.user_id}
        p.hold_type = None
        await sm.transition(db, p, "SCREENING", who, f"Released by the bank: {body.reason}", {"staff": ctx.user_id})
        await pay.screen_and_send(db, p, None)
    elif a == "reject":
        if p.status in sm.TERMINAL or p.status in ("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED"):
            raise AppError("INVALID_TRANSITION", "That payment can no longer be rejected.")
        await sm.transition(db, p, "REJECTED_BY_BANK", who, f"Rejected by the bank: {body.reason}", {"staff": ctx.user_id})
        await alerts.emit(db, "pay.rejected", p.company_id, user_id=p.created_by, title=f"Payment {p.reference} was rejected by the bank", body=body.reason, link=f"/payments/{p.id}")
    elif a == "repair":
        if p.status != "FORMAT_REJECTED":
            raise AppError("INVALID_TRANSITION", "Only format rejects can be repaired.")
        if not body.changes:
            raise AppError("VALIDATION_ERROR", "Give the fields to repair, for example {\"bic\": \"DEUTDEFF\"}.")
        cctx = await build_ctx(db, p.created_by, p.company_id)
        await pay.repair(db, cctx, p, body.changes)
        await alerts.emit(db, "pay.format_rejected", p.company_id, user_id=p.created_by, title=f"The bank repaired payment {p.reference}", body=f"Changed: {', '.join(body.changes)}. {body.reason}", link=f"/payments/{p.id}")
    elif a == "warehouse":
        try:
            d = date.fromisoformat(body.date or "")
        except ValueError:
            raise AppError("VALIDATION_ERROR", "Give the release date, for example 2026-10-08.") from None
        if d <= clock.today():
            raise AppError("VALIDATION_ERROR", "The release date must be in the future.")
        d = calendars.roll_forward(calendars.calendar_for(p.rail, p.currency), d)
        if p.status == "ON_HOLD" and p.hold_type in ("bank_release", "funds", "cool_off", "warehouse"):
            p.value_date = p.effective_date = d.isoformat()
            p.hold_type = "warehouse"
            p.status_reason = f"Warehoused by the bank until {d:%d %b %Y}."
        elif sm.can_transition(p.status, "SCHEDULED"):
            p.value_date = p.effective_date = d.isoformat()
            await sm.transition(db, p, "SCHEDULED", who, f"Warehoused by the bank until {d}: {body.reason}", {"staff": ctx.user_id})
        else:
            raise AppError("INVALID_TRANSITION", "That payment cannot be warehoused in its current status.")
    elif a == "force_complete":
        from app.core.config import settings

        if settings.env == "prod":
            raise AppError("FORBIDDEN", "Force-complete is a simulator tool and is disabled in production.")
        hub = (p.behaviour_json or {}).get("hub")
        if p.status not in ("TRANSMITTED", "ACKNOWLEDGED") or not hub:
            raise AppError("INVALID_TRANSITION", "Only transmitted payments can be force-completed.")
        hub["ack_at"] = hub["complete_at"] = (utcnow() - timedelta(seconds=1)).isoformat()
        p.behaviour_json = {**p.behaviour_json, "hub": hub}
        from app.domain.payments import ledger

        await payment_hub.tick(db, sm, ledger)
        await payment_hub.tick(db, sm, ledger)
    elif a == "resend":
        if p.status not in ("AWAITING_TRANSMISSION", "VALIDATING", "TRANSMITTED"):
            raise AppError("INVALID_TRANSITION", "Only payments waiting to be sent can be re-sent.")
        if p.status == "TRANSMITTED":
            raise AppError("INVALID_TRANSITION", "A payment that was already transmitted cannot be sent twice. Use recall instead.")
        await pay.validate_and_transmit(db, p, None)
    db.add(PaymentEvent(id=__import__("app.core.types", fromlist=["uuid7"]).uuid7(), payment_id=p.id, company_id=p.company_id, at=utcnow(), from_status=p.status, to_status=p.status, actor=who, reason=f"Bank action {a}: {body.reason}", payload_json={"staff": ctx.user_id}))
    await audit(db, ctx, f"bo.payment_{a}", "payment", p.id, after={"reason": body.reason}, company_id=p.company_id)
    return _row(p, None)


# ===================================================================== hub monitor (BO-08)
@router.get("/hub/monitor")
async def hub_monitor(hours: int = Query(24, ge=1, le=2160), ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    since = utcnow() - timedelta(hours=hours)
    rows = (await db.execute(select(Payment.rail, Payment.status, func.count()).where(Payment.created_at >= since, Payment.status.notin_(("DRAFT", "DELETED"))).group_by(Payment.rail, Payment.status))).all()
    by: dict[str, dict] = {}
    for rail, st, n in rows:
        r = by.setdefault(rail, {"rail": rail, "total": 0, "rejected": 0, "returned": 0, "completed": 0, "in_flight": 0})
        r["total"] += n
        if st in ("REJECTED_BY_BANK", "FORMAT_REJECTED"):
            r["rejected"] += n
        elif st == "RETURNED":
            r["returned"] += n
        elif st == "COMPLETED":
            r["completed"] += n
        elif st in ("TRANSMITTED", "ACKNOWLEDGED", "VALIDATING", "AWAITING_TRANSMISSION", "SCREENING"):
            r["in_flight"] += n
    lat = (await db.execute(select(Payment.rail, Payment.transmitted_at, Payment.completed_at).where(Payment.transmitted_at.is_not(None), Payment.completed_at.is_not(None), Payment.completed_at >= since).limit(5000))).all()
    sums: dict[str, list[float]] = {}
    for rail, t, c in lat:
        sums.setdefault(rail, []).append((c - t).total_seconds())
    for rail, r in by.items():
        v = sorted(sums.get(rail, []))
        r["avg_completion_seconds"] = round(sum(v) / len(v), 1) if v else None
        r["p95_completion_seconds"] = round(v[int(0.95 * (len(v) - 1))], 1) if v else None
        r["reject_rate_pct"] = round(100 * r["rejected"] / r["total"], 1) if r["total"] else 0
    depth = {key: (await db.scalar(select(func.count()).select_from(Payment).where(cond()))) or 0 for key, (_l, cond) in QUEUES.items()}
    return {"hours": hours, "rails": sorted(by.values(), key=lambda x: -x["total"]), "queue_depths": depth, "speed": {"ack": payment_hub.config.ack, "complete": payment_hub.config.complete, "speed": getattr(payment_hub.config, "speed", 1)}}


# ===================================================================== positive pay operations (BO-09)
@router.get("/pospay/progress")
async def pospay_progress(ctx: Ctx = Depends(require_bo("bo.pospay.ops")), db: AsyncSession = Depends(get_db, scope="function")):
    """Client decisioning progress before cut-off."""
    today = clock.today().isoformat()
    rows = (await db.execute(select(PPException.company_id, PPException.status, func.count()).where(PPException.exception_date == today).group_by(PPException.company_id, PPException.status))).all()
    names = {c.id: c.name for c in (await db.scalars(select(Company))).all()}
    by: dict[str, dict] = {}
    for cid, st, n in rows:
        r = by.setdefault(cid, {"company": names.get(cid), "company_id": cid, "open": 0, "decided": 0, "defaulted": 0})
        if st == "open":
            r["open"] += n
        elif st == "defaulted":
            r["defaulted"] += n
        else:
            r["decided"] += n
    for r in by.values():
        tot = r["open"] + r["decided"] + r["defaulted"]
        r["percent_decided"] = round(100 * (r["decided"] + r["defaulted"]) / tot) if tot else 100
    return {"cutoff": calendars.cutoff_status("positive_pay_decision"), "companies": sorted(by.values(), key=lambda r: -r["open"])}


@router.post("/pospay/presentment")
async def load_presentment(file: UploadFile = File(...), ctx: Ctx = Depends(require_bo("bo.pospay.ops")), db: AsyncSession = Depends(get_db, scope="function")):
    """Loads a presentment file (CSV: account_last4, company_code, check_number, amount, payee, presentment) and matches each item."""
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    done = {"paid": 0, "exception": 0, "stop_hit": 0}
    errors = []
    for i, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            q = select(Account).join(Company, Company.id == Account.company_id).where(Account.account_number_last4 == r["account_last4"], Account.status == "open")
            if r.get("company_code"):
                q = q.where(Company.short_code == r["company_code"])
            a = (await db.scalars(q.limit(1))).first()
            if a is None:
                raise ValueError("Account not found.")
            res = await pospay.present(db, a, r["check_number"], D(r["amount"]), r.get("payee"), "clearing", int(r.get("presentment") or 1))
            done["paid" if res["result"] == "paid" else "exception" if res["result"] == "exception" else "stop_hit"] += 1
        except (KeyError, ValueError, ArithmeticError, AppError) as e:
            errors.append({"row": i, "message": str(getattr(e, "message", e))})
    await audit(db, ctx, "bo.pospay_presentment_loaded", "pp_exception", None, after={**done, "errors": len(errors)})
    return {**done, "errors": errors}


@router.post("/pospay/apply-defaults")
async def apply_defaults(force: bool = False, ctx: Ctx = Depends(require_bo("bo.pospay.ops")), db: AsyncSession = Depends(get_db, scope="function")):
    """Applies each client's default decision to items past the cut-off. force=true treats the cut-off as passed (demo)."""
    n = await pospay.apply_defaults(db, clock.now() + timedelta(days=1) if force else None)
    await audit(db, ctx, "bo.pospay_defaults_applied", "pp_exception", None, after={"applied": n, "forced": force})
    return {"applied": n}


@router.get("/pospay/return-file")
async def return_file(business_date: str | None = None, ctx: Ctx = Depends(require_bo("bo.pospay.ops")), db: AsyncSession = Depends(get_db, scope="function")):
    """CSV of returned items for the day, to send to the check-processing system."""
    d = business_date or clock.today().isoformat()
    rows = (await db.execute(select(PPException, Account.account_number_last4, Company.short_code).join(Account, Account.id == PPException.account_id).join(Company, Company.id == PPException.company_id).where(
        PPException.exception_date == d, PPException.status.in_(("returned", "defaulted")), PPException.decision_by.is_not(None) | (PPException.status == "defaulted")))).all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["business_date", "company", "account_last4", "kind", "check_number", "amount", "reason", "return_code", "decided_by"])
    n = 0
    for e, l4, cc in rows:
        if e.status == "defaulted" and not (e.return_reason or "").strip():
            continue
        w.writerow([d, cc, l4, e.kind, e.check_number or "", format(e.amount, "f"), e.return_reason or "", "R29" if e.kind == "ach" else "", e.decision_by or "system"])
        n += 1
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="pospay_returns_{d}.csv"', "X-Row-Count": str(n)})


_ = (or_, to_dict)
