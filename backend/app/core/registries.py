"""Shared catalogues (SPEC 5.5, 7.4A, 7.5A, 7.7A). Every screen, the API and the frontend read these definitions
(exposed at /api/v1/meta/catalogues) so filters, views and date options stay identical across the app."""
from __future__ import annotations

# ---------------------------------------------------------------------------------------------------------------
# Date options (5.5)
# ---------------------------------------------------------------------------------------------------------------
RELATIVE_PRESETS = [
    ("current_day", "Current day (intraday)"), ("prior_day", "Prior day"), ("today", "Today"), ("yesterday", "Yesterday"),
    ("last_business_day", "Last business day"), ("last_2_business_days", "Last 2 business days"),
    ("last_5_business_days", "Last 5 business days"), ("this_week", "This week"), ("last_week", "Last week"),
    ("week_to_date", "Week to date"), ("last_7_days", "Last 7 days"), ("last_14_days", "Last 14 days"),
    ("last_30_days", "Last 30 days"), ("last_60_days", "Last 60 days"), ("last_90_days", "Last 90 days"),
    ("last_120_days", "Last 120 days"), ("last_180_days", "Last 180 days"), ("last_365_days", "Last 365 days"),
    ("month_to_date", "Month to date"), ("last_month", "Last month"), ("last_3_months", "Last 3 months"),
    ("last_6_months", "Last 6 months"), ("quarter_to_date", "Quarter to date"), ("last_quarter", "Last quarter"),
    ("year_to_date", "Year to date"), ("last_year", "Last year"), ("fiscal_ytd", "Fiscal year to date"),
    ("last_fiscal_year", "Last fiscal year"), ("last_2_years", "Last 2 years"), ("last_3_years", "Last 3 years"),
    ("last_5_years", "Last 5 years"), ("last_7_years", "Last 7 years (full retention)"),
]
FORWARD_PRESETS = [
    ("tomorrow", "Tomorrow"), ("next_business_day", "Next business day"), ("next_7_days", "Next 7 days"),
    ("next_30_days", "Next 30 days"), ("next_90_days", "Next 90 days"), ("this_month_remaining", "This month (remaining)"),
    ("next_month", "Next month"), ("custom_future", "Custom future range"),
]
ABSOLUTE_OPTIONS = [
    ("single_date", "Single date"), ("range", "Date range"), ("month", "Specific month"), ("quarter", "Specific quarter"),
    ("year", "Specific year"), ("statement_period", "Specific statement period"),
]
DATE_FIELDS = {
    "transactions": [("posted_date", "Posted date"), ("value_date", "Value date (effective)"), ("report_date", "As-of / report date"),
                     ("expected_post_date", "Pending expected-posting date"), ("check_issue_date", "Check issue date"),
                     ("check_paid_date", "Check paid date")],
    "payments": [("created_at", "Created date"), ("submitted_at", "Submitted date"), ("approved_at", "Approved date"),
                 ("value_date", "Value / effective date"), ("settlement_date", "Settlement date"),
                 ("transmitted_at", "Transmitted date"), ("completed_at", "Completed date"), ("returned_at", "Returned date"),
                 ("updated_at", "Last updated date")],
    "positive_pay": [("issue_date", "Issue date"), ("presented_date", "Presented date"), ("decision_at", "Decision date"),
                     ("decision_cutoff_at", "Decision cut-off date")],
    "statements": [("period_end", "Statement period"), ("document_date", "Document date")],
}
MAX_HISTORY_YEARS = 7

# ---------------------------------------------------------------------------------------------------------------
# Account catalogue (7.4A)
# ---------------------------------------------------------------------------------------------------------------
# (account_type category, subtype key, label)
ACCOUNT_TYPES: list[tuple[str, str, str]] = [
    ("demand_deposit", "commercial_checking", "Commercial checking (DDA)"),
    ("demand_deposit", "analysed_checking", "Analysed checking"),
    ("demand_deposit", "interest_checking", "Interest-bearing checking"),
    ("demand_deposit", "small_business_checking", "Small business checking"),
    ("demand_deposit", "payroll", "Payroll account"),
    ("demand_deposit", "operating", "Operating account"),
    ("demand_deposit", "disbursement", "Disbursement account"),
    ("demand_deposit", "concentration_master", "Concentration / master account"),
    ("structured", "zba_master", "ZBA master"),
    ("structured", "zba_sub", "ZBA sub-account"),
    ("structured", "target_balance_sub", "Target balance sub-account"),
    ("structured", "cda", "Controlled disbursement (CDA)"),
    ("structured", "cda_funding", "Controlled disbursement funding account"),
    ("structured", "lockbox_wholesale", "Lockbox (wholesale)"),
    ("structured", "lockbox_retail", "Lockbox (retail)"),
    ("structured", "deposit_only", "Deposit-only account"),
    ("structured", "positive_pay_only", "Positive-pay-only account"),
    ("savings_investment", "business_savings", "Business savings"),
    ("savings_investment", "mmda", "Money market deposit (MMDA)"),
    ("savings_investment", "time_deposit", "Time deposit / CD"),
    ("savings_investment", "sweep_investment_mmf", "Sweep investment (money market fund)"),
    ("savings_investment", "repo_sweep", "Repo sweep"),
    ("savings_investment", "ecr", "ECR (earnings credit) account"),
    ("fiduciary", "escrow", "Escrow"),
    ("fiduciary", "iolta", "IOLTA"),
    ("fiduciary", "trust", "Trust"),
    ("fiduciary", "client_funds", "Client funds / segregated"),
    ("fiduciary", "tenant_deposit", "Tenant security deposit"),
    ("fiduciary", "public_funds", "Public funds (collateralised)"),
    ("credit", "term_loan", "Term loan"),
    ("credit", "revolver", "Revolving line of credit"),
    ("credit", "commercial_mortgage", "Commercial mortgage"),
    ("credit", "equipment_loan", "Equipment loan"),
    ("credit", "letter_of_credit", "Letter of credit (view)"),
    ("credit", "overdraft_line", "Overdraft line"),
    ("credit", "commercial_card", "Commercial card account"),
    ("foreign_currency", "fx_dda_eur", "Foreign currency DDA - EUR"),
    ("foreign_currency", "fx_dda_gbp", "Foreign currency DDA - GBP"),
    ("foreign_currency", "fx_dda_cad", "Foreign currency DDA - CAD"),
    ("foreign_currency", "fx_dda_inr", "Foreign currency DDA - INR"),
    ("foreign_currency", "fx_dda_jpy", "Foreign currency DDA - JPY"),
    ("foreign_currency", "fx_dda_aud", "Foreign currency DDA - AUD"),
    ("foreign_currency", "fx_dda_chf", "Foreign currency DDA - CHF"),
    ("foreign_currency", "fx_dda_sgd", "Foreign currency DDA - SGD"),
    ("foreign_currency", "fx_dda_cny", "Foreign currency DDA - CNY"),
    ("foreign_currency", "fx_dda_mxn", "Foreign currency DDA - MXN"),
    ("foreign_currency", "multi_currency", "Multi-currency account"),
    ("virtual", "virtual_account", "Virtual account"),
    ("virtual", "virtual_collections", "Virtual account for collections"),
    ("virtual", "virtual_payments_obo", "Virtual account for payments-on-behalf-of"),
    ("external", "external_bank", "Account at another bank"),
    ("consumer", "personal_checking", "Personal checking"),
    ("consumer", "personal_savings", "Personal savings"),
]
ACCOUNT_CATEGORIES = [
    ("demand_deposit", "Demand deposit"), ("structured", "Structured"), ("savings_investment", "Savings and investment"),
    ("fiduciary", "Fiduciary"), ("credit", "Credit"), ("foreign_currency", "Foreign currency"), ("virtual", "Virtual"),
    ("external", "External"), ("consumer", "Consumer (B2C)"),
]
ACCOUNT_STATUSES = ["open", "dormant", "frozen", "closed", "pending_open"]
ACCOUNT_ROLES = ["master", "sub", "standalone"]
ACCOUNT_SERVICES = [
    ("positive_pay", "Positive pay"), ("payee_positive_pay", "Payee positive pay"), ("reverse_positive_pay", "Reverse positive pay"),
    ("ach_filter", "ACH filter"), ("ach_block", "ACH block"), ("sweeps", "Sweeps"), ("lockbox", "Lockbox"), ("rdc", "RDC"),
    ("cda", "CDA"), ("investment_sweep", "Investment sweep"), ("e_statements", "e-statements"),
]
ACCOUNT_VIEWS = [
    ("list", "List"), ("grouped", "Grouped"), ("tree", "Tree"), ("cards", "Cards"), ("balance_matrix", "Balance matrix"),
    ("currency_summary", "Currency summary"), ("structure_map", "Structure map"), ("day_compare", "Current vs prior day"),
    ("exceptions", "Exceptions"),
]
ACCOUNT_GROUP_BY = ["legal_entity", "account_group", "bank", "currency", "account_type", "country", "book", "company"]

# Balance types (ACCT-04) with BAI2 codes.
BALANCE_TYPES = [
    # (column, label, bai2 code, description)
    ("opening_ledger", "Opening ledger", "010", "Ledger balance at start of day"),
    ("closing_ledger", "Closing ledger (prior day)", "015", "Ledger balance at end of prior business day"),
    ("current_ledger", "Current ledger", "030", "Ledger balance right now"),
    ("current_available", "Current available", "060", "Funds you can use right now"),
    ("collected", "Collected", "046", "Collected balance (cleared funds only)"),
    ("opening_available", "Opening available", "040", "Available balance at start of day"),
    ("closing_available", "Closing available", "045", "Available balance at close of prior day"),
    ("float_1day", "1-day float", "072", "Deposits that become available in 1 business day"),
    ("float_2plus", "2+-day float", "074", "Deposits that become available in 2 or more business days"),
    ("total_float", "Total float", "063", "Sum of all float"),
    ("hold_amount", "Hold amount", "076", "Amount on hold"),
    ("interest_accrued", "Interest accrued", "400", "Interest accrued this period"),
    ("avg_ledger_mtd", "Average ledger MTD", "020", "Average closing ledger month to date"),
    ("avg_collected_mtd", "Average collected MTD", "050", "Average collected balance month to date"),
    ("avg_ledger_ytd", "Average ledger YTD", "025", "Average closing ledger year to date"),
    ("avg_collected_ytd", "Average collected YTD", "055", "Average collected balance year to date"),
    ("cda_first_presentment", "First presentment", "401", "CDA first presentment total"),
    ("cda_second_presentment", "Second presentment", "402", "CDA second presentment total"),
    ("cda_total_presentment", "Total presentment", "403", "CDA total presentment"),
    ("cda_funding_requirement", "Funding requirement", "404", "Amount needed to fund the CDA today"),
]
DEFAULT_BALANCE_COLUMNS = ["current_ledger", "current_available"]

# ---------------------------------------------------------------------------------------------------------------
# BAI2 type codes (best-effort full list) -> (group, description, dc)
# ---------------------------------------------------------------------------------------------------------------
BAI2_CODES: dict[str, tuple[str, str, str]] = {
    # Credits
    "108": ("miscellaneous", "Credit (any type)", "C"), "115": ("lockbox", "Lockbox deposit", "C"),
    "116": ("lockbox", "Item in lockbox deposit", "C"), "118": ("lockbox", "Lockbox adjustment credit", "C"),
    "120": ("miscellaneous", "EDI transaction credit", "C"), "142": ("ACH", "ACH credit received", "C"),
    "143": ("ACH", "ACH concentration credit", "C"), "146": ("ACH", "ACH return item credit", "C"),
    "154": ("ACH", "Bank originated ACH credit", "C"), "165": ("ACH", "Preauthorized ACH credit", "C"),
    "166": ("ACH", "ACH settlement", "C"), "169": ("ACH", "Miscellaneous ACH credit", "C"),
    "171": ("loan", "Loan proceeds / drawdown", "C"), "174": ("deposit", "Other deposit", "C"),
    "175": ("deposit", "Check deposit package", "C"), "180": ("deposit", "Branch deposit", "C"),
    "186": ("fees", "Fee refund / adjustment credit", "C"), "191": ("wire", "Incoming international money transfer", "C"),
    "195": ("wire", "Incoming money transfer", "C"), "196": ("wire", "Money transfer adjustment credit", "C"),
    "201": ("deposit", "Individual automated transfer credit", "C"), "206": ("deposit", "Remote deposit capture credit", "C"),
    "208": ("deposit", "Cash deposit", "C"), "210": ("deposit", "Returned deposited item adjustment credit", "C"),
    "232": ("sweep", "Zero balance transfer credit", "C"), "233": ("sweep", "Sweep credit from sub-account", "C"),
    "250": ("miscellaneous", "Interest credit", "C"), "251": ("investment", "Investment sweep redemption", "C"),
    "252": ("investment", "Securities maturity credit", "C"), "255": ("miscellaneous", "Interest paid on deposits", "C"),
    "260": ("deposit", "Merchant card settlement credit", "C"), "266": ("miscellaneous", "Card settlement credit", "C"),
    "301": ("loan", "Loan interest rebate", "C"), "320": ("miscellaneous", "Foreign exchange credit", "C"),
    "399": ("miscellaneous", "Miscellaneous credit", "C"),
    # Debits
    "408": ("miscellaneous", "Debit (any type)", "D"), "451": ("ACH", "ACH debit received", "D"),
    "452": ("ACH", "ACH preauthorized payment debit", "D"), "455": ("ACH", "ACH concentration debit", "D"),
    "456": ("ACH", "ACH return item debit", "D"), "462": ("ACH", "Bank originated ACH debit", "D"),
    "468": ("ACH", "ACH settlement debit", "D"), "469": ("ACH", "Miscellaneous ACH debit", "D"),
    "475": ("check", "Check paid", "D"), "476": ("check", "Check paid - cumulative", "D"),
    "477": ("check", "Controlled disbursement presentment", "D"), "481": ("check", "Stop payment fee debit", "D"),
    "491": ("wire", "Outgoing international money transfer", "D"), "495": ("wire", "Outgoing money transfer", "D"),
    "496": ("wire", "Money transfer adjustment debit", "D"), "501": ("sweep", "Individual automated transfer debit", "D"),
    "502": ("deposit", "Returned deposited item", "D"), "506": ("deposit", "Deposit correction debit", "D"),
    "508": ("deposit", "Cash withdrawal", "D"), "513": ("deposit", "ATM withdrawal", "D"),
    "532": ("sweep", "Zero balance transfer debit", "D"), "533": ("sweep", "Sweep debit to master account", "D"),
    "551": ("investment", "Investment sweep purchase", "D"), "555": ("loan", "Loan payment", "D"),
    "557": ("loan", "Loan interest payment", "D"), "561": ("loan", "Loan principal payment", "D"),
    "575": ("miscellaneous", "Card settlement debit", "D"), "581": ("miscellaneous", "Foreign exchange debit", "D"),
    "661": ("fees", "Account analysis fee", "D"), "666": ("fees", "Service charge", "D"), "672": ("fees", "Wire transfer fee", "D"),
    "673": ("fees", "ACH processing fee", "D"), "674": ("fees", "Positive pay fee", "D"), "699": ("miscellaneous", "Miscellaneous debit", "D"),
}
BAI2_GROUPS = ["ACH", "wire", "check", "lockbox", "deposit", "sweep", "loan", "fees", "investment", "miscellaneous"]
TXN_CATEGORIES = [
    "Payroll", "Vendor payment", "Customer receipt", "Tax", "Bank fee", "Interest", "Loan", "Transfer", "Card settlement",
    "Intercompany", "Utilities", "Rent", "Insurance", "Benefits", "Treasury", "Other",
]

SEC_CODES = [
    ("CCD", "Corporate Credit or Debit"), ("CCD+", "CCD with addenda"), ("CTX", "Corporate Trade Exchange"),
    ("PPD", "Prearranged Payment and Deposit"), ("PPD+", "PPD with addenda"), ("IAT", "International ACH Transaction"),
    ("WEB", "Internet-initiated entry"), ("TEL", "Telephone-initiated entry"), ("ARC", "Accounts receivable entry"),
    ("BOC", "Back office conversion"), ("POP", "Point of purchase"), ("RCK", "Re-presented check"),
    ("CIE", "Customer-initiated entry"), ("ENR", "Automated enrollment"), ("ACK", "ACH payment acknowledgement"),
    ("ATX", "Acknowledgement of CTX"), ("COR", "Notification of change (COR/NOC)"), ("DNE", "Death notification entry"),
]
ADDENDA_TYPES = [("TXP", "Tax payment"), ("DED", "Child support"), ("remittance", "Remittance"), ("EDI820", "EDI 820"), ("none", "None")]

TXN_STATUSES = ["pending", "memo", "posted", "reversed", "returned", "held", "float", "rejected"]
TXN_RAILS = [
    ("book", "Book transfer"), ("internal", "Internal transfer"), ("ach", "ACH"), ("wire", "Domestic wire (Fedwire)"),
    ("intl_wire", "International wire (SWIFT)"), ("rtp", "RTP"), ("fednow", "FedNow"), ("check_paid", "Check paid"),
    ("check_deposit", "Check deposited"), ("rdc", "RDC deposit"), ("branch_deposit", "Branch deposit"),
    ("cash", "Cash deposit/withdrawal"), ("atm", "ATM"), ("lockbox", "Lockbox"), ("card", "Card settlement"),
    ("loan", "Loan"), ("sweep", "Sweep"), ("interest", "Interest"), ("fee", "Fee"), ("fx", "FX"),
    ("adjustment", "Adjustment"), ("return", "Return"), ("zba", "Zero-balance transfer"),
]
RAIL_SUBTYPES = {
    "wire_type": ["customer", "bank_to_bank", "drawdown", "return"],
    "instant_type": ["credit_transfer", "rfp_payment", "return"],
    "ach_timing": ["same_day", "standard"],
}
SOURCE_FORMATS = ["core", "bai2", "mt940", "mt942", "camt052", "camt053", "camt054"]
RISK_BANDS = [("low", 0, 249), ("medium", 250, 499), ("high", 500, 749), ("critical", 750, 1000)]

TXN_VIEWS = [
    ("all", "All activity"), ("current_day", "Current-day activity"), ("prior_day", "Prior-day activity"), ("pending", "Pending only"),
    ("debits_credits", "Debits and credits split"), ("by_account", "Grouped by account"), ("by_bai", "Grouped by BAI2 type code"),
    ("by_rail", "Grouped by rail / SEC code"), ("by_counterparty", "Grouped by counterparty"), ("by_date", "Grouped by date"),
    ("statement", "Statement-style view"), ("checks", "Checks view"), ("deposits", "Deposits view"), ("large_value", "Large-value view"),
    ("heatmap", "Calendar heatmap"), ("charts", "Charts view"), ("reconciliation", "Reconciliation view"),
]
TXN_QUICK_CHIPS = [
    ("debits", "Debits"), ("credits", "Credits"), ("ach", "ACH"), ("wires", "Wires"), ("checks", "Checks"),
    ("instant", "RTP/FedNow"), ("pending", "Pending"), ("over_x", "Over $X"), ("unreconciled", "Unreconciled"), ("with_notes", "With notes"),
]

# Transaction filter catalogue (TXN-11). Drives the advanced filter drawer; "key" is the API filter key.
TXN_FILTER_CATALOGUE = [
    {"group": "Scope", "filters": [
        {"key": "account_ids", "label": "Accounts", "type": "multi", "source": "accounts"},
        {"key": "group_ids", "label": "Account groups", "type": "multi", "source": "account_groups"},
        {"key": "legal_entity_ids", "label": "Legal entities", "type": "multi", "source": "legal_entities"},
        {"key": "company_ids", "label": "Companies in hierarchy", "type": "multi", "source": "companies"},
        {"key": "book_ids", "label": "Books", "type": "multi", "source": "books"},
        {"key": "banks", "label": "Banks", "type": "multi", "source": "banks"},
        {"key": "account_types", "label": "Account types", "type": "multi", "source": "account_categories"},
        {"key": "account_subtypes", "label": "Account subtypes", "type": "multi", "source": "account_subtypes"},
        {"key": "currencies", "label": "Currencies", "type": "multi", "source": "currencies"},
        {"key": "countries", "label": "Countries", "type": "multi", "source": "countries"},
    ]},
    {"group": "Dates", "filters": [
        {"key": "date", "label": "Date range", "type": "date", "fields": "transactions"},
        {"key": "time_after", "label": "Received after (time of day, ET)", "type": "time"},
    ]},
    {"group": "Status", "filters": [{"key": "statuses", "label": "Status", "type": "multi", "options": TXN_STATUSES}]},
    {"group": "Direction", "filters": [{"key": "dc", "label": "Direction", "type": "select", "options": ["D", "C"]}]},
    {"group": "Amount", "filters": [
        {"key": "amount_exact", "label": "Exact amount", "type": "amount"},
        {"key": "amount_min", "label": "Minimum", "type": "amount"},
        {"key": "amount_max", "label": "Maximum", "type": "amount"},
        {"key": "amount_gt", "label": "Greater than", "type": "amount"},
        {"key": "amount_lt", "label": "Less than", "type": "amount"},
        {"key": "round_only", "label": "Round amounts only", "type": "bool"},
        {"key": "amount_in_base", "label": "Compare in base currency", "type": "bool"},
    ]},
    {"group": "Rail / channel", "filters": [{"key": "rails", "label": "Rail / channel", "type": "multi", "options": [r[0] for r in TXN_RAILS]}]},
    {"group": "Rail sub-type", "filters": [
        {"key": "sec_codes", "label": "ACH SEC code", "type": "multi", "options": [s[0] for s in SEC_CODES]},
        {"key": "addenda_types", "label": "ACH addenda type", "type": "multi", "options": [a[0] for a in ADDENDA_TYPES]},
        {"key": "same_day", "label": "ACH same-day", "type": "select", "options": ["true", "false"]},
        {"key": "wire_types", "label": "Wire type", "type": "multi", "options": RAIL_SUBTYPES["wire_type"]},
        {"key": "instant_types", "label": "Instant type", "type": "multi", "options": RAIL_SUBTYPES["instant_type"]},
    ]},
    {"group": "Transaction type", "filters": [
        {"key": "bai_codes", "label": "BAI2 type code", "type": "multi", "source": "bai2"},
        {"key": "bai_groups", "label": "BAI2 code group", "type": "multi", "options": BAI2_GROUPS},
        {"key": "categories", "label": "Bank category", "type": "multi", "options": TXN_CATEGORIES},
    ]},
    {"group": "References", "filters": [
        {"key": "bank_ref", "label": "Bank reference", "type": "text"}, {"key": "customer_ref", "label": "Customer reference", "type": "text"},
        {"key": "end_to_end_id", "label": "End-to-end ID", "type": "text"}, {"key": "uetr", "label": "UETR", "type": "text"},
        {"key": "imad", "label": "IMAD / OMAD", "type": "text"}, {"key": "trace_number", "label": "ACH trace number", "type": "text"},
        {"key": "ach_company_id", "label": "ACH company ID", "type": "text"},
        {"key": "ach_entry_desc", "label": "ACH company entry description", "type": "text"},
        {"key": "batch_number", "label": "Batch number", "type": "text"}, {"key": "file_name", "label": "File name", "type": "text"},
        {"key": "lockbox_number", "label": "Lockbox number", "type": "text"}, {"key": "deposit_ticket", "label": "Deposit ticket number", "type": "text"},
    ]},
    {"group": "Checks", "filters": [
        {"key": "check_number", "label": "Check number", "type": "text"},
        {"key": "check_from", "label": "Check number from", "type": "text"}, {"key": "check_to", "label": "Check number to", "type": "text"},
        {"key": "has_image", "label": "Check image available", "type": "bool"},
        {"key": "pp_status", "label": "Positive pay status", "type": "multi", "options": ["matched", "exception_paid", "exception_returned"]},
        {"key": "stop_hit", "label": "Stop payment hit", "type": "bool"},
    ]},
    {"group": "Counterparty", "filters": [
        {"key": "counterparty", "label": "Payee / payer name (fuzzy)", "type": "text"},
        {"key": "counterparty_last4", "label": "Counterparty account last 4", "type": "text"},
        {"key": "counterparty_bank", "label": "Counterparty bank (ABA/BIC)", "type": "text"},
        {"key": "counterparty_country", "label": "Counterparty country", "type": "text"},
        {"key": "originator", "label": "Originator company name/ID (ACH)", "type": "text"},
        {"key": "ultimate_party", "label": "Ultimate debtor/creditor", "type": "text"},
    ]},
    {"group": "Text", "filters": [
        {"key": "q", "label": "Description contains", "type": "text"}, {"key": "remittance", "label": "Remittance contains", "type": "text"},
        {"key": "addenda", "label": "Addenda contains", "type": "text"},
    ]},
    {"group": "Origination", "filters": [
        {"key": "originated_in_portal", "label": "Originated in this portal", "type": "bool"},
        {"key": "initiated_by", "label": "Initiated by user", "type": "text"}, {"key": "template_id", "label": "Template", "type": "text"},
        {"key": "recurring_series_id", "label": "Recurring series", "type": "text"},
        {"key": "origination_channel", "label": "Channel", "type": "multi", "options": ["portal", "import", "api", "template", "recurring"]},
    ]},
    {"group": "Reconciliation", "filters": [
        {"key": "reconciled", "label": "Reconciled", "type": "bool"}, {"key": "tag", "label": "Tagged with", "type": "text"},
        {"key": "has_note", "label": "Has note", "type": "bool"}, {"key": "matched_invoice", "label": "Matched to invoice", "type": "bool"},
        {"key": "dispute_open", "label": "Dispute open", "type": "bool"},
    ]},
    {"group": "Risk", "filters": [
        {"key": "risk_bands", "label": "Fraud score band", "type": "multi", "options": [b[0] for b in RISK_BANDS]},
        {"key": "flagged", "label": "Flagged by user", "type": "bool"}, {"key": "has_fraud_case", "label": "Part of a fraud case", "type": "bool"},
    ]},
    {"group": "Multi-bank", "filters": [
        {"key": "source_formats", "label": "Source format", "type": "multi", "options": SOURCE_FORMATS},
        {"key": "file_received", "label": "File received date", "type": "date"},
    ]},
]

# ---------------------------------------------------------------------------------------------------------------
# Payment taxonomy (7.7A, PAY-23)
# ---------------------------------------------------------------------------------------------------------------
RAILS = [
    ("book", "Book / transfer"), ("ach_credit", "ACH credit"), ("ach_debit", "ACH debit (collections)"),
    ("wire_domestic", "Domestic wire (Fedwire)"), ("wire_intl", "International wire (SWIFT)"), ("instant", "Instant"),
    ("check", "Check"), ("card", "Card"),
]


def _n(rail, ptype, ptype_label, sub, sub_label, **kw):
    d = {"rail": rail, "payment_type": ptype, "type_label": ptype_label, "payment_subtype": sub, "subtype_label": sub_label}
    d.update(kw)
    return d


PAYMENT_TREE: list[dict] = [
    _n("book", "internal_transfer", "Internal transfer", "same_currency", "Same currency", permission="transfers.internal"),
    _n("book", "internal_transfer", "Internal transfer", "cross_currency", "Cross-currency", permission="transfers.internal", fx=True),
    _n("book", "book_transfer", "Book transfer", "to_demo_bank_client", "To another Demo Bank client", permission="transfers.book"),
    _n("book", "loan", "Loan", "drawdown", "Drawdown", permission="transfers.loan"),
    _n("book", "loan", "Loan", "payment_principal", "Loan payment - principal", permission="transfers.loan"),
    _n("book", "loan", "Loan", "payment_interest", "Loan payment - interest", permission="transfers.loan"),
    _n("book", "loan", "Loan", "payment_fees", "Loan payment - fees", permission="transfers.loan"),
    _n("book", "loan", "Loan", "payment_split", "Loan payment - split", permission="transfers.loan"),
    _n("book", "card", "Card", "balance_payment", "Card balance payment", permission="transfers.card"),
    # ACH credit
    _n("ach_credit", "corporate", "Corporate (B2B)", "ccd", "CCD", sec="CCD", permission="payments.ach.corporate", template="ach_ccd"),
    _n("ach_credit", "corporate", "Corporate (B2B)", "ccd_plus", "CCD+ (remittance addenda)", sec="CCD+", addenda="remittance", permission="payments.ach.corporate", template="ach_ccd"),
    _n("ach_credit", "corporate", "Corporate (B2B)", "ctx", "CTX (EDI 820 addenda)", sec="CTX", addenda="EDI820", permission="payments.ach.corporate", template="ach_ctx"),
    _n("ach_credit", "consumer", "Consumer (B2C)", "ppd", "PPD", sec="PPD", b2c=True, permission="payments.ach.consumer", template="ach_ppd"),
    _n("ach_credit", "consumer", "Consumer (B2C)", "ppd_plus", "PPD+", sec="PPD+", addenda="remittance", b2c=True, permission="payments.ach.consumer", template="ach_ppd"),
    _n("ach_credit", "payroll", "Payroll", "ppd_direct_deposit", "PPD direct deposit (payroll)", sec="PPD", b2c=True, permission="payments.ach.payroll", template="ach_ppd"),
    _n("ach_credit", "payroll", "Payroll", "payroll_batch", "Payroll batch from template group", sec="PPD", b2c=True, permission="payments.ach.payroll", template="ach_ppd"),
    _n("ach_credit", "tax", "Tax", "federal", "Federal tax (TXP, EFTPS-style)", sec="CCD+", addenda="TXP", permission="payments.ach.tax", template="tax"),
    _n("ach_credit", "tax", "Tax", "state", "State tax (TXP state formats)", sec="CCD+", addenda="TXP", permission="payments.ach.tax", template="tax"),
    _n("ach_credit", "tax", "Tax", "local", "Local tax", sec="CCD+", addenda="TXP", permission="payments.ach.tax", template="tax"),
    _n("ach_credit", "child_support", "Child support", "ded", "DED addenda (CCD+)", sec="CCD+", addenda="DED", permission="payments.ach.child_support", template="child_support"),
    _n("ach_credit", "vendor", "Vendor / supplier", "ccd_plus_remit", "CCD+ with invoice remittance", sec="CCD+", addenda="remittance", permission="payments.ach.corporate", template="ach_ccd"),
    _n("ach_credit", "vendor", "Vendor / supplier", "ctx_remit", "CTX with invoice remittance", sec="CTX", addenda="EDI820", permission="payments.ach.corporate", template="ach_ctx"),
    _n("ach_credit", "expense_reimbursement", "Expense reimbursement", "ppd", "PPD", sec="PPD", b2c=True, permission="payments.ach.consumer", template="ach_ppd"),
    _n("ach_credit", "international_ach", "International ACH", "iat", "IAT (outbound)", sec="IAT", permission="payments.ach.iat", template="ach_iat", international=True),
    _n("ach_credit", "prenote", "Pre-note", "ccd", "Pre-note CCD", sec="CCD", prenote=True, permission="payments.ach.corporate", template="ach_ccd"),
    _n("ach_credit", "prenote", "Pre-note", "ppd", "Pre-note PPD", sec="PPD", prenote=True, b2c=True, permission="payments.ach.consumer", template="ach_ppd"),
    _n("ach_credit", "prenote", "Pre-note", "ctx", "Pre-note CTX", sec="CTX", prenote=True, permission="payments.ach.corporate", template="ach_ctx"),
    _n("ach_credit", "prenote", "Pre-note", "iat", "Pre-note IAT", sec="IAT", prenote=True, international=True, permission="payments.ach.iat", template="ach_iat"),
    # ACH debit
    _n("ach_debit", "corporate_debit", "Corporate", "ccd_debit", "CCD debit", sec="CCD", dc="D", permission="payments.ach.debit", template="ach_ccd"),
    _n("ach_debit", "corporate_debit", "Corporate", "ctx_debit", "CTX debit", sec="CTX", dc="D", addenda="EDI820", permission="payments.ach.debit", template="ach_ctx"),
    _n("ach_debit", "consumer_debit", "Consumer", "ppd_debit", "PPD debit", sec="PPD", dc="D", b2c=True, permission="payments.ach.debit", template="ach_ppd"),
    _n("ach_debit", "consumer_debit", "Consumer", "web_debit", "WEB debit (internet authorised)", sec="WEB", dc="D", b2c=True, permission="payments.ach.debit", template="ach_ppd"),
    _n("ach_debit", "consumer_debit", "Consumer", "tel_debit", "TEL debit (phone authorised)", sec="TEL", dc="D", b2c=True, permission="payments.ach.debit", template="ach_ppd"),
    _n("ach_debit", "reversal", "Reversal", "file", "Reversal of prior ACH file", permission="payments.ach.reverse"),
    _n("ach_debit", "reversal", "Reversal", "batch", "Reversal of prior ACH batch", permission="payments.ach.reverse"),
    _n("ach_debit", "reversal", "Reversal", "entry", "Reversal of prior ACH entry", permission="payments.ach.reverse"),
    # Domestic wire
    _n("wire_domestic", "customer_transfer", "Customer transfer", "standard", "Standard", permission="payments.wire", template="wire_domestic"),
    _n("wire_domestic", "customer_transfer", "Customer transfer", "with_remittance", "With remittance (Fedwire ISO extended)", permission="payments.wire", template="wire_domestic"),
    _n("wire_domestic", "bank_transfer", "Bank transfer", "to_fi", "To a financial institution", permission="payments.wire", template="wire_domestic"),
    _n("wire_domestic", "drawdown", "Drawdown", "request", "Drawdown request (view only)", permission="payments.wire", view_only=True),
    _n("wire_domestic", "tax_wire", "Tax wire", "federal", "Federal tax by wire", permission="payments.wire", template="wire_domestic"),
    # International wire
    _n("wire_intl", "usd_wire", "USD wire", "mt103_pacs008", "MT103 / pacs.008 in USD", permission="payments.intl", template="wire_intl", international=True),
    _n("wire_intl", "fx_wire", "FX wire", "spot", "Foreign currency, spot quote", permission="payments.intl", template="wire_intl", international=True, fx=True),
    _n("wire_intl", "fx_wire", "FX wire", "forward", "Foreign currency, forward contract", permission="payments.intl", template="wire_intl", international=True, fx=True),
    _n("wire_intl", "cover_serial", "Cover / serial", "direct", "Direct", permission="payments.intl", template="wire_intl", international=True),
    _n("wire_intl", "cover_serial", "Cover / serial", "via_intermediary", "Via intermediary bank", permission="payments.intl", template="wire_intl", international=True),
    # Instant
    _n("instant", "rtp", "RTP", "credit_transfer", "Credit transfer", permission="payments.instant", template="rtp", network="RTP"),
    _n("instant", "rtp", "RTP", "payment_against_rfp", "Payment against RfP", permission="payments.instant", template="rtp", network="RTP"),
    _n("instant", "rtp", "RTP", "return_of_funds", "Return of funds", permission="payments.instant", template="rtp", network="RTP"),
    _n("instant", "fednow", "FedNow", "credit_transfer", "Credit transfer", permission="payments.instant", template="fednow", network="FedNow"),
    _n("instant", "fednow", "FedNow", "payment_against_rfp", "Payment against RfP", permission="payments.instant", template="fednow", network="FedNow"),
    _n("instant", "fednow", "FedNow", "return_of_funds", "Return of funds", permission="payments.instant", template="fednow", network="FedNow"),
    _n("instant", "rfp_out", "Request for Payment (out)", "rtp_rfp", "RTP RfP", permission="payments.instant", network="RTP"),
    _n("instant", "rfp_out", "Request for Payment (out)", "fednow_rfp", "FedNow RfP", permission="payments.instant", network="FedNow"),
    # Check
    _n("check", "issued_check", "Issued check", "bank_printed", "Bank-printed commercial check", permission="payments.check"),
    _n("check", "issued_check", "Issued check", "official_check", "Official / cashier's check request", permission="payments.check"),
    # Card
    _n("card", "virtual_card", "Virtual card", "single_use", "Single-use supplier payment", permission="cards.virtual"),
]
ENTRY_MODES = ["single", "template", "template_group", "batch", "import", "recurring", "api", "ai_draft"]
PAYMENT_STATUSES = [
    "DRAFT", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED", "SCREENING", "ON_HOLD", "VALIDATING",
    "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED", "REJECTED_BY_APPROVER", "REJECTED_BY_BANK",
    "FORMAT_REJECTED", "CANCELLED", "DELETED", "RETURNED", "REVERSED", "RECALLED", "EXPIRED",
]
STATUS_GROUPS = {
    "needs_action": ["DRAFT", "PENDING_APPROVAL", "FORMAT_REJECTED", "ON_HOLD"],
    "in_flight": ["APPROVED", "PENDING_RELEASE", "SCHEDULED", "SCREENING", "VALIDATING", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED"],
    "done": ["COMPLETED"],
    "problems": ["REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "RETURNED", "EXPIRED", "RECALLED", "REVERSED", "FORMAT_REJECTED"],
}
PAYMENT_VIEWS = [
    ("list", "Flat list"), ("by_rail", "Grouped by rail > type > sub-type"), ("by_status", "Grouped by status"),
    ("by_value_date", "Grouped by value date"), ("by_account", "Grouped by debit account"), ("by_payee", "Grouped by payee"),
    ("batches", "Batch view"), ("files", "File view"), ("approval_queue", "Approval queue by level"),
    ("cutoff", "Cut-off view"), ("charts", "Charts"),
]
PAYMENT_TABS = [
    ("drafts", "Drafts"), ("pending_mine", "Pending my approval"), ("pending_others", "Pending others' approval"),
    ("scheduled", "Scheduled"), ("in_process", "In process"), ("awaiting_transmission", "Awaiting transmission"),
    ("completed", "Completed"), ("rejected_returned", "Rejected / Returned"), ("all", "All"),
]
PAYMENT_FILTER_CATALOGUE = [
    {"group": "Classification", "filters": [
        {"key": "rails", "label": "Rail", "type": "multi", "options": [r[0] for r in RAILS]},
        {"key": "type_tree", "label": "Type / sub-type", "type": "tree"},
        {"key": "sec_codes", "label": "SEC code", "type": "multi", "options": ["CCD", "CCD+", "CTX", "PPD", "PPD+", "IAT", "WEB", "TEL"]},  # codes a client can originate
        {"key": "addenda_types", "label": "Addenda type", "type": "multi", "options": [a[0] for a in ADDENDA_TYPES]},
        {"key": "same_day", "label": "Same-day ACH", "type": "select", "options": ["true", "false"]},
        {"key": "b2c", "label": "B2B / B2C", "type": "select", "options": ["b2b", "b2c"]},
        {"key": "credit_debit", "label": "Credit / debit", "type": "select", "options": ["credit", "debit"]},
        {"key": "international", "label": "Domestic / international", "type": "select", "options": ["domestic", "international"]},
        {"key": "currencies", "label": "Currency", "type": "multi", "source": "currencies"},
        {"key": "countries", "label": "Destination country", "type": "multi", "source": "countries"},
    ]},
    {"group": "Status", "filters": [
        {"key": "statuses", "label": "Status", "type": "multi", "options": PAYMENT_STATUSES},
        {"key": "status_group", "label": "Status group", "type": "select", "options": list(STATUS_GROUPS)},
    ]},
    {"group": "Approval", "filters": [
        {"key": "approval", "label": "Approval", "type": "select", "options": ["pending_mine", "pending_others", "approved_by_me", "rejected_by_me"]},
        {"key": "approval_level", "label": "Approval level", "type": "number"}, {"key": "approval_rule", "label": "Approval rule matched", "type": "text"},
    ]},
    {"group": "People", "filters": [
        {"key": "created_by", "label": "Created by", "type": "text"}, {"key": "approved_by", "label": "Approved by", "type": "text"},
        {"key": "released_by", "label": "Released by", "type": "text"}, {"key": "cancelled_by", "label": "Cancelled by", "type": "text"},
        {"key": "mine", "label": "My items only", "type": "bool"},
    ]},
    {"group": "Accounts", "filters": [
        {"key": "account_ids", "label": "Debit account(s)", "type": "multi", "source": "accounts"},
        {"key": "group_ids", "label": "Account group", "type": "multi", "source": "account_groups"},
        {"key": "legal_entity_ids", "label": "Legal entity", "type": "multi", "source": "legal_entities"},
        {"key": "book_ids", "label": "Book", "type": "multi", "source": "books"},
    ]},
    {"group": "Payee", "filters": [
        {"key": "payee", "label": "Payee name (fuzzy)", "type": "text"}, {"key": "payee_type", "label": "Payee type", "type": "select", "options": ["business", "consumer"]},
        {"key": "payee_last4", "label": "Payee account last 4", "type": "text"}, {"key": "beneficiary_bank", "label": "Beneficiary bank (ABA/BIC/name)", "type": "text"},
        {"key": "beneficiary_country", "label": "Beneficiary country", "type": "text"}, {"key": "new_payee", "label": "New payee (first payment)", "type": "bool"},
        {"key": "payee_cool_off", "label": "Payee in cool-off", "type": "bool"},
    ]},
    {"group": "Amount", "filters": [
        {"key": "amount_exact", "label": "Exact", "type": "amount"}, {"key": "amount_min", "label": "Minimum", "type": "amount"},
        {"key": "amount_max", "label": "Maximum", "type": "amount"}, {"key": "amount_in_base", "label": "Compare in base currency", "type": "bool"},
    ]},
    {"group": "Dates", "filters": [{"key": "date", "label": "Date range", "type": "date", "fields": "payments"}]},
    {"group": "Source", "filters": [
        {"key": "entry_modes", "label": "Entry mode", "type": "multi", "options": ENTRY_MODES},
        {"key": "template_id", "label": "Template", "type": "text"}, {"key": "template_group_id", "label": "Template group", "type": "text"},
        {"key": "recurring_series_id", "label": "Recurring series", "type": "text"}, {"key": "import_name", "label": "File import name", "type": "text"},
        {"key": "batch_id", "label": "Batch ID", "type": "text"}, {"key": "api_client", "label": "API client", "type": "text"},
    ]},
    {"group": "References", "filters": [
        {"key": "reference", "label": "Payment reference", "type": "text"}, {"key": "customer_reference", "label": "Customer reference", "type": "text"},
        {"key": "e2e_id", "label": "End-to-end ID", "type": "text"}, {"key": "iso_message_id", "label": "ISO message ID", "type": "text"},
        {"key": "uetr", "label": "UETR", "type": "text"}, {"key": "imad", "label": "IMAD / OMAD", "type": "text"},
        {"key": "trace_number", "label": "ACH trace number", "type": "text"}, {"key": "ach_batch_number", "label": "ACH batch number", "type": "text"},
        {"key": "ach_entry_desc", "label": "ACH company entry description", "type": "text"}, {"key": "file_name", "label": "File name", "type": "text"},
    ]},
    {"group": "Exceptions", "filters": [
        {"key": "return_code", "label": "Return reason code (R01...)", "type": "text"}, {"key": "noc_code", "label": "NOC code (C01...)", "type": "text"},
        {"key": "reject_code", "label": "ISO reject reason (AC01...)", "type": "text"}, {"key": "format_rejected", "label": "Format-rejected", "type": "bool"},
        {"key": "hold_types", "label": "Hold type", "type": "multi", "options": ["fraud", "sanctions", "funds", "callback", "cool_off", "bank_release", "warehouse"]},
    ]},
    {"group": "Risk", "filters": [
        {"key": "risk_bands", "label": "Fraud score band", "type": "multi", "options": [b[0] for b in RISK_BANDS]},
        {"key": "flagged", "label": "Flagged", "type": "bool"}, {"key": "has_fraud_case", "label": "Linked to fraud case", "type": "bool"},
    ]},
    {"group": "Fees / FX", "filters": [
        {"key": "fee_min", "label": "Fee minimum", "type": "amount"}, {"key": "fee_max", "label": "Fee maximum", "type": "amount"},
        {"key": "fx_deal", "label": "FX deal reference", "type": "text"}, {"key": "fx", "label": "FX vs same-currency", "type": "select", "options": ["fx", "same_currency"]},
    ]},
]

ACCOUNT_FILTER_CATALOGUE = [
    "account_types", "account_subtypes", "legal_entity_ids", "company_ids", "group_ids", "book_ids", "banks", "currencies",
    "countries", "statuses", "roles", "services", "overdrawn", "below_target", "above_target", "interest_bearing",
    "opened", "last_activity", "authority", "q", "tags", "balance_ranges",
]

WIDGET_TYPES = [
    ("cash_position", "Cash position summary"), ("balances_by_group", "Balances by entity / group / bank"),
    ("account_list", "Account list with balances"), ("intraday_trend", "Intraday balance trend"),
    ("balance_history", "30/60/90-day balance history"), ("cash_forecast", "Cash forecast (13 weeks)"),
    ("pending_approvals", "Pending approvals"), ("payments_in_flight", "Payments in flight"),
    ("upcoming_payments", "Upcoming scheduled and recurring payments"), ("pospay_exceptions", "Positive pay exceptions due today"),
    ("fraud_alerts", "Fraud alerts and open cases"), ("recent_alerts", "Recent alerts"),
    ("messages", "Unread messages and open requests"), ("cda_presentment", "Controlled disbursement presentment"),
    ("loan_summary", "Loan summary"), ("fx_watchlist", "FX rates watchlist"), ("cutoff_clock", "Cut-off clock"),
    ("quick_actions", "Quick actions"), ("bulletins", "Bank bulletins"), ("academy_next", "Academy: recommended next lesson"),
    ("top_counterparties", "Top counterparties"), ("cards_spend", "Cards spend summary"),
]

SERVICE_REQUEST_TYPES = [
    ("add_remove_service", "Add or remove account services"), ("open_account", "Open an account"), ("close_account", "Close an account"),
    ("change_signers", "Change authorised signers"), ("order_checks", "Order checks"), ("stop_payment_renewal", "Stop payment renewal"),
    ("wire_recall_trace", "Wire recall / trace"), ("ach_return_request", "ACH return request"), ("statement_copy", "Statement copy"),
    ("address_change", "Address change"), ("card_request", "Card request"), ("user_token_request", "User token request"),
    ("positive_pay_enrolment", "Positive pay enrolment"), ("sweep_setup", "Sweep setup"), ("kyc_update", "KYC document update"),
    ("transaction_inquiry", "Transaction inquiry / dispute"), ("covenant_report", "Covenant reporting upload"),
    ("lc_amendment", "Letter of credit amendment"), ("check_reorder", "Check reorder"),
]
MESSAGE_TOPICS = ["payments", "positive_pay", "account_services", "technical_support", "fraud", "billing", "loans", "other"]
CURRENCIES = ["USD", "EUR", "GBP", "CAD", "INR", "JPY", "AUD", "CHF", "SGD", "CNY", "MXN"]
CURRENCY_MINOR = {"JPY": 0, "USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "INR": 2, "AUD": 2, "CHF": 2, "SGD": 2, "CNY": 2, "MXN": 2}


# Column catalogue for the transaction table (TXN-07, TXN-14): key, label, align, default visible, group
TXN_COLUMNS = [
    ("posted_date", "Posted date", "left", True, "Dates"), ("value_date", "Value date", "left", False, "Dates"), ("report_date", "As-of date", "left", False, "Dates"),
    ("expected_post_date", "Expected posting", "left", False, "Dates"), ("posted_at", "Time received", "left", False, "Dates"),
    ("account", "Account", "left", True, "Scope"), ("status", "Status", "left", True, "Core"), ("dc", "D/C", "left", False, "Core"),
    ("description", "Description", "left", True, "Core"), ("counterparty_name", "Counterparty", "left", True, "Core"),
    ("amount", "Amount", "right", True, "Core"), ("currency", "Ccy", "left", True, "Core"), ("base_amount", "Amount (base)", "right", False, "Core"),
    ("running_ledger", "Running ledger", "right", False, "Balance impact"), ("running_available", "Running available", "right", False, "Balance impact"),
    ("bai_type_code", "BAI2 code", "left", True, "Type"), ("bai_description", "BAI2 description", "left", False, "Type"), ("bai_group", "BAI2 group", "left", False, "Type"),
    ("category", "Category", "left", False, "Type"), ("rail", "Rail", "left", True, "Type"), ("rail_subtype", "Rail sub-type", "left", False, "Type"),
    ("sec_code", "SEC code", "left", False, "ACH"), ("addenda_type", "Addenda type", "left", False, "ACH"), ("addenda_text", "Addenda", "left", False, "ACH"),
    ("ach_company_name", "ACH company", "left", False, "ACH"), ("ach_company_id", "ACH company ID", "left", False, "ACH"), ("ach_entry_desc", "ACH entry description", "left", False, "ACH"),
    ("trace_number", "Trace number", "left", False, "ACH"), ("batch_number", "Batch number", "left", False, "ACH"), ("same_day", "Same-day", "left", False, "ACH"),
    ("bank_ref", "Bank reference", "left", False, "References"), ("customer_ref", "Customer reference", "left", False, "References"),
    ("end_to_end_id", "End-to-end ID", "left", False, "References"), ("uetr", "UETR", "left", False, "References"), ("imad", "IMAD", "left", False, "References"),
    ("omad", "OMAD", "left", False, "References"), ("file_name", "File name", "left", False, "References"), ("lockbox_number", "Lockbox", "left", False, "References"),
    ("deposit_ticket", "Deposit ticket", "left", False, "References"), ("remittance_text", "Remittance", "left", False, "References"),
    ("check_number", "Check #", "left", False, "Checks"), ("image", "Image", "left", False, "Checks"), ("pp_status", "Positive pay", "left", False, "Checks"),
    ("counterparty_bank", "Counterparty bank", "left", False, "Counterparty"), ("counterparty_country", "Cpty country", "left", False, "Counterparty"),
    ("counterparty_account_last4", "Cpty acct last 4", "left", False, "Counterparty"),
    ("tags", "Tags", "left", False, "Workflow"), ("has_note", "Note", "left", False, "Workflow"), ("reconciled", "Reconciled", "left", False, "Workflow"),
    ("matched_invoice", "Matched invoice", "left", False, "Workflow"), ("related_payment_id", "Payment", "left", False, "Workflow"),
    ("risk_score", "Risk score", "right", False, "Risk"), ("source_format", "Source", "left", False, "Multi-bank"),
]

ACCT_COLUMNS = [
    ("nickname", "Account", "left", True), ("account_number", "Number", "left", True), ("legal_entity", "Legal entity", "left", True), ("bank_name", "Bank", "left", False),
    ("account_subtype", "Type", "left", True), ("currency", "Ccy", "left", True), ("country", "Country", "left", False), ("status", "Status", "left", False),
    ("role", "Role", "left", False), ("opened_at", "Opened", "left", False), ("last_activity_date", "Last activity", "left", False),
    ("interest_rate", "Rate %", "right", False), ("overdraft_limit", "Overdraft limit", "right", False), ("target_balance", "Target", "right", False),
    ("last_refreshed_at", "Refreshed", "left", False), ("source", "Source", "left", False),
]


def catalogues() -> dict:
    return {
        "date": {
            "relative": [{"key": k, "label": v} for k, v in RELATIVE_PRESETS],
            "forward": [{"key": k, "label": v} for k, v in FORWARD_PRESETS],
            "absolute": [{"key": k, "label": v} for k, v in ABSOLUTE_OPTIONS],
            "fields": {k: [{"key": a, "label": b} for a, b in v] for k, v in DATE_FIELDS.items()},
            "max_history_years": MAX_HISTORY_YEARS,
        },
        "accounts": {
            "types": [{"category": c, "subtype": s, "label": l} for c, s, l in ACCOUNT_TYPES],
            "categories": [{"key": k, "label": v} for k, v in ACCOUNT_CATEGORIES],
            "statuses": ACCOUNT_STATUSES, "roles": ACCOUNT_ROLES,
            "services": [{"key": k, "label": v} for k, v in ACCOUNT_SERVICES],
            "views": [{"key": k, "label": v} for k, v in ACCOUNT_VIEWS],
            "group_by": ACCOUNT_GROUP_BY,
            "balance_types": [{"key": k, "label": l, "bai": b, "description": d} for k, l, b, d in BALANCE_TYPES],
            "default_balance_columns": DEFAULT_BALANCE_COLUMNS,
            "filters": ACCOUNT_FILTER_CATALOGUE,
            "columns": [{"key": k, "label": l, "align": a, "default": d} for k, l, a, d in ACCT_COLUMNS],
        },
        "transactions": {
            "filters": TXN_FILTER_CATALOGUE,
            "views": [{"key": k, "label": v} for k, v in TXN_VIEWS],
            "chips": [{"key": k, "label": v} for k, v in TXN_QUICK_CHIPS],
            "statuses": TXN_STATUSES, "rails": [{"key": k, "label": v} for k, v in TXN_RAILS],
            "bai_codes": [{"code": c, "group": g, "description": d, "dc": dc} for c, (g, d, dc) in sorted(BAI2_CODES.items())],
            "bai_groups": BAI2_GROUPS, "sec_codes": [{"code": c, "name": n} for c, n in SEC_CODES],
            "categories": TXN_CATEGORIES,
            "columns": [{"key": k, "label": l, "align": a, "default": d, "group": g} for k, l, a, d, g in TXN_COLUMNS],
        },
        "payments": {
            "rails": [{"key": k, "label": v} for k, v in RAILS],
            "tree": PAYMENT_TREE, "entry_modes": ENTRY_MODES, "statuses": PAYMENT_STATUSES, "status_groups": STATUS_GROUPS,
            "views": [{"key": k, "label": v} for k, v in PAYMENT_VIEWS],
            "tabs": [{"key": k, "label": v} for k, v in PAYMENT_TABS],
            "filters": PAYMENT_FILTER_CATALOGUE,
        },
        "misc": {
            "widgets": [{"key": k, "label": v} for k, v in WIDGET_TYPES],
            "service_request_types": [{"key": k, "label": v} for k, v in SERVICE_REQUEST_TYPES],
            "message_topics": MESSAGE_TOPICS, "currencies": CURRENCIES, "risk_bands": [b[0] for b in RISK_BANDS],
        },
    }
