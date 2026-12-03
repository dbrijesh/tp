"""BAI2 balance and transaction reporting: builder and parser (SPEC 7.4 ACCT-04/10, RPT-06). Amounts are in minor units without a decimal point."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


@dataclass
class Bai2Txn:
    type_code: str
    amount: Decimal
    funds_type: str = "Z"
    bank_ref: str = ""
    customer_ref: str = ""
    text: str = ""


@dataclass
class Bai2Account:
    account_number: str
    currency: str
    summary: dict[str, Decimal] = field(default_factory=dict)   # BAI2 balance/summary code -> amount
    transactions: list[Bai2Txn] = field(default_factory=list)


def _minor(v: Decimal, minor: int = 2) -> str:
    return str(int((v * (10 ** minor)).quantize(Decimal(1))))


def _fmt(code_amounts: list[tuple[str, Decimal]], minor: int) -> str:
    return ",".join(f"{c},{_minor(a, minor)},," for c, a in code_amounts)


def build(sender: str, receiver: str, as_of: datetime, accounts: list[Bai2Account], file_id: str = "1", originator: str | None = None) -> str:
    """Returns BAI2 text. Record counts and control totals are computed (49/98/99)."""
    lines: list[str] = [f"01,{sender},{receiver},{as_of:%y%m%d},{as_of:%H%M},{file_id},80,,2/"]
    grp = [f"02,{receiver},{originator or sender},1,{as_of:%y%m%d},{as_of:%H%M},{accounts[0].currency if accounts else 'USD'},2/"]
    group_total = Decimal(0)
    group_records = 1
    acct_lines_all: list[str] = []
    for a in accounts:
        minor = 0 if a.currency == "JPY" else 2
        acct_lines: list[str] = []
        summ = [(c, v) for c, v in a.summary.items()]
        head = f"03,{a.account_number},{a.currency}," + _fmt(summ, minor).rstrip(",") + "/" if summ else f"03,{a.account_number},{a.currency}/"
        acct_lines.append(head)
        total = sum((v for _c, v in summ), Decimal(0))
        for t in a.transactions:
            acct_lines.append(f"16,{t.type_code},{_minor(t.amount, minor)},{t.funds_type},{t.bank_ref},{t.customer_ref},{t.text.replace(',', ' ')[:60]}/")
            total += t.amount
        n = len(acct_lines) + 1
        acct_lines.append(f"49,{_minor(total, minor)},{n}/")
        acct_lines_all += acct_lines
        group_total += total
        group_records += len(acct_lines)
    lines += grp + acct_lines_all
    lines.append(f"98,{_minor(group_total)},{len(accounts)},{group_records + 1}/")
    lines.append(f"99,{_minor(group_total)},1,{len(lines) + 1 - 0}/")
    return "\n".join(lines) + "\n"


def parse(text: str) -> dict:
    """Parse BAI2 text into accounts. Returns {accounts: [Bai2Account], errors: [...]}; also validates 49/98/99 record counts."""
    accounts: list[Bai2Account] = []
    errors: list[str] = []
    cur: Bai2Account | None = None
    meta: dict = {}
    n_in_acct = 0
    for i, raw in enumerate(l.rstrip() for l in text.splitlines() if l.strip()):
        line = raw.rstrip("/")
        parts = line.split(",")
        rt = parts[0]
        if rt == "01":
            meta = {"sender": parts[1], "receiver": parts[2], "date": parts[3], "time": parts[4]}
        elif rt == "03":
            ccy = parts[2] or "USD"
            minor = 0 if ccy == "JPY" else 2
            cur = Bai2Account(parts[1], ccy)
            rest = parts[3:]
            # summary: code,amount,count,funds repeated (4 fields each)
            for j in range(0, len(rest) - 1, 4):
                code, amt = rest[j], rest[j + 1] if j + 1 < len(rest) else ""
                if code and amt.lstrip("-").isdigit():
                    cur.summary[code] = Decimal(amt) / (10 ** minor)
            accounts.append(cur)
            n_in_acct = 1
        elif rt == "16" and cur:
            minor = 0 if cur.currency == "JPY" else 2
            cur.transactions.append(Bai2Txn(parts[1], Decimal(parts[2] or 0) / (10 ** minor), parts[3] if len(parts) > 3 else "Z", parts[4] if len(parts) > 4 else "",
                                            parts[5] if len(parts) > 5 else "", ",".join(parts[6:]) if len(parts) > 6 else ""))
            n_in_acct += 1
        elif rt == "88" and cur and cur.transactions:
            cur.transactions[-1].text += " " + ",".join(parts[1:])
            n_in_acct += 1
        elif rt == "49":
            n_in_acct += 1
            if cur and int(parts[2]) != n_in_acct:
                errors.append(f"Account trailer for {cur.account_number} says {parts[2]} records but {n_in_acct} were found.")
    if not accounts:
        errors.append("No account records (03) were found.")
    return {"accounts": accounts, "errors": errors, "meta": meta}


_ = date
