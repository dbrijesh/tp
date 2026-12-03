"""Seed touches the AI agents rely on: target balances on operating accounts, so "anything below target" has something to find (SPEC_AGENTS 1.2)."""
from __future__ import annotations

import hashlib
from decimal import Decimal

from sqlalchemy import select

from app.models.accounts import Account, AccountBalance


def seed_ai(s, rng, ctx) -> None:  # noqa: ANN001
    rows = s.execute(select(Account, AccountBalance.current_available).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.is_external.is_(False), Account.status == "open", Account.target_balance.is_(None), Account.account_subtype.in_(("operating", "commercial_checking", "disbursement", "payroll", "concentration_master")) | Account.account_subtype.like("fx_dda_%"))).all()
    n = 0
    for a, avail in rows:
        if avail is None or Decimal(avail) <= 0:
            continue
        bucket = int(hashlib.sha256(a.id.encode()).hexdigest(), 16) % 10
        if bucket < 2:       # a fifth sit below their target
            a.target_balance = (Decimal(avail) * Decimal("1.15")).quantize(Decimal("1000"))
        elif bucket < 6:     # a few more are comfortably above theirs
            a.target_balance = (Decimal(avail) * Decimal("0.80")).quantize(Decimal("1000"))
        else:
            continue
        n += 1
    print(f"  ai targets: {n} accounts")
