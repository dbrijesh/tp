import asyncio
from sqlalchemy import select
from app.core.db import read_session
from app.models.payments import Payment
async def main():
    async with read_session() as s:
        for r in ("PAY-2026-000654","PAY-2026-000041"):
            p=await s.scalar(select(Payment).where(Payment.reference==r))
            print(r, p and (p.status,p.company_id[:8],p.return_code if hasattr(p,'return_code') else None, p.value_date))
        rows=(await s.execute(select(Payment.reference,Payment.status).where(Payment.status.in_(["RETURNED"])).limit(5))).all()
        print(rows)
asyncio.run(main())
