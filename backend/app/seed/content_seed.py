"""Seed content (SPEC 11): documents, file exchange, connected apps and API clients. Help and Academy content is added by help_seed."""
from __future__ import annotations

import random
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core import security
from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.models.platform import ApiClient, ConnectedApp, Document, FileExchangeItem

KINDS = [("advice", "Payment advice {ref}"), ("noc", "Notice of change {ref}"), ("returned_item", "Returned item notice {ref}"), ("notice", "Bank notice: {topic}"), ("tax_form", "Form 1099-INT {year}")]
TOPICS = ["Fee schedule update", "Holiday processing hours", "Wire cut-off change", "Security reminder", "Account analysis statement available"]


def seed_content(s: Session, rng: random.Random, ctx: dict) -> None:
    today = clock.today()
    W = ctx["W"]
    n_docs = 0
    for ckey, cid in W["companies"].items():
        accts = [a for a in ctx["accounts"] if a["company_id"] == cid and a["status"] == "open" and a["category"] == "demand_deposit"][:12]
        for i in range(60 if ckey == "northwind" else 12):
            kind, title = rng.choice(KINDS)
            d = today - timedelta(days=rng.randint(0, 400))
            a = rng.choice(accts) if accts else None
            ref = f"{rng.randint(100000, 999999)}"
            body = {"advice": f"A payment of {rng.randint(500, 90000):,}.00 USD was sent on {d}. Reference {ref}. Beneficiary received the funds.", "noc": f"The receiving bank advises a change to account details for reference {ref}. Update your records (code C0{rng.randint(1, 3)}).",
                    "returned_item": f"Item {ref} was returned unpaid on {d}. Reason: {rng.choice(['Insufficient funds', 'Account closed', 'Not authorised'])}.", "notice": "Please review the attached notice and contact your relationship manager with questions.",
                    "tax_form": f"Interest income reported for tax year {d.year - 1}: {rng.randint(100, 20000):,}.00 USD."}[kind]
            s.add(Document(id=uuid7(), company_id=cid, account_id=a["id"] if a and kind != "notice" else None, kind=kind, title=title.format(ref=ref, topic=rng.choice(TOPICS), year=d.year - 1), document_date=d.isoformat(), body_text=body,
                           read_at=utcnow() if rng.random() < 0.55 else None, related_json=None))
            n_docs += 1
    nw = W["companies"]["northwind"]
    kinds = [("payments", "nacha", "payroll_{d}.ach", "in"), ("payments", "pain001", "vendors_{d}.xml", "in"), ("positive_pay", "csv", "issues_{d}.csv", "in"), ("bai2", "bai2", "prior_day_{d}.bai", "out"), ("camt053", "camt053", "camt053_{d}.xml", "out"),
             ("mt940", "mt940", "mt940_{d}.sta", "out"), ("pain002", "pain002", "status_{d}.xml", "out"), ("ach_return", "nacha", "returns_{d}.ach", "out")]
    for i in range(40):
        kind, fmt, fname, direction = rng.choice(kinds)
        d = today - timedelta(days=rng.randint(0, 30))
        st = "processed" if direction == "out" else rng.choices(["processed", "partially_rejected", "rejected", "received"], [70, 12, 10, 8])[0]
        errs = [{"row": rng.randint(2, 40), "field": "Amount", "message": "Amount must be greater than zero."}] if st in ("partially_rejected", "rejected") else []
        total = rng.randint(5, 400)
        s.add(FileExchangeItem(id=uuid7(), company_id=nw, direction=direction, kind=kind, format=fmt, filename=fname.format(d=d.strftime("%Y%m%d")), file_key=None, status=st, errors_json=errs, size_bytes=rng.randint(2000, 400000),
                               rows_total=total, rows_ok=total - len(errs) if st != "rejected" else 0, created_at=utcnow() - timedelta(days=(today - d).days)))
    for app_, st in (("sap", "connected"), ("oracle", "disconnected"), ("netsuite", "connected"), ("quickbooks", "disconnected"), ("xero", "disconnected")):
        s.add(ConnectedApp(id=uuid7(), company_id=nw, app=app_, status=st, config_json={"format": {"sap": "camt053", "oracle": "bai2", "netsuite": "csv", "quickbooks": "qbo", "xero": "csv"}[app_]}, last_sync_at=utcnow() - timedelta(hours=5) if st == "connected" else None))
    s.add(ApiClient(id=uuid7(), company_id=nw, name="ERP integration", client_id="demo-client-erp", secret_hash=security.sha256("demo-secret-erp"), scopes_json=["balances.read", "transactions.read", "payments.read", "payments.write", "positive_pay.read", "positive_pay.write"],
                    ip_allow_json=[], status="active", rate_limit_per_min=120, created_by=W["users"][("northwind", "treasurer1")]))
    s.flush()
    from app.seed.help_seed import seed_help

    ctx["ops_stats"]["content"] = {"documents": n_docs, **seed_help(s)}
