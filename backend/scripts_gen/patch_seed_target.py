p = "app/seed/ops_seed.py"
s = open(p, encoding="utf-8").read()
old = '''def _credit(s: Session, rng: random.Random, ctx: dict) -> None:
    """Loans, revolvers and letters of credit with schedules; live balances come from the loan accounts."""
    from sqlalchemy import select

    from app.models.accounts import AccountBalance
    from app.models.ops import Loan, LoanSchedule
'''
new = '''def _ensure_below_target(s: Session, ctx: dict) -> None:
    """The demo always has one target-balance account that is under its target, so the 'below target' filter, alert and sweep have something to show."""
    from app.models.accounts import Account, AccountBalance
    from sqlalchemy import select

    accts = s.scalars(select(Account).where(Account.target_balance.is_not(None), Account.status == "open").order_by(Account.id)).all()
    if not accts:
        return
    bals = {a.id: s.get(AccountBalance, a.id) for a in accts}
    if any(b is not None and b.current_ledger < a.target_balance for a in accts if (b := bals[a.id]) is not None):
        return
    a = accts[0]
    b = bals[a.id]
    if b is not None:
        low = (a.target_balance * Decimal("0.62")).quantize(Decimal("0.01"))
        b.current_ledger = b.opening_ledger = low
        if hasattr(b, "current_available"):
            b.current_available = b.opening_available = low


def _credit(s: Session, rng: random.Random, ctx: dict) -> None:
    """Loans, revolvers and letters of credit with schedules; live balances come from the loan accounts."""
    from sqlalchemy import select

    from app.models.accounts import AccountBalance
    from app.models.ops import Loan, LoanSchedule

    _ensure_below_target(s, ctx)
'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
