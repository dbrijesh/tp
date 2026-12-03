"""SAM catalogue: services, permissions, system roles (SPEC 6.2). Permissions are hierarchical:
having `payments.ach.initiate` implies `payments.ach.tax.initiate`."""
from __future__ import annotations

from fnmatch import fnmatch

ACTIONS = ["view", "initiate", "edit", "approve", "release", "cancel", "decision", "export", "admin"]
PAY_ACTIONS = ["view", "initiate", "edit", "approve", "release", "cancel", "export"]

# (code, name, category)
SERVICES: list[tuple[str, str, str]] = [
    ("info_reporting", "Information reporting (balances and transactions)", "reporting"),
    ("transfers", "Transfers (internal, book, loan, card)", "payments"),
    ("ach", "ACH origination", "payments"),
    ("tax_payments", "Tax payments", "payments"),
    ("child_support", "Child support payments", "payments"),
    ("wires_domestic", "Domestic wires", "payments"),
    ("wires_intl", "International wires (SWIFT)", "payments"),
    ("instant", "Instant payments (RTP / FedNow)", "payments"),
    ("check_services", "Check issuance and services", "payments"),
    ("fx", "Foreign exchange", "payments"),
    ("payees", "Payees and beneficiary banks", "payments"),
    ("positive_pay", "Check positive pay", "fraud"),
    ("ach_positive_pay", "ACH positive pay and debit filters", "fraud"),
    ("stop_payments", "Stop payments", "fraud"),
    ("liquidity", "Liquidity (sweeps, cash position, forecasting)", "liquidity"),
    ("lockbox", "Lockbox", "receivables"),
    ("rdc", "Remote deposit capture", "receivables"),
    ("virtual_accounts", "Virtual accounts", "receivables"),
    ("receivables", "Receivables matching and incoming payments", "receivables"),
    ("loans", "Loans and credit", "credit"),
    ("cards", "Commercial cards", "credit"),
    ("reports", "Reports, statements and exports", "reporting"),
    ("files", "File exchange (host-to-host)", "integration"),
    ("open_api", "Open API and webhooks", "integration"),
    ("alerts", "Alerts and notifications", "communication"),
    ("messaging", "Messages and service requests", "communication"),
    ("fraud_view", "Fraud and security view", "fraud"),
    ("admin", "Client administration", "admin"),
    ("assistant", "AI treasury assistant", "productivity"),
    ("dashboard", "Dashboards and treasury monitor", "productivity"),
    ("academy", "Academy and help", "productivity"),
]

PAY_GROUPS: dict[str, str] = {  # permission prefix -> service
    "transfers": "transfers", "transfers.internal": "transfers", "transfers.book": "transfers", "transfers.loan": "transfers",
    "transfers.card": "transfers", "payments.ach": "ach", "payments.ach.corporate": "ach", "payments.ach.consumer": "ach",
    "payments.ach.payroll": "ach", "payments.ach.tax": "tax_payments", "payments.ach.child_support": "child_support",
    "payments.ach.iat": "ach", "payments.ach.debit": "ach", "payments.ach.reverse": "ach", "payments.wire": "wires_domestic",
    "payments.intl": "wires_intl", "payments.instant": "instant", "payments.check": "check_services", "cards.virtual": "cards",
}

# (code, description, service)
_SIMPLE: list[tuple[str, str, str]] = [
    ("accounts.view", "View accounts and balances", "info_reporting"), ("accounts.export", "Export account data", "info_reporting"),
    ("accounts.manage", "Rename accounts, manage groups and books", "info_reporting"),
    ("accounts.reveal_number", "Reveal full account numbers", "info_reporting"), ("accounts.refresh", "Refresh balances", "info_reporting"),
    ("accounts.letter", "Account verification letter", "info_reporting"),
    ("transactions.view", "View and search transactions", "info_reporting"), ("transactions.export", "Export transactions", "info_reporting"),
    ("transactions.edit", "Tag, note and reconcile transactions", "info_reporting"),
    ("transactions.dispute", "Raise a transaction inquiry", "info_reporting"),
    ("payments.view", "View the Payment Centre", "transfers"), ("payments.import", "Import payment files", "ach"),
    ("payments.batch", "Create batch payments", "ach"), ("payments.recurring", "Manage recurring payments", "transfers"),
    ("payments.reverse", "Reverse ACH payments", "ach"), ("payments.recall", "Recall wires and instant payments", "wires_domestic"),
    ("templates.view", "View templates", "transfers"), ("templates.use", "Use templates", "transfers"),
    ("templates.manage", "Create and edit templates", "transfers"),
    ("payees.view", "View payees", "payees"), ("payees.create", "Create payees", "payees"), ("payees.edit", "Edit payees", "payees"),
    ("payees.approve", "Approve payees", "payees"), ("payees.onetime", "Use one-time payees", "payees"),
    ("banks.manage", "Manage approved beneficiary banks", "payees"),
    ("approvals.view", "See the approvals inbox", "transfers"), ("approvals.delegate", "Delegate approvals", "transfers"),
    ("fx.view", "View FX rates and deals", "fx"), ("fx.quote", "Request FX quotes", "fx"), ("fx.book", "Book FX deals", "fx"),
    ("pospay.view", "View positive pay", "positive_pay"), ("pospay.issue", "Submit check issues", "positive_pay"),
    ("pospay.decision", "Decide positive pay exceptions", "positive_pay"), ("pospay.admin", "Change positive pay settings", "positive_pay"),
    ("achfilter.view", "View ACH filters", "ach_positive_pay"), ("achfilter.edit", "Edit ACH filters", "ach_positive_pay"),
    ("achfilter.decision", "Decide ACH exceptions", "ach_positive_pay"),
    ("checks.view", "Check inquiry and images", "check_services"), ("stop.view", "View stop payments", "stop_payments"),
    ("stop.initiate", "Place stop payments", "stop_payments"), ("stop.cancel", "Cancel stop payments", "stop_payments"),
    ("liquidity.view", "View cash position and forecast", "liquidity"), ("liquidity.sweeps.edit", "Edit sweeps", "liquidity"),
    ("liquidity.forecast.edit", "Edit forecast entries", "liquidity"),
    ("receivables.view", "View incoming payments", "receivables"), ("receivables.match", "Match receivables", "receivables"),
    ("lockbox.view", "View lockbox", "lockbox"), ("lockbox.decision", "Decide lockbox exceptions", "lockbox"),
    ("rdc.view", "View RDC deposits", "rdc"), ("rdc.initiate", "Make RDC deposits", "rdc"),
    ("virtual.view", "View virtual accounts", "virtual_accounts"), ("virtual.edit", "Manage virtual accounts", "virtual_accounts"),
    ("rfp.view", "View request for payment", "instant"), ("rfp.send", "Send request for payment", "instant"),
    ("loans.view", "View loans", "loans"), ("loans.drawdown", "Request drawdowns", "loans"), ("loans.payment", "Make loan payments", "loans"),
    ("cards.view", "View cards", "cards"), ("cards.admin", "Administer cards", "cards"),
    ("reports.view", "View reports", "reports"), ("reports.run", "Run reports", "reports"), ("reports.build", "Build reports", "reports"),
    ("reports.schedule", "Schedule reports", "reports"), ("exports.run", "Use the export centre", "reports"),
    ("reports.special.view", "View special reports", "reports"), ("reports.special.export", "Download and print special reports", "reports"),
    ("statements.view", "View statements", "reports"), ("documents.view", "View documents", "reports"),
    ("files.view", "View file exchange", "files"), ("files.upload", "Upload files", "files"), ("files.download", "Download files", "files"),
    ("alerts.view", "View alerts", "alerts"), ("alerts.subscribe", "Manage alert subscriptions", "alerts"),
    ("alerts.contacts", "Manage contact points", "alerts"),
    ("messages.view", "View messages", "messaging"), ("messages.create", "Send messages", "messaging"),
    ("service_requests.create", "Create service requests", "messaging"), ("service_requests.view", "View service requests", "messaging"),
    ("fraud.view", "View fraud and security dashboard", "fraud_view"), ("fraud.report", "Report suspected fraud", "fraud_view"),
    ("fraud.callback", "Confirm held items", "fraud_view"),
    ("admin.plan", "View and change the company service plan", "admin"), ("admin.policy", "Edit the company approval policy and run what-if checks", "admin"), ("admin.users.view", "View users", "admin"), ("admin.users.edit", "Create and edit users", "admin"),
    ("admin.users.approve", "Approve user changes", "admin"), ("admin.roles.edit", "Manage roles", "admin"),
    ("admin.entitlements.view", "View entitlements matrix", "admin"), ("admin.entitlements.edit", "Edit entitlements", "admin"),
    ("admin.limits.view", "View limits", "admin"), ("admin.limits.edit", "Edit user limits", "admin"),
    ("admin.settings.view", "View company settings", "admin"), ("admin.settings.edit", "Edit company settings", "admin"),
    ("admin.approval_rules.view", "View approval rules", "admin"), ("admin.approval_rules.edit", "Edit approval rules", "admin"),
    ("admin.audit.view", "View audit log", "admin"), ("admin.api.edit", "Manage API credentials and webhooks", "open_api"),
    ("admin.review.run", "Run entitlement reviews", "admin"),
    ("assistant.use", "Use the AI assistant", "assistant"),
    ("dashboard.view", "View dashboards", "dashboard"), ("dashboard.manage", "Manage dashboards", "dashboard"),
    ("monitor.view", "Treasury monitor", "dashboard"), ("academy.view", "Academy and help", "academy"),
]

PERMISSIONS: list[tuple[str, str, str, str]] = []  # (code, description, service, action)
for _prefix, _svc in PAY_GROUPS.items():
    _acts = ["initiate"] if _prefix.endswith("reverse") else PAY_ACTIONS
    for _a in _acts:
        PERMISSIONS.append((f"{_prefix}.{_a}", f"{_a.capitalize()} {_prefix.replace('.', ' ')}", _svc, _a))
for _code, _desc, _svc in _SIMPLE:
    PERMISSIONS.append((_code, _desc, _svc, _code.rsplit(".", 1)[1]))

PERM_SERVICE = {p[0]: p[2] for p in PERMISSIONS}
ALL_PERM_CODES = [p[0] for p in PERMISSIONS]

# Back-office permissions (bank staff).
BO_PERMISSIONS = [
    ("bo.clients.view", "View client 360"), ("bo.clients.edit", "Onboard and service clients (maker)"),
    ("bo.clients.approve", "Approve client changes (checker)"), ("bo.support.impersonate", "View as user"),
    ("bo.support.reset", "Reset tokens, unlock users"), ("bo.ops.view", "View operations queues"), ("bo.ops.act", "Act on payments"),
    ("bo.ops.config", "Cut-offs, calendars, fees, FX spreads"), ("bo.pospay.ops", "Positive pay operations"),
    ("bo.fraud.view", "View fraud queue"), ("bo.fraud.act", "Work fraud alerts and cases"), ("bo.fraud.rules", "Manage fraud rules"),
    ("bo.fraud.models", "Model monitoring and retraining"), ("bo.sanctions.act", "Work sanctions queue"),
    ("bo.watchlists.edit", "Manage mule and watch lists"), ("bo.crm.act", "Specialist workspace"),
    ("bo.bulletins.edit", "Author bulletins"), ("bo.content.edit", "Help and Academy content"),
    ("bo.config.edit", "Brand, reference data"), ("bo.health.view", "System health"), ("bo.audit.view", "Global audit search"),
    ("bo.dev.simulator", "Simulator control panel"),
    ("bo.fileops.view", "View FileOps interfaces, runs and rejects"), ("bo.fileops.operate", "Run, pause, restart and repair"),
    ("bo.fileops.config", "Change interface and layout configuration (maker)"), ("bo.fileops.approve", "Approve FileOps configuration (checker)"),
    ("bo.fileops.reverse", "Reverse loads and backfill"),
    ("bo.events.view", "View business events and company timelines"), ("bo.search.use", "Customer 360 search"), ("bo.policy.view", "View policies, risk scorers and decisions"),
    ("bo.policy.edit", "Author, test and activate policies"), ("bo.configcore.view", "View versioned configuration and compare versions"), ("bo.configcore.edit", "Propose, approve, activate and roll back configuration versions"),
    ("bo.audit.seal", "Seal and verify the audit chain"),
    ("bo.evidence.view", "View controls, control tests and evidence packs"), ("bo.evidence.build", "Build evidence packs and run control tests"), ("bo.evidence.engage", "Manage auditor engagements"),
    ("bo.copilot.plan", "Approve and run copilot plans"),
    ("bo.sessions.view", "View live client sessions, risk scores and the actions taken"), ("bo.sessions.terminate", "End client sessions, one or many"), ("bo.sessions.approve", "Approve ending more than 50 sessions (checker)"), ("bo.sessions.inject", "Inject session signals in the dev panel"),
    ("bo.hierarchy.view", "View enterprise hierarchies and inherited settings"), ("bo.hierarchy.edit", "Change hierarchy nodes and settings, and propose moves and closures"), ("bo.hierarchy.approve", "Approve and run hierarchy changes (checker)"),
    ("bo.onboarding.view", "View onboarding cases and KYB results"), ("bo.onboarding.work", "Work onboarding cases: documents, checks, stages"), ("bo.onboarding.waive", "Waive an onboarding stage with a reason"),
    ("bo.onboarding.activate", "Activate a company (checker)"), ("bo.health.score", "View client health and next best product"),
    ("bo.identity.view", "View authenticator adoption, recoveries and authentication history"), ("bo.identity.act", "Revoke passkeys, unpair devices, invite enrollment, set the token sunset"),
    ("bo.access.attributes", "Set staff attributes (region, segment, clearance, shift)"), ("bo.access.elevate", "Request a time-boxed elevated role"), ("bo.access.elevate.approve", "Approve elevation requests (second person)"),
    ("bo.access.scan", "Run the access certification scan"),
    ("bo.support.explain", "Ask why a client user can or cannot do something, and draft the fix"), ("bo.support.explorer", "Use the entitlement explorer and export access reviews"),
    ("bo.calendar.view", "View calendars, cut-offs and calendar changes"), ("bo.calendar.edit", "Propose calendar and cut-off changes and run holiday loads"), ("bo.calendar.approve", "Approve and release calendar changes"), ("bo.cutoff.extend", "Hold a cut-off open"),
    ("bo.aiops.view", "View the flow monitor, alerts and integrations health"), ("bo.aiops.act", "Acknowledge alerts, propose and run runbook steps, accept incidents"), ("bo.aiops.approve", "Approve runbook steps and confirm client banners"),
    ("bo.flags.view", "View feature flags and rollouts"), ("bo.flags.edit", "Draft flags and run rollouts"), ("bo.flags.approve", "Approve and activate flag changes"), ("bo.flags.kill", "Turn a flag off everywhere"),
    ("bo.govern.view", "Compare versions, see the change calendar and promotion history"), ("bo.govern.edit", "Roll back and promote configuration"), ("bo.govern.approve", "Approve a rollback of a high-risk setting"),
    ("bo.params.view", "View business and sign-in parameters"), ("bo.params.edit", "Propose parameter changes"), ("bo.params.approve", "Approve parameter changes"),
    ("bo.retention.view", "View the data map, retention rules and runs"), ("bo.retention.edit", "Propose retention rules"), ("bo.retention.approve", "Approve rules and real retention runs"), ("bo.retention.run", "Start retention runs"), ("bo.retention.hold", "Place and release legal holds"),
    ("bo.privacy.view", "View privacy requests"), ("bo.privacy.act", "Work privacy requests"),
    ("bo.analytics.view", "View the prebuilt bank dashboards"), ("bo.analytics.sql", "Use the SQL sandbox on masked views"), ("bo.analytics.promote", "Accept a saved query into the semantic layer"),
    ("bo.engage.view", "View campaigns, audiences and performance"), ("bo.engage.edit", "Draft, edit and submit campaigns"), ("bo.engage.approve", "Approve or reject campaigns as compliance"), ("bo.engage.kill", "Pause a campaign or all marketing"),
    ("bo.pricing.view", "View price lists, product lifecycle, usage and statements"), ("bo.pricing.edit", "Propose price lists and lifecycle changes, rebuild usage"), ("bo.pricing.approve", "Approve and activate price lists and lifecycle changes"),
    ("bo.alerts.view", "View alert definitions, delivery results and the 30-day preview"), ("bo.alerts.edit", "Propose alert definitions and run the alert engine"), ("bo.alerts.approve", "Approve and activate alert definitions"),
    ("bo.copilot.use", "bo.copilot.plan", "Use the admin copilot"), ("bo.copilot.govern", "View the model inventory with monitoring and approve model changes"),
    ("bo.research.unmask", "Unmask sensitive fields with a reason"), ("bo.breakglass.approve", "Approve emergency access"), ("bo.access.review", "Run staff access reviews"),
]
BO_ALL = [p[0] for p in BO_PERMISSIONS]
STAFF_ROLES = {
    "ops": ["bo.analytics.view", "bo.calendar.view", "bo.cutoff.extend", "bo.aiops.view", "bo.aiops.act", "bo.copilot.use", "bo.copilot.plan", "bo.clients.view", "bo.ops.view", "bo.ops.act", "bo.ops.config", "bo.pospay.ops", "bo.health.view", "bo.dev.simulator", "bo.fileops.view", "bo.fileops.operate", "bo.search.use"],
    "ops_supervisor": ["bo.flags.view", "bo.flags.kill", "bo.analytics.view", "bo.analytics.sql", "bo.engage.view", "bo.engage.kill", "bo.pricing.view", "bo.alerts.view", "bo.calendar.view", "bo.calendar.edit", "bo.calendar.approve", "bo.cutoff.extend", "bo.aiops.view", "bo.aiops.act", "bo.aiops.approve", "bo.copilot.use", "bo.copilot.plan", "bo.clients.view", "bo.ops.view", "bo.ops.act", "bo.ops.config", "bo.pospay.ops", "bo.health.view", "bo.fileops.view", "bo.fileops.operate", "bo.fileops.reverse", "bo.events.view", "bo.search.use"],
    "fileops_config": ["bo.fileops.view", "bo.fileops.operate", "bo.fileops.config", "bo.health.view"],
    "fileops_approver": ["bo.fileops.view", "bo.fileops.approve", "bo.health.view"],
    "fraud": ["bo.aiops.view", "bo.copilot.use", "bo.copilot.plan", "bo.clients.view", "bo.ops.view", "bo.fraud.view", "bo.fraud.act", "bo.fraud.rules", "bo.fraud.models", "bo.watchlists.edit", "bo.dev.simulator", "bo.events.view", "bo.search.use", "bo.sessions.view", "bo.sessions.terminate"],
    "compliance": ["bo.evidence.view", "bo.evidence.build", "bo.evidence.engage", "bo.flags.view", "bo.retention.view", "bo.retention.run", "bo.retention.hold", "bo.retention.approve", "bo.privacy.view", "bo.privacy.act", "bo.params.view", "bo.analytics.view", "bo.engage.view", "bo.engage.approve", "bo.engage.kill", "bo.copilot.use", "bo.copilot.plan", "bo.clients.view", "bo.fraud.view", "bo.sanctions.act", "bo.watchlists.edit", "bo.audit.view", "bo.events.view", "bo.search.use", "bo.policy.view", "bo.onboarding.view", "bo.onboarding.work", "bo.onboarding.waive", "bo.hierarchy.view", "bo.hierarchy.approve", "bo.sessions.view", "bo.sessions.approve"],
    "specialist": ["bo.copilot.use", "bo.copilot.plan", "bo.support.explain", "bo.support.explorer", "bo.identity.view", "bo.identity.act", "bo.access.elevate", "bo.clients.view", "bo.clients.edit", "bo.clients.approve", "bo.support.impersonate", "bo.support.reset", "bo.crm.act", "bo.bulletins.edit", "bo.events.view", "bo.search.use", "bo.onboarding.view", "bo.onboarding.work", "bo.health.score", "bo.hierarchy.view", "bo.hierarchy.edit", "bo.sessions.view"],
    "content": ["bo.engage.view", "bo.engage.edit", "bo.content.edit", "bo.bulletins.edit"],
    "platform_admin": BO_ALL,
    # ENT-27: the remaining SAM staff roles. Least rights that do the job; none can approve its own changes.
    "help_desk_1": ["bo.access.elevate", "bo.clients.view", "bo.support.reset", "bo.search.use"],
    "help_desk_2": ["bo.copilot.use", "bo.copilot.plan", "bo.support.explain", "bo.support.explorer", "bo.identity.view", "bo.identity.act", "bo.access.elevate", "bo.clients.view", "bo.support.reset", "bo.support.impersonate", "bo.events.view", "bo.search.use", "bo.sessions.view"],
    "account_researcher": ["bo.copilot.use", "bo.copilot.plan", "bo.access.elevate", "bo.clients.view", "bo.ops.view", "bo.research.unmask", "bo.events.view", "bo.search.use"],
    "auditor": ["bo.evidence.view", "bo.evidence.build", "bo.flags.view", "bo.govern.view", "bo.params.view", "bo.retention.view", "bo.privacy.view", "bo.analytics.view", "bo.analytics.sql", "bo.engage.view", "bo.pricing.view", "bo.alerts.view", "bo.calendar.view", "bo.aiops.view", "bo.copilot.govern", "bo.copilot.use", "bo.copilot.plan", "bo.support.explorer", "bo.identity.view", "bo.clients.view", "bo.ops.view", "bo.audit.view", "bo.fileops.view", "bo.health.view", "bo.access.review", "bo.events.view", "bo.search.use", "bo.policy.view", "bo.configcore.view", "bo.audit.seal", "bo.onboarding.view", "bo.health.score", "bo.hierarchy.view", "bo.sessions.view"],
    "relationship_manager": ["bo.analytics.view", "bo.copilot.use", "bo.copilot.plan", "bo.support.explorer", "bo.clients.view", "bo.crm.act", "bo.events.view", "bo.search.use", "bo.onboarding.view", "bo.health.score", "bo.hierarchy.view"],
    "config_manager": ["bo.flags.view", "bo.flags.edit", "bo.flags.kill", "bo.govern.view", "bo.govern.edit", "bo.params.view", "bo.params.edit", "bo.retention.view", "bo.retention.edit", "bo.analytics.view", "bo.analytics.promote", "bo.engage.view", "bo.engage.edit", "bo.pricing.view", "bo.pricing.edit", "bo.alerts.view", "bo.alerts.edit", "bo.calendar.view", "bo.calendar.edit", "bo.aiops.view", "bo.copilot.use", "bo.copilot.plan", "bo.config.edit", "bo.ops.config", "bo.clients.view", "bo.configcore.view", "bo.configcore.edit", "bo.policy.view", "bo.policy.edit"],
    "config_approver": ["bo.flags.view", "bo.flags.approve", "bo.govern.view", "bo.govern.approve", "bo.params.view", "bo.params.approve", "bo.retention.view", "bo.retention.approve", "bo.pricing.view", "bo.pricing.approve", "bo.alerts.view", "bo.alerts.approve", "bo.calendar.view", "bo.calendar.approve", "bo.copilot.govern", "bo.clients.approve", "bo.clients.view", "bo.configcore.view", "bo.policy.view"],
    "personnel_admin": ["bo.support.explorer", "bo.access.attributes", "bo.access.scan", "bo.access.elevate.approve", "bo.identity.view", "bo.access.review", "bo.clients.view"],
    "sam_super_admin": [p for p in BO_ALL if p != "bo.breakglass.approve"],
}
STAFF_LABELS = {"ops_supervisor": "Operations supervisor", "fileops_config": "FileOps configuration admin (maker)", "fileops_approver": "FileOps configuration approver (checker)", "ops": "Operations analyst", "fraud": "Fraud analyst", "compliance": "Compliance officer",
                "specialist": "Client specialist", "content": "Content editor", "platform_admin": "Platform administrator", "help_desk_1": "Help desk tier 1", "help_desk_2": "Help desk tier 2", "account_researcher": "Account researcher", "auditor": "Auditor",
                "relationship_manager": "Relationship manager", "config_manager": "Configuration manager (maker)", "config_approver": "Configuration approver (checker)", "personnel_admin": "Personnel administrator", "sam_super_admin": "SAM super admin"}


def _match(patterns: list[str]) -> list[str]:
    out: list[str] = []
    for code in ALL_PERM_CODES:
        for p in patterns:
            if fnmatch(code, p) and not (p.startswith("*") and code.startswith("admin.")):  # wildcards never grant admin
                out.append(code)
                break
    return out


_VIEW_ALL = ["*.view"]
_COMMON = ["alerts.*", "messages.*", "service_requests.*", "dashboard.*", "monitor.view", "academy.view", "assistant.use",
           "accounts.view", "transactions.view", "statements.view", "documents.view", "reports.view", "reports.run", "exports.run", "reports.special.*"]

SYSTEM_ROLES: dict[str, dict] = {
    "Company Administrator": {"description": "Manages users, roles, entitlements and company settings.", "perms": _match(
        ["admin.*", "alerts.*", "messages.*", "service_requests.*", "dashboard.*", "academy.view", "accounts.view", "accounts.manage",
         "assistant.use", "approvals.view", "files.view", "fraud.view", "reports.view", "statements.view", "documents.view",
         "accounts.reveal_number", "transactions.view", "reports.run", "reports.build", "reports.schedule", "reports.special.*"])},
    "Treasury Manager": {"description": "Full treasury operations: payments, liquidity, positive pay, receivables.", "perms": [
        c for c in ALL_PERM_CODES if not c.startswith("admin.") and c not in ("accounts.reveal_number",)]},
    "Payment Initiator": {"description": "Creates payments and transfers; cannot approve.", "perms": _match(
        _COMMON + ["transfers.*.view", "transfers.*.initiate", "transfers.*.edit", "transfers.*.cancel", "transfers.view", "transfers.initiate",
                   "transfers.edit", "transfers.cancel", "payments.*.view", "payments.*.initiate", "payments.*.edit", "payments.*.cancel",
                   "payments.view", "payments.import", "payments.batch", "payments.recurring", "templates.*", "payees.view", "payees.create",
                   "payees.edit", "payees.onetime", "fx.view", "fx.quote", "approvals.view", "files.*", "loans.view", "cards.view",
                   "fraud.report", "fraud.view", "pospay.view", "checks.view", "stop.view"])},
    "Payment Approver": {"description": "Approves payments, payees and templates.", "perms": _match(
        _COMMON + ["*.view", "*.approve", "payees.approve", "approvals.*", "payments.view", "templates.view", "fx.view", "fraud.report"])},
    "Payment Releaser": {"description": "Releases approved payments to the bank.", "perms": _match(
        _COMMON + ["*.view", "*.release", "approvals.view", "payments.view", "payments.recall"])},
    "Viewer / Information Reporting only": {"description": "Read-only balances, transactions, statements and reports.", "perms": _match(
        _COMMON + ["loans.view", "cards.view", "liquidity.view", "pospay.view", "checks.view", "stop.view", "lockbox.view", "rdc.view",
                   "virtual.view", "receivables.view", "fx.view", "fraud.view", "transactions.dispute", "files.view"])},
    "Positive Pay Decisioner": {"description": "Decides check and ACH positive pay exceptions.", "perms": _match(
        _COMMON + ["pospay.*", "achfilter.*", "checks.view", "stop.*", "fraud.view"])},
    "Receivables Clerk": {"description": "Lockbox, RDC, virtual accounts and receivables matching.", "perms": _match(
        _COMMON + ["receivables.*", "lockbox.*", "rdc.*", "virtual.*", "rfp.*", "payees.view", "transactions.edit", "files.view"])},
    "Auditor": {"description": "Read-only access including the audit log.", "perms": _match(
        _COMMON + ["*.view", "admin.audit.view", "admin.users.view", "admin.entitlements.view", "admin.limits.view", "admin.settings.view"])},
    "Card Administrator": {"description": "Administers the commercial card programme.", "perms": _match(
        _COMMON + ["cards.*", "cards.virtual.*", "transfers.card.*"])},
}


def candidates(code: str) -> list[str]:
    """Hierarchy: payments.ach.tax.initiate -> payments.ach.initiate -> payments.initiate."""
    parts = code.split(".")
    act, mid = parts[-1], parts[:-1]
    return [".".join(mid[:i] + [act]) for i in range(len(mid), 0, -1)]


def default_limits(tier: str = "standard") -> dict:
    return {"standard": {"ach_credit": 1_000_000, "ach_debit": 500_000, "wire_domestic": 2_000_000, "wire_intl": 1_000_000,
                         "instant": 100_000, "book": 10_000_000}}[tier]
