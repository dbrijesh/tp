"""Positive pay and ACH authorization interfaces from addendum v2.2.

FI-127  ACH authorization data from PEP+ (rules made or changed in PEP+ appear in the portal marked "Source: PEP+")
FI-128  ACH review/post items (entries PEP+ already posted, for the client to accept or return before the cut-off)
FI-040  decisions on those review items            FI-130  decisions on authorization exceptions
FI-136  final disposition from SMS/ARP, with a full trail on every exception

Record conventions (the layouts are fixed width, 80 characters):
  FI-127  key = rule reference, account, value_date = expiry (00000000 = none), amount = maximum, status = AD add / CH change / DL delete, description = company ID (10) + originator name (20)
  FI-128  key = entry reference, account, amount, status = DB, description = company ID (10) + originator name (17) + entry class (3)
  FI-136  key = check number or entry reference, account, amount, status = PD paid / RT returned / DF default applied / CL cleared by the bank, description = reason
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.fileops import codec, registry
from app.models.accounts import Account
from app.models.fileops import RejectRecord
from app.models.identity import Company
from app.models.ops import AchFilterRule, PPException

REVIEW = "POSTED_REVIEW"
FINAL = {"PD": "paid", "RT": "returned", "DF": "defaulted", "CL": "cleared"}
SENT = {"paid": "PD", "returned": "RT", "defaulted": "DF"}                                  # what we told the host, in the host's codes
RETURN_CODE = re.compile(r"^R\d{2}$")


def is_review(e: PPException) -> bool:
    return REVIEW in (e.reason_codes or [])


def review_only():
    """SQL condition for ACH review items (a JSON list, so compare on its text)."""
    return cast(PPException.reason_codes, String).like(f"%{REVIEW}%")


def add_trail(e: PPException, step: str, detail: str, ref: str | None = None) -> None:
    """One line of the exception's history. `ref` is the file or interface the step came from."""
    e.trail_json = [*(e.trail_json or []), {"at": utcnow().isoformat(), "step": step, "detail": detail, "ref": ref}]


def _company_and_name(desc: str) -> tuple[str, str]:
    d = (desc or "")
    return d[:10].strip(), d[10:30].strip()


# ---- FI-127 ------------------------------------------------------------------------------------------------------------
async def load_auth_rules(st) -> None:  # noqa: ANN001
    """Adds, changes and deletes of ACH authorization rules held by PEP+. A rule the portal sent is matched by its reference; anything else is new with source PEP+."""
    from app.fileops.handlers import account_map
    s: AsyncSession = st.s
    amap = await account_map(s)
    added = changed = removed = 0
    undo: dict = {}
    for r in st.records:
        ref = (r.get("key") or "").strip()
        acct_id = amap[(r.get("account") or "").strip()]
        cid, name = _company_and_name(r.get("description") or "")
        code = (r.get("status") or "").strip().upper()
        row = await s.scalar(select(AchFilterRule).where(AchFilterRule.account_id == acct_id, (AchFilterRule.rule_ref == ref) | (AchFilterRule.id == ref)).limit(1))
        exp = r.get("value_date")
        exp_s = exp.isoformat() if hasattr(exp, "isoformat") and exp and 1 < exp.year < 9999 else None
        amt = Decimal(str(r.get("amount") or 0))
        if code == "DL":
            if row is not None:
                undo[row.id] = {"expires_at": row.expires_at, "sync_status": row.sync_status}
                row.expires_at = (clock.today() - timedelta(days=1)).isoformat()
                row.sync_status = "Removed in PEP+"
                removed += 1
            continue
        if row is None:
            a = await s.get(Account, acct_id)
            row = AchFilterRule(id=uuid7(), company_id=a.company_id, account_id=acct_id, mode="allow_listed", direction="debit", originator_company_id=cid or None, originator_name=name or None,
                                max_amount=amt or None, sec_codes=[], expires_at=exp_s, rule_type="threshold" if amt else "any", approval_status="approved", sync_status="Synced", source="PEP+", rule_ref=ref,
                                description=f"Created in PEP+ ({ref})")
            s.add(row)
            added += 1
        else:
            undo[row.id] = {"max_amount": str(row.max_amount) if row.max_amount is not None else None, "expires_at": row.expires_at}
            row.max_amount, row.expires_at, row.sync_status, row.rule_ref = amt or None, exp_s, "Synced", row.rule_ref or ref
            if cid:
                row.originator_company_id = cid
            changed += 1
    # a full file (not a delta) lists every rule PEP+ holds for the accounts it mentions: a portal rule that is missing from it is a difference for BJ-21
    diffs: list[dict] = []
    if "delta" not in st.name.lower():
        seen = {amap[(r.get("account") or "").strip()]: set() for r in st.records}
        for r in st.records:
            seen[amap[(r.get("account") or "").strip()]].add((r.get("key") or "").strip())
        for acct_id, refs in seen.items():
            for row in (await s.scalars(select(AchFilterRule).where(AchFilterRule.account_id == acct_id, AchFilterRule.source == "portal", AchFilterRule.sync_status.in_(("Synced", "Sent"))))).all():
                if row.id not in refs and (row.rule_ref or "") not in refs:
                    diffs.append({"rule_id": row.id, "account_id": acct_id, "difference": "Missing in PEP+"})
    st.run.params_json = {**(st.run.params_json or {}), "rules": {"added": added, "changed": changed, "removed": removed}, "reconciliation": diffs}
    st.tables = {"ach_filter_rule": added + changed + removed}
    st.undo = {"ach_rules": undo}
    st.counts["loaded"] = added + changed + removed


# ---- FI-128 ------------------------------------------------------------------------------------------------------------
async def load_review_items(st) -> None:  # noqa: ANN001
    """Posted ACH entries for review. Each becomes an open exception with the review reason and the company's decision cut-off."""
    from app.domain.pospay.service import decision_cutoff
    from app.fileops.handlers import account_map
    s: AsyncSession = st.s
    amap = await account_map(s)
    today = st.as_of or clock.today().isoformat()
    n = 0
    ids = []
    for r in st.records:
        ref = (r.get("key") or "").strip()[:40]
        a = await s.get(Account, amap[(r.get("account") or "").strip()])
        if await s.scalar(select(PPException.id).where(PPException.account_id == a.id, PPException.ach_entry_ref == ref)):
            continue
        d = r.get("description") or ""
        e = PPException(id=uuid7(), company_id=a.company_id, account_id=a.id, kind="ach", ach_entry_ref=ref, amount=Decimal(str(r.get("amount") or 0)), originator_company_id=d[:10].strip() or None,
                        originator_name=d[10:27].strip() or "Unknown originator", sec_code=(d[27:30].strip() or None), reason_codes=[REVIEW], status="open", exception_date=today,
                        decision_cutoff_at=decision_cutoff(await s.get(Company, a.company_id)))
        add_trail(e, "Received from PEP+", f"Posted entry {ref} sent for review", st.iface["host_file_name"])
        s.add(e)
        ids.append(e.id)
        n += 1
    st.tables = {"pp_exception": n}
    st.undo = {"pp_exceptions": ids}
    st.counts["loaded"] = n


# ---- decisions out (FI-040, FI-130, and the trail on FI-068) ----------------------------------------------------------------------
def _lines(rows: list[PPException], note) -> tuple[list[str], Decimal]:  # noqa: ANN001
    lines, total = [], Decimal(0)
    for e in rows:
        ref = (e.ach_entry_ref or e.check_number or "")[:12]
        verb = "P" if e.status == "paid" else "R"
        lines.append(f"D{ref:<12}{verb:<2}{int(e.amount * 100):015d}{(e.return_reason or '')[:3]:<3}".ljust(80))
        total += e.amount
        note(e)
    return lines, total


async def extract_ach_decisions(s: AsyncSession, iface: dict, review: bool) -> tuple[str, bytes, int, Decimal]:
    """FI-040 (review=True) and FI-130 (review=False): decided ACH exceptions that have not gone out yet."""
    today = clock.today().isoformat()
    q = select(PPException).where(PPException.kind == "ach", PPException.status.in_(("paid", "returned", "defaulted")), PPException.exception_date <= today)
    rows = [e for e in (await s.scalars(q)).all() if is_review(e) == review and not any(t["step"].startswith("Decision sent") for t in (e.trail_json or []))]
    host = iface.get("host_file_name") or iface["id"]
    lines, total = _lines(rows, lambda e: add_trail(e, "Decision sent", f"{'Pay' if e.status == 'paid' else 'Return'} sent to the bank on {iface['id']}", host))
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    body = "\n".join([f"H{today.replace('-', '')}{iface['id']:<8}0001".ljust(80), *lines, f"T{len(lines):08d}{int(total * 100):015d}".ljust(80)]) + "\n"
    return f"{host}_{stamp}.dat", body.encode(), len(rows), total


# ---- FI-136 ------------------------------------------------------------------------------------------------------------
async def load_final_disposition(st) -> None:  # noqa: ANN001
    """SMS/ARP's last word on each item. If it differs from what we sent, it goes to the ops queue as a rejected record (SAM-84) for a person to look at."""
    s: AsyncSession = st.s
    n = 0
    mismatches = []
    for r in st.records:
        ref = (r.get("key") or "").strip()
        final = FINAL[(r.get("status") or "").strip().upper()]
        e = await _find(s, ref, (r.get("account") or "").strip())
        before = e.status
        e.final_status, e.final_at = final, utcnow()
        add_trail(e, "Final disposition", f"The bank confirmed: {final}{(' - ' + r['description'].strip()) if (r.get('description') or '').strip() else ''}", st.iface["host_file_name"])
        sent = {"paid": "paid", "returned": "returned", "defaulted": "defaulted"}.get(before)
        if sent and final != "cleared" and final != sent and not (before == "defaulted" and final in ("returned", "paid")):
            mismatches.append({"exception_id": e.id, "sent": before, "final": final})
            s.add(RejectRecord(id=uuid7(), run_id=st.run.id, interface_code=st.iface["id"], record_no=r.get("_no", 0), raw=f"{ref} {before} -> {final}", parsed_json={"exception_id": e.id, "sent": before, "final": final},
                               error=f"We sent {before} but the bank finished it as {final}. Check the item with the bank.", field="status", status="open"))
        n += 1
    st.run.params_json = {**(st.run.params_json or {}), "mismatches": mismatches}
    st.tables = {"pp_exception": n}
    st.counts["loaded"] = n
    st.counts["mismatched"] = len(mismatches)


async def _find(s: AsyncSession, ref: str, account: str) -> PPException:
    q = select(PPException).where((PPException.check_number == ref) | (PPException.ach_entry_ref == ref)).order_by(PPException.created_at.desc())
    return (await s.scalars(q.limit(1))).first()


async def known_item(s: AsyncSession, ref: str) -> bool:
    return await s.scalar(select(PPException.id).where((PPException.check_number == ref) | (PPException.ach_entry_ref == ref)).limit(1)) is not None


# ---- simulator ------------------------------------------------------------------------------------------------------------------
async def sample(s: AsyncSession, iface: dict, variant: str, company_id: str | None) -> tuple[str, bytes]:
    """A file built from current data, so a simulated drop loads cleanly."""
    from app.fileops import sim
    code, handler = iface["id"], iface["handler"]
    lay = registry.get_layout(iface["layout"])
    recs = {r.code: r for r in lay.records}
    today = clock.today().isoformat()
    rows = [codec.build_record({"rec": "H", "file_date": today, "interface": code, "seq": 1}, lay, recs["H"])]
    n, total = 0, Decimal(0)
    if handler == "pp_final_in":
        q = select(PPException, Account.account_number_enc).join(Account, Account.id == PPException.account_id).where(PPException.status.in_(("paid", "returned", "defaulted")), PPException.final_status.is_(None))
        if company_id:
            q = q.where(PPException.company_id == company_id)
        from app.core import security
        for e, enc in (await s.execute(q.order_by(PPException.created_at).limit(3))).all():
            ref = e.ach_entry_ref or e.check_number or ""
            rows.append(codec.build_record({"rec": "D", "key": ref, "account": security.decrypt(enc), "value_date": today, "amount": e.amount, "status": SENT[e.status], "description": "Confirmed"}, lay, recs["D"]))
            n, total = n + 1, total + e.amount
    else:
        for i, (a, _b, num) in enumerate(await sim._accounts(s, 3, company_id)):
            if handler == "ach_auth_in":
                row = {"key": f"PEPR{clock.today():%m%d}{i:03d}", "status": "AD", "amount": Decimal("5000.00"), "description": "1234567890" + "PEP SAMPLE ORIGINATOR".ljust(20)[:20]}
            else:
                row = {"key": f"PEPE{clock.today():%m%d}{i:03d}", "status": "DB", "amount": Decimal("1250.00") + i, "description": "9876543210" + "SAMPLE UTILITY".ljust(17)[:17] + "CCD"}
            rows.append(codec.build_record({"rec": "D", "account": num, "value_date": "9999-12-31" if handler == "ach_auth_in" else today, **row}, lay, recs["D"]))
            n, total = n + 1, total + row["amount"]
    rows.append(codec.build_record({"rec": "T", "count": n + (1 if variant == "bad_trailer" else 0), "total": total}, lay, recs["T"]))
    return f"{code}_{sim._stamp()}.dat", codec.join_records(rows, lay)
