"""Batches (PAY-04, XFER-03): many payments under ONE approval (up to 200 wires, 500 transfers, large ACH batches) with a combined NACHA file."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.filestore import store
from app.core.types import utcnow, uuid7
from app.domain.approvals import service as approvals
from app.domain.payments import messages, rules, service as svc, statemachine as sm
from app.formats import nacha
from app.models.accounts import Account, AccountGroupMember
from app.models.identity import LegalEntity
from app.models.ops import ApprovalRequest
from app.models.payments import Payee, Payment, PaymentBatch

LIMITS = {"wire_domestic": 200, "wire_intl": 200, "book": 500, "ach_credit": 50000, "ach_debit": 50000, "instant": 500, "check": 1000}


async def create_batch(s: AsyncSession, ctx: Ctx, name: str | None, entries: list[dict], common: dict, skip_errors: bool = False) -> tuple[PaymentBatch, list[dict]]:
    """Validates every row (row-level errors returned); creates DRAFT payments linked to a batch."""
    rail = common["rail"]
    cap = LIMITS.get(rail, 200)
    if len(entries) > cap:
        raise AppError("VALIDATION_ERROR", f"A {rail.replace('_', ' ')} batch can hold at most {cap:,} entries.")
    if not entries:
        raise AppError("VALIDATION_ERROR", "Add at least one entry.")
    batch = PaymentBatch(id=uuid7(), company_id=ctx.company_id, name=name or f"Batch {clock.now():%Y-%m-%d %H:%M}", rail=rail, type=common["payment_type"], status="DRAFT", created_by=ctx.user_id)
    s.add(batch)
    await s.flush()
    errors: list[dict] = []
    ok: list[Payment] = []
    for i, e in enumerate(entries, start=1):
        try:
            async with s.begin_nested():
                p, _w = await svc.create(s, ctx, {**common, **e, "entry_mode": "batch"}, batch_id=batch.id)
                ok.append(p)
        except AppError as ex:
            errors.append({"row": i, "code": ex.code, "message": ex.message, "fields": ex.details.get("fields", [])})
    if errors and not skip_errors:
        raise AppError("VALIDATION_ERROR", f"{len(errors)} of {len(entries)} rows have errors. Fix them or choose to skip the rows with errors.", {"row_errors": errors[:200]})
    if not ok:
        raise AppError("VALIDATION_ERROR", "No valid rows to create.", {"row_errors": errors[:200]})
    batch.count = len(ok)
    batch.total = sum((p.base_amount or p.amount for p in ok), Decimal(0))
    batch.currency = "USD"
    await audit(s, ctx, "payment_batch.created", "payment_batch", batch.id, after={"count": batch.count, "total": str(batch.total), "rail": rail})
    return batch, errors


async def submit_batch(s: AsyncSession, ctx: Ctx, batch: PaymentBatch, request=None) -> PaymentBatch:  # noqa: ANN001
    pays = list((await s.scalars(select(Payment).where(Payment.batch_id == batch.id, Payment.status == "DRAFT"))).all())
    if not pays:
        raise AppError("INVALID_TRANSITION", "This batch has no drafts to submit.")
    total_base = sum((p.base_amount or Decimal(0) for p in pays), Decimal(0))
    first = pays[0]
    # initiation checks for the whole batch (limits are per transaction and cumulative)
    from app.entitlements import service as ents

    await ents.check_limits(s, ctx.company_id, ctx.user_id, rules.rail_key(first), first.sec_code, "USD", first.debit_account_id, total_base, "initiate")
    if request is not None:
        from app.auth import service as auth

        if float(total_base) >= float(ctx.setting("step_up_threshold", 10000)):
            await auth.require_step_up(s, request, ctx, "submit_batch", {"count": len(pays), "total": str(total_base)})
    for p in pays:
        await sm.transition(s, p, "PENDING_APPROVAL", ctx.user.display_name, f"Submitted in batch {batch.name}", ctx=ctx)
    grp = list((await s.scalars(select(AccountGroupMember.group_id).where(AccountGroupMember.account_id == first.debit_account_id))).all())
    facts = {"rail": first.rail, "payment_type": first.payment_type, "payment_subtype": first.payment_subtype, "currency": "USD", "base_amount": total_base, "amount": total_base,
             "debit_account_id": first.debit_account_id, "group_ids": grp, "new_payee": any(p.payee_id is None for p in pays), "country": first.country, "from_template": False,
             "initiator_id": ctx.user_id, "entry_mode": "batch"}
    req = await approvals.create_request(s, ctx, "batch", batch.id, facts, f"Batch '{batch.name}': {len(pays)} payments, {total_base:,.2f} USD", total_base, "USD")
    batch.status = "PENDING_APPROVAL" if req.status != "approved" else batch.status
    for p in pays:
        p.approvals_required = sum(lv["k"] for lv in req.levels_json)
        p.behaviour_json = {**(p.behaviour_json or {}), "approval_request_id": req.id}
    await audit(s, ctx, "payment_batch.submitted", "payment_batch", batch.id, after={"count": len(pays)})
    return batch


@approvals.on_approved("batch")
async def _batch_approved(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    batch = await s.get(PaymentBatch, req.object_id)
    if batch is None:
        return
    pays = list((await s.scalars(select(Payment).where(Payment.batch_id == batch.id, Payment.status == "PENDING_APPROVAL"))).all())
    company_sep = bool(ctx.setting("separate_release", False)) if ctx else False
    for p in pays:
        p.approved_at = utcnow()
        p.approved_by = ctx.user_id if ctx else None
        p.approvals_done = p.approvals_required
        await sm.transition(s, p, "APPROVED", ctx.user.display_name if ctx else "system", f"Batch approved", ctx=ctx)
        if company_sep:
            await sm.transition(s, p, "PENDING_RELEASE", "system", "Waiting for release", ctx=ctx)
        else:
            await svc.proceed(s, p, ctx)
    batch.status = "PENDING_RELEASE" if company_sep else "APPROVED"
    if not company_sep:
        await finalize_files(s, batch)


@approvals.on_rejected("batch")
async def _batch_rejected(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    batch = await s.get(PaymentBatch, req.object_id)
    if batch is None:
        return
    for p in (await s.scalars(select(Payment).where(Payment.batch_id == batch.id, Payment.status == "PENDING_APPROVAL"))).all():
        await sm.transition(s, p, "REJECTED_BY_APPROVER", ctx.user.display_name if ctx else "approver", "Batch rejected", ctx=ctx)
    batch.status = "REJECTED"


async def release_batch(s: AsyncSession, ctx: Ctx, batch: PaymentBatch, request=None) -> int:  # noqa: ANN001
    n = 0
    for p in (await s.scalars(select(Payment).where(Payment.batch_id == batch.id, Payment.status == "PENDING_RELEASE"))).all():
        await svc.release(s, ctx, p, request if n == 0 else None)
        n += 1
    batch.status = "RELEASED"
    await finalize_files(s, batch)
    return n


async def finalize_files(s: AsyncSession, batch: PaymentBatch) -> None:
    """One combined NACHA file per ACH batch (the per-payment messages were used for validation)."""
    if batch.rail not in ("ach_credit", "ach_debit"):
        return
    pays = list((await s.scalars(select(Payment).where(Payment.batch_id == batch.id, Payment.status.in_(("AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED", "SCHEDULED"))))).all())
    if not pays:
        return
    first = pays[0]
    debit = await s.get(Account, first.debit_account_id)
    le = await s.get(LegalEntity, debit.legal_entity_id) if debit else None
    entries = []
    for p in pays:
        b = p.one_time_payee_json or {}
        tc = ("22" if b.get("account_type") != "savings" else "32") if p.rail == "ach_credit" else ("27" if b.get("account_type") != "savings" else "37")
        entries.append(nacha.AchEntry(tc, b.get("routing_number") or "", rules.snap_number(b), nacha.cents(p.amount), p.reference[-15:], (b.get("name") or "")[:22], [], p.trace_number or "", p.reference))
    tax = "".join(c for c in ((le.tax_id if le else "") or "") if c.isdigit()) or "1234567890"
    batch_rec = nacha.AchBatch((le.name if le else "COMPANY")[:16], f"1{tax}"[:10], first.sec_code or "CCD", first.ach_entry_desc or messages.ENTRY_DESC.get(first.payment_type, "PAYMENT"),
                               date.fromisoformat(first.effective_date or first.value_date), messages.DEMO_ABA[:8], entries=entries, same_day=first.same_day_ach)
    text = nacha.build_file([batch_rec], messages.DEMO_ABA, f"1{tax}"[:10], "DEMO BANK", (le.name if le else "COMPANY")[:23])
    key = store.put(f"outbound/{batch.company_id}/batch-{batch.id[:8]}.ach", text.encode())
    batch.batch_number = f"{batch.id[:6]}"
    from app.models.platform import FileExchangeItem

    s.add(FileExchangeItem(id=uuid7(), company_id=batch.company_id, direction="out", kind="payments", format="nacha", filename=f"batch-{batch.id[:8]}.ach", file_key=key, status="processed",
                           size_bytes=len(text), rows_total=len(entries), rows_ok=len(entries)))


_ = (func, Payee)
