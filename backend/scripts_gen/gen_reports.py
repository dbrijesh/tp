"""One-off generator: reads the report tables of docs/SPEC_ENHANCEMENTS.md section 3.3/3.4 and writes backend/app/reports/catalog/*.yaml.
After this runs the YAML is the source of truth; edit the YAML, not this file. A report whose data does not exist in the demo database is written with
`status: no_source` and a plain note, so it is listed, can be opened, and says why it is empty."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "docs" / "SPEC_ENHANCEMENTS.md").read_text(encoding="utf-8")
OUT = ROOT / "backend" / "app" / "reports" / "catalog"

FAILED = ["REJECTED_BY_BANK", "FORMAT_REJECTED", "EXPIRED", "REJECTED_BY_APPROVER", "REVERSED", "CANCELLED"]
# default shapes per semantic model: summary group/measures, detail fields, trend dimension and measures
DEF = {
    "balances": dict(g=["currency", "account_name"], ms=["accounts", "ledger", "available"], f=["account_name", "currency", "ledger", "available", "collected", "float_1day", "float_2plus", "holds"]),
    "balance_history": dict(g=["account_name"], ms=["average", "lowest", "highest"], f=["account_name", "as_of", "amount"], t=["month"], tm=["average"], date="last_30"),
    "transactions": dict(g=["rail", "direction"], ms=["count", "debits", "credits"], f=["posted_date", "account_name", "direction", "amount", "currency", "type_code", "rail", "description", "bank_ref"], t=["month"], tm=["debits", "credits"], date="last_30"),
    "payments": dict(g=["rail", "status"], ms=["count", "amount"], f=["reference", "value_date", "rail", "payment_type", "status", "recipient", "amount", "currency", "account_name"], t=["month"], tm=["count", "amount"], date="last_30"),
    "transfers": dict(g=["status"], ms=["count", "amount"], f=["reference", "value_date", "from_name", "status", "amount", "currency"], t=["month"], tm=["count", "amount"], date="last_30"),
    "recipients": dict(g=["type", "status"], ms=["count"], f=["code", "name", "type", "status", "country", "last_paid"]),
    "positive_pay": dict(g=["kind", "status"], ms=["count", "amount"], f=["day", "account_name", "kind", "check_number", "amount", "payee", "status", "return_reason"], t=["month"], tm=["count", "returned"], date="last_30"),
    "ach_rules": dict(g=["rule_type", "approval"], ms=["count"], f=["originator", "originator_id", "rule_type", "approval", "sync", "expires", "max_amount"]),
    "stops": dict(g=["kind", "status"], ms=["count", "amount", "hits"], f=["check_from", "check_to", "amount", "status", "host_status", "expires", "hits"]),
    "files": dict(g=["interface", "direction", "status"], ms=["count", "bytes"], f=["name", "interface", "direction", "status", "received_at", "size"], t=["day"], tm=["count", "rejected"], date="last_30"),
    "jobs": dict(g=["job", "status"], ms=["count", "failed"], f=["job", "status", "started_at", "ended_at", "error"], t=["day"], tm=["count", "failed"], date="last_30"),
    "users": dict(g=["type", "status"], ms=["count"], f=["login_id", "name", "email", "status", "last_login_at", "failed_attempts"]),
    "audit": dict(g=["action", "outcome"], ms=["count"], f=["occurred_at", "action", "object_type", "object_id", "actor", "outcome"], t=["day"], tm=["count"], date="last_30"),
    "check_issues": dict(g=["account_name", "status"], ms=["count", "amount"], f=["check_number", "issue_date", "account_name", "payee", "amount", "status", "paid_date"], t=["month"], tm=["count", "amount"], date="last_30"),
    "presented": dict(g=["account_name", "match"], ms=["count", "amount"], f=["check_number", "presented_date", "account_name", "payee", "amount", "match"], t=["day"], tm=["count", "amount"], date="last_30"),
    "sweeps": dict(g=["status"], ms=["count", "amount"], f=["business_date", "from_account", "to_account", "amount", "status"], t=["day"], tm=["amount"], date="last_30"),
    "forecast": dict(g=["category", "scenario"], ms=["count", "amount"], f=["date", "category", "scenario", "amount", "description"], t=["month"], tm=["amount"], date="next_30"),
    "lockbox": dict(g=["remittance", "decision"], ms=["count", "amount"], f=["payer", "check_number", "amount", "remittance", "decision", "invoices"]),
    "rdc": dict(g=["status"], ms=["count", "amount"], f=["check_number", "amount", "status", "duplicate"]),
    "virtual_accounts": dict(g=["status", "purpose"], ms=["count", "balance", "received_ytd"], f=["name", "virtual_number", "reference", "status", "balance"]),
    "invoice_matches": dict(g=["status", "method"], ms=["count"], f=["status", "method", "confidence"]),
    "loans": dict(g=["type", "status"], ms=["count", "principal", "available_credit", "accrued_interest"], f=["name", "type", "status", "principal", "rate", "maturity", "next_due_date", "next_due_amount"]),
    "loan_schedule": dict(g=["paid"], ms=["count", "principal", "interest"], f=["seq", "due_date", "principal", "interest", "balance", "paid"]),
    "card_transactions": dict(g=["mcc"], ms=["count", "amount", "declined"], f=["at", "merchant", "mcc", "amount", "status", "flagged"], t=["month"], tm=["amount"], date="last_30"),
    "alert_deliveries": dict(g=["channel", "status"], ms=["count", "failed"], f=["at", "channel", "status", "destination", "error"], t=["day"], tm=["count", "failed"], date="last_30"),
    "service_requests": dict(g=["type", "status"], ms=["count"], f=["reference", "type", "status", "sla_due_at"]),
    "crm_cases": dict(g=["queue", "status"], ms=["count", "open"], f=["case_number", "subject", "queue", "status", "priority"]),
    "logins": dict(g=["outcome"], ms=["count", "failed", "new_devices"], f=["at", "user", "outcome", "ip", "new_device"], t=["day"], tm=["count", "failed"], date="last_30"),
    "webhooks": dict(g=["event", "status"], ms=["count", "failed"], f=["event", "status", "attempts", "response", "error"]),
    "approvals": dict(g=["type", "status"], ms=["count", "amount", "pending"], f=["day", "type", "summary", "amount", "status"], t=["day"], tm=["count"], date="last_30"),
    "companies": dict(g=["segment", "status"], ms=["count"], f=["name", "short_code", "segment", "tier", "status", "created_at"]),
    "import_runs": dict(g=["profile_type", "status"], ms=["count", "records", "accepted", "rejected"], f=["created_at", "profile_type", "profile", "file_name", "records_total", "accepted", "rejected", "status"], t=["day"], tm=["count", "rejected"], date="last_30"),
    "approved_banks": dict(g=["status", "type"], ms=["count"], f=["identifier", "name", "type", "status"]),
    "templates": dict(g=["type", "status"], ms=["count"], f=["name", "type", "rail", "status", "last_used"]),
}
# id -> overrides. m=model g=group dims ms=measures f=fields x=fixed filters e=exception filters t/tm=trend dims/measures date=default date range nosrc=reason
BANK_STATUS = ["PENDING_APPROVAL", "PENDING_RELEASE"]
R: dict[str, dict] = {
    "R-BAL-01": dict(m="balances", date="today"), "R-BAL-02": dict(m="balances", f=["account_name", "currency", "opening_ledger", "closing_ledger", "closing_ledger"], date="yesterday"),
    "R-BAL-03": dict(m="balance_history", g=["account_name", "day"], ms=["balance"], f=["account_name", "as_of", "amount"], date="last_30"),
    "R-BAL-04": dict(m="balance_history"), "R-BAL-05": dict(m="balances", g=["entity", "currency", "bank"]), "R-BAL-06": dict(m="balances", g=["currency"], ms=["accounts", "ledger", "available"]),
    "R-BAL-07": dict(m="balances", g=["account_name"], ms=["float_1day", "float_2plus", "total_float"], note="Trend is not offered: only the latest float is kept per account."),
    "R-BAL-08": dict(m="balances", f=["account_name", "currency", "ledger", "available", "holds"], e={"holds": {"gte": "0.01"}}),
    "R-BAL-09": dict(m="balances", g=["currency"], ms=["negative_accounts", "ledger"], f=["account_name", "currency", "ledger", "overdraft_limit"], e={"ledger": {"lte": "-0.01"}}),
    "R-BAL-10": dict(m="balances", f=["account_name", "currency", "ledger", "target_balance"], e={"target_balance": {"gte": "0.01"}}),
    "R-BAL-11": dict(m="balances", g=["bank", "currency"]),
    "R-BAL-12": dict(nosrc="Book balances are not part of the reporting data yet."),
    "R-BAL-13": dict(m="balance_history", g=["account_name", "month"], ms=["average", "lowest", "highest"], note="Month-end is approximated by the monthly average, lowest and highest of daily snapshots."),
    "R-BAL-14": dict(m="balances", g=["currency"], ms=["accounts", "ledger"], f=["account_name", "currency", "ledger"], note="Interest earned is not stored; shows balances only."),
    "R-BAL-15": dict(m="balances", x={"subtype": ["savings", "money_market"]}),
    "R-BAL-16": dict(nosrc="Time deposits and CDs are not in this demo."),
    "R-BAL-17": dict(m="balances", g=["subtype", "currency"]),
    "R-TXN-01": dict(m="transactions", date="today"), "R-TXN-02": dict(m="transactions", date="yesterday"), "R-TXN-03": dict(m="transactions", g=["type_code"]),
    "R-TXN-04": dict(m="transactions", g=["rail", "sec_code"]), "R-TXN-05": dict(m="transactions", g=["description"], ms=["count", "amount"], note="Counterparty is taken from the description."),
    "R-TXN-06": dict(m="transactions", amount_param="amount_min", x={"amount": {"gte": "{amount_min}"}}, d_only=True, amount_default="100000"),
    "R-TXN-07": dict(m="transactions", g=["direction"], ms=["count", "amount"]), "R-TXN-08": dict(m="transactions", g=["status"], x={"status": ["pending", "posted"]}),
    "R-TXN-09": dict(m="transactions", x={"status": "returned"}, g=["rail"], ms=["count", "amount"]),
    "R-TXN-10": dict(m="transactions", x={"direction": "C"}, g=["rail"], ms=["count", "amount"], note="Deposits are credits to the account."),
    "R-TXN-11": dict(m="presented", g=["presentment"], ms=["count", "amount"]),
    "R-TXN-12": dict(m="transactions", x={"description": {"like": "ZBA"}}, g=["account_name"], ms=["count", "amount"]),
    "R-TXN-13": dict(m="transactions", g=["day"], ms=["count", "amount"], note="Hourly grain is not kept; activity is shown by day."),
    "R-TXN-14": dict(nosrc="Transactions are not marked as reconciled in this demo."), "R-TXN-15": dict(nosrc="Tags and notes are not part of the reporting data yet."),
    "R-TXN-16": dict(m="transactions", x={"rail": "check_paid"}, g=["account_name"], ms=["count", "amount"]),
    "R-TXN-17": dict(m="transactions", x={"description": {"like": "fee"}}, g=["account_name"], ms=["count", "amount"]), "R-TXN-18": dict(m="transactions", d_only=True),
    "R-PAY-01": dict(m="payments", g=["rail", "payment_type", "sub_type"]), "R-PAY-02": dict(m="payments", f=["reference", "value_date", "rail", "payment_type", "sub_type", "status", "recipient", "amount", "currency", "charges", "purpose", "remittance", "status_reason", "created_at"]),
    "R-PAY-03": dict(m="payments", g=["status"]), "R-PAY-04": dict(m="payments", g=["creator"]), "R-PAY-05": dict(m="payments", g=["entry_mode"], x={"entry_mode": ["template", "template_group"]}),
    "R-PAY-06": dict(m="payments", x={"status": "PENDING_APPROVAL"}, e={"status": "PENDING_APPROVAL"}), "R-PAY-07": dict(m="approvals", g=["type", "status"]),
    "R-PAY-08": dict(m="payments", x={"status": ["APPROVED", "SCHEDULED", "FORMAT_REJECTED"]}, e={"status": ["FORMAT_REJECTED"]}),
    "R-PAY-09": dict(m="payments", x={"rail": ["ach_credit", "ach_debit"]}, d_only=True), "R-PAY-10": dict(m="files", g=["interface", "status"], x={"direction": "out"}),
    "R-PAY-11": dict(m="transactions", x={"status": "returned", "rail": "ach"}, g=["sec_code"], ms=["count", "amount"]),
    "R-PAY-12": dict(nosrc="Notifications of change are not stored in this demo."), "R-PAY-13": dict(m="payments", x={"prenote": True}, g=["status"], ms=["count"], e={"status": FAILED}),
    "R-PAY-14": dict(m="payments", x={"same_day_ach": True}), "R-PAY-15": dict(m="payments", x={"payment_type": "tax"}), "R-PAY-16": dict(m="payments", x={"payment_type": "child_support"}),
    "R-PAY-17": dict(m="payments", x={"payment_type": "payroll"}), "R-PAY-18": dict(m="payments", x={"rail": "wire_domestic"}), "R-PAY-19": dict(m="payments", x={"rail": "wire_intl"}, f=["reference", "value_date", "recipient", "amount", "currency", "base_amount", "fx_rate", "charges", "status"]),
    "R-PAY-20": dict(nosrc="SWIFT gpi tracking events are not stored in this demo."), "R-PAY-21": dict(m="payments", x={"rail": "instant"}),
    "R-PAY-22": dict(m="payments", x={"entry_mode": "recurring"}), "R-PAY-23": dict(m="payments", x={"status": "SCHEDULED"}, date="next_30"),
    "R-PAY-24": dict(m="payments", x={"status": FAILED}), "R-PAY-25": dict(m="payments", x={"status": ["REVERSED", "RECALLED"]}),
    "R-PAY-26": dict(nosrc="Payment fees are not stored per payment in this demo."), "R-PAY-27": dict(nosrc="Duplicate-warning overrides are not stored in reportable form."),
    "R-PAY-28": dict(nosrc="First-payment dates per recipient are not stored in reportable form."), "R-PAY-29": dict(nosrc="Submit and release times against cut-off are not stored in reportable form."),
    "R-PAY-30": dict(m="import_runs"), "R-PAY-31": dict(m="audit", x={"action": {"like": "amend"}}),
    "R-PAY-32": dict(m="payments", x={"sec_code": "IAT"}),
    "R-XFR-01": dict(m="transfers", g=["entry_mode", "status"]), "R-XFR-02": dict(m="transfers", x={"status": "SCHEDULED"}, date="next_30"),
    "R-XFR-03": dict(m="transfers", x={"status": FAILED}, e={"status": FAILED}), "R-XFR-04": dict(nosrc="Cross-entity transfers are not flagged in reportable form."),
    "R-XFR-05": dict(m="import_runs", x={"profile_type": "transfer"}),
    "R-RCP-01": dict(m="recipients"), "R-RCP-02": dict(m="audit", x={"action": {"like": "payee"}}), "R-RCP-03": dict(m="recipients", x={"status": ["hold", "suspended"]}, e={"status": ["hold", "suspended"]}),
    "R-RCP-04": dict(m="approved_banks"), "R-RCP-05": dict(m="templates"), "R-RCP-06": dict(m="payments", x={"entry_mode": ["template", "template_group"]}, g=["entry_mode", "month"], ms=["count", "amount"]),
    "R-RCP-07": dict(nosrc="Template group membership is not part of the reporting data yet."), "R-RCP-08": dict(m="templates", e={"status": "suspended"}, note="Shows suspended templates; usage by days is not filtered."),
    "R-FRD-01": dict(m="check_issues"), "R-FRD-02": dict(m="check_issues", x={"status": "outstanding"}), "R-FRD-03": dict(m="check_issues", x={"status": "paid"}),
    "R-FRD-04": dict(m="check_issues", x={"stale": True}, e={"stale": True}), "R-FRD-05": dict(m="check_issues", x={"status": "void"}, d_only=True),
    "R-FRD-06": dict(m="positive_pay", x={"kind": "check"}, e={"status": "open"}), "R-FRD-07": dict(m="positive_pay", x={"status": ["default_returned", "default_paid"]}, d_only=True),
    "R-FRD-08": dict(m="presented", g=["match"], ms=["count", "amount"]), "R-FRD-09": dict(m="presented", x={"match": "unmatched"}, g=["account_name"], ms=["count", "amount"]),
    "R-FRD-10": dict(nosrc="Deposit reconciliation data is not stored in this demo."), "R-FRD-11": dict(m="positive_pay", x={"kind": "ach"}, e={"status": "open"}),
    "R-FRD-12": dict(m="ach_rules", d_only=True), "R-FRD-13": dict(m="ach_rules", e={"expires": {"lte": "{today+days}"}}, days_param=14, d_only=True),
    "R-FRD-14": dict(m="stops"), "R-FRD-15": dict(m="payments", x={"status": "ON_HOLD"}, g=["risk_band"], ms=["count", "amount"]),
    "R-FRD-16": dict(m="logins", e={"new_device": True}, d_only=True), "R-FRD-17": dict(m="presented", x={"channel": "teller"}),
    "R-CHK-01": dict(m="presented", d_only=True), "R-CHK-02": dict(nosrc="Deposited item detail is not stored in this demo."), "R-CHK-03": dict(nosrc="Returned deposited items are not stored in this demo."),
    "R-CHK-04": dict(nosrc="CDA funding data is not part of the reporting data yet."),
    "R-REC-01": dict(m="lockbox"), "R-REC-02": dict(m="lockbox", e={"remittance": ["exception", "missing"]}, d_only=True), "R-REC-03": dict(m="rdc"),
    "R-REC-04": dict(m="payments", x={"direction": "IN"}), "R-REC-05": dict(m="virtual_accounts"), "R-REC-06": dict(m="invoice_matches", e={"status": ["unmatched", "suggested", "exception"]}),
    "R-REC-07": dict(m="transactions", x={"rail": "ach", "direction": "C"}, g=["status"], ms=["count", "amount"]),
    "R-LIQ-01": dict(m="balances", g=["currency", "entity"], ms=["accounts", "ledger", "available"]), "R-LIQ-02": dict(m="sweeps"),
    "R-LIQ-03": dict(nosrc="Intercompany position data is not stored in this demo."), "R-LIQ-04": dict(m="forecast", note="Actuals are not joined to the forecast yet; shows the forecast only."),
    "R-LIQ-05": dict(nosrc="Notional pooling is not in this demo."), "R-LIQ-06": dict(m="sweeps", note="Shows all sweep executions."), "R-LIQ-07": dict(nosrc="FX deals are not part of the reporting data yet."),
    "R-LON-01": dict(m="loans"), "R-LON-02": dict(m="loan_schedule", x={"paid": True}, d_only=True), "R-LON-03": dict(m="loan_schedule", d_only=True),
    "R-LON-04": dict(m="loans", g=["type"], ms=["count", "accrued_interest"]), "R-LON-05": dict(m="loan_schedule", e={"paid": False}, d_only=True),
    "R-CRD-01": dict(m="card_transactions"), "R-CRD-02": dict(m="card_transactions", x={"status": "declined"}, d_only=True), "R-CRD-03": dict(nosrc="Virtual card usage is not separated in this demo."),
    "R-FIL-01": dict(m="files"), "R-FIL-02": dict(m="import_runs"), "R-FIL-03": dict(m="files", x={"status": ["rejected", "duplicate"]}, e={"status": ["rejected", "duplicate"]}, d_only=True),
    "R-FIL-04": dict(nosrc="Export delivery history is not stored in reportable form yet."),
    "R-ADM-01": dict(m="users", d_only=True), "R-ADM-02": dict(nosrc="The entitlement matrix is served by the entitlement screens, not a report model yet."),
    "R-ADM-03": dict(m="audit", x={"action": {"like": "grant"}}, d_only=True), "R-ADM-04": dict(nosrc="Role membership is served by the entitlement screens, not a report model yet."),
    "R-ADM-05": dict(nosrc="Limit utilisation is not stored in reportable form."), "R-ADM-06": dict(m="logins"), "R-ADM-07": dict(m="logins", x={"outcome": ["failed", "locked", "bad_password", "bad_mfa"]}, e={"outcome": ["failed", "locked", "bad_password", "bad_mfa"]}, d_only=True),
    "R-ADM-08": dict(m="approvals", x={"status": "pending"}, d_only=True), "R-ADM-09": dict(m="audit", d_only=True),
    "R-ADM-10": dict(m="users", x={"last_login_at": {"lte": "{today-90}"}}, e={"last_login_at": {"lte": "{today-90}"}}, d_only=True),
    "R-ADM-11": dict(nosrc="Separation-of-duties findings are not part of the reporting data yet."), "R-ADM-12": dict(nosrc="Recertification results are not part of the reporting data yet."),
    "R-ADM-13": dict(m="webhooks"),
    "R-BIL-01": dict(nosrc="Account analysis is not part of this demo."), "R-BIL-02": dict(nosrc="Fee detail by service is not part of this demo."),
    "R-BIL-03": dict(nosrc="Service usage counts are not part of this demo."), "R-BIL-04": dict(nosrc="Earnings credit is not part of this demo."),
    "R-ALR-01": dict(nosrc="Alert delivery is bank-wide data; see the bank report R-SAM-30 family."), "R-ALR-02": dict(m="service_requests"),
    "R-SAM-01": dict(m="companies"), "R-SAM-02": dict(m="companies", g=["segment", "tier"]), "R-SAM-03": dict(m="logins"), "R-SAM-04": dict(m="payments", g=["rail", "day"]),
    "R-SAM-05": dict(nosrc="Origination exposure against limit is not stored in reportable form."),
    "R-SAM-06": dict(m="transactions", x={"rail": "ach"}, g=["sec_code"], ms=["count", "returned", "return_rate"], e={"status": "returned"}),
    "R-SAM-07": dict(m="payments", x={"rail": ["wire_domestic", "wire_intl"]}, g=["rail", "status"], ms=["count", "amount", "failure_rate"]),
    "R-SAM-08": dict(m="positive_pay", g=["kind"], ms=["count", "return_rate", "default_rate"], e={"status": ["default_returned", "default_paid"]}),
    "R-SAM-09": dict(m="positive_pay", g=["status"]), "R-SAM-10": dict(m="ach_rules", e={"sync": ["Rejected by PEP+", "Pending sync"]}, d_only=True),
    "R-SAM-11": dict(m="files", g=["interface"], ms=["count", "rejected", "reject_rate"], e={"status": ["rejected", "duplicate"]}),
    "R-SAM-12": dict(m="jobs", ms=["count", "failed", "success_rate"], e={"status": "failed"}), "R-SAM-13": dict(nosrc="Reject and repair queue ageing is not stored in reportable form."),
    "R-SAM-14": dict(m="payments", x={"status": "ON_HOLD"}, g=["risk_band"], ms=["count", "amount"]), "R-SAM-15": dict(nosrc="Sanctions screening hits are not part of the reporting data yet."),
    "R-SAM-16": dict(nosrc="KYC refresh dates are not stored in this demo."), "R-SAM-17": dict(m="audit", x={"action": {"like": "grant"}, "actor_type": "client"}, d_only=True),
    "R-SAM-18": dict(m="audit", x={"actor_type": "bank"}, d_only=True), "R-SAM-19": dict(m="audit", x={"action": {"like": "impersonat"}}, d_only=True),
    "R-SAM-20": dict(nosrc="Fee revenue is not part of this demo."), "R-SAM-21": dict(m="users", x={"last_login_at": {"lte": "{today-90}"}}, e={"last_login_at": {"lte": "{today-90}"}}),
    "R-SAM-22": dict(nosrc="Limit breaches are not stored in reportable form."), "R-SAM-23": dict(nosrc="Cut-off performance is not stored in reportable form."),
    "R-SAM-24": dict(m="crm_cases"), "R-SAM-25": dict(nosrc="Help feedback and academy completion are not part of the reporting data yet."),
    "R-SAM-26": dict(nosrc="AI agent usage is reported once the agent platform is built."), "R-SAM-27": dict(m="audit", x={"action": {"like": "config"}}, d_only=True),
    "R-SAM-28": dict(nosrc="Bank directory change history is not stored in reportable form."), "R-SAM-29": dict(m="payments", x={"rail": ["wire_domestic", "wire_intl"], "amount": {"gte": "{amount_min}"}}, amount_param="amount_min", amount_default="1000000", d_only=True),
    "R-SAM-30": dict(nosrc="System health samples are not stored in this demo."), "R-SAM-31": dict(m="stops"), "R-SAM-32": dict(m="audit", x={"action": {"like": "payee"}}, e={"outcome": ["denied", "failure"]}, d_only=True),
    "R-SAM-33": dict(m="payments", x={"same_day_ach": True}, g=["day"], ms=["count", "amount"]), "R-SAM-34": dict(m="crm_cases", x={"queue": {"like": "research"}}),
    "R-SAM-35": dict(m="files", g=["interface"], ms=["count", "rejected", "reject_rate"]), "R-SAM-36": dict(nosrc="Product enrollment is not part of the reporting data yet."),
    "R-SAM-37": dict(nosrc="Class of Service is not part of the reporting data yet."), "R-SAM-38": dict(nosrc="Holding company views are not part of the reporting data yet."),
    "R-SAM-39": dict(nosrc="Transaction type mappings are not part of the reporting data yet."), "R-SAM-40": dict(m="users", x={"type": "bank"}, d_only=True),
    "R-SAM-41": dict(nosrc="End-of-day checklist history is not stored in this demo."), "R-SAM-42": dict(nosrc="Incidents are not stored in this demo."),
    "R-SAM-43": dict(m="audit", x={"action": {"like": "config_change"}}, d_only=True), "R-SAM-44": dict(nosrc="Key and certificate expiry is not stored in this demo."),
    "R-SAM-45": dict(nosrc="Staff approval limit usage is not stored in reportable form."),
}
CATEGORY = {"BAL": "Balances and information reporting", "TXN": "Transactions", "PAY": "Payments", "XFR": "Transfers", "RCP": "Recipients and templates", "FRD": "Fraud Center and positive pay",
            "CHK": "Check services", "REC": "Receivables", "LIQ": "Liquidity", "LON": "Loans and credit", "CRD": "Cards", "FIL": "Files and imports", "ADM": "Administration", "BIL": "Billing",
            "ALR": "Alerts and service", "SAM": "Bank operations"}


def parse() -> list[tuple[str, str, list[str]]]:
    out = []
    for ln in SPEC.splitlines():
        m = re.match(r"^\|\s*(R-[A-Z]+-\d+)\s*\|\s*(.+?)\s*\|\s*([SDET/]+)\s*\|?", ln)
        if m:
            out.append((m.group(1), m.group(2), m.group(3).split("/")))
    return out


def build(rid: str, name: str, vs: list[str]) -> dict:
    cat = rid.split("-")[1]
    ov = R.get(rid)
    if ov is None:
        raise SystemExit(f"no rule for {rid}")
    bank = cat == "SAM"
    d: dict = {"id": rid, "name": name, "category": CATEGORY[cat], "audience": "bank" if bank else "client", "entitlement": "bo.ops.view" if bank else "reports.run",
               "schedulable": True, "burstable_by": [] if bank else ["account", "entity"], "retention_days": 90, "formats": ["screen", "pdf", "xlsx", "csv", "json"]}
    d["description"] = name
    if "nosrc" in ov:
        d.update(status="no_source", data_source=None, note=ov["nosrc"], variants=dict.fromkeys(["summary", "detail"], {}), parameters=["date_range"])
        return d
    base = DEF[ov["m"]]
    g, ms, f = ov.get("g", base["g"]), ov.get("ms", base["ms"]), ov.get("f", base["f"])
    variants: dict = {}
    x = ov.get("x") or {}
    for v in vs:
        if v == "S" and not ov.get("d_only"):
            variants["summary"] = {"group_by": g, "measures": ms}
        elif v == "D" or (v == "S" and ov.get("d_only")):
            variants.setdefault("detail", {"fields": f})
        elif v == "E":
            variants["exception"] = {"fields": f, "filters": ov.get("e") or {}}
        elif v == "T" and base.get("t"):
            variants["trend"] = {"group_by": base["t"], "measures": base["tm"]}
    if "detail" not in variants:
        variants["detail"] = {"fields": f}  # every report offers at least Summary and Detail (RPT2-02)
    if "summary" not in variants:
        variants["summary"] = {"group_by": g, "measures": ms}
    params = ["date_range"] if base.get("date") or ov["m"] in ("transactions", "payments", "transfers", "positive_pay", "files", "jobs", "audit", "logins", "approvals", "import_runs", "check_issues", "presented", "sweeps", "forecast", "stops", "loan_schedule", "card_transactions") else []
    params += ["accounts"] if DEF and ov["m"] in ("balances", "balance_history", "transactions", "payments", "positive_pay", "check_issues", "presented", "stops") else []
    if ov.get("amount_param"):
        params.append("amount_range")
    d.update(status="ok", data_source=ov["m"], parameters=params or ["none"], variants=variants, fixed_filters=x, default_date=ov.get("date", base.get("date", "none")),
             totals=ms, default_grouping=g, default_sort=ms[0], drilldowns=[{"to": "detail", "from": "summary"}])
    if ov.get("amount_param"):
        d["amount_default"] = ov.get("amount_default", "100000")
    if ov.get("days_param"):
        d["days_default"] = ov["days_param"]
    if ov.get("note"):
        d["note"] = ov["note"]
    return d


def main() -> None:
    rows = parse()
    OUT.mkdir(parents=True, exist_ok=True)
    by_cat: dict[str, list] = {}
    for rid, name, vs in rows:
        by_cat.setdefault(rid.split("-")[1].lower(), []).append(build(rid, name, vs))
    for k, items in by_cat.items():
        (OUT / f"{k}.yaml").write_text(yaml.safe_dump({"reports": items}, sort_keys=False, allow_unicode=True, width=200), encoding="utf-8")
    n = sum(len(v) for v in by_cat.values())
    nosrc = sum(1 for v in by_cat.values() for r in v if r["status"] == "no_source")
    print(f"{n} reports written, {nosrc} without a data source")


if __name__ == "__main__":
    main()
