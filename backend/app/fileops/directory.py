"""FOPS-39: bank directory files (FI-050 FedACH, FI-059 Fedwire, FI-060 SWIFT BIC). A bank that is removed is listed with everything that uses it, its client admins are told, and new payments to it are blocked until it comes back."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import uuid7
from app.domain.alerts import service as alerts
from app.models.payments import ApprovedBank, BankDirectory, Payee, PayeeAccount, PaymentTemplate
from app.models.sam import BlockedBank

REMOVED = "DL"
CHANGED = "CH"
ABA = re.compile(r"^\d{9}$")
BIC = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
REASON = "Removed from the bank directory by the file {file}. New payments to this bank are blocked until it is listed again."
FLAG = {"FI-050": "ach_participant", "FI-059": "wire_participant"}


def ident_type(iface_id: str) -> str:
    return "bic" if iface_id == "FI-060" else "aba"


def valid_identifier(iface_id: str, ident: str) -> bool:
    return bool(BIC.match(ident) if ident_type(iface_id) == "bic" else ABA.match(ident))


async def impact(s: AsyncSession, ident: str, typ: str) -> dict:
    """What depends on this bank: recipient accounts (and their recipients), templates for those recipients, and approved-bank entries, grouped by client."""
    cond = PayeeAccount.routing_number == ident if typ == "aba" else func.substr(PayeeAccount.bic, 1, 8) == ident[:8]
    rows = (await s.execute(select(PayeeAccount.id, PayeeAccount.payee_id, PayeeAccount.company_id).where(cond))).all()
    payees = {r[1] for r in rows}
    companies = {r[2] for r in rows}
    tpl = (await s.execute(select(PaymentTemplate.id, PaymentTemplate.company_id).where(PaymentTemplate.payee_id.in_(payees)))).all() if payees else []
    ab_cond = ApprovedBank.bank_identifier == ident if typ == "aba" else ApprovedBank.bank_identifier.like(f"{ident[:8]}%")
    approved = (await s.execute(select(ApprovedBank.id, ApprovedBank.company_id).where(ab_cond))).all()
    companies |= {t[1] for t in tpl} | {a[1] for a in approved}
    return {"identifier": ident, "type": typ, "recipient_accounts": len(rows), "recipients": len(payees), "templates": len(tpl), "approved_bank_entries": len(approved), "companies": sorted(companies)}


async def apply(st) -> None:  # noqa: ANN001
    """Load stage for the three directory files. Writes nothing in a sandbox or test run, but still reports the impact."""
    s: AsyncSession = st.s
    iid = st.iface["id"]
    typ = ident_type(iid)
    flag = FLAG.get(iid)
    removed, changed, added = [], [], 0
    for r in st.records:
        ident = (r.get("key") or "").strip().upper()
        name = (r.get("description") or "").strip()[:120]
        code = (r.get("status") or "").strip().upper()
        row = await s.get(BankDirectory, (ident, typ))
        if code == REMOVED:
            imp = await impact(s, ident, typ)
            imp["name"] = row.name if row else name
            removed.append(imp)
            if st.sandbox or row is None and not imp["recipient_accounts"]:
                continue
            if row is not None:
                if flag:
                    setattr(row, flag, False)
                if not flag or not (row.ach_participant or row.wire_participant):
                    await s.delete(row)
            b = await s.scalar(select(BlockedBank).where(BlockedBank.identifier == ident))
            reason = REASON.format(file=st.name)
            if b is None:
                s.add(BlockedBank(id=uuid7(), identifier=ident, identifier_type=typ, reason=reason, status="blocked"))
            else:
                b.status, b.reason = "blocked", reason
            continue
        if st.sandbox:
            continue
        if row is None:
            row = BankDirectory(identifier=ident, type=typ, name=name or ident, country=ident[4:6] if typ == "bic" else "US")
            s.add(row)
            added += 1
        elif code == CHANGED and name and name != row.name:
            changed.append({"identifier": ident, "type": typ, "old_name": row.name, "new_name": name, **await impact(s, ident, typ)})
            row.name = name
        if flag:
            setattr(row, flag, True)
        b = await s.scalar(select(BlockedBank).where(BlockedBank.identifier == ident, BlockedBank.status == "blocked", BlockedBank.reason.like("Removed from the bank directory%")))
        if b is not None:
            b.status = "released"                                                                        # the bank is listed again, so payments to it can go ahead
    if not st.sandbox:
        for imp in removed:
            for cid in imp["companies"]:
                await alerts.emit(s, "directory.bank_removed", cid, user_ids=await alerts._admins(s, cid), title=f"{imp['name']} ({imp['identifier']}) was removed from the bank directory",
                                  body="New payments to this bank are blocked. Update the recipients that use it.", link="/payees", dedupe_key=f"dirrm:{imp['identifier']}:{cid}")
    st.run.params_json = {**(st.run.params_json or {}), "directory_impact": {"removed": removed, "changed": changed, "added": added}}
    st.tables = {"bank_directory": added + len(changed) + len(removed)}
    st.counts["loaded"] = len(st.records)
