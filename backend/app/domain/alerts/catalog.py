"""Alert catalogue (ALRT-01, ALRT-06). params describe the configurable thresholds."""
from __future__ import annotations

# (code, category, name, description, severity, params, mandatory, recommended)
_A = [
    # Balance
    ("bal.below", "Balance", "Balance below threshold", "Available balance drops below the amount you set.", "warning", {"account_id": "account", "threshold": "amount"}, False, "Set on operating accounts at about 1 day of average outflow."),
    ("bal.above", "Balance", "Balance above threshold", "Available balance rises above the amount you set (idle cash).", "info", {"account_id": "account", "threshold": "amount"}, False, "Set on accounts that should be swept."),
    ("bal.overdraft", "Balance", "Account overdrawn", "An account goes into overdraft.", "critical", {"account_id": "account"}, False, "Enable for every operating account."),
    ("bal.drop_pct", "Balance", "Available balance drop", "Available balance drops by X% in a day.", "warning", {"account_id": "account", "percent": "number"}, False, "20% is a common starting point."),
    # Transactions
    ("txn.credit_over", "Transactions", "Credit over amount", "A credit over the amount you set posts.", "info", {"account_id": "account", "min_amount": "amount"}, False, "Use to spot large receipts."),
    ("txn.debit_over", "Transactions", "Debit over amount", "A debit over the amount you set posts.", "warning", {"account_id": "account", "min_amount": "amount"}, False, "Use for large unexpected debits."),
    ("txn.counterparty", "Transactions", "Specific counterparty", "A transaction from or to a named counterparty posts.", "info", {"counterparty": "text"}, False, None),
    ("txn.bai_code", "Transactions", "Specific BAI2 code", "A transaction with a chosen BAI2 type code posts.", "info", {"bai_code": "text"}, False, None),
    ("txn.check_cleared", "Transactions", "Check cleared", "A specific check number is paid.", "info", {"check_number": "text"}, False, None),
    ("txn.returned_deposit", "Transactions", "Returned deposit", "A deposited item is returned.", "warning", {}, False, "Enable for lockbox and RDC accounts."),
    # Payments
    ("pay.submitted", "Payments", "Payment submitted", "A payment is submitted.", "info", {}, False, None),
    ("pay.needs_approval", "Payments", "Needs my approval", "A payment is waiting for your approval.", "warning", {}, False, "Approvers should enable email and SMS."),
    ("pay.approved", "Payments", "Payment approved", "A payment is fully approved.", "info", {}, False, None),
    ("pay.rejected", "Payments", "Payment rejected", "A payment is rejected by an approver or the bank.", "warning", {}, False, "Initiators should enable this."),
    ("pay.released", "Payments", "Payment released", "A payment is released to the bank.", "info", {}, False, None),
    ("pay.transmitted", "Payments", "Payment transmitted", "A payment is transmitted to the network.", "info", {}, False, None),
    ("pay.completed", "Payments", "Payment completed", "A payment is completed.", "info", {}, False, None),
    ("pay.returned", "Payments", "Payment returned", "An ACH or wire payment is returned.", "critical", {}, False, "Always enable."),
    ("pay.noc", "Payments", "Notification of change", "An ACH notification of change is received for a payee.", "warning", {}, False, "Review and update payee details."),
    ("pay.format_rejected", "Payments", "Format rejected", "A payment failed format checks and needs repair.", "warning", {}, False, None),
    ("pay.held_fraud", "Payments", "Held by fraud review", "A payment is held for a security review.", "critical", {}, False, "Always enable."),
    ("pay.recalled", "Payments", "Payment recalled", "A recall request was sent or answered.", "warning", {}, False, None),
    ("pay.recurring_upcoming", "Payments", "Recurring payment upcoming", "A recurring payment will be created soon.", "info", {"days": "number"}, False, None),
    ("pay.cutoff_unapproved", "Payments", "Cut-off approaching with unapproved items", "A rail cut-off is near and items are not fully approved.", "warning", {"minutes": "number"}, False, "Set 60 minutes before cut-off."),
    # Positive pay
    ("pp.exceptions", "Positive pay", "Exceptions waiting", "Positive pay exceptions need a decision (check and ACH).", "warning", {}, False, "Decisioners should enable email and SMS."),
    ("pp.deadline", "Positive pay", "Decision deadline approaching", "The decision cut-off is near and exceptions remain.", "critical", {"minutes": "number"}, False, "Set 60 minutes before cut-off."),
    ("pp.default_applied", "Positive pay", "Default decision applied", "The default decision was applied because no decision was made.", "warning", {}, False, None),
    ("ach.blocked", "ACH filter", "Blocked ACH debit", "An ACH debit was blocked by your filter.", "warning", {}, False, None),
    # Fraud / security
    ("sec.new_device", "Security", "Login from new device", "Your account was used from a device we have not seen.", "critical", {}, True, "Cannot be switched off."),
    ("sec.failed_logins", "Security", "Failed logins", "Repeated failed sign-ins on your account.", "critical", {}, True, "Cannot be switched off."),
    ("sec.password_changed", "Security", "Password changed", "A password was changed.", "critical", {}, True, "Cannot be switched off."),
    ("sec.mfa_changed", "Security", "MFA changed", "MFA enrolment changed.", "critical", {}, True, "Cannot be switched off."),
    ("sec.payee_bank_changed", "Security", "Payee bank details changed", "A payee's bank details were changed. Payments are held during the cool-off.", "critical", {}, True, "Cannot be switched off."),
    ("sec.user_added", "Security", "User added", "A new user was added.", "critical", {}, True, "Cannot be switched off."),
    ("sec.entitlements_changed", "Security", "Entitlements changed", "A user's access was changed.", "critical", {}, True, "Cannot be switched off."),
    ("sec.admin_action", "Security", "Admin action", "An administrative action was taken.", "warning", {}, False, None),
    ("sec.contact_changed", "Security", "Contact details changed", "Alert contact details were changed.", "critical", {}, True, "Cannot be switched off."),
    ("sec.impersonation", "Security", "Bank support viewed your session", "Bank support viewed the portal as one of your users.", "warning", {}, True, "Cannot be switched off."),
    # Liquidity
    ("liq.sweep_executed", "Liquidity", "Sweep executed", "A sweep ran at end of day.", "info", {}, False, None),
    ("liq.forecast_variance", "Liquidity", "Forecast variance", "Forecast variance is above the percentage you set.", "warning", {"percent": "number"}, False, "10% is typical."),
    ("liq.guardian", "Liquidity", "Liquidity Guardian", "One note a day at most, when the cash projection changes in a way that matters.", "warning", {}, False, "Recommended for treasurers."),
    # Loans
    ("loan.due", "Loans", "Loan payment due", "A loan payment is due in N days.", "warning", {"days": "number"}, False, "Set 3 business days."),
    ("loan.rate_change", "Loans", "Rate change", "A loan rate changed.", "info", {}, False, None),
    # Cards
    ("card.txn_over", "Cards", "Card transaction over amount", "A card transaction over the amount you set.", "info", {"min_amount": "amount"}, False, None),
    ("card.declined", "Cards", "Card declined", "A card transaction was declined.", "info", {}, False, None),
    # Files
    ("xfer.failed", "Payments", "Transfer failed", "A scheduled, recurring or file-based transfer failed.", "warning", {}, False, "Enable for treasury operators."),
    ("xfer.large", "Payments", "Large transfer", "A transfer above the threshold your administrator set was submitted.", "info", {}, False, "Administrators should enable this."),
    ("fraud.ach_rule_expiring", "Fraud", "ACH rule expiring", "An ACH authorization rule expires within 14 days.", "warning", {}, False, "Enable for fraud contacts."),
    ("fraud.cutoff_default", "Fraud", "Default decision applied", "Open exceptions took the default decision at the cut-off.", "warning", {}, False, "Enable for fraud contacts."),
    ("file.received", "Files", "File received", "A file was received.", "info", {}, False, None),
    ("file.processed", "Files", "File processed", "A file was processed.", "info", {}, False, None),
    ("file.rejected", "Files", "File rejected", "A file was rejected or partly rejected.", "warning", {}, False, "Enable for payment files."),
    # Messages etc.
    ("msg.new", "Messages", "New message", "A message arrived from the bank.", "info", {}, False, None),
    ("msg.request_status", "Messages", "Service request status", "A service request changed status.", "info", {}, False, None),
    ("bulletin.new", "Bulletins", "New bank bulletin", "The bank published a bulletin.", "info", {}, False, None),
    ("stmt.available", "Statements", "Statement available", "A new statement is available.", "info", {}, False, None),
    ("admin.change_pending", "Administration", "Admin change awaiting approval", "A user or entitlement change needs a second administrator.", "warning", {}, False, "Administrators should enable this."),
    ("directory.bank_removed", "Payments", "Bank removed from the directory", "A bank used by one of your recipients is no longer listed. New payments to it are blocked.", "warning", {}, False, "Administrators should enable this."),
    ("report.special", "Reports", "Special report available", "A new special report (for example ACH returns or an account analysis statement) is available.", "info", {}, False, None),
    ("report.ready", "Reports", "Report or export ready", "A scheduled report or export is ready.", "info", {}, False, None),
]

ALERT_TYPES = [{"code": c, "category": cat, "name": n, "description": d, "severity": sev, "params_json": p, "mandatory": m, "recommended": r}
               for c, cat, n, d, sev, p, m, r in _A]
CHANNELS = ["in_app", "email", "sms", "push", "voice", "webhook"]
