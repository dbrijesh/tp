"""Privacy requests (SPEC_BANK_ADMIN 6.5, SAM-302): intake, identity check, discovery across data classes, retention and hold check, fulfilment, response letter, closure."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.base import Base
from app.models.gov33 import PrivacyRequest, RetentionHold
from app.models.identity import User
from app.retention import classes as dc
from app.retention import service as rt

KINDS = ("access", "correction", "deletion")
SLA_DAYS = {"US": 45, "US-STATE": 45, "CA": 45, "EU": 30, "UK": 30}  # days to answer, by jurisdiction
USER_COLUMNS = ("user_id", "actor_user_id", "created_by", "maker_id", "owner_id", "requested_by", "opened_by", "placed_by", "approved_by")
KEEP_CLASSES = {"payment_record", "audit_log", "fraud_record", "privacy_record", "legal_hold_record"}  # kept by law or by the audit chain; never deleted for a request


async def open_request(s: AsyncSession, ctx, kind: str, subject_type: str, subject_ref: str, jurisdiction: str, details: str | None) -> PrivacyRequest:  # noqa: ANN001
    if kind not in KINDS:
        raise AppError("VALIDATION_ERROR", f"A request is one of: {', '.join(KINDS)}.")
    if subject_type not in ("user", "individual") or not subject_ref.strip():
        raise AppError("VALIDATION_ERROR", "Say who the request is about: a login ID for a portal user, or a name and contact for anyone else.")
    if jurisdiction not in SLA_DAYS:
        raise AppError("VALIDATION_ERROR", f"A jurisdiction is one of: {', '.join(SLA_DAYS)}.")
    uid = None
    if subject_type == "user":
        u = await s.scalar(select(User).where(User.login_id == subject_ref.strip(), User.user_type == "client"))
        if u is None:
            raise AppError("NOT_FOUND", "There is no portal user with that login ID.")
        uid = u.id
    r = PrivacyRequest(kind=kind, subject_type=subject_type, subject_ref=subject_ref.strip(), subject_user_id=uid, jurisdiction=jurisdiction, details=(details or None), due_at=utcnow() + timedelta(days=SLA_DAYS[jurisdiction]), opened_by=ctx.user_id)
    s.add(r)
    await s.flush()
    await audit(s, ctx, "privacy.request_opened", "privacy_request", r.id, after={"kind": kind, "jurisdiction": jurisdiction}, reason=f"{kind.capitalize()} request received")
    return r


async def _get(s: AsyncSession, rid: str, *states: str) -> PrivacyRequest:
    r = await s.get(PrivacyRequest, rid)
    if r is None:
        raise AppError("NOT_FOUND", "That privacy request does not exist.")
    if states and r.status not in states:
        raise AppError("INVALID_STATE", f"This request is at '{r.status}'. It needs to be at: {', '.join(states)}.")
    return r


async def verify(s: AsyncSession, ctx, rid: str, method: str) -> PrivacyRequest:  # noqa: ANN001
    """Identity check. The real check is FI-151 (simulated); here a person records how they confirmed who is asking."""
    r = await _get(s, rid, "intake")
    if len(method.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say how you confirmed who is asking.")
    r.status, r.verified_by, r.verified_at = "verified", ctx.user_id, utcnow()
    await audit(s, ctx, "privacy.identity_verified", "privacy_request", r.id, reason=method)
    return r


async def inventory(s: AsyncSession, r: PrivacyRequest) -> list[dict]:
    """Where the person's data is, by data class: rows in any table that point at their user."""
    out: dict[str, dict] = {}
    if r.subject_user_id:
        for name, t in sorted(Base.metadata.tables.items()):
            cols = [c for c in USER_COLUMNS if c in t.c] + (["id"] if name == "user" else [])
            if not cols:
                continue
            cond = None
            for c in cols:
                cond = (t.c[c] == r.subject_user_id) if cond is None else cond | (t.c[c] == r.subject_user_id)
            n = int(await s.scalar(select(func.count()).select_from(t).where(cond)) or 0)
            if n:
                c = dc.classify(name)
                e = out.setdefault(c, {"class": c, "tables": {}, "records": 0})
                e["tables"][name], e["records"] = n, e["records"] + n
    else:
        from app.models.onboarding import BeneficialOwner

        n = int(await s.scalar(select(func.count()).select_from(BeneficialOwner).where(func.lower(BeneficialOwner.name) == r.subject_ref.split(",")[0].strip().lower())) or 0)
        if n:
            out["kyb_document"] = {"class": "kyb_document", "tables": {"beneficial_owner": n}, "records": n}
    return sorted(out.values(), key=lambda x: x["class"])


async def discover(s: AsyncSession, ctx, rid: str, inv: list[dict] | None = None) -> PrivacyRequest:  # noqa: ANN001
    """Step 4. `inv` is the inventory a person (or the AGT-35 draft) has already built; otherwise it is worked out here."""
    r = await _get(s, rid, "verified", "discovered")
    r.inventory_json = inv if inv is not None else await inventory(s, r)
    r.status = "discovered"
    await audit(s, ctx, "privacy.data_discovered", "privacy_request", r.id, after={"classes": [i["class"] for i in r.inventory_json]}, reason="Inventory built")
    return r


async def review(s: AsyncSession, ctx, rid: str) -> PrivacyRequest:  # noqa: ANN001
    """Step 5: what can go, what must stay and why, and anything on hold."""
    r = await _get(s, rid, "discovered", "reviewed")
    rs = rt.effective(await rt.rules(s))
    user = await s.get(User, r.subject_user_id) if r.subject_user_id else None
    holds = (await s.scalars(select(RetentionHold).where(RetentionHold.status == "active"))).all()
    user_held = [h for h in holds if (h.scope_type == "user" and h.scope_id in (r.subject_user_id, r.subject_ref)) or (h.scope_type == "company" and user and h.scope_id == user.company_id)]
    conflicts, keep, delete_ = [], [], []
    held_cls = {h.scope_id for h in holds if h.scope_type == "data_class"}
    for i in r.inventory_json:
        c = i["class"]
        if c in held_cls or user_held:
            conflicts.append(f"{c}: on legal hold ({(user_held or [h for h in holds if h.scope_id == c])[0].reason}).")
            keep.append({"class": c, "reason": "Legal hold"})
        elif c in KEEP_CLASSES:
            days = rs.get(c, {}).get("days")
            keep.append({"class": c, "reason": f"Must be kept{f' for {days} days' if days else ''} by retention rules and the audit chain."})
        else:
            delete_.append(c)
    if r.kind == "deletion" and not delete_ and not keep:
        conflicts.append("No data was found for this person.")
    r.conflicts_json, r.plan_json, r.status = conflicts, {"delete": delete_, "keep": keep}, "reviewed"
    await audit(s, ctx, "privacy.request_reviewed", "privacy_request", r.id, after={"delete": delete_, "keep": [k["class"] for k in keep], "conflicts": len(conflicts)}, reason="Retention and legal hold check")
    return r


async def _package(s: AsyncSession, r: PrivacyRequest) -> dict:
    u = await s.get(User, r.subject_user_id) if r.subject_user_id else None
    prof = {"login_id": u.login_id, "name": u.display_name, "email": u.email, "mobile": u.mobile, "timezone": u.timezone, "status": u.status} if u else {"name": r.subject_ref}
    return {"profile": prof, "inventory": r.inventory_json, "generated_at": utcnow().isoformat(timespec="seconds")}


async def fulfil(s: AsyncSession, ctx, rid: str, corrections: dict | None = None) -> PrivacyRequest:  # noqa: ANN001
    r = await _get(s, rid, "reviewed")
    plan = dict(r.plan_json)
    u = await s.get(User, r.subject_user_id) if r.subject_user_id else None
    if r.kind == "access":
        plan["package"] = await _package(s, r)
    elif r.kind == "correction":
        allowed = {"display_name", "email", "mobile", "timezone"}
        bad = set(corrections or {}) - allowed
        if not corrections or bad or u is None:
            raise AppError("VALIDATION_ERROR", f"Give the corrected values for a portal user, from: {', '.join(sorted(allowed))}.")
        plan["before"] = {k: getattr(u, k) for k in corrections}
        for k, v in corrections.items():
            setattr(u, k, v)
        plan["after"] = dict(corrections)
    else:
        if u is not None:
            await s.execute(delete(Base.metadata.tables["mfa_factor"]).where(Base.metadata.tables["mfa_factor"].c.user_id == u.id))
            await s.execute(delete(Base.metadata.tables["alert_preference"]).where(Base.metadata.tables["alert_preference"].c.user_id == u.id))
            u.display_name, u.email, u.mobile, u.security_phrase, u.password_hash = "Deleted user", None, None, None, None
            u.login_id, u.status, u.prefs_json = f"deleted-{u.id[:8]}", "suspended", {}
            plan["anonymised_user"] = u.id
    r.plan_json, r.status = plan, "fulfilled"
    await audit(s, ctx, "privacy.request_fulfilled", "privacy_request", r.id, after={"kind": r.kind}, reason=f"{r.kind.capitalize()} request fulfilled")
    return r


def letter(r: PrivacyRequest) -> str:
    what = {"access": "a copy of the data we hold about you", "correction": "the correction you asked for", "deletion": "the deletion you asked for"}[r.kind]
    keep = r.plan_json.get("keep") or []
    lines = [f"Dear {r.subject_ref.split(',')[0] if r.subject_type == 'individual' else 'customer'},", "", f"You asked us for {what}. This is our answer.", ""]
    if r.kind == "access":
        lines.append("A copy is attached. It lists your profile and where your data is kept.")
    elif r.kind == "correction":
        lines.append("We have changed the details you asked us to change.")
    else:
        lines.append("We have removed your personal details and closed your access.")
    if keep:
        lines += ["", "Some records must stay. The law and our record keeping rules require it:"] + [f"- {k['class'].replace('_', ' ')}: {k['reason']}" for k in keep]
    lines += ["", f"Reference {r.id}. If you disagree with this answer, reply to this letter."]
    return "\n".join(lines)


async def respond(s: AsyncSession, ctx, rid: str) -> PrivacyRequest:  # noqa: ANN001
    r = await _get(s, rid, "fulfilled")
    r.response_text = letter(r)
    await audit(s, ctx, "privacy.response_drafted", "privacy_request", r.id, reason="Response letter written")
    return r


async def close(s: AsyncSession, ctx, rid: str) -> PrivacyRequest:  # noqa: ANN001
    r = await _get(s, rid, "fulfilled")
    if not r.response_text:
        raise AppError("VALIDATION_ERROR", "Write the response letter before you close the request.")
    r.status, r.closed_at = "closed", utcnow()
    await audit(s, ctx, "privacy.request_closed", "privacy_request", r.id, after={"on_time": r.closed_at <= r.due_at}, reason="Closed")
    return r


def view(r: PrivacyRequest) -> dict:
    now = utcnow()
    left = (r.due_at - (r.closed_at or now)).days
    return {"id": r.id, "kind": r.kind, "subject_type": r.subject_type, "subject_ref": r.subject_ref, "jurisdiction": r.jurisdiction, "status": r.status, "due_at": r.due_at.isoformat(), "days_left": left,
            "overdue": r.status != "closed" and now > r.due_at, "inventory": r.inventory_json, "conflicts": r.conflicts_json, "plan": r.plan_json, "response": r.response_text, "details": r.details, "created_at": r.created_at.isoformat()}
