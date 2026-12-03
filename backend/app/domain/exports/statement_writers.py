"""Statement-style export writers (RPT-06): BAI2, MT940, MT942, camt.052/053/054, QuickBooks QBO (OFX) and IIF.
Rows come from the transactions source ordered by account then date. Closing balance is the account's current ledger and the
opening balance is closing minus the net of the exported rows, so a date-limited export always balances."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.core import security
from app.core.clock import clock
from app.core.db import read_session
from app.domain.exports.service import Dataset, register_writer
from app.formats import bai2 as B
from app.formats import iso20022 as X
from app.formats import swift_mt as M
from app.models.accounts import Account, AccountBalance

Progress = Callable[[int], Awaitable[None]]


def _d(s: str | None) -> date:
    return date.fromisoformat(s) if s else clock.today()


def _signed(r: dict) -> Decimal:
    a = Decimal(str(r.get("amount") or 0))
    return a if r.get("dc") == "C" else -a


async def _collect(ds: Dataset) -> tuple["OrderedDict[str, list[dict]]", dict[str, tuple[Account, AccountBalance | None]]]:
    by: "OrderedDict[str, list[dict]]" = OrderedDict()
    async for r in ds.rows:
        by.setdefault(r["account_id"], []).append(r)
    async with read_session() as s:
        info = {}
        for aid in by:
            info[aid] = (await s.get(Account, aid), await s.get(AccountBalance, aid))
        for a, _b in info.values():
            s.expunge(a)
    return by, info


def _number(a: Account) -> str:
    try:
        return security.decrypt(a.account_number_enc)
    except Exception:  # noqa: BLE001
        return f"****{a.account_number_last4}"


def _bal(rows: list[dict], b: AccountBalance | None) -> tuple[Decimal, Decimal]:
    closing = b.current_ledger if b is not None else Decimal(0)
    return closing - sum((_signed(r) for r in rows), Decimal(0)), closing


async def write_bai2(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
    by, info = await _collect(ds)
    accts, n = [], 0
    for aid, rows in by.items():
        a, b = info[aid]
        op, cl = _bal(rows, b)
        acc = B.Bai2Account(account_number=_number(a), currency=a.currency, summary={"010": op, "015": cl, "045": b.current_available if b else cl})
        for r in rows:
            acc.transactions.append(B.Bai2Txn(type_code=r.get("bai_type_code") or ("165" if r["dc"] == "C" else "475"), amount=Decimal(str(r["amount"])), bank_ref=r.get("bank_ref") or "", customer_ref=r.get("customer_ref") or "",
                                              text=(r.get("description") or "") + ((" " + r["remittance_text"]) if options.get("include_addenda") and r.get("remittance_text") else "")))
            n += 1
        accts.append(acc)
    path.write_text(B.build("DEMOBANK", "CLIENT", clock.now(), accts), encoding="utf-8")
    return n


def _mt_statements(by, info) -> tuple[list[M.MtStatement], int]:  # noqa: ANN001
    out, n = [], 0
    for i, (aid, rows) in enumerate(by.items(), start=1):
        a, b = info[aid]
        op, cl = _bal(rows, b)
        st = M.MtStatement(reference=f"STMT{i:05d}", account=_number(a), currency=a.currency, statement_no=f"{i:05d}/001", opening=op, closing=cl, opening_date=_d(rows[0]["posted_date"]), closing_date=_d(rows[-1]["posted_date"]),
                           available_closing=b.current_available if b else None)
        for r in rows:
            st.lines.append(M.MtLine(value_date=_d(r.get("value_date") or r["posted_date"]), entry_date=_d(r["posted_date"]), credit=r["dc"] == "C", amount=Decimal(str(r["amount"])), type_code="NTRF",
                                     reference=(r.get("customer_ref") or "NONREF")[:16], bank_reference=(r.get("bank_ref") or "")[:16], details=(r.get("description") or "")[:100]))
            n += 1
        out.append(st)
    return out, n


async def write_mt940(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
    by, info = await _collect(ds)
    sts, n = _mt_statements(by, info)
    path.write_text("\n".join(M.build_mt940(s) for s in sts), encoding="utf-8")
    return n


async def write_mt942(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
    by, info = await _collect(ds)
    sts, n = _mt_statements(by, info)
    path.write_text("\n".join(M.build_mt942(s.reference, s.account, s.currency, s.statement_no, clock.now(), s.lines) for s in sts), encoding="utf-8")
    return n


def _camt(kind: str):  # noqa: ANN202
    async def writer(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
        by, info = await _collect(ds)
        sts, n = [], 0
        for i, (aid, rows) in enumerate(by.items(), start=1):
            a, b = info[aid]
            op, cl = _bal(rows, b)
            entries = []
            for r in rows:
                amt = Decimal(str(r["amount"]))
                entries.append(X.CamtEntry(amount=amt, currency=a.currency, credit=r["dc"] == "C", booking_date=_d(r["posted_date"]), value_date=_d(r.get("value_date") or r["posted_date"]), status="BOOK" if r.get("status") == "posted" else "PDNG",
                                           reference=r.get("bank_ref"), bank_tx_code=("PMNT", "RCDT" if r["dc"] == "C" else "ICDT", "ESCT"), end_to_end_id=r.get("end_to_end_id"), uetr=r.get("uetr"), counterparty=r.get("counterparty_name"),
                                           remittance=[x for x in (r.get("remittance_text"),) if x] if options.get("include_addenda") else [], info=(r.get("description") or "")[:100]))
                n += 1
            f, t = _d(rows[0]["posted_date"]), _d(rows[-1]["posted_date"])
            sts.append(X.CamtStatement(stmt_id=f"{kind.upper()}-{clock.now():%Y%m%d}-{i:04d}", account_iban=a.iban, account_other=None if a.iban else _number(a), currency=a.currency, owner="Client", opening=op, closing=cl, from_date=f, to_date=t,
                                       entries=entries, available_closing=b.current_available if b else None))
        path.write_bytes(X.build_camt(f"{kind[:4]}.{kind[4:]}.001.08", f"{kind.upper()}-{clock.now():%Y%m%d%H%M%S}", sts))
        return n

    return writer


async def write_qbo(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
    """QuickBooks Web Connect (OFX 1.x SGML) bank statement."""
    by, info = await _collect(ds)
    n = 0
    now = clock.now().strftime("%Y%m%d%H%M%S")
    parts = ["OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\nCHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n<OFX>\n<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS>"
             f"<DTSERVER>{now}<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1>\n<BANKMSGSRSV1>"]
    for aid, rows in by.items():
        a, b = info[aid]
        _op, cl = _bal(rows, b)
        parts.append(f"<STMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS><STMTRS><CURDEF>{a.currency}<BANKACCTFROM><BANKID>{a.routing_number or '021000021'}<ACCTID>{_number(a)}<ACCTTYPE>CHECKING</BANKACCTFROM>"
                     f"<BANKTRANLIST><DTSTART>{rows[0]['posted_date'].replace('-', '')}<DTEND>{rows[-1]['posted_date'].replace('-', '')}")
        for r in rows:
            amt = _signed(r)
            parts.append(f"<STMTTRN><TRNTYPE>{'CREDIT' if amt >= 0 else 'DEBIT'}<DTPOSTED>{r['posted_date'].replace('-', '')}<TRNAMT>{amt:f}<FITID>{(r.get('bank_ref') or r['id'])[:30]}"
                         f"<NAME>{(r.get('counterparty_name') or r.get('description') or '')[:32]}<MEMO>{(r.get('description') or '')[:60]}</STMTTRN>")
            n += 1
        parts.append(f"</BANKTRANLIST><LEDGERBAL><BALAMT>{cl:f}<DTASOF>{now}</LEDGERBAL></STMTRS></STMTTRNRS>")
    parts.append("</BANKMSGSRSV1></OFX>\n")
    path.write_text("\n".join(parts), encoding="ascii", errors="replace")
    return n


async def write_iif(path: Path, ds: Dataset, options: dict, progress: Progress, total_hint: int | None = None) -> int:
    """QuickBooks IIF transaction import."""
    by, info = await _collect(ds)
    n = 0
    lines = ["!TRNS\tTRNSTYPE\tDATE\tACCNT\tNAME\tAMOUNT\tDOCNUM\tMEMO", "!SPL\tTRNSTYPE\tDATE\tACCNT\tNAME\tAMOUNT\tDOCNUM\tMEMO", "!ENDTRNS"]
    for aid, rows in by.items():
        a, _b = info[aid]
        acct = a.nickname or f"Bank {a.account_number_last4}"
        for r in rows:
            amt = _signed(r)
            dt = datetime.strptime(r["posted_date"], "%Y-%m-%d").strftime("%m/%d/%Y")
            name = (r.get("counterparty_name") or "").replace("\t", " ")
            memo = (r.get("description") or "").replace("\t", " ")
            lines.append(f"TRNS\t{'DEPOSIT' if amt >= 0 else 'CHECK'}\t{dt}\t{acct}\t{name}\t{amt:f}\t{r.get('check_number') or ''}\t{memo}")
            lines.append(f"SPL\t{'DEPOSIT' if amt >= 0 else 'CHECK'}\t{dt}\t{'Uncategorized Income' if amt >= 0 else 'Uncategorized Expense'}\t{name}\t{-amt:f}\t{r.get('check_number') or ''}\t{memo}")
            lines.append("ENDTRNS")
            n += 1
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return n


register_writer("bai2", "bai", "text/plain", write_bai2)
register_writer("mt940", "sta", "text/plain", write_mt940)
register_writer("mt942", "sta", "text/plain", write_mt942)
register_writer("camt052", "xml", "application/xml", _camt("camt052"))
register_writer("camt053", "xml", "application/xml", _camt("camt053"))
register_writer("camt054", "xml", "application/xml", _camt("camt054"))
register_writer("qbo", "qbo", "application/vnd.intu.qbo", write_qbo)
register_writer("iif", "iif", "text/plain", write_iif)
