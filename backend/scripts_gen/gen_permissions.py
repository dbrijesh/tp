"""Generates app/entitlements/permissions.yaml from the SPEC_ENHANCEMENTS 6.2 tree (run once; the YAML is the source of truth afterwards)."""
from pathlib import Path

import yaml

ACT_VIEW = ["view", "export"]
ACT_PAY = ["view", "initiate", "approve", "release"]
ACT_CRUD = ["view", "create", "edit", "delete"]
T: list[tuple[str, str, list[str], bool]] = []


def add(prefix, desc, acts, sensitive=False):
    T.append((prefix, desc, acts, sensitive))


add("dashboard.personal", "Personal dashboards", ACT_CRUD)
add("dashboard.shared", "Shared dashboards", ACT_CRUD)
add("dashboard.treasury_monitor", "Treasury monitor", ["view"])
for w in ["balances", "cash_position", "approvals", "alerts", "cutoffs", "positive_pay", "payments_status", "forecast", "fx", "loans", "cards", "lockbox", "files", "exceptions", "limits", "news", "kpi", "waterfall", "sankey", "heatmap", "treemap", "map", "bullet"]:
    add(f"dashboard.widgets.{w}", f"Dashboard widget: {w}", ["view"])
add("dashboard.ai_designer", "AI dashboard designer", ["view", "create"])
for f in ["overview", "detail", "groups", "books", "nicknames", "verification_letter", "multi_bank"]:
    add(f"accounts.{f}", f"Accounts: {f}", ACT_VIEW + (["create", "edit", "delete"] if f in ("groups", "books", "nicknames") else []))
for b in ["ledger", "available", "collected", "float", "opening", "intraday", "projected", "interest", "loan", "cd"]:
    add(f"accounts.balances.{b}", f"Balance type: {b}", ["view", "export"])
add("accounts.account_numbers", "Full account numbers", ["view_masked", "view_full"], True)
for f in ["search", "current_day", "prior_day", "saved_searches", "tags_notes", "reconciliation", "images", "disputes", "export"]:
    add(f"transactions.{f}", f"Transactions: {f}", ["view", "create", "edit", "delete", "export"] if f in ("saved_searches", "tags_notes") else ["view", "export"])
for f in ["single", "loan", "one_to_many", "many_to_one", "many_to_many", "cross_entity", "cross_currency", "cross_company", "recurring", "templates", "import", "import_history"]:
    add(f"transfers.{f}", f"Transfers: {f}", ["view", "initiate", "approve"])
for f in ["ccd", "ccd_plus", "ctx", "ppd", "ppd_plus", "payroll", "tax.federal", "tax.state", "tax.local", "child_support", "iat", "web_debit", "tel_debit", "ccd_debit", "prenote", "reversal", "same_day", "addenda"]:
    add(f"payments.ach.{f}", f"ACH {f}", ACT_PAY)
for f in ["domestic", "international.usd", "international.fx", "book", "tax", "recall", "intermediary", "fx_quote"]:
    add(f"payments.wire.{f}", f"Wire {f}", ACT_PAY)
for f in ["rtp", "fednow", "rfp_send", "rfp_receive"]:
    add(f"payments.instant.{f}", f"Instant: {f}", ACT_PAY)
for f in ["single_entry", "templates", "template_groups", "multi_template", "batch", "recurring", "payment_center", "same_day_modify", "edit_own_until_approved", "calendar", "fees_view"]:
    add(f"payments.common.{f}", f"Payments: {f}", ["view", "export"] if f in ("calendar", "fees_view", "payment_center") else ["view", "create", "approve"])
for p in ["wire_standard", "wire_repetitive", "wire_non_repetitive", "ach_nacha", "ach_user_defined", "transfer", "pospay_issue", "recipient", "stop_payment"]:
    add(f"payments.common.import.{p}", f"Import profile: {p}", ["view", "import", "manage"])
for f in ["inbox", "bulk_approve", "rules.manage", "rules.simulate", "delegation"]:
    add(f"approvals.{f}", f"Approvals: {f}", ["view", "approve", "manage", "grant"])
for f in ["master_recipient", "accounts.ach", "accounts.wire", "review", "prenote", "hold", "preferred_banks", "bank_search", "import", "export", "groups"]:
    add(f"recipients.{f}", f"Recipients: {f}", ["view", "edit", "approve"])
add("recipients.accounts.ach.number", "Recipient account numbers", ["view_masked", "view_full", "edit"], True)
add("recipients.address", "Recipient address", ["view_masked", "view_full", "edit"], True)
add("recipients.tax_id", "Recipient tax ID", ["view_masked", "view_full", "edit"], True)
for f in ["center", "arps.exception", "ach.exception", "teller", "issues.single", "issues.bulk", "issues.void", "issues.import", "ach_auth_rule", "stops.single", "stops.multiple", "stops.range", "stops.ach", "research", "image_search", "cases", "report_fraud", "security_score"]:
    add(f"fraud.{f}", f"Fraud Center: {f}", ["view", "edit", "decide"])
for f in ["inquiry", "research", "images", "cda"]:
    add(f"checks.{f}", f"Checks: {f}", ["view", "export", "print"])
add("checks.image_content", "Check image content", ["view_masked", "view_full"], True)
for f in ["cash_position", "sweeps", "forecast", "pooling", "investment", "fx"]:
    add(f"liquidity.{f}", f"Liquidity: {f}", ACT_CRUD)
for f in ["lockbox", "rdc", "incoming", "virtual_accounts", "matching", "collections", "rfp"]:
    add(f"receivables.{f}", f"Receivables: {f}", ["view", "edit", "decide"])
for f in ["view", "drawdown", "payment", "statements", "covenants", "letters_of_credit"]:
    add(f"loans.{f}", f"Loans: {f}", ["view", "create", "submit", "approve"])
for f in ["view", "issue", "limits", "suspend", "virtual_card", "transactions"]:
    add(f"cards.{f}", f"Cards: {f}", ["view", "create", "edit", "manage"])
add("cards.number", "Card numbers", ["view_masked", "view_full"], True)
for f in ["designer", "schedule", "burst", "export", "ai_analyst"]:
    add(f"reports.{f}", f"Reports: {f}", ["view", "create", "schedule"])
for f in ["file_services", "download", "import_profiles.manage", "import_profiles.public", "export_profiles.manage"]:
    add(f"files.{f}", f"Files: {f}", ["view", "create", "manage"])
for t in ["payments", "issues", "recipients", "transfers"]:
    add(f"files.upload.{t}", f"Upload {t}", ["create"])
for f in ["subscriptions", "contact_points", "mandatory.manage", "center"]:
    add(f"alerts.{f}", f"Alerts: {f}", ACT_CRUD)
for f in ["threads", "call_requests", "bulletins"]:
    add(f"messages.{f}", f"Messages: {f}", ["view", "create", "edit"])
for t in ["stop_request", "limit_increase", "new_account", "token", "other"]:
    add(f"messages.service_requests.{t}", f"Service request: {t}", ["view", "create"])
for f in ["users", "roles", "entitlements", "limits", "approval_rules", "company_settings", "pending_changes", "audit", "api_clients", "webhooks", "recertification", "transfer_controls"]:
    add(f"admin.{f}", f"Admin: {f}", ["view", "edit", "approve", "grant"])
for f in ["assistant", "report_analyst", "dashboard_designer", "brief"]:
    add(f"ai.{f}", f"AI: {f}", ["view", "create"])
for n in range(1, 13):
    add(f"ai.agents.AGT-{n:02d}", f"Agent AGT-{n:02d}", ["view", "create", "approve"])
SAM = ["home", "activity", "holding_companies", "companies", "users", "account_research", "account_research.cross_company", "account_research.unmask", "products", "class_of_service",
       "transaction_codes.types", "transaction_codes.mappings", "transaction_codes.groups", "transaction_codes.payment_types", "banks",
       "operations.processing_day", "operations.cutoffs", "operations.queues", "operations.exceptions", "operations.investigations", "operations.eod_checklist", "operations.reconciliation", "operations.incidents", "operations.adjustments",
       "fraud_ops", "fraud_compliance", "fileops", "support", "entitlements", "personnel", "configuration.parameters", "configuration.change_sets", "configuration.freeze", "configuration.promotion",
       "audit", "reports", "queries", "system.jobs", "system.endpoints", "system.keys", "system.security_policy", "system.logs", "system.data", "system.maintenance", "system.cache", "content", "agents"]
for f in SAM:
    add(f"sam.{f}", f"Bank portal: {f}", ["view", "edit", "approve"])
for n in range(13, 28):
    add(f"sam.agents.AGT-{n:02d}", f"Agent AGT-{n:02d}", ["view", "create", "approve"])
for n in (1, 2, 8, 32, 33, 34, 67, 68, 126):
    add(f"fileops.interface.FI-{n:03d}", f"Interface FI-{n:03d}", ["view", "rerun", "edit"])
add("fileops.interface.all", "All interfaces", ["view", "rerun", "pause", "backfill", "edit", "approve"])
add("fileops.repair", "Repair queue", ["view", "edit", "cancel"])
add("fileops.layouts", "Layouts", ACT_CRUD)
add("fileops.runs", "Runs", ["view", "cancel", "reverse"])

rows = []
for prefix, desc, acts, sens in T:
    for a in acts:
        rows.append({"code": f"{prefix}.{a}", "description": f"{desc} - {a.replace('_', ' ')}", "module": prefix.split(".")[0], "action": a,
                     "grantable": not prefix.startswith(("sam.", "fileops.")), "sensitive": sens})
out = Path(__file__).resolve().parents[1] / "app" / "entitlements" / "permissions.yaml"
out.write_text("# Permission tree (ENT-02/03). Generated once from SPEC_ENHANCEMENTS 6.2, edit freely. Code = module.feature.function.action\n" + yaml.safe_dump({"permissions": rows}, sort_keys=False, width=200), encoding="utf-8")
print(len(rows), "permissions")
