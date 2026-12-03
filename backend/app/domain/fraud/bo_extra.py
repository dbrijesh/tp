"""Back Office fraud extras: linked-entity graph (BO-10), rule backtest and maker-checker (BO-12), monitoring (BO-13), sanctions list tools (BO-14)."""
from __future__ import annotations

import csv
import io
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.fraud import sanctions
from app.domain.fraud.engine import DEFAULT_BANDS
from app.domain.backoffice.clients import bo_handler
from app.models.entitlements import PendingAdminChange
from app.models.fraud import CountryRisk, FraudCase, FraudCaseLink, FraudRule, RiskAssessment, SanctionsListEntry, SanctionsWhitelist, ScreeningHit
from app.models.identity import Company, Device, User
from app.models.payments import Payee, PayeeAccount, Payment

router = APIRouter(prefix="/bo", tags=["backoffice-fraud-extra"])
D = Decimal


# ===================================================================== linked entities graph (BO-10)
@router.get("/fraud/graph")
async def graph(payment_id: str | None = None, company_id: str | None = None, ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Nodes and edges linking client, users, devices, payees and accounts around a payment (or a company's recent held items)."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(i: str, kind: str, label: str, **extra) -> str:  # noqa: ANN003
        nodes.setdefault(i, {"id": i, "kind": kind, "label": label, **extra})
        return i

    def edge(a: str, b: str, label: str) -> None:
        if {"from": a, "to": b, "label": label} not in edges:
            edges.append({"from": a, "to": b, "label": label})

    pays: list[Payment] = []
    if payment_id:
        p = await db.get(Payment, payment_id)
        if p is None:
            raise AppError("NOT_FOUND", "Payment not found.")
        pays = [p]
    elif company_id:
        pays = list((await db.scalars(select(Payment).where(Payment.company_id == company_id, Payment.hold_type.in_(("fraud", "callback", "sanctions"))).order_by(Payment.updated_at.desc()).limit(15))).all())
    else:
        raise AppError("VALIDATION_ERROR", "Give a payment_id or a company_id.")
    for p in pays:
        co = await db.get(Company, p.company_id)
        c = node(f"co:{co.id}", "company", co.name)
        pn = node(f"pay:{p.id}", "payment", f"{p.reference} {p.amount:,.0f} {p.currency}", score=p.risk_score, status=p.status)
        edge(c, pn, "owns")
        for uid, role in ((p.created_by, "created"), (p.approved_by, "approved"), (p.released_by, "released")):
            if uid:
                u = await db.get(User, uid)
                if u:
                    un = node(f"user:{u.id}", "user", u.display_name)
                    edge(un, pn, role)
                    edge(c, un, "employs")
                    for d in (await db.scalars(select(Device).where(Device.user_id == u.id).order_by(Device.last_seen.desc()).limit(3))).all():
                        edge(un, node(f"dev:{d.id}", "device", d.label or "device"), "uses")
        if p.payee_id:
            py = await db.get(Payee, p.payee_id)
            if py:
                pyn = node(f"payee:{py.id}", "payee", py.name)
                edge(pn, pyn, "pays")
                for pa in (await db.scalars(select(PayeeAccount).where(PayeeAccount.payee_id == py.id))).all():
                    an = node(f"acct:{pa.id}", "beneficiary_account", f"••••{pa.last4} {pa.bank_name or ''}".strip())
                    edge(pyn, an, "account")
                    # other payees (any client) with the same bank account number = a mule-network signal
                    try:
                        num = security.decrypt(pa.account_number_enc)
                    except Exception:  # noqa: BLE001
                        num = None
                    if num:
                        for other in (await db.scalars(select(PayeeAccount).where(PayeeAccount.id != pa.id, PayeeAccount.last4 == pa.last4).limit(40))).all():
                            try:
                                if security.decrypt(other.account_number_enc) == num:
                                    op = await db.get(Payee, other.payee_id)
                                    oc = await db.get(Company, other.company_id)
                                    edge(an, node(f"payee:{op.id}", "payee", op.name, shared=True), "same account")
                                    edge(node(f"co:{oc.id}", "company", oc.name), node(f"payee:{op.id}", "payee", op.name), "pays")
                            except Exception:  # noqa: BLE001
                                continue
        elif p.one_time_payee_json:
            b = p.one_time_payee_json
            an = node(f"otb:{p.id}", "beneficiary_account", f"{b.get('name')} ••••{b.get('last4', '')}")
            edge(pn, an, "one-time beneficiary")
        if p.debit_account_id:
            edge(node(f"deb:{p.debit_account_id}", "account", "debit account"), pn, "funds")
        case = await db.scalar(select(FraudCase).join(FraudCaseLink, FraudCaseLink.case_id == FraudCase.id).where(FraudCaseLink.object_id == p.id).limit(1))
        if case:
            edge(node(f"case:{case.id}", "case", case.case_number, status=case.status), pn, "about")
    return {"nodes": list(nodes.values()), "edges": edges}


# ===================================================================== rule backtest (BO-12)
class BacktestIn(BaseModel):
    days: int = Field(default=30, ge=1, le=365)
    conditions: dict | None = None
    weight: int | None = Field(default=None, ge=0, le=1000)
    action: str | None = Field(default=None, pattern="^(score|hold|block|callback)$")


UNSUPPORTED = {"mule_account", "name_mismatch", "payee_bank_changed", "new_device_geo", "same_device_approver", "velocity_amount"}


def evaluate(code: str, c: dict, p: Payment, ctx: dict) -> bool:
    amt = D(p.base_amount or p.amount)
    if code == "round_amount":
        return amt >= D(str(c.get("min_amount", 50000))) and amt % D(str(c.get("multiple", 10000))) == 0
    if code == "just_under_threshold":
        return any(D(t) * (1 - D(str(c.get("pct", 5))) / 100) <= amt < D(t) for t in c.get("thresholds", []))
    if code == "new_payee_large":
        pc = ctx["payee_created"].get(p.payee_id)
        new = p.payee_id is None or (pc is not None and p.created_at is not None and pc >= p.created_at - timedelta(days=int(c.get("payee_age_days", 7))))
        return amt >= D(str(c.get("min_amount", 100000))) and new
    if code == "high_risk_country":
        return bool(p.country) and ctx["country_risk"].get(p.country, "standard") != "standard"
    if code == "after_hours":
        if p.created_at is None:
            return False
        local = p.created_at.astimezone(clock.tz)
        return local.hour < int(c.get("normal_start", 7)) or local.hour >= int(c.get("normal_end", 20)) or local.weekday() >= 5
    if code == "intl_callback":
        return p.rail == "wire_intl" and amt >= D(str(c.get("min_amount", 250000)))
    if code == "new_country":
        return bool(p.country) and p.country != "US" and p.country not in ctx["seen_countries"].get(p.company_id, set())
    if code == "unusual_currency":
        return p.currency not in ctx["seen_currencies"].get(p.company_id, {"USD"})
    if code == "duplicate_payment":
        k = (p.company_id, p.payee_id or p.payee_name, p.amount, p.currency)
        return any(abs((d - p.created_at).days) <= int(c.get("days", 3)) for d in ctx["dupes"].get(k, []) if d != p.created_at)
    if code == "velocity_count":
        w = timedelta(minutes=int(c.get("window_min", 60)))
        k = (p.company_id, p.created_by)
        return sum(1 for d in ctx["by_user"].get(k, []) if p.created_at - w <= d <= p.created_at) > int(c.get("max", 8))
    return False


async def run_backtest(db: AsyncSession, rule: FraudRule, body: BacktestIn) -> dict:
    if rule.code in UNSUPPORTED:
        return {"supported": False, "note": "This rule needs live context (devices, bank-detail history or the day's running total), so it cannot be replayed on stored payments."}
    since = utcnow() - timedelta(days=body.days)
    q = select(Payment).where(Payment.created_at >= since, Payment.status.notin_(("DRAFT", "DELETED")))
    if rule.company_id:
        q = q.where(Payment.company_id == rule.company_id)
    pays = (await db.scalars(q.order_by(Payment.created_at).limit(30000))).all()
    ctx: dict = {"payee_created": {x.id: x.created_at for x in (await db.scalars(select(Payee))).all()}, "country_risk": {c.country: c.risk_level for c in (await db.scalars(select(CountryRisk))).all()},
                 "seen_countries": {}, "seen_currencies": {}, "dupes": {}, "by_user": {}}
    for p in pays:
        ctx["dupes"].setdefault((p.company_id, p.payee_id or p.payee_name, p.amount, p.currency), []).append(p.created_at)
        ctx["by_user"].setdefault((p.company_id, p.created_by), []).append(p.created_at)
    cond = body.conditions if body.conditions is not None else rule.conditions_json
    hits, sample = 0, []
    for p in pays:
        if evaluate(rule.code, cond, p, ctx):
            hits += 1
            if len(sample) < 10:
                sample.append({"reference": p.reference, "amount": format(p.amount, "f"), "currency": p.currency, "date": p.created_at.date().isoformat(), "payee": p.payee_name})
        if rule.code == "new_country" and p.country:
            ctx["seen_countries"].setdefault(p.company_id, set()).add(p.country)
        if rule.code == "unusual_currency":
            ctx["seen_currencies"].setdefault(p.company_id, {"USD"}).add(p.currency)
    action = body.action or rule.action
    weight = body.weight if body.weight is not None else rule.weight
    return {"supported": True, "rule": rule.code, "window_days": body.days, "payments_evaluated": len(pays), "hits": hits, "hit_rate_pct": round(100 * hits / len(pays), 2) if pays else 0,
            "would_hold": hits if action in ("hold", "block", "callback") or weight >= DEFAULT_BANDS["hold"] else 0, "action": action, "weight": weight, "sample": sample}


@router.post("/fraud/rules/{rid}/backtest")
async def backtest(rid: str, body: BacktestIn, ctx: Ctx = Depends(require_bo("bo.fraud.rules")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(FraudRule, rid)
    if r is None:
        raise AppError("NOT_FOUND", "Rule not found.")
    return await run_backtest(db, r, body)


# ---- rule maker-checker (BO-12)
@bo_handler("fraud_rule")
async def _apply_rule(s: AsyncSession, cid: str, by: str, p: dict) -> dict:
    r = await s.get(FraudRule, p["rule_id"])
    for k, v in p["changes"].items():
        setattr(r, {"conditions": "conditions_json"}.get(k, k), v)
    r.rule_version += 1
    r.status = "active"
    return {"rule": r.code, "version": r.rule_version}


class RuleProposal(BaseModel):
    weight: int | None = Field(default=None, ge=0, le=1000)
    active: bool | None = None
    conditions: dict | None = None
    action: str | None = Field(default=None, pattern="^(score|hold|block|callback)$")
    reason: str = Field(min_length=5, max_length=200)


@router.post("/fraud/rules/{rid}/propose")
async def propose(rid: str, body: RuleProposal, ctx: Ctx = Depends(require_bo("bo.fraud.rules")), db: AsyncSession = Depends(get_db, scope="function")):
    """A rule change is made by one analyst and approved by another (via /bo/changes). The proposal includes a 30-day backtest."""
    r = await db.get(FraudRule, rid)
    if r is None:
        raise AppError("NOT_FOUND", "Rule not found.")
    changes = {k: v for k, v in body.model_dump(exclude={"reason"}).items() if v is not None}
    if not changes:
        raise AppError("VALIDATION_ERROR", "Change at least one thing.")
    bt = await run_backtest(db, r, BacktestIn(days=30, conditions=changes.get("conditions"), weight=changes.get("weight"), action=changes.get("action")))
    cid = r.company_id or (await db.scalar(select(Company.id).order_by(Company.created_at).limit(1)))
    ch = PendingAdminChange(id=uuid7(), company_id=cid, change_type="bo.fraud_rule", payload_json={"rule_id": r.id, "changes": changes}, diff_json={"reason": body.reason, "backtest": bt}, requested_by=ctx.user_id, status="pending",
                            summary=f"Fraud rule {r.code}: {', '.join(changes)} ({body.reason})"[:300], approvals_json=[], created_by=ctx.user_id)
    db.add(ch)
    r.status = "pending_review"
    await audit(db, ctx, "bo.fraud_rule.requested", "pending_change", ch.id, after={"rule": r.code, "changes": changes}, company_id=cid)
    return {"change_id": ch.id, "backtest": bt}


# ===================================================================== monitoring (BO-13)
@router.get("/fraud/monitoring")
async def monitoring(days: int = Query(30, ge=1, le=180), ctx: Ctx = Depends(require_bo("bo.fraud.models")), db: AsyncSession = Depends(get_db, scope="function")):
    since = utcnow() - timedelta(days=days)
    rows = (await db.execute(select(RiskAssessment.score, RiskAssessment.outcome).where(RiskAssessment.object_type == "payment", RiskAssessment.at >= since))).all()
    buckets = [0] * 10
    held = 0
    for sc, outcome in rows:
        buckets[min(sc // 100, 9)] += 1
        held += 1 if outcome in ("hold", "block") else 0
    closed = (await db.execute(select(FraudCase.status, func.count()).where(FraudCase.source == "hold", FraudCase.status.in_(("closed_loss", "closed_no_loss", "recovered"))).group_by(FraudCase.status))).all()
    cs = dict(closed)
    total_closed = sum(cs.values())
    fp = cs.get("closed_no_loss", 0)
    return {"days": days, "scored": len(rows), "distribution": [{"range": f"{i * 100}-{i * 100 + 99 if i < 9 else 1000}", "count": n} for i, n in enumerate(buckets)], "hold_rate_pct": round(100 * held / len(rows), 2) if rows else 0,
            "closed_hold_cases": total_closed, "false_positive_rate_pct": round(100 * fp / total_closed, 1) if total_closed else None, "outcomes": cs}


# ===================================================================== sanctions tools (BO-14)
@router.get("/sanctions/hits/{hid}")
async def hit_detail(hid: str, ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """Side-by-side: what we screened against the list entry, with the similarity of each name and alias."""
    h = await db.get(ScreeningHit, hid)
    if h is None:
        raise AppError("NOT_FOUND", "Hit not found.")
    e = await db.get(SanctionsListEntry, h.entry_id)
    names = [e.name, *(e.aliases_json or [])] if e else []
    party: dict = {}
    if h.object_type == "payment":
        p = await db.get(Payment, h.object_id)
        if p:
            b = p.one_time_payee_json or {}
            party = {"reference": p.reference, "amount": format(p.amount, "f"), "currency": p.currency, "country": p.country, "beneficiary": b.get("name") or p.payee_name, "bank": b.get("bank_name"), "role": h.party_role}
    elif h.object_type == "payee":
        py = await db.get(Payee, h.object_id)
        if py:
            party = {"payee": py.name, "country": py.country, "type": py.type}
    return {"hit": to_dict(h), "screened": {"text": h.matched_text, "role": h.party_role, **party},
            "list_entry": {"list": e.list_name, "name": e.name, "aliases": e.aliases_json, "country": e.country, "type": e.type, "dob": e.dob} if e else None,
            "similarity": [{"name": n, "score": sanctions.similarity(h.matched_text, n)} for n in names]}


@router.get("/sanctions/whitelist")
async def whitelist(ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(SanctionsWhitelist).order_by(SanctionsWhitelist.created_at.desc()))).all()
    return {"items": [to_dict(w, exclude={"created_by"}) for w in rows]}


@router.delete("/sanctions/whitelist/{wid}")
async def whitelist_remove(wid: str, ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await db.get(SanctionsWhitelist, wid)
    if w is None:
        raise AppError("NOT_FOUND", "Whitelist entry not found.")
    await db.delete(w)
    await audit(db, ctx, "sanctions.whitelist_removed", "sanctions_whitelist", wid, before={"name": w.name})
    return {"ok": True}


@router.get("/sanctions/lists")
async def lists(ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.execute(select(SanctionsListEntry.list_name, func.count()).group_by(SanctionsListEntry.list_name))).all()
    return {"items": [{"list": n, "entries": c} for n, c in rows], "threshold": await sanctions.threshold(db)}


@router.post("/sanctions/lists/upload")
async def list_upload(file: UploadFile = File(...), mode: str = Query("append", pattern="^(append|replace)$"), list_name: str | None = None, ctx: Ctx = Depends(require_bo("bo.sanctions.act")),
                      db: AsyncSession = Depends(get_db, scope="function")):
    """Update a sanctions list from CSV: list_name,name,aliases (semicolon separated),country,type,dob. 'replace' swaps the whole named list."""
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    rows, errors = [], []
    for i, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        ln = list_name or r.get("list_name")
        if not ln or ln not in ("OFAC", "EU", "UN", "UK") or not r.get("name"):
            errors.append({"row": i, "message": "Each row needs a list (OFAC, EU, UN or UK) and a name."})
            continue
        typ = r.get("type") or "entity"
        if typ not in ("person", "entity", "vessel", "bank"):
            errors.append({"row": i, "message": f"Unknown type {typ}."})
            continue
        rows.append((ln, r["name"], [a.strip() for a in (r.get("aliases") or "").split(";") if a.strip()], (r.get("country") or "").upper()[:2] or None, typ, r.get("dob") or None))
    if not rows:
        raise AppError("FILE_INVALID", "No valid rows were found.", {"errors": errors[:20]})
    removed = 0
    if mode == "replace":
        for ln in {r[0] for r in rows}:
            for old in (await db.scalars(select(SanctionsListEntry).where(SanctionsListEntry.list_name == ln))).all():
                await db.delete(old)
                removed += 1
    for ln, name, aliases, ctry, typ, dob in rows:
        db.add(SanctionsListEntry(id=uuid7(), list_name=ln, name=name, aliases_json=aliases, country=ctry, type=typ, dob=dob))
    await db.flush()
    sanctions.reset_cache()
    await audit(db, ctx, "sanctions.list_updated", "sanctions_list", None, after={"added": len(rows), "removed": removed, "mode": mode})
    return {"added": len(rows), "removed": removed, "errors": errors}


_ = (settings, Device)
