"""Interface handlers: business validation, reconcile, load, post-process and reversal per interface type (SPEC_ENHANCEMENTS 5.4 stages 11-14).
The nine interfaces named in the phase 16 exit check have real domain handlers; the rest use `generic`, which parses, validates and stages records and records the
target tables it would load (see docs/DECISIONS.md)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.models.accounts import Account, AccountBalance, BalanceSnapshot, Transaction
from app.models.fileops import LoadRegistry, RejectRecord, StagedRecord
from app.models.ops import AchFilterRule, PPException
from app.models.payments import Payment

BAI_RAIL = {"108": "check_deposit", "115": "check_deposit", "142": "ach", "165": "ach", "195": "wire", "191": "wire", "399": "adjustment", "451": "ach", "475": "check_paid",
            "495": "wire", "698": "fee", "501": "ach", "357": "sweep", "275": "interest", "174": "adjustment", "354": "interest"}
SNAP_CODES = {"010": "opening_ledger", "015": "closing_ledger", "040": "opening_available", "045": "closing_available", "072": "float_1day", "074": "float_2plus", "075": "total_float",
              "100": None, "400": None}
STATUS_MAP = {"OP": "open", "CL": "closed", "DO": "dormant", "FR": "frozen"}
BULK_FTS_THRESHOLD = 20_000
_ACCT_CACHE: dict[int, dict[str, str]] = {}


async def account_map(s: AsyncSession) -> dict[str, str]:
    """Plain account number -> account id. Numbers are stored encrypted, so decrypt once per run."""
    key = id(s)
    if key not in _ACCT_CACHE:
        rows = (await s.execute(select(Account.id, Account.account_number_enc).where(Account.account_number_enc.is_not(None)))).all()
        _ACCT_CACHE.clear()
        _ACCT_CACHE[key] = {security.decrypt(enc): aid for aid, enc in rows}
    return _ACCT_CACHE[key]


async def account_type_map(s: AsyncSession) -> dict[str, tuple[str, str]]:
    return {aid: (cat, sub) for aid, cat, sub in (await s.execute(select(Account.id, Account.account_type, Account.account_subtype))).all()}


def type_allowed(iface: dict, cat: str, sub: str) -> bool:
    """FOPS-40: does this account type belong in this interface's file? Interfaces with no `account_types` accept any."""
    allowed = iface.get("account_types")
    if not allowed:
        return True
    return any(a["category"] == cat and (not a.get("subtypes") or sub in a["subtypes"]) for a in allowed)


def type_label(iface: dict) -> str:
    return ", ".join((" / ".join(a.get("subtypes") or [a["category"]])).replace("_", " ") for a in iface.get("account_types", []))


def _kind(st) -> str:  # noqa: ANN001
    return st.iface.get("handler", "generic")


def _prior(st) -> bool:  # noqa: ANN001
    return "prior-day" in st.iface["name"].lower() or "prior day" in st.iface["name"].lower()


# ---- stage 11: business validation -------------------------------------------------------------------------------
async def validate(st) -> None:  # noqa: ANN001
    from app.fileops.pipeline import _add_reject
    k = _kind(st)
    if k in ("bai2_balances", "account_master"):
        amap = await account_map(st.s)
        tmap = await account_type_map(st.s) if st.iface.get("account_types") or k == "bai2_balances" else {}
        keep = []
        by_type: dict[str, int] = {}
        for r in st.records:
            num = (r.get("account") or r.get("account_number") or "").strip()
            if num not in amap:
                _add_reject(st, r.get("_no", 0), num or r.get("_raw", ""), r, f"Account {num or '(blank)'} is not on file for any enrolled client.", "account")
                continue
            cat, sub = tmap.get(amap[num], ("", ""))
            if k == "bai2_balances" and not type_allowed(st.iface, cat, sub):
                _add_reject(st, r.get("_no", 0), num, r, f"Account {num} is a {sub.replace('_', ' ')} account. This file is for {type_label(st.iface)} accounts only. Check which host sent it.", "account_type")
                continue
            by_type[f"{cat}/{sub}"] = by_type.get(f"{cat}/{sub}", 0) + 1
            keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
        if by_type:
            st.counts["by_account_type"] = by_type
    elif k == "nacha_returns":
        keep = []
        for r in st.records:
            ret = next((a for a in r.get("addenda", []) if len(a) >= 18 and a[0] == "R"), None)  # portal convention: reason code (3) + original trace (15)
            if not ret:
                _add_reject(st, r["row"], r["trace"], r, "Return entry has no return reason and original trace in its addenda.", "addenda")
                continue
            orig = ret[3:18].strip()
            p = await st.s.scalar(select(Payment).where(Payment.trace_number == orig))
            if p is None:
                _add_reject(st, r["row"], r["trace"], r, f"No payment found with original trace {orig}.", "trace")
                continue
            r["_payment_id"], r["_code"] = p.id, ret[:3].strip()
            keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "origination_ack":
        keep = []
        for r in st.records:
            key = (r.get("key") or "").strip()  # the fixed layout's key field is 12 wide and a trace is 15, so match on the prefix
            p = await st.s.scalar(select(Payment).where(Payment.trace_number.startswith(key)).limit(1)) if key else None
            if p is None:
                _add_reject(st, r.get("_no", 0), r.get("key", ""), r, f"No payment with trace {r.get('key')}.", "key")
            else:
                r["_payment_id"] = p.id
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "ach_rules_ack":
        keep = []
        for r in st.records:
            if (r.get("status") or "").strip() not in ("AK", "RJ"):
                _add_reject(st, r.get("_no", 0), r.get("key", ""), r, "Status must be AK (accepted) or RJ (rejected).", "status")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k in ("ach_auth_in", "ach_review_in", "pp_final_in"):
        from app.fileops import pospay25
        amap = await account_map(st.s)
        keep = []
        for r in st.records:
            num, ref = (r.get("account") or "").strip(), (r.get("key") or "").strip()
            if num not in amap:
                _add_reject(st, r.get("_no", 0), num or ref, r, f"Account {num or '(blank)'} is not enrolled.", "account")
            elif k == "ach_auth_in" and (r.get("status") or "").strip().upper() not in ("AD", "CH", "DL"):
                _add_reject(st, r.get("_no", 0), ref, r, "Status must be AD (add), CH (change) or DL (delete).", "status")
            elif k == "pp_final_in" and (r.get("status") or "").strip().upper() not in pospay25.FINAL:
                _add_reject(st, r.get("_no", 0), ref, r, "Status must be PD (paid), RT (returned), DF (default applied) or CL (cleared).", "status")
            elif k == "pp_final_in" and not await pospay25.known_item(st.s, ref):
                _add_reject(st, r.get("_no", 0), ref, r, f"No exception with reference {ref} on file.", "key")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "bank_directory":
        from app.fileops import directory
        keep = []
        if st.iface["id"] == "FI-060":  # the SWIFT directory arrives as XML: <bank bic="CHASUS33" name="..." status="OK"/>
            import xml.etree.ElementTree as ET
            try:
                root = ET.fromstring(st.data)
            except ET.ParseError:
                root = None
            st.records = [{"_no": i, "_raw": ET.tostring(e, encoding="unicode")[:120], "key": e.get("bic", ""), "description": e.get("name", ""), "status": e.get("status", "OK")} for i, e in enumerate(root.iter("bank"), 1)] if root is not None else []
        for r in st.records:
            ident = (r.get("key") or "").strip().upper()
            if not directory.valid_identifier(st.iface["id"], ident):
                _add_reject(st, r.get("_no", 0), ident, r, f"{ident or '(blank)'} is not a valid {'BIC' if st.iface['id'] == 'FI-060' else '9-digit routing number'}.", "key")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "arps_exceptions":
        amap = await account_map(st.s)
        keep = []
        for r in st.records:
            if (r.get("account") or "").strip() not in amap:
                _add_reject(st, r.get("_no", 0), r.get("account", ""), r, f"Account {r.get('account')} is not enrolled.", "account")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)


async def reconcile(st) -> None:  # noqa: ANN001
    """Prior-day closing ledger should equal today's opening ledger (warn only)."""
    if _kind(st) != "bai2_balances" or not _prior(st):
        return
    for r in st.records:
        if r.get("_type") != "ACCT":
            continue
        opening = r["summary"].get("010")
        acct_id = (await account_map(st.s)).get(r["account"])
        bal = await st.s.get(AccountBalance, acct_id) if acct_id else None
        if opening is not None and bal is not None and bal.closing_ledger and Decimal(opening) != bal.closing_ledger:
            st.warnings.append(f"Account {r['account'][-4:]}: opening {opening} differs from stored prior close {bal.closing_ledger}.")
            break


# ---- stage 13: load ----------------------------------------------------------------------------------------------
async def load(st) -> None:  # noqa: ANN001
    k = _kind(st)
    fn = {"bai2_balances": _load_bai2, "account_master": _load_master, "nacha_returns": _load_returns, "origination_ack": _load_ack, "arps_exceptions": _load_arps_exceptions,
          "ach_rules_ack": _load_rule_ack, "bank_directory": _load_directory, "ach_auth_in": _load_auth_rules, "ach_review_in": _load_review_items, "pp_final_in": _load_final, "arps_defaults": _load_host_decisions, "arps_paid": _load_noop}.get(k, _load_generic)
    await fn(st)
    st.counts["loaded"] = st.counts.get("loaded", 0) or st.counts["valid"]


async def _load_host_decisions(st) -> None:  # noqa: ANN001
    """PPDEC02: decisions and defaults the host recorded. Each one is added to the trail of the exception it belongs to; items we do not know are counted and skipped."""
    from app.fileops.pospay25 import add_trail
    n = 0
    for r in st.records:
        ref = (r.get("key") or "").strip()
        e = (await st.s.scalars(select(PPException).where((PPException.check_number == ref) | (PPException.ach_entry_ref == ref)).order_by(PPException.created_at.desc()).limit(1))).first()
        if e is None:
            continue
        code = (r.get("status") or "").strip().upper()
        add_trail(e, "Host recorded decision", f"The host recorded {'a default' if code == 'DF' else 'the decision'} ({code or 'no code'})", st.iface.get("host_file_name"))
        n += 1
    st.tables = {"pp_exception": n}
    st.counts["loaded"] = n


async def _load_auth_rules(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_auth_rules(st)


async def _load_review_items(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_review_items(st)


async def _load_final(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_final_disposition(st)


async def _load_directory(st) -> None:  # noqa: ANN001
    from app.fileops import directory
    await directory.apply(st)


async def _load_rule_ack(st) -> None:  # noqa: ANN001
    from app.domain.pospay import ach_rules
    n = 0
    undo = {}
    for r in st.records:
        row = await st.s.scalar(select(AchFilterRule).where(AchFilterRule.id.startswith((r.get("key") or "").strip())).limit(1))
        if row is None:
            continue
        undo[row.id] = {"sync_status": row.sync_status, "sync_reason": row.sync_reason}
        await ach_rules.apply_ack(st.s, row.id, (r.get("status") or "").strip() == "AK", (r.get("description") or "").strip())
        n += 1
    st.tables = {"ach_filter_rule": n}
    st.undo = {"ach_rules": undo}
    st.counts["loaded"] = n


async def _load_noop(st) -> None:  # noqa: ANN001
    st.tables = {"staged_record": len(st.records)}


async def _load_generic(st) -> None:  # noqa: ANN001
    st.tables = {"staged_record": len(st.records), **{t: 0 for t in st.iface.get("loads_into", [])[:1]}}
    st.tables = {"staged_record": len(st.records)}


async def _load_bai2(st) -> None:  # noqa: ANN001
    s, amap = st.s, await account_map(st.s)
    prior = _prior(st)
    asof = st.as_of or clock.today().isoformat()
    tag = st.load_id[:12]
    n_txn = n_bal = 0
    big = sum(len(r.get("transactions", [])) for r in st.records) > BULK_FTS_THRESHOLD
    trigger_sql = None
    if big:  # the search-index trigger fires per row; for a huge file index the batch once at the end instead
        trigger_sql = await s.scalar(text("select sql from sqlite_master where type='trigger' and name='txn_ai'"))
        if trigger_sql:
            await s.execute(text("drop trigger txn_ai"))
    undo_bal: dict = {}
    undo_snap: dict = {}
    for r in st.records:
        if r.get("_type") != "ACCT":
            continue
        aid = amap[r["account"]]
        bal = await s.get(AccountBalance, aid)
        fields = ["opening_ledger", "closing_ledger", "current_ledger", "current_available", "opening_available", "closing_available", "float_1day", "float_2plus", "total_float", "as_of", "prior_day_date"]
        if bal is not None:
            undo_bal[aid] = {f: (str(getattr(bal, f)) if isinstance(getattr(bal, f), Decimal) else (getattr(bal, f).isoformat() if hasattr(getattr(bal, f), "isoformat") else getattr(bal, f))) for f in fields}
        summ = {c: Decimal(v) for c, v in r["summary"].items()}
        if bal is not None:
            for code, col in SNAP_CODES.items():
                if col and code in summ:
                    setattr(bal, col, summ[code])
            if prior:
                bal.prior_day_date = asof
                if "015" in summ:
                    bal.current_ledger = summ["015"]
                if "045" in summ:
                    bal.current_available = summ["045"]
            else:
                if "015" in summ:
                    bal.current_ledger = summ["015"]
                if "045" in summ:
                    bal.current_available = summ["045"]
            bal.source = "fileops"
            n_bal += 1
        for code, amt in summ.items():
            old = await s.get(BalanceSnapshot, (aid, asof, code))
            undo_snap[f"{aid}|{asof}|{code}"] = str(old.amount) if old else None
            if old:
                old.amount, old.source = amt, f"fo:{st.load_id[:8]}"
            else:
                s.add(BalanceSnapshot(account_id=aid, as_of=asof, balance_type_code=code, amount=amt, source=f"fo:{st.load_id[:8]}"))
        acct = await s.get(Account, aid)
        # one query for what is already posted, then a single bulk insert: per-row lookups and ORM objects made 200k-row files take minutes
        seen = {(x[0], x[1], x[2]) for x in (await s.execute(select(Transaction.bank_ref, Transaction.bai_type_code, Transaction.amount).where(Transaction.account_id == aid, Transaction.posted_date == asof))).all()}
        rows = []
        for t in r["transactions"]:
            amt = Decimal(t["amount"])
            ref = (t["bank_ref"] or f"{t['type_code']}-{amt}")[:40]
            key = (ref, t["type_code"], amt)
            if key in seen:
                continue
            seen.add(key)
            code = int(t["type_code"] or 0)
            rows.append(dict(id=uuid7(), company_id=acct.company_id, account_id=aid, posted_date=asof, value_date=asof, report_date=asof, status="posted" if prior else "memo",
                             dc="C" if code < 400 else "D", amount=amt, currency=r["currency"], bai_type_code=t["type_code"], rail=BAI_RAIL.get(t["type_code"], "adjustment"),
                             description=(t["text"] or f"BAI {t['type_code']}")[:240], bank_ref=ref, customer_ref=(t["customer_ref"] or None), batch_number=tag, file_name=st.name[:80],
                             created_at=utcnow(), updated_at=utcnow(), version=1))
        for i in range(0, len(rows), 5000):
            await s.execute(insert(Transaction), rows[i:i + 5000])
        n_txn += len(rows)
        acct.last_activity_date = asof
    if trigger_sql:
        await s.execute(text('insert into txn_fts(rowid, description, counterparty_name, addenda_text, remittance_text) '
                             'select rowid, description, counterparty_name, addenda_text, remittance_text from "transaction" where batch_number = :t'), {"t": tag})
        await s.execute(text(trigger_sql))
    st.tables = {"account_balance": n_bal, "balance_snapshot": len(undo_snap), "transaction": n_txn}
    st.undo = {"balances": undo_bal, "snapshots": undo_snap, "tag": tag}
    st.counts["loaded"] = n_txn + n_bal


async def _load_master(st) -> None:  # noqa: ANN001
    s, amap = st.s, await account_map(st.s)
    undo, n = {}, 0
    for r in st.records:
        a = await s.get(Account, amap[(r.get("account") or "").strip()])
        new = STATUS_MAP.get((r.get("status") or "").strip().upper())
        if new and new != a.status:
            undo[a.id] = {"status": a.status, "branch": a.branch}
            a.status = new
            n += 1
        desc = (r.get("description") or "").strip()
        if desc and a.branch != desc[:60] and new:
            a.branch = desc[:60]
    st.tables = {"account": n, "staged_record": len(st.records)}
    st.undo = {"accounts": undo}
    st.counts["loaded"] = len(st.records)


async def _load_returns(st) -> None:  # noqa: ANN001
    from app.domain.payments import statemachine as sm
    undo = {}
    for r in st.records:
        p = await st.s.get(Payment, r["_payment_id"])
        undo[p.id] = {"status": p.status, "return_code": p.return_code}
        p.return_code = r["_code"]
        if p.is_prenote and p.payee_account_id:  # NOTE-18: a prenote that comes back marks the recipient account Prenote failed
            from app.models.payments import PayeeAccount
            pa = await st.s.get(PayeeAccount, p.payee_account_id)
            if pa is not None:
                undo[p.id]["payee_account"] = {"id": pa.id, "status": pa.status, "code": pa.prenote_return_code}
                pa.status, pa.prenote_return_code = "prenote_failed", r["_code"]
        if sm.can_transition(p.status, "RETURNED"):
            await sm.transition(st.s, p, "RETURNED", "PEP+", f"ACH return {r['_code']}", payload={"trace": r["trace"], "file": st.name}, notify=True)
        elif p.status == "TRANSMITTED":
            p.status = "RETURNED"
    st.tables = {"payment": len(undo)}
    st.undo = {"payments": undo}
    st.counts["loaded"] = len(undo)


async def _load_ack(st) -> None:  # noqa: ANN001
    from app.domain.payments import statemachine as sm
    undo = {}
    for r in st.records:
        p = await st.s.get(Payment, r["_payment_id"])
        undo[p.id] = {"status": p.status, "behaviour": dict(p.behaviour_json or {})}
        ack = (r.get("status") or "AK").strip().upper()
        p.behaviour_json = {**(p.behaviour_json or {}), "fileops_ack": ack, "fileops_ack_file": st.name}
        if ack == "AK" and sm.can_transition(p.status, "ACKNOWLEDGED"):
            await sm.transition(st.s, p, "ACKNOWLEDGED", "PEP+", "Origination acknowledged", notify=False)
        elif ack == "NK" and sm.can_transition(p.status, "REJECTED_BY_BANK"):
            await sm.transition(st.s, p, "REJECTED_BY_BANK", "PEP+", "Origination rejected by PEP+", notify=True)
    st.tables = {"payment": len(undo)}
    st.undo = {"payments": undo}
    st.counts["loaded"] = len(undo)


async def _load_arps_exceptions(st) -> None:  # noqa: ANN001
    from app.domain.pospay.service import decision_cutoff
    from app.models.identity import Company
    s, amap = st.s, await account_map(st.s)
    n = 0
    today = st.as_of or clock.today().isoformat()
    ids = []
    for r in st.records:
        a = await s.get(Account, amap[(r.get("account") or "").strip()])
        ref = (r.get("key") or "").strip()
        if await s.scalar(select(PPException.id).where(PPException.account_id == a.id, PPException.check_number == ref, PPException.exception_date == today)):
            continue
        e = PPException(id=uuid7(), company_id=a.company_id, account_id=a.id, kind="check", check_number=ref[:12], amount=Decimal(str(r.get("amount") or 0)), payee_name=(r.get("description") or "")[:120],
                        reason_codes=["NOT_ISSUED"], status="open", exception_date=today, decision_cutoff_at=decision_cutoff(await s.get(Company, a.company_id)))
        from app.fileops.pospay25 import add_trail
        add_trail(e, "Received from SMS/ARP", f"Exception {ref} loaded", st.iface.get("host_file_name"))
        s.add(e)
        ids.append(e.id)
        n += 1
    st.tables = {"pp_exception": n}
    st.undo = {"pp_exceptions": ids}
    st.counts["loaded"] = n


# ---- stage 14 ----------------------------------------------------------------------------------------------------
async def post(st) -> None:  # noqa: ANN001
    from app.core.events import bus
    k = _kind(st)
    if k == "bai2_balances":
        bus.publish("balances.updated", {"interface": st.iface["id"], "accounts": st.tables.get("account_balance", 0)})
    elif k == "nacha_returns":
        bus.publish("returns.received", {"interface": st.iface["id"], "count": st.counts.get("loaded", 0)})
    elif k == "arps_exceptions":
        bus.publish("exceptions.created", {"interface": st.iface["id"], "count": st.tables.get("pp_exception", 0)})


# ---- reversal ----------------------------------------------------------------------------------------------------
async def reverse(s: AsyncSession, reg: LoadRegistry) -> dict:
    u = reg.undo_json or {}
    out: dict = {}
    if "tag" in u:
        res = await s.execute(delete(Transaction).where(Transaction.batch_number == u["tag"]))
        out["transactions_deleted"] = res.rowcount
        for aid, vals in (u.get("balances") or {}).items():
            bal = await s.get(AccountBalance, aid)
            if bal is None:
                continue
            for f, v in vals.items():
                if f in ("as_of",) and v:
                    from datetime import datetime
                    setattr(bal, f, datetime.fromisoformat(v))
                elif f == "prior_day_date":
                    setattr(bal, f, v)
                else:
                    setattr(bal, f, Decimal(v))
        for key, old in (u.get("snapshots") or {}).items():
            aid, asof, code = key.split("|")
            row = await s.get(BalanceSnapshot, (aid, asof, code))
            if row is None:
                continue
            if old is None:
                await s.delete(row)
            else:
                row.amount = Decimal(old)
        out["balances_restored"] = len(u.get("balances") or {})
    for aid, vals in (u.get("accounts") or {}).items():
        a = await s.get(Account, aid)
        if a:
            a.status, a.branch = vals["status"], vals["branch"]
    for pid, vals in (u.get("payments") or {}).items():
        p = await s.get(Payment, pid)
        if p:
            p.status = vals["status"]
            if "return_code" in vals:
                p.return_code = vals["return_code"]
            if "behaviour" in vals:
                p.behaviour_json = vals["behaviour"]
            if vals.get("payee_account"):
                from app.models.payments import PayeeAccount
                pa = await s.get(PayeeAccount, vals["payee_account"]["id"])
                if pa is not None:
                    pa.status, pa.prenote_return_code = vals["payee_account"]["status"], vals["payee_account"]["code"]
    for rid, vals in (u.get("ach_rules") or {}).items():
        row = await s.get(AchFilterRule, rid)
        if row:
            row.sync_status, row.sync_reason = vals["sync_status"], vals["sync_reason"]
    if u.get("pp_exceptions"):
        await s.execute(delete(PPException).where(PPException.id.in_(u["pp_exceptions"]), PPException.status == "open"))
    return out


async def reprocess_reject(s: AsyncSession, rej: RejectRecord) -> tuple[bool, str]:
    """Re-run one repaired record. For account-keyed interfaces the corrected account number must now resolve."""
    amap = await account_map(s)
    num = (rej.parsed_json.get("account") or rej.parsed_json.get("account_number") or "").strip()
    if rej.field in ("account", "account_number") and num not in amap:
        return False, f"Account {num or '(blank)'} still does not match an enrolled account."
    s.add(StagedRecord(id=uuid7(), load_id=uuid7(), record_no=rej.record_no, record_type="D", raw=rej.raw, parsed_json=rej.parsed_json, status="loaded"))
    return True, "ok"


_ = date
