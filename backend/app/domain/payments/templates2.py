"""Template gaps (SPEC_ENHANCEMENTS NOTE-09, NOTE-35..37): transfer templates for 1-M and M-1, template group types, the run-time amount grid and multi-template initiation."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.types import uuid7
from app.domain.payments import service as svc
from app.domain.payments import transfers2
from app.domain.payments.templates_router import draft_from_template
from app.models.accounts import Account
from app.models.enh18 import InitiationSet
from app.models.payments import Payment, PaymentTemplate, TemplateGroup, TemplateGroupMember

router = APIRouter(tags=["templates"])

# group type -> template types that may join (None = anything) and how a run of the group is approved
GROUP_TYPES: dict[str, dict] = {
    "general": {"label": "General", "accepts": None, "approval": "rules"},
    "large_payment": {"label": "Large payment", "accepts": {"wire_domestic", "wire_intl"}, "approval": "always"},
    "international": {"label": "International payment", "accepts": {"wire_intl", "ach_iat"}, "approval": "always"},
    "payroll": {"label": "Payroll", "accepts": {"ach_ppd", "ach_ccd"}, "approval": "always"},
    "vendor": {"label": "Vendor", "accepts": {"ach_ccd", "ach_ctx", "wire_domestic", "wire_intl"}, "approval": "rules"},
    "tax": {"label": "Tax", "accepts": {"tax"}, "approval": "rules"},
    "child_support": {"label": "Child support", "accepts": {"child_support"}, "approval": "rules"},
    "intercompany": {"label": "Intercompany", "accepts": {"transfer_multi", "wire_domestic"}, "approval": "rules"},
}


def _check_members(gtype: str, temps: list[PaymentTemplate]) -> None:
    acc = GROUP_TYPES[gtype]["accepts"]
    if acc is None:
        return
    bad = [t for t in temps if t.template_type not in acc]
    if bad:
        raise AppError("VALIDATION_ERROR", f"A {GROUP_TYPES[gtype]['label']} group cannot take the template '{bad[0].name}' ({bad[0].template_type.replace('_', ' ')}).")


class TypeIn(BaseModel):
    group_type: str


async def _members(db: AsyncSession, gid: str) -> list[PaymentTemplate]:
    return list((await db.scalars(select(PaymentTemplate).join(TemplateGroupMember, TemplateGroupMember.template_id == PaymentTemplate.id).where(TemplateGroupMember.group_id == gid))).all())


@router.get("/template-group-types")
async def group_types(ctx: Ctx = Depends(require("templates.view"))):
    return {"items": [{"type": k, "label": v["label"], "accepts": sorted(v["accepts"]) if v["accepts"] else "any", "approval": v["approval"]} for k, v in GROUP_TYPES.items()]}


@router.post("/template-groups/{gid}/type")
async def set_type(gid: str, body: TypeIn, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.group_type not in GROUP_TYPES:
        raise AppError("VALIDATION_ERROR", f"Group type must be one of {', '.join(GROUP_TYPES)}.")
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    _check_members(body.group_type, await _members(db, g.id))
    g.group_type = body.group_type
    await audit(db, ctx, "template_group.type", "template_group", g.id, after={"type": body.group_type})
    return {"id": g.id, "group_type": g.group_type}


@router.post("/template-groups/{gid}/members/{tid}")
async def add_member(gid: str, tid: str, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Adds one template; the group's type decides if it fits."""
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    t = await get_scoped(db, ctx, PaymentTemplate, tid)
    _check_members(g.group_type, [t])
    if await db.get(TemplateGroupMember, (g.id, t.id)) is None:
        db.add(TemplateGroupMember(group_id=g.id, template_id=t.id))
    return {"ok": True}


# ---- run-time grid (NOTE-36, NOTE-37) -----------------------------------------------------------------------------------------------
class Line(BaseModel):
    template_id: str
    amount: str | None = None
    skip: bool = False


class GridIn(BaseModel):
    lines: list[Line] = Field(min_length=1, max_length=200)
    value_date: date | None = None
    submit: bool = False
    name: str | None = Field(default=None, max_length=100)


class SelectIn(BaseModel):
    template_ids: list[str] = Field(min_length=1, max_length=200)


def _row(t: PaymentTemplate) -> dict:
    return {"template_id": t.id, "name": t.name, "rail": t.rail, "payment_type": t.payment_type, "currency": (t.payload_json or {}).get("currency", "USD"), "default_amount": (t.payload_json or {}).get("amount"),
            "amount_editable": "amount" in (t.editable_fields or []), "status": t.status}


def _totals(rows: list[tuple[str, str, Decimal]]) -> dict:
    out: dict = {"by_currency": {}, "by_rail": {}}
    for cur, rail, amt in rows:
        out["by_currency"][cur] = format(Decimal(out["by_currency"].get(cur, "0")) + amt, "f")
        out["by_rail"][rail] = format(Decimal(out["by_rail"].get(rail, "0")) + amt, "f")
    return out


@router.get("/template-groups/{gid}/grid")
async def group_grid(gid: str, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    return {"group": {"id": g.id, "name": g.name, "group_type": g.group_type}, "rows": [_row(t) for t in await _members(db, g.id) if t.status == "active"]}


@router.post("/templates/grid")
async def selection_grid(body: SelectIn, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-37: the same grid for any templates picked from the list."""
    return {"rows": [_row(await get_scoped(db, ctx, PaymentTemplate, i)) for i in body.template_ids]}


async def _run_lines(db: AsyncSession, ctx: Ctx, request: Request, body: GridIn, name: str, source: str, group: TemplateGroup | None) -> dict:
    made, errors, rows = [], [], []
    for i, ln in enumerate(body.lines, start=1):
        if ln.skip:
            continue
        try:
            t = await get_scoped(db, ctx, PaymentTemplate, ln.template_id)
            if group is not None:
                _check_members(group.group_type, [t])
            if ln.amount is not None:
                try:
                    bad = Decimal(ln.amount) <= 0
                except InvalidOperation as e:
                    raise AppError("VALIDATION_ERROR", "The amount is not a number.") from e
                if bad:
                    raise AppError("VALIDATION_ERROR", "The amount must be above zero.")
            async with db.begin_nested():
                p, _w = await draft_from_template(db, ctx, t, ln.amount, body.value_date, {}, "template_group" if group else "template_selection", group.id if group else None)
            made.append(p)
            rows.append((p.currency, p.rail, p.base_amount or p.amount))
        except AppError as e:
            errors.append({"line": i, "template_id": ln.template_id, "reason": e.message})
    if not made:
        raise AppError("VALIDATION_ERROR", errors[0]["reason"] if errors else "Every line was skipped. Nothing to create.")
    st = InitiationSet(id=uuid7(), company_id=ctx.company_id, name=body.name or name, source=source, group_id=group.id if group else None, payment_ids_json=[p.id for p in made],
                       totals_json=_totals(rows), created_by=ctx.user_id)
    db.add(st)
    for p in made:
        p.behaviour_json = {**(p.behaviour_json or {}), "initiation_set_id": st.id}
        if body.submit:
            await svc.submit(db, ctx, p, request)
    await audit(db, ctx, "initiation_set.created", "initiation_set", st.id, after={"count": len(made), "errors": len(errors)})
    return {"set_id": st.id, "count": len(made), "errors": errors, "totals": st.totals_json, "payments": [{"id": p.id, "reference": p.reference, "status": p.status} for p in made]}


@router.post("/template-groups/{gid}/run-grid")
async def run_grid(gid: str, body: GridIn, request: Request, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-36: set each amount, one value date, skip lines, then submit. Lines that fail are reported; the rest go ahead."""
    g = await get_scoped(db, ctx, TemplateGroup, gid)
    return await _run_lines(db, ctx, request, body, g.name, "group", g)


@router.post("/templates/initiate")
async def initiate_selected(body: GridIn, request: Request, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-37: wires and ACH together become separate payments under one initiation set."""
    return await _run_lines(db, ctx, request, body, "Selected templates", "selection", None)


@router.get("/initiation-sets/{sid}")
async def get_set(sid: str, ctx: Ctx = Depends(require("templates.view")), db: AsyncSession = Depends(get_db, scope="function")):
    st = await get_scoped(db, ctx, InitiationSet, sid)
    pays = (await db.scalars(select(Payment).where(Payment.id.in_(st.payment_ids_json)))).all()
    statuses: dict = {}
    for p in pays:
        statuses[p.status] = statuses.get(p.status, 0) + 1
    return {"id": st.id, "name": st.name, "source": st.source, "totals": st.totals_json, "status_counts": statuses,
            "payments": [{"id": p.id, "reference": p.reference, "rail": p.rail, "status": p.status, "amount": format(p.amount, "f")} for p in pays]}


# ---- transfer templates (NOTE-09) ------------------------------------------------------------------------------------------------------------
class TransferTemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    mode: str = Field(pattern="^(single|loan|one_to_many|many_to_one)$")
    one_account_id: str
    legs: list[transfers2.Leg] = Field(min_length=1, max_length=200)
    allow_amount_change: bool = True


@router.post("/transfer-templates")
async def create_transfer_template(body: TransferTemplateIn, ctx: Ctx = Depends(require("templates.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.mode in ("single", "loan") and len(body.legs) != 1:
        raise AppError("VALIDATION_ERROR", "A single or loan transfer template has exactly one leg.")
    for aid in [body.one_account_id, *[lg.account_id for lg in body.legs]]:
        a = await db.get(Account, aid)
        if a is None or a.company_id not in ctx.company_ids:
            raise AppError("NOT_FOUND", "An account in this template was not found.")
    t = PaymentTemplate(id=uuid7(), company_id=ctx.company_id, name=body.name, template_type="transfer_multi", rail="book", payment_type="transfer", mode="repetitive", kind="transfer",
                        editable_fields=["amount"] if body.allow_amount_change else [], status="active", debit_account_id=body.one_account_id,
                        payload_json={"transfer_mode": body.mode, "one_account_id": body.one_account_id, "legs": [lg.model_dump(mode="json") for lg in body.legs]}, created_by=ctx.user_id)
    db.add(t)
    await audit(db, ctx, "template.created", "payment_template", t.id, after={"name": t.name, "mode": body.mode, "legs": len(body.legs)})
    return {"id": t.id, "name": t.name, "mode": body.mode, "legs": len(body.legs)}


class TransferRun(BaseModel):
    amounts: dict[str, str] = {}   # leg account id -> amount, when the template allows changes
    skip: list[str] = []           # leg account ids to leave out
    value_date: date | None = None
    submit: bool = False


@router.post("/transfer-templates/{tid}/run")
async def run_transfer_template(tid: str, body: TransferRun, request: Request, ctx: Ctx = Depends(require("templates.use")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, PaymentTemplate, tid)
    if t.kind != "transfer" or t.status != "active":
        raise AppError("VALIDATION_ERROR", "This is not an active transfer template.")
    pl = t.payload_json
    if body.amounts and "amount" not in (t.editable_fields or []):
        raise AppError("FORBIDDEN", "This template does not allow changing amounts.")
    legs = [transfers2.Leg(**{**lg, "amount": body.amounts.get(lg["account_id"], lg.get("amount"))}) for lg in pl["legs"] if lg["account_id"] not in body.skip]
    if not legs:
        raise AppError("VALIDATION_ERROR", "Every leg was skipped. Nothing to transfer.")
    mode = pl["transfer_mode"]
    if mode in ("one_to_many", "many_to_one"):
        res = await transfers2._fan(db, ctx, request, transfers2.FanIn(legs=legs, one_account_id=pl["one_account_id"], value_date=body.value_date, submit=body.submit, name=t.name), mode)
        return {**res, "count": len(res["created"])}
    lg = legs[0]
    if not lg.amount:
        raise AppError("VALIDATION_ERROR", "Enter an amount.")
    p = await transfers2._make(db, ctx, request, mode, uuid7(), pl["one_account_id"], lg.account_id, Decimal(lg.amount), lg.memo, body.value_date, body.submit)
    return {"count": 1, "payments": [{"id": p.id, "reference": p.reference, "status": p.status}]}
