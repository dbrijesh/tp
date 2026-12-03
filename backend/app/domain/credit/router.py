"""Loans and credit (LOAN-01..06) and card programmes (CARD-01..05)."""
from __future__ import annotations

import io
import random
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.approvals import service as approvals
from app.domain.payments import service as pay
from app.domain.messaging import service as msg
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.ops import Card, CardProgram, CardTransaction, Loan, LoanSchedule

router = APIRouter(tags=["credit"])


@approvals.on_approved("card_limit")
async def _limit_approved(s: AsyncSession, req, ctx) -> None:  # noqa: ANN001
    c = await s.get(Card, req.object_id)
    if c is not None and c.pending_limit is not None:
        c.credit_limit, c.pending_limit = c.pending_limit, None


@approvals.on_rejected("card_limit")
async def _limit_rejected(s: AsyncSession, req, ctx) -> None:  # noqa: ANN001
    c = await s.get(Card, req.object_id)
    if c is not None:
        c.pending_limit = None
D = Decimal


def _live(l: Loan, b: AccountBalance | None) -> dict:
    """Principal and available credit follow the live ledger of the loan account (drawdowns and payments post there)."""
    d = to_dict(l)
    if b is not None and l.loan_type in ("revolver", "term"):
        principal = abs(b.current_ledger)
        d["principal"] = format(principal, "f")
        if l.credit_limit:
            d["available_credit"] = format(max(l.credit_limit - principal, D(0)), "f")
    d["rate_pct"] = format(l.rate * 100 if l.rate < 1 else l.rate, ".3f")
    d["days_to_due"] = (clock.today() - clock.today()).days if not l.next_due_date else (__import__("datetime").date.fromisoformat(l.next_due_date) - clock.today()).days
    return d


@router.get("/loans")
async def loans(ctx: Ctx = Depends(require("loans.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Loan).where(Loan.company_id.in_(ctx.company_ids), Loan.status != "closed").order_by(Loan.name))).all()
    bals = {b.account_id: b for b in (await db.scalars(select(AccountBalance).where(AccountBalance.account_id.in_([r.account_id for r in rows])))).all()} if rows else {}
    items = [_live(r, bals.get(r.account_id)) for r in rows]
    return {"items": items, "totals": {"principal": format(sum((D(i["principal"]) for i in items), D(0)), "f"), "available_credit": format(sum((D(i["available_credit"] or 0) for i in items), D(0)), "f")}}


@router.get("/loans/{lid}")
async def loan_detail(lid: str, ctx: Ctx = Depends(require("loans.view")), db: AsyncSession = Depends(get_db, scope="function")):
    l = await get_scoped(db, ctx, Loan, lid)
    b = await db.get(AccountBalance, l.account_id)
    sched = (await db.scalars(select(LoanSchedule).where(LoanSchedule.loan_id == l.id).order_by(LoanSchedule.seq))).all()
    hist = (await db.scalars(select(Transaction).where(Transaction.account_id == l.account_id, Transaction.rail == "loan").order_by(Transaction.posted_date.desc()).limit(60))).all()
    return {**_live(l, b), "schedule": [to_dict(s) for s in sched], "payment_history": [{"date": t.posted_date, "type": t.description, "amount": format(t.amount, "f"), "dc": t.dc, "bai": t.bai_type_code} for t in hist]}


@router.get("/loans/{lid}/schedule.csv")
async def schedule_csv(lid: str, ctx: Ctx = Depends(require("loans.view")), db: AsyncSession = Depends(get_db, scope="function")):
    l = await get_scoped(db, ctx, Loan, lid)
    if l.loan_type != "term":
        raise AppError("VALIDATION_ERROR", "Only term loans have an amortisation schedule.")
    out = io.StringIO()
    out.write("seq,due_date,principal,interest,balance,paid\n")
    for s in (await db.scalars(select(LoanSchedule).where(LoanSchedule.loan_id == l.id).order_by(LoanSchedule.seq))).all():
        out.write(f"{s.seq},{s.due_date},{s.principal},{s.interest},{s.balance},{s.paid}\n")
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="amortisation_{l.name}.csv"'})


class DrawIn(BaseModel):
    to_account_id: str
    amount: str
    remittance_text: str | None = None


@router.post("/loans/{lid}/drawdown")
async def drawdown(lid: str, body: DrawIn, ctx: Ctx = Depends(require("loans.drawdown")), db: AsyncSession = Depends(get_db, scope="function")):
    """LOAN-02: a drawdown request is a draft payment (loan > drawdown) the user then submits for approval; limits and cut-off apply."""
    l = await get_scoped(db, ctx, Loan, lid)
    if l.loan_type != "revolver":
        raise AppError("VALIDATION_ERROR", "Drawdowns are only available on revolving lines.")
    b = await db.get(AccountBalance, l.account_id)
    avail = max((l.credit_limit or D(0)) - abs(b.current_ledger), D(0)) if b else l.available_credit
    try:
        amt = D(body.amount)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid amount.") from None
    if amt <= 0 or amt > avail:
        raise AppError("VALIDATION_ERROR", f"The drawdown must be between 0.01 and the available credit of {avail:,.2f}.")
    p, warns = await pay.create(db, ctx, {"rail": "book", "payment_type": "loan", "payment_subtype": "drawdown", "debit_account_id": l.account_id, "credit_account_id": body.to_account_id, "amount": str(amt),
                                          "remittance_text": body.remittance_text or "Revolver drawdown"})
    from app.core.calendars import calendars

    st = calendars.cutoff_status("book_transfer")
    return {"payment_id": p.id, "reference": p.reference, "status": p.status, "warnings": warns, "same_day": bool(st.get("open"))}


class LoanPayIn(BaseModel):
    from_account_id: str
    amount: str
    split: str = Field(default="split", pattern="^(principal|interest|fees|split)$")
    recurring: dict | None = None


@router.post("/loans/{lid}/payment")
async def loan_payment(lid: str, body: LoanPayIn, ctx: Ctx = Depends(require("loans.payment")), db: AsyncSession = Depends(get_db, scope="function")):
    """LOAN-03: principal, interest, fees or split; one-time (a draft payment) or recurring (a recurring series from the draft)."""
    l = await get_scoped(db, ctx, Loan, lid)
    try:
        amt = D(body.amount)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid amount.") from None
    if amt <= 0:
        raise AppError("VALIDATION_ERROR", "Amount must be greater than zero.")
    p, warns = await pay.create(db, ctx, {"rail": "book", "payment_type": "loan", "payment_subtype": f"payment_{body.split}", "debit_account_id": body.from_account_id, "credit_account_id": l.account_id, "amount": str(amt),
                                          "remittance_text": f"Loan payment {l.name}"})
    out = {"payment_id": p.id, "reference": p.reference, "status": p.status, "warnings": warns}
    if body.recurring:
        from app.models.payments import RecurringSeries

        freq = body.recurring.get("frequency", "monthly")
        if freq not in ("weekly", "biweekly", "monthly", "quarterly"):
            raise AppError("VALIDATION_ERROR", "Choose weekly, biweekly, monthly or quarterly.")
        rs = RecurringSeries(id=uuid7(), company_id=ctx.company_id, kind="payment", name=f"Loan payment {l.name}", schedule_json={"frequency": freq}, end_rule_json=body.recurring.get("end") or {"type": "never"},
                             next_run_date=(body.recurring.get("start") or l.next_due_date or clock.today().isoformat()), status="active", auto_approve=False, generated_count=0, lead_days=2,
                             template_payload_json={"rail": "book", "payment_type": "loan", "payment_subtype": f"payment_{body.split}", "debit_account_id": body.from_account_id, "credit_account_id": l.account_id, "amount": str(amt)},
                             created_by=ctx.user_id)
        db.add(rs)
        out["recurring_id"] = rs.id
    return out


@router.get("/letters-of-credit")
async def lcs(ctx: Ctx = Depends(require("loans.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Loan).where(Loan.company_id.in_(ctx.company_ids), Loan.loan_type == "lc"))).all()
    return {"items": [to_dict(r) for r in rows]}


# ================================================================ cards
def _card(c: Card) -> dict:
    d = to_dict(c)
    d["utilisation_pct"] = round(float(c.spend_mtd / c.credit_limit * 100), 1) if c.credit_limit else 0
    d["mcc_block_names"] = [R_MCC.get(x, x) for x in (c.mcc_blocks or [])]
    return d


R_MCC: dict[str, str] = {"7995": "Gambling", "5813": "Bars", "6010": "Cash advance", "5993": "Tobacco", "7273": "Dating services", "5921": "Liquor stores"}


@router.get("/cards/overview")
async def overview(ctx: Ctx = Depends(require("cards.view")), db: AsyncSession = Depends(get_db, scope="function")):
    progs = (await db.scalars(select(CardProgram).where(CardProgram.company_id.in_(ctx.company_ids)))).all()
    n = dict((await db.execute(select(Card.status, func.count()).where(Card.company_id.in_(ctx.company_ids)).group_by(Card.status))).all())
    return {"programs": [to_dict(p) for p in progs], "cards_by_status": n, "mcc_options": R_MCC}


@router.get("/cards")
async def cards(status: str | None = None, q: str | None = None, ctx: Ctx = Depends(require("cards.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Card).where(Card.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(Card.status == status)
    if q:
        stmt = stmt.where(Card.holder_name.ilike(f"%{q}%") | (Card.last4 == q))
    return {"items": [_card(c) for c in (await db.scalars(stmt.order_by(Card.holder_name).limit(500))).all()]}


class CardReq(BaseModel):
    holder_name: str = Field(min_length=2, max_length=80)
    credit_limit: str
    mcc_blocks: list[str] = []
    program_id: str | None = None


@router.post("/cards")
async def request_card(body: CardReq, ctx: Ctx = Depends(require("cards.admin")), db: AsyncSession = Depends(get_db, scope="function")):
    """CARD-02: issue request. The card starts as pending_issue and becomes active when the bank fulfils it (service request opened)."""
    prog = await db.get(CardProgram, body.program_id) if body.program_id else await db.scalar(select(CardProgram).where(CardProgram.company_id.in_(ctx.company_ids)))
    if prog is None or prog.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "No card programme found.")
    try:
        lim = D(body.credit_limit)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid limit.") from None
    if lim <= 0 or lim > D(500000):
        raise AppError("VALIDATION_ERROR", "A card limit must be between 1 and 500,000.")
    bad = [m for m in body.mcc_blocks if m not in R_MCC]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown merchant category {bad[0]}.")
    c = Card(id=uuid7(), company_id=prog.company_id, program_id=prog.id, holder_name=body.holder_name, last4=f"{random.randint(0, 9999):04d}", card_type="physical", status="pending_issue", credit_limit=lim, spend_mtd=D(0),
             mcc_blocks=body.mcc_blocks, single_use=False, expires=(clock.today() + timedelta(days=365 * 3)).strftime("%m/%y"), created_by=ctx.user_id)
    db.add(c)
    await db.flush()
    sr = await msg.create_service_request(db, ctx, "card_request", {"card_type": "New card", "cardholder": body.holder_name, "card_id": c.id}, subject=f"New card for {body.holder_name}")
    await audit(db, ctx, "card.requested", "card", c.id, after={"holder": body.holder_name, "limit": str(lim)})
    return {**_card(c), "service_request": sr.reference}


class CardAction(BaseModel):
    action: str = Field(pattern="^(suspend|unsuspend|close|activate)$")


@router.post("/cards/{cid}/action")
async def card_action(cid: str, body: CardAction, ctx: Ctx = Depends(require("cards.admin")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, Card, cid)
    allowed = {"suspend": ("active",), "unsuspend": ("suspended",), "close": ("active", "suspended", "pending_issue"), "activate": ("pending_issue",)}
    if c.status not in allowed[body.action]:
        raise AppError("INVALID_TRANSITION", f"A {c.status.replace('_', ' ')} card cannot be {body.action}d.")
    c.status = {"suspend": "suspended", "unsuspend": "active", "close": "closed", "activate": "active"}[body.action]
    await audit(db, ctx, f"card.{body.action}", "card", c.id)
    return _card(c)


class LimitIn(BaseModel):
    credit_limit: str


@router.post("/cards/{cid}/limit")
async def change_limit(cid: str, body: LimitIn, ctx: Ctx = Depends(require("cards.admin")), db: AsyncSession = Depends(get_db, scope="function")):
    """Limit changes need approval: stored as a pending limit and a request to the approvers."""
    from app.domain.approvals import service as appr

    c = await get_scoped(db, ctx, Card, cid)
    try:
        lim = D(body.credit_limit)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid limit.") from None
    if lim <= 0 or lim > D(500000):
        raise AppError("VALIDATION_ERROR", "A card limit must be between 1 and 500,000.")
    if c.pending_limit is not None:
        raise AppError("CONFLICT", "A limit change is already waiting for approval.")
    c.pending_limit = lim
    req = await appr.create_request(db, ctx, "card_limit", c.id, {"amount": float(lim), "current": float(c.credit_limit)}, f"Card limit {c.holder_name}: {c.credit_limit:,.0f} to {lim:,.0f}", lim, "USD")
    return {**_card(c), "approval_request_id": req.id}


@router.get("/cards/{cid}/transactions")
async def card_txns(cid: str, ctx: Ctx = Depends(require("cards.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, Card, cid)
    rows = (await db.scalars(select(CardTransaction).where(CardTransaction.card_id == c.id).order_by(CardTransaction.at.desc()).limit(200))).all()
    return {"items": [to_dict(r) for r in rows]}


class CtxQ(BaseModel):
    card_id: str | None = None
    merchant: str | None = None
    min_amount: str | None = None
    flagged: bool | None = None
    status: str | None = None
    limit: int = 100
    offset: int = 0


@router.post("/card-transactions/search")
async def search_txns(body: CtxQ, ctx: Ctx = Depends(require("cards.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(CardTransaction, Card.holder_name, Card.last4).join(Card, Card.id == CardTransaction.card_id).where(CardTransaction.company_id.in_(ctx.company_ids))
    if body.card_id:
        stmt = stmt.where(CardTransaction.card_id == body.card_id)
    if body.merchant:
        stmt = stmt.where(CardTransaction.merchant.ilike(f"%{body.merchant}%"))
    if body.min_amount:
        stmt = stmt.where(CardTransaction.amount >= D(body.min_amount))
    if body.flagged is not None:
        stmt = stmt.where(CardTransaction.flagged.is_(body.flagged))
    if body.status:
        stmt = stmt.where(CardTransaction.status == body.status)
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.execute(stmt.order_by(CardTransaction.at.desc()).limit(body.limit).offset(body.offset))).all()
    return {"total": total, "items": [{**to_dict(t), "holder": h, "last4": l4} for t, h, l4 in rows]}


@router.post("/card-transactions/{tid}/flag")
async def flag_txn(tid: str, ctx: Ctx = Depends(require("cards.view")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, CardTransaction, tid)
    t.flagged = not t.flagged
    return {"flagged": t.flagged}


class VirtualIn(BaseModel):
    supplier: str = Field(min_length=2, max_length=80)
    amount: str
    program_id: str | None = None


@router.post("/cards/virtual")
async def virtual_card(body: VirtualIn, ctx: Ctx = Depends(require("cards.admin")), db: AsyncSession = Depends(get_db, scope="function")):
    """CARD-04: a single-use virtual card number for a supplier payment (simulated)."""
    prog = await db.get(CardProgram, body.program_id) if body.program_id else await db.scalar(select(CardProgram).where(CardProgram.company_id.in_(ctx.company_ids)))
    if prog is None:
        raise AppError("NOT_FOUND", "No card programme found.")
    try:
        amt = D(body.amount)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid amount.") from None
    if amt <= 0 or amt > prog.credit_limit - prog.statement_balance:
        raise AppError("VALIDATION_ERROR", "The amount must be above zero and within the programme's remaining limit.")
    pan = "4" + "".join(str(random.randint(0, 9)) for _ in range(15))
    c = Card(id=uuid7(), company_id=prog.company_id, program_id=prog.id, holder_name=f"VIRTUAL - {body.supplier}", last4=pan[-4:], card_type="virtual", status="active", credit_limit=amt, spend_mtd=D(0), mcc_blocks=[],
             single_use=True, expires=(clock.today() + timedelta(days=30)).strftime("%m/%y"), created_by=ctx.user_id)
    db.add(c)
    await audit(db, ctx, "card.virtual_issued", "card", c.id, after={"supplier": body.supplier, "amount": str(amt)})
    return {"id": c.id, "number": " ".join(pan[i:i + 4] for i in range(0, 16, 4)), "cvv": f"{random.randint(0, 999):03d}", "expires": c.expires, "limit": format(amt, "f"), "single_use": True,
            "note": "Shown once. Simulated number for demonstration."}


class CardPayIn(BaseModel):
    from_account_id: str
    amount: str | None = None  # default: statement balance
    program_id: str | None = None


@router.post("/cards/pay-balance")
async def pay_balance(body: CardPayIn, ctx: Ctx = Depends(require("transfers.card.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """CARD-05: pay the card statement balance from a deposit account (a draft card > balance_payment payment)."""
    prog = await db.get(CardProgram, body.program_id) if body.program_id else await db.scalar(select(CardProgram).where(CardProgram.company_id.in_(ctx.company_ids)))
    if prog is None or not prog.payment_account_id:
        raise AppError("NOT_FOUND", "No card programme account found.")
    amt = D(body.amount) if body.amount else prog.statement_balance
    if amt <= 0:
        raise AppError("VALIDATION_ERROR", "There is no balance to pay.")
    p, warns = await pay.create(db, ctx, {"rail": "book", "payment_type": "card", "payment_subtype": "balance_payment", "debit_account_id": body.from_account_id, "credit_account_id": prog.payment_account_id,
                                          "amount": str(amt), "remittance_text": "Card balance payment"})
    return {"payment_id": p.id, "reference": p.reference, "amount": format(amt, "f"), "warnings": warns}


_ = (R, utcnow, Account)
