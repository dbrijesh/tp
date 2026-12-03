"""Other control-panel scenarios (SPEC 10): multi-bank reporting file drop."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.deps import build_ctx
from app.core.errors import AppError
from app.domain.integrations.router import generate_outbound
from app.models.accounts import Account
from app.models.identity import Company, User
from app.simulators.control import register_scenario


async def multibank_files(s: AsyncSession, p: dict) -> dict:
    """Drops BAI2, MT940/942 and camt.053 files for 'other bank' accounts into the file exchange inbox."""
    co = await s.scalar(select(Company).where(Company.short_code == p.get("company", "northwind")))
    u = await s.scalar(select(User).where(User.company_id == co.id, User.status == "active").limit(1))
    ctx = await build_ctx(s, u.id, co.id)
    ext = (await s.scalars(select(Account.id).where(Account.company_id == co.id, Account.is_external.is_(True), Account.status == "open"))).all()
    if not ext:
        raise AppError("NOT_FOUND", "This client has no external-bank accounts.")
    today = clock.today()
    out = []
    for kind in ("bai2", "mt940", "mt942", "camt053"):
        item = await generate_outbound(s, ctx, kind, (today - timedelta(days=3)).isoformat(), today.isoformat(), list(ext), "multi-bank drop")
        item.direction = "in"
        item.filename = f"otherbank_{item.filename}"
        out.append({"kind": kind, "file": item.filename, "rows": item.rows_total})
    return {"accounts": len(ext), "files": out}


register_scenario("multibank_files", "Files", "Drop multi-bank statement files (BAI2, MT940/942, camt.053) into the inbox", multibank_files)
