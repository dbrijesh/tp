"""Client health score and next best product (SPEC_BANK_ADMIN SAM-160..163). Computed from facts in the database with the YAML scorer for attrition; nothing here calls a model."""
from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import utcnow, uuid7
from app.models.accounts import Account
from app.models.bank_admin import BizEvent
from app.models.comms import ServiceRequest
from app.models.entitlements import CompanyService
from app.models.fraud import FraudCase
from app.models.identity import Company, LoginEvent, User
from app.models.onboarding import ClientHealth, NbpSuggestion
from app.models.payments import Payment
from app.risk import port as risk

HERE = Path(__file__).parent
OPEN_STATUSES = ("new", "open", "in_progress", "pending")


@lru_cache(maxsize=None)
def _yaml(name: str) -> dict:
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8")) or {}


def clamp(n: float) -> int:
    return max(0, min(100, int(round(n))))


async def facts_for(s: AsyncSession, company_id: str, now=None) -> dict:  # noqa: ANN001
    """Everything the four parts need, as plain numbers. Dates are relative to `now` so a test can pin them."""
    now = now or utcnow()
    d30, d90, d60 = now - timedelta(days=30), now - timedelta(days=90), now - timedelta(days=60)
    users = (await s.scalars(select(User.id).where(User.company_id == company_id, User.status == "active", User.user_type == "client"))).all()
    n_users = len(users)

    async def active_users(a, b) -> int:  # noqa: ANN001
        if not users:
            return 0
        return await s.scalar(select(func.count(func.distinct(LoginEvent.user_id))).where(LoginEvent.user_id.in_(users), LoginEvent.outcome == "success", LoginEvent.at >= a, LoginEvent.at < b)) or 0

    au30, au_prev = await active_users(d30, now), await active_users(d60, d30)
    logins30 = await s.scalar(select(func.count()).select_from(LoginEvent).where(LoginEvent.company_id == company_id, LoginEvent.outcome == "success", LoginEvent.at >= d30)) or 0

    async def count_payments(a, b, **where) -> int:  # noqa: ANN001
        q = select(func.count()).select_from(Payment).where(Payment.company_id == company_id, Payment.created_at >= a, Payment.created_at < b)
        for k, v in where.items():
            q = q.where(getattr(Payment, k).in_(v))
        return await s.scalar(q) or 0

    p30, pprev = await count_payments(d30, now), await count_payments(d90, d30)
    baseline = pprev / 2 if pprev else 0  # the prior 60 days, per 30
    vol_change = round(100 * (p30 - baseline) / baseline, 1) if baseline else 0.0
    rails90 = (await s.scalars(select(func.distinct(Payment.rail)).where(Payment.company_id == company_id, Payment.created_at >= d90))).all()
    enrolled = (await s.scalars(select(CompanyService.service_code).where(CompanyService.company_id == company_id, CompanyService.enabled.is_(True)))).all()
    fraud90 = await s.scalar(select(func.count()).select_from(FraudCase).where(FraudCase.company_id == company_id, FraudCase.created_at >= d90)) or 0
    open_sr = await s.scalar(select(func.count()).select_from(ServiceRequest).where(ServiceRequest.company_id == company_id, ServiceRequest.status.in_(OPEN_STATUSES))) or 0
    risky_changes = await s.scalar(select(func.count()).select_from(BizEvent).where(BizEvent.company_id == company_id, BizEvent.type.like("entitlement.%"), BizEvent.risk_score >= 60, BizEvent.occurred_at >= d30)) or 0
    return {"users": n_users, "active_users_30d": au30, "active_user_change_pct": round(100 * (au30 - au_prev) / au_prev, 1) if au_prev else 0.0, "logins_30d": logins30,
            "payments_30d": p30, "volume_change_pct": vol_change, "rails_used_90d": sorted(rails90), "services_enrolled": len(enrolled), "enrolled": sorted(enrolled),
            "products_used": len({r.split("_")[0] for r in rails90}), "fraud_cases_90d": fraud90, "open_service_requests": open_sr, "risky_admin_changes_30d": risky_changes, "hardware_tokens": 0}


def parts_from(f: dict) -> dict:
    """Each part is 0-100 with plain reasons. Adoption and usage: higher is better. Fraud and attrition: higher is worse (the attrition score is the YAML scorer's)."""
    r: dict[str, list[str]] = {"adoption": [], "usage": [], "fraud_risk": [], "attrition_risk": []}
    users = max(f["users"], 1)
    active_ratio = f["active_users_30d"] / users
    adoption = clamp(100 * active_ratio * 0.7 + min(100, f["logins_30d"] / users * 100 / 8) * 0.3)  # eight logins a user a month counts as full engagement
    r["adoption"].append(f"{f['active_users_30d']} of {f['users']} users signed in during the last 30 days")
    if f["active_user_change_pct"] < -20:
        r["adoption"].append(f"Active users fell {abs(f['active_user_change_pct']):.0f}% against the 30 days before")
    enrolled = max(f["services_enrolled"], 1)
    rails_ratio = min(1.0, len(f["rails_used_90d"]) / max(3, enrolled / 4))
    trend = max(-50.0, min(50.0, f["volume_change_pct"]))
    usage = clamp(100 * rails_ratio * 0.6 + (50 + trend) * 0.4)
    r["usage"].append(f"{len(f['rails_used_90d'])} payment types used in the last 90 days, {f['services_enrolled']} services enrolled")
    r["usage"].append(f"Payments in the last 30 days are {f['volume_change_pct']:+.0f}% against the usual pace")
    fraud = clamp(30 * f["fraud_cases_90d"] + 20 * f["risky_admin_changes_30d"])
    if f["fraud_cases_90d"]:
        r["fraud_risk"].append(f"{f['fraud_cases_90d']} fraud case(s) in the last 90 days")
    if f["risky_admin_changes_30d"]:
        r["fraud_risk"].append(f"{f['risky_admin_changes_30d']} high-risk administrative change(s) in the last 30 days")
    r["fraud_risk"] = r["fraud_risk"] or ["No fraud signals"]
    sc = risk.score("client_health", f)
    r["attrition_risk"] = [x["label"] for x in sc["reasons"]] or ["No attrition signals"]
    w = _yaml("weights.yaml")["weights"]
    overall = clamp(w["adoption"] * adoption + w["usage"] * usage + w["fraud_risk"] * (100 - fraud) + w["attrition_risk"] * (100 - sc["score"]))
    b = _yaml("weights.yaml")["bands"]
    return {"adoption": adoption, "usage": usage, "fraud_risk": fraud, "attrition_risk": sc["score"], "overall": overall, "band": "at_risk" if overall < b["at_risk"] else "watch" if overall < b["watch"] else "healthy", "reasons": r}


async def compute(s: AsyncSession, company_id: str, now=None, store: bool = True) -> dict:  # noqa: ANN001
    now = now or utcnow()
    f = await facts_for(s, company_id, now)
    p = parts_from(f)
    day = now.date().isoformat()
    if store:
        row = await s.scalar(select(ClientHealth).where(ClientHealth.company_id == company_id, ClientHealth.as_of == day))
        vals = dict(adoption=p["adoption"], usage=p["usage"], fraud_risk=p["fraud_risk"], attrition_risk=p["attrition_risk"], overall=p["overall"], reasons_json={**p["reasons"], "facts": {k: f[k] for k in ("users", "active_users_30d", "payments_30d", "volume_change_pct")}})
        if row:
            for k, v in vals.items():
                setattr(row, k, v)
        else:
            s.add(ClientHealth(id=uuid7(), company_id=company_id, as_of=day, **vals))
    return {"company_id": company_id, "as_of": day, **p, "facts": f}


async def portfolio(s: AsyncSession, company_ids: list[str] | None, now=None, store: bool = False) -> list[dict]:  # noqa: ANN001
    """SAM-162: every company sorted by how much its score moved since the previous stored day, with the main driver of the move."""
    q = select(Company).where(Company.status == "active")
    if company_ids is not None:
        q = q.where(Company.id.in_(company_ids))
    out = []
    for c in (await s.scalars(q.order_by(Company.name))).all():
        cur = await compute(s, c.id, now, store=store)
        prev = await s.scalar(select(ClientHealth).where(ClientHealth.company_id == c.id, ClientHealth.as_of < cur["as_of"]).order_by(ClientHealth.as_of.desc()).limit(1))
        delta = cur["overall"] - prev.overall if prev else 0
        driver = None
        if prev:
            moves = {"adoption": cur["adoption"] - prev.adoption, "usage": cur["usage"] - prev.usage, "fraud risk": -(cur["fraud_risk"] - prev.fraud_risk), "attrition risk": -(cur["attrition_risk"] - prev.attrition_risk)}
            k = max(moves, key=lambda x: abs(moves[x]))
            driver = f"{k.capitalize()} {'improved' if moves[k] > 0 else 'worsened'} by {abs(moves[k])}" if moves[k] else None
        out.append({"company_id": c.id, "name": c.name, "segment": c.segment, "overall": cur["overall"], "band": cur["band"], "delta": delta, "driver": driver, "reasons": cur["reasons"]["attrition_risk"][:2]})
    return sorted(out, key=lambda x: (x["delta"], x["overall"]))


async def holding_rollup(s: AsyncSession, holding_id: str, now=None) -> dict:  # noqa: ANN001
    """SAM-163: the holding's health is the members' health weighted by recent payment volume (a stand-in for revenue until fee data exists)."""
    members = (await s.scalars(select(Company).where((Company.holding_company_id == holding_id) | (Company.id == holding_id)))).all()
    rows, tw, ts = [], 0.0, 0.0
    for c in members:
        h = await compute(s, c.id, now, store=False)
        w = max(1.0, float(h["facts"]["payments_30d"]))
        rows.append({"company_id": c.id, "name": c.name, "overall": h["overall"], "weight": w})
        tw, ts = tw + w, ts + w * h["overall"]
    return {"holding_id": holding_id, "overall": clamp(ts / tw) if tw else 0, "members": rows}


# ---- next best product (SAM-161) ----------------------------------------------------------------------------------------------------------
async def needs_for(s: AsyncSession, company_id: str, now=None) -> dict[str, int]:  # noqa: ANN001
    """Counts behind each named need, over the last 90 days."""
    now = now or utcnow()
    d90 = now - timedelta(days=90)

    async def n(**where) -> int:  # noqa: ANN003
        q = select(func.count()).select_from(Payment).where(Payment.company_id == company_id, Payment.created_at >= d90)
        for k, v in where.items():
            q = q.where(getattr(Payment, k).in_(v))
        return await s.scalar(q) or 0

    accounts = await s.scalar(select(func.count()).select_from(Account).where(Account.company_id == company_id)) or 0
    return {"manual_checks": await n(rail=["check"]), "ach_debits": await n(rail=["ach_debit"]), "foreign_payments": await n(rail=["wire_intl"]), "urgent_payments": await n(rail=["wire_domestic"]),
            "manual_checks_in": await n(rail=["check"]) // 2, "many_accounts": accounts}


NEED_THRESHOLD = {"manual_checks": 10, "ach_debits": 15, "foreign_payments": 5, "urgent_payments": 15, "manual_checks_in": 5, "many_accounts": 6}


async def suggest(s: AsyncSession, company_id: str, now=None) -> list[dict]:  # noqa: ANN001
    cfg = _yaml("nbp_rules.yaml")
    c = await s.get(Company, company_id)
    enrolled = set((await s.scalars(select(CompanyService.service_code).where(CompanyService.company_id == company_id, CompanyService.enabled.is_(True)))).all())
    peers = (await s.scalars(select(Company.id).where(Company.segment == c.segment, Company.id != company_id, Company.status == "active"))).all()
    needs = await needs_for(s, company_id, now)
    out = []
    for code, spec in cfg["products"].items():
        if code in enrolled:
            continue
        share = 0.0
        if peers:
            users = await s.scalar(select(func.count(func.distinct(CompanyService.company_id))).where(CompanyService.company_id.in_(peers), CompanyService.service_code == code, CompanyService.enabled.is_(True))) or 0
            share = users / len(peers)
        if share < cfg["peer_share"]:
            continue
        seen = needs.get(spec["need"], 0)
        if seen < NEED_THRESHOLD.get(spec["need"], 10):
            continue
        out.append({"product_code": code, "label": spec["label"], "reason": f"{spec['reason']} {seen} related items in 90 days; {round(100 * share)}% of similar companies use it.", "peer_share": round(share, 2), "evidence": {spec["need"]: seen}})
    out.sort(key=lambda x: (-sum(x["evidence"].values()), -x["peer_share"]))
    return out[: cfg["max_suggestions"]]


async def refresh_suggestions(s: AsyncSession, company_id: str, now=None) -> list[dict]:  # noqa: ANN001
    """Store the current suggestions. One that was dismissed or accepted stays as it is; open ones that no longer qualify are removed."""
    cur = await suggest(s, company_id, now)
    have = {r.product_code: r for r in (await s.scalars(select(NbpSuggestion).where(NbpSuggestion.company_id == company_id))).all()}
    keep = {c["product_code"] for c in cur}
    for c in cur:
        if c["product_code"] not in have:
            s.add(NbpSuggestion(id=uuid7(), company_id=company_id, product_code=c["product_code"], reason=c["reason"]))
    for code, r in have.items():
        if code not in keep and r.status == "open":
            await s.delete(r)
    return cur
