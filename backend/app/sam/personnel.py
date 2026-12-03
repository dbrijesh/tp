"""Bank personnel (SAM-94..99): the HR feed, leavers and approval limits. A termination takes effect at once: the login is suspended, sessions end and open portfolio work moves to a named person."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.fileops import ConfigChange
from app.models.identity import User, UserSession
from app.models.sam import HoldingCompany, Personnel
from app.sam.config import applier

LIMIT_KEYS = {"wire_release": "Wire release", "cutoff_extension_minutes": "Cut-off extension (minutes)", "limit_exceedance": "Limit exceedance", "bank_adjustment": "Bank adjustment"}
MONEY_KEYS = {"wire_release", "limit_exceedance", "bank_adjustment"}


def to_units(key: str, v) -> int:  # noqa: ANN001
    """Wire value -> stored value. Money is a decimal string over the wire and ten-thousandths in the database."""
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise AppError("VALIDATION_ERROR", f"{LIMIT_KEYS.get(key, key)} must be a number.") from None
    if d < 0:
        raise AppError("VALIDATION_ERROR", f"{LIMIT_KEYS.get(key, key)} cannot be negative.")
    return int(d * 10_000) if key in MONEY_KEYS else int(d)


def from_units(key: str, v: int) -> str:
    return f"{Decimal(v) / 10_000:.2f}" if key in MONEY_KEYS else str(v)


def view(p: Personnel) -> dict:
    return {"id": p.id, "employee_id": p.employee_id, "user_id": p.user_id, "name": p.name, "title": p.title, "department": p.department, "team": p.team, "region": p.region, "branch": p.branch, "manager_employee_id": p.manager_employee_id,
            "email": p.email, "phone": p.phone, "status": p.status, "start_date": p.start_date, "end_date": p.end_date, "sso_id": p.sso_id, "skills": p.skills_json or [],
            "limits": {k: from_units(k, v) for k, v in (p.limits_json or {}).items()}, "reassigned_to": p.reassigned_to}


async def by_employee(s: AsyncSession, eid: str) -> Personnel:
    p = await s.scalar(select(Personnel).where(Personnel.employee_id == eid))
    if p is None:
        raise AppError("NOT_FOUND", "No employee with that ID.")
    return p


async def portfolio(s: AsyncSession, p: Personnel) -> list[dict]:
    if not p.user_id:
        return []
    rows = (await s.scalars(select(HoldingCompany).where(or_(HoldingCompany.relationship_manager_id == p.user_id, HoldingCompany.treasury_officer_id == p.user_id)).order_by(HoldingCompany.name))).all()
    return [{"id": h.id, "name": h.name, "role": "Relationship manager" if h.relationship_manager_id == p.user_id else "Treasury officer"} for h in rows]


async def leave(s: AsyncSession, ctx, p: Personnel, reassign_to: str | None, end_date: str | None = None) -> dict:  # noqa: ANN001
    """SAM-96 leaver: revoke access, end sessions, hand the portfolio to someone else and record who."""
    if p.status == "terminated":
        raise AppError("ALREADY_ACTIONED", "This person has already left.")
    if p.user_id and getattr(ctx, "user_id", None) == p.user_id:
        raise AppError("FORBIDDEN", "You cannot end your own access.")
    heir_id = reassign_to or p.manager_employee_id
    heir = await by_employee(s, heir_id) if heir_id else None
    if heir is None or heir.status != "active" or heir.id == p.id:
        raise AppError("VALIDATION_ERROR", "Choose an active colleague to receive the open work.")
    moved = 0
    if p.user_id:
        u = await s.get(User, p.user_id)
        if u is not None:
            u.status = "suspended"
            for sess in (await s.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None)))).all():
                sess.revoked_at = utcnow()
        if not heir.user_id and await portfolio(s, p):
            raise AppError("VALIDATION_ERROR", "This person looks after customers. Choose a colleague who has a staff login to take them over.")
        if heir.user_id:
            for col in ("relationship_manager_id", "treasury_officer_id"):
                r = await s.execute(update(HoldingCompany).where(getattr(HoldingCompany, col) == p.user_id).values({col: heir.user_id}))
                moved += r.rowcount or 0
    p.status, p.end_date, p.reassigned_to = "terminated", end_date or clock.today().isoformat(), heir.employee_id
    await audit(s, ctx, "personnel.left", "personnel", p.employee_id, after={"reassigned_to": heir.employee_id, "portfolio_moved": moved})
    return {"employee_id": p.employee_id, "reassigned_to": heir.employee_id, "portfolio_moved": moved}


FEED_FIELDS = ("name", "title", "department", "team", "region", "branch", "manager_employee_id", "email", "phone", "start_date", "sso_id")


async def sync(s: AsyncSession, ctx, rows: list[dict]) -> dict:  # noqa: ANN001
    """FI-126 (simulated): upsert by employee ID. A termination dated today or earlier ends access now; a future date is kept for the next feed."""
    created = updated = left = 0
    today = clock.today().isoformat()
    for r in rows:
        p = await s.scalar(select(Personnel).where(Personnel.employee_id == r["employee_id"]))
        if p is None:
            p = Personnel(employee_id=r["employee_id"], name=r["name"], user_id=None)
            s.add(p)
            created += 1
        else:
            updated += 1
        for f in FEED_FIELDS:
            if r.get(f) is not None:
                setattr(p, f, r[f])
        if not p.user_id and r.get("login_id"):
            u = await s.scalar(select(User).where(User.login_id == r["login_id"], User.user_type == "bank"))
            p.user_id = u.id if u else None
        st = r.get("status") or "active"
        if st == "terminated" and p.status != "terminated":
            if (r.get("end_date") or today) <= today:
                await s.flush()
                await leave(s, ctx, p, r.get("reassign_to"), r.get("end_date"))
                left += 1
            else:
                p.end_date = r["end_date"]
        elif st in ("active", "on_leave"):
            p.status = st
        await s.flush()
    await audit(s, ctx, "personnel.synced", "personnel", None, after={"created": created, "updated": updated, "left": left})
    return {"created": created, "updated": updated, "left": left}


@applier("staff_limit")
async def _apply_limits(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    p = await by_employee(s, ch.object_key)
    p.limits_json = dict((ch.before_json if back else ch.after_json).get("limits", {}))
