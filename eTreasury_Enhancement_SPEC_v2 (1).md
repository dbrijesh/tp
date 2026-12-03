# eTreasury Platform — Enhancement Specification 2.0

**Version:** 2.1 · **Date:** 2 Nov 2026 · **Owner:** Brijesh (Hexaware DnS)
**Target builder:** Claude Code
**Builds on:** `docs/SPEC.md` (v1.1). Save this file as `docs/SPEC_ENHANCEMENTS.md`.
**Stack (unchanged):** React 18 + TypeScript, Python 3.12 + FastAPI, SQLite, runs locally with no Docker.
**Theme (unchanged):** White and green, primary `#54B848`.

**Changes in 2.1:** SAM portal reorganised and extended with Holding Companies, Companies, Products, Class of Service, Transaction Types & Groups, Operations, Personnel, Configuration and System management (§7.0, §7.3–7.20); seven-layer rights resolution (overrides ENT-01); FI-126 HR feed; R-SAM-36..45; AGT-27; phase 20A.

---

## 0. How to use this document (instructions for Claude Code)

1. Read `docs/SPEC.md` first. This document adds modules on top of it. All rules in SPEC.md still apply: SQLite rules (§4.4), money as integer minor units, simulators for every external system, audit on every change, requirement IDs as the unit of work, `TRACEABILITY.md` kept current.
2. Where this document changes something in SPEC.md, it says **"Overrides SPEC §x"**. In those places this document wins.
3. Requirement ID prefixes added here: `NOTE-` (gaps from field notes), `RPT2-` (reporting framework), `R-xxx-nn` (report catalogue), `AIR-` (AI reporting and dashboards), `FOPS-` (file and batch processing), `FI-nnn` (interface catalogue), `BJ-nn` (non-file batch jobs), `ENT-` (entitlements), `SAM-` (bank admin portal), `AGT-` (agent platform and agents).
4. Build in the phase order in Section 12 (phases 15 to 24, continuing after SPEC.md phase 14). Phases 15 and 16 can start as soon as SPEC.md phase 4 is done, because later work depends on the entitlement engine and FileOps.
5. Everything stays local. External systems named here (mainframe, PEP+, PayPlus, ARPS, Titan, TIBCO, XAA, Salesforce, Federal Reserve directories) are **simulated** behind ports. File channels are local folders. Nothing calls a real network.
6. Keep the bank brand generic ("Demo Bank"). Where the field notes name the bank, the spec uses "the bank" or "on-us".
7. Big catalogues in this document (reports, interfaces, permissions, agents) must live as **data**: YAML files loaded at startup and seeded into SQLite. Do not hard-code them in screens. Section 9 lists the files.

---

## 1. What this pack adds

| # | Area | Section | Summary |
|---|---|---|---|
| 1 | Gaps from new field notes | 2 | Check services (single/multiple stops, research, image search to 7 years), transfers (one-to-many, many-to-one, import, import history, failed/recurring views, approval controls), Fraud Center with ARPS (2 PM decisioning), issue maintenance, ACH authorization rules synced to PEP+, payment initiation details, import/export profiles, master recipients, template groups |
| 2 | Comprehensive reporting | 3 | Report framework, semantic layer, 191 client and bank reports with summary/detail/exception variants, scheduling, bursting, delivery to TIBCO |
| 3 | AI for reporting and dashboards | 4 | Report Analyst agent, Dashboard Designer agent, daily treasury brief, chart "why?" explainer, insight monitor, CFO pack, plus a visual quality bar for dashboards |
| 4 | File and batch processing admin | 5 | FileOps engine and console: layouts (including EBCDIC/COBOL copybook), channels, pipeline stages, scheduling with dependencies and SLAs, reject repair, control totals, 126 configured interfaces and 22 batch jobs |
| 5 | Fine-grained entitlements | 6 | RBAC + attribute rules, permission tree down to function and field, conditions, explicit deny, separation of duties, explain/simulate, delegated admin, recertification. **Overrides SPEC §6.2** |
| 6 | SAM portal for bank admins | 7 | Bank admin portal: holding companies, companies, products, class of service, transaction types and groups, banks, users, account research, activity monitoring, operations (processing day, cut-offs, EOD checklist, incidents), personnel, configuration management (change sets, freeze windows, promotion), system management, FileOps, reports and queries. **Replaces SPEC §7.22 Back Office** |
| 7 | Agentic AI everywhere | 8 | Agent platform (registry, tools, on-behalf-of identity, proposals inbox, evals, cost metering, kill switch) and 27 agents across client and bank sides |

---

## 2. Gaps from the new field notes

### 2.1 Notes mapping

| Note (as captured) | Interpretation | Covered by |
|---|---|---|
| Check services: stop payment — single stop, multiple stop | Single stop, multi-check stop (list of unrelated checks in one request), range stop | NOTE-01, NOTE-02 |
| Research tools — only for 365 days | Existing tool limits check research to 1 year. Prototype goes to 7 years (configurable) | NOTE-03 |
| Check inquiry | Status of any check by number/amount/date | NOTE-04 |
| Image search — Titan — 7 year | Image archive called Titan holds 7 years of images | NOTE-05, FI-082..086 |
| File services | File services screen for clients | NOTE-06, FOPS |
| Transfer — within the bank: single / loan / 1-M / M-1 | Transfer modes: single, loan, one-to-many, many-to-one | NOTE-07 |
| Import (transfers), import history | Transfer file import and import history | NOTE-08 |
| Templates — one to many, many to one | Transfer templates for multi-leg modes | NOTE-09 |
| View transfers — recurring, check for failure, schedule | Transfer views: scheduled, recurring, failed | NOTE-10 |
| No control mostly (without approval) — **GAP** | Transfers mostly run with no approval control today. Add configurable controls | NOTE-11 |
| Fraud center — ARPS system — 2 PM to decision / return | Positive pay decisions through ARPS, cut-off 2:00 PM, pay or return | NOTE-12, NOTE-13 |
| ACH / check — integration | ACH and check exceptions in one Fraud Center, integrated with ARPS and PEP+ | NOTE-14 |
| Issue maintenance — multiple checks | Add, edit, void many issued checks at once | NOTE-15 |
| ACH authorization → PEP+ system; set rules — single amount / threshold amount, with expiration, need company ACH ID | ACH debit authorization rules, synced to PEP+, rule types single amount or threshold, expiry date, company ACH ID required | NOTE-16, NOTE-17 |
| Initiate payment — active / hold / prenote | Recipient account status drives whether an entry can be paid | NOTE-18 |
| Add addenda | Addenda entry per ACH entry | NOTE-19 |
| Payment center — detailed report, reverse txn, reverse pay, reject, delete | Already in SPEC PAY-07; detailed report added as R-PAY-02 | PAY-07, R-PAY-02 |
| Wires — select debit acct / credit acct, conversion rate, intermediary payment | Wire entry details | NOTE-20 |
| Edit/delete as submitter till approved; ACH/wire can be modified same day | Submitter edit rights and same-day modification | NOTE-21, NOTE-22 |
| Import file profiles for payment: wire import, wire standard, non-repetitive; ACH NACHA; batch format; public/private; profile name; from file select field; import success/failure — only the good ones imported; NACHA format (user defined / NACHA); default; user defined | Import profile designer | NOTE-23..NOTE-27 |
| Export profile | Export profile designer | NOTE-28 |
| Holiday calendar | Already in SPEC PAY-12 and §6.5 | PAY-12 |
| Master recipient — address, wire, create recipient (ACH/wire), CCD CTX PPD, recipient review, help, preferred bank list, search bank list, bank list — Federal Reserve, prenote, manage recipient, PayPlus / PEP+ → wires / ACH | Master recipient book with preferred banks, Fed directory search, prenote, and sync to PEP+ (ACH) and PayPlus (wires) | NOTE-29..NOTE-34 |
| Manage template group — large payment, international payment, set payment amount, multi-template | Template group types, amounts set at run time, multi-template initiation | NOTE-35..NOTE-37 |

### 2.2 Check services

- **NOTE-01 Stop payment types.**
  - Single stop: account, check number, amount (optional, exact or range tolerance), payee (optional), issue date, reason code (lost, stolen, duplicate issued, disputed, other), duration (6 or 12 months), auto-renew flag.
  - Multiple stop: one request containing up to 100 unrelated checks entered in a grid (paste from Excel supported). Each line is validated on its own. A line that fails does not block the others. The confirmation lists accepted and rejected lines.
  - Range stop: from/to check number on one account, optional amount.
  - ACH stop: stop a future debit by ACH company ID, amount and date range (feeds the ACH authorization engine in NOTE-16 as a block rule).
  - Before placing a stop, check whether the item has already paid (search paid items and Titan). Warn the user if it has.
  - Fee shown per stop line. Stops go to the mainframe DDA through FI-079. Confirmations come back through FI-080 and update status: Pending, Active, Rejected by host, Expired, Released, Hit (a presented item matched the stop).
- **NOTE-02 Stop payment management.** List of stops with filters (account, status, check number, date placed, expiry window), renew, release (cancel), and an "expiring in 30 days" view with bulk renew.
- **NOTE-03 Check research tools.** Research a paid, deposited or returned item by account, check number or range, amount or amount range, paid date, serial, sequence number, deposit date. **Lookback:** 7 years, set by the bank in SAM per client segment (default 7 years; the bank can set 365 days to match current policy). Results show the item, posting, image thumbnails, positive pay status, stop hits and related transactions.
- **NOTE-04 Check inquiry.** Single-check status lookup: Issued, Outstanding, Paid, Stopped, Voided, Stale, Exception (pending decision), Returned. Shows the full history of the check across issue file, ARPS, presentment and decisions.
- **NOTE-05 Image search (Titan).** `ImageArchivePort` with a `TitanImageArchive` simulator. Search images for paid checks, deposited items, returned items and lockbox items for 7 years. Viewer: front/back, zoom, rotate, invert, greyscale, side-by-side compare (for example issued data vs presented image), print, download as PDF (single or bulk up to 500 images as a ZIP), and secure share as a time-limited link. Every image view is audited.
- **NOTE-06 File services (client).** A client "File Services" screen: upload files (payments, issues, recipients, transfers), see the status of every file sent and received through host-to-host (FI-119..FI-125), download files the bank has produced, and see import history across all import types. It reads from FileOps (Section 5) filtered to the client's company.

### 2.3 Transfers

- **NOTE-07 Transfer modes** (extends SPEC XFER-01..09):
  - Single: one from-account, one to-account.
  - Loan: drawdown or loan payment (SPEC XFER-04).
  - One-to-many (1-M): one from-account funds many to-accounts, each with its own amount and memo. Typical use: funding branch or subsidiary accounts.
  - Many-to-one (M-1): many from-accounts sweep into one to-account, each with an amount or "full available balance" or "balance above target X". Typical use: manual concentration.
  - Many-to-many grid: SPEC XFER-03.
  All modes support immediate, future-dated and recurring, and cross-currency with an FX quote.
- **NOTE-08 Transfer import and import history.** Upload transfer files (CSV, delimited, fixed width) using a transfer import profile (NOTE-23). Import history lists every file: file name, profile, uploaded by, time, record count, total amount, accepted, rejected, status, with a download of the error report and a link to the created transfers.
- **NOTE-09 Transfer templates.** Templates for single, loan, 1-M and M-1 modes. A 1-M or M-1 template stores the leg list. At run time the user can change amounts (if the template allows) and skip legs.
- **NOTE-10 View transfers.** One screen with tabs: Scheduled (future-dated), Recurring (series with next run date, remaining occurrences, skip next, pause, edit series, end series), Pending approval, Completed, **Failed** (insufficient funds, account closed, cut-off missed, host reject) with the reason and a "retry" or "re-date" action, Cancelled. Filters: from/to account, mode, amount, date (any SPEC §5.5 option), created by, template, import file.
- **NOTE-11 Transfer controls (GAP fix).** Today transfers mostly run with no approval control. Add company settings, editable by client admins under dual control:
  - Approval required: never / above amount X / always, set separately per mode (single, 1-M, M-1, loan, cross-entity, cross-currency).
  - Cross-entity transfers (different legal entities) always need approval when "dual control for intercompany" is on.
  - Per-user transfer limits (per transfer, daily) through the entitlement engine.
  - Notification to admins of any transfer above a threshold even when no approval is needed.
  - Failed transfer alert (new alert type).

### 2.4 Fraud Center (positive pay with ARPS and PEP+)

- **NOTE-12 ARPS integration.** ARPS (Account Reconciliation and Positive Pay System) is the system of record for issued and paid checks. `ArpsPort` with `SimulatedArps`. Flows:
  - Issues created in the portal (manual, bulk, file) are sent to ARPS (FI-071, FI-072) and acknowledged (FI-074).
  - ARPS sends paid items (FI-070) and exception items (FI-067) each morning.
  - Client decisions go back to ARPS (FI-068). Defaults applied at cut-off come back in FI-069.
  - ARPS reconciliation outputs (full, partial, deposit reconciliation) come in through FI-075..FI-077 and show as reports (R-FRD-*).
- **NOTE-13 Decision window.** **Overrides SPEC PP-04 default.** Decision cut-off is **2:00 PM bank time** (configurable by the bank in SAM per product and per client). The screen shows a countdown. At cut-off, open exceptions take the account's default decision (Pay or Return, set per account; bank default Return). Decisions can be changed until cut-off. Late decisions are blocked with a clear message.
- **NOTE-14 One Fraud Center.** A single Fraud Center screen with tabs: Check exceptions, ACH exceptions, Teller exceptions, Decided today, History. Shared filters: account, exception reason, amount, presented date, payee name, ACH company ID/name, SEC code, decision status, decided by. Shared actions: Pay, Return (with return reason), bulk decide, add note, view image, view issue record, open fraud case.
- **NOTE-15 Issue maintenance.**
  - Grid entry for many checks at once (up to 1,000 rows, paste from Excel): account, check number, amount, issue date, payee name, additional payee lines, void flag.
  - Edit and void issued checks in bulk. Changes after an issue was sent to ARPS create correction records (FI-073).
  - Issue search with filters (status: issued, outstanding, paid, voided, stale, exception), duplicate-number warning, and an issue register report.
  - Issue file upload with issue import profiles (NOTE-23).
- **NOTE-16 ACH authorization rules.** Per account, a rule list that tells PEP+ which ACH debits to allow. **Extends SPEC PP-06.** Rule fields:
  - Account (required)
  - **Company ACH ID** (required, 10 characters, validated format) and company name (optional, shown for reference)
  - SEC codes allowed (any, or a list: CCD, CTX, PPD, WEB, TEL, etc.)
  - Direction: debits (default), credits, both
  - **Rule type:**
    - **Single amount**: allow only an entry of exactly this amount
    - **Threshold amount**: allow entries up to this maximum
    - Any amount: allow any amount from this company ID
  - **Expiration date** (optional; rule stops matching after this date; an alert goes out 14 days before expiry)
  - Effective date, description, created by, approval status
  Rule changes go through approval (entitlement `fraud.ach_auth_rule.approve`). Rules can also be created straight from an ACH exception ("Pay and add rule").
- **NOTE-17 PEP+ sync.** Approved rules are sent to PEP+ (FI-037) and acknowledged (FI-038). Each rule shows sync status: Pending sync, Synced, Rejected by PEP+ (with reason), Expired. A daily reconciliation job compares portal rules to the PEP+ rule extract and lists differences in SAM.

### 2.5 Payment initiation details

- **NOTE-18 Recipient account status.** Each recipient account (ACH or wire) has a status:
  - **Active**: can be paid.
  - **Hold**: stays on templates and recipient lists but is excluded from batches. The batch shows it as "skipped (on hold)".
  - **Prenote**: a zero-dollar prenotification was sent. Live entries are blocked until the waiting period ends (configurable; default 3 banking days; confirm against current Nacha rules) and no return or NOC came back. Then the status moves to Active on its own (BJ-20).
  - **Prenote failed**: a return came back. Shows the return code and the fix needed.
  Users can set Active/Hold and trigger a prenote from the recipient, template or batch screen.
- **NOTE-19 Addenda entry.** Per ACH entry, an "Add addenda" action:
  - CCD+/PPD+: one addenda record, 80 characters, with a live character counter.
  - CTX: structured remittance (EDI 820 segments) through a guided form or raw text, up to 9,999 addenda records.
  - TXP (tax) and DED (child support): field-by-field forms (SPEC PAY-13, PAY-14) that build the addenda string and show a preview.
  - IAT: the mandatory IAT addenda records built from recipient and originator data.
- **NOTE-20 Wire entry.** Steps: select debit account (shows available balance and the wire limit left) → select credit account (recipient's wire account, or another own account for a book wire) → amount and currency → if currencies differ, show the **conversion rate** with a 30-second firm quote, the debit amount and the credit amount → optional **intermediary bank** (BIC or ABA, name, account at intermediary) → purpose and remittance → charges (OUR/SHA/BEN) → review → submit.
- **NOTE-21 Submitter edit rights.** The submitter can edit or delete their own ACH batch or wire until the first approval is recorded. After the first approval, only "recall to draft" is allowed, which clears approvals and returns it to the submitter.
- **NOTE-22 Same-day modification.** An approved ACH batch or wire can be modified on the same business day until it is released to PEP+ or PayPlus. Any change to amount, account, recipient or date resets approvals. Changes to memo or addenda only need one re-approval. After release, only recall (wires) or reversal (ACH) is possible.

### 2.6 Import and export profiles

- **NOTE-23 Import profile types.**
  | Profile type | Formats |
  |---|---|
  | Wire import, standard (free-form, full details per row) | Delimited, fixed width, Excel, pain.001 |
  | Wire import, repetitive (by template code, amount and date) | Delimited, fixed width, Excel |
  | Wire import, non-repetitive | Delimited, fixed width, Excel |
  | ACH import, NACHA | NACHA (system default profile) |
  | ACH import, user-defined | Delimited, fixed width, Excel |
  | Transfer import | Delimited, fixed width, Excel |
  | Positive pay issue import | Delimited, fixed width, Excel |
  | Recipient import | Delimited, Excel |
  | Stop payment import | Delimited, Excel |
- **NOTE-24 Profile designer.** Fields: profile name, description, type, **visibility (Public: everyone in the company with import rights; Private: owner only)**, owner, format, delimiter, text qualifier, header rows to skip, trailer rows to skip, date format, amount format (decimal point or implied decimals), encoding. Mapping is built **from the file**: upload a sample, the designer shows the parsed columns with sample values, the user picks a target field for each column (or "ignore"), sets default values for missing fields, and adds simple transforms (trim, pad, uppercase, split name, date reformat, lookup recipient by code). A live preview shows the first 20 rows as they would be imported, with errors highlighted.
- **NOTE-25 Batch format rules.** For ACH user-defined profiles: how rows become batches — one batch per file, per effective date, per SEC code, per company entry description, or per offset account. Also: company entry description, company discretionary data, effective date source (file column or fixed offset), and balanced/unbalanced file option.
- **NOTE-26 NACHA profile behaviour.** A system "NACHA standard" profile is the default and cannot be deleted. Users can create a user-defined NACHA profile that overrides selected header values (company ID, company name, effective date, offset account) and validation strictness. The profile picker shows Default first, then the user's own and public profiles.
- **NOTE-27 Import results (partial import).** Validation mode per profile: **Partial (default)**: only valid records are imported, failed records are listed with line number, raw text, field and reason; or **All or nothing**: any error rejects the file. The result screen shows success and failure counts and totals, a download of failed records in the original format (so they can be fixed and re-uploaded) and a link to the created payments.
- **NOTE-28 Export profiles.** A user designs what an export looks like: data source (transactions, balances, payments, recipients, issues, stops, transfers), columns and order, headers, format (CSV, delimited, fixed width with field widths, Excel, BAI2, NACHA for payment re-export), date and amount formats, file naming pattern, and grouping/totals. Visibility Public or Private. Export profiles are used by the export centre (SPEC RPT-06), scheduled exports and host-to-host delivery.

### 2.7 Master recipients and template groups

- **NOTE-29 Master recipient record.** **Extends SPEC PAYEE-01.** The master recipient is the single record for a person or business the company pays. Fields: recipient ID/code (user-defined, unique), name, short name, type (business/individual), full address (required for wires and IAT), country, email, phone, tax ID (optional, masked), tags. A recipient holds several accounts:
  - ACH accounts: routing number, account number, account type (checking, savings, GL, loan), allowed SEC codes (CCD, CTX, PPD and others), default SEC code, status (NOTE-18).
  - Wire accounts: domestic (ABA) or international (BIC, IBAN or local clearing code), currency, intermediary bank, status.
- **NOTE-30 Recipient review.** New recipients and changes to account details go to review and approval (SPEC PAYEE-03) with a side-by-side diff for changes. Approvers see account verification results and the bank-detail change cool-off (SPEC PAYEE-05).
- **NOTE-31 Bank lookup.** When adding an account:
  - **Preferred bank list**: a company-curated list of banks it uses often. Pick from it in one click. Admins manage it.
  - **Search bank list**: search the Federal Reserve FedACH and Fedwire participant directories (FI-050, FI-059) by routing number, name, city, state; and the SWIFT BIC directory (FI-060) by BIC, name, country, city. Results show which rails the bank supports (ACH, wire, RTP, FedNow).
  - Adding a bank that is not yet approved for the company triggers SPEC PAYEE-02 approval.
- **NOTE-32 Prenote from the recipient.** "Send prenote" on any ACH account creates a zero-dollar prenote entry in the next ACH window and sets the status to Prenote.
- **NOTE-33 Manage recipients.** List with filters (type, status, SEC code, bank, country, tag, created by, last paid, has hold), bulk actions (hold, activate, prenote, tag, delete, export), recipient import (NOTE-23) and export (NOTE-28), and contextual help on every field.
- **NOTE-34 Sync to payment hubs.** Recipient accounts used for ACH are synced to PEP+ (FI-049) and wire accounts to PayPlus (FI-061) where the hub keeps its own beneficiary store. Sync status shown per account.
- **NOTE-35 Template group types.** **Extends SPEC PAY-02.** Template groups have a type: Large payment, International payment, Payroll, Vendor, Tax, Child support, Intercompany, or user-defined. Type drives default approval rules and which templates can join (an International group only takes international wire templates).
- **NOTE-36 Set payment amount at run time.** Running a group opens a grid of its templates where the user sets each amount (or keeps the template default), sets the value date once for all, skips lines, and sees totals per currency and rail before submitting. One approval covers the group run when the rule allows.
- **NOTE-37 Multi-template initiation.** From the template list, select any templates (across groups and rails), click "Initiate selected", and get the same grid as NOTE-36. Wires and ACH in one go create separate payments under one "initiation set" that can be approved together.

---

## 3. Comprehensive reporting

**Extends SPEC §7.17.** SPEC RPT-01..08 stay. This section adds the framework, the semantic layer and the full catalogue.

### 3.1 Report framework

- **RPT2-01 Report registry.** Every report is a YAML definition in `backend/app/reports/catalog/*.yaml`, loaded at startup. Fields: `id`, `name`, `category`, `audience` (client | bank | both), `entitlement` (permission code), `description`, `data_source` (semantic model name), `parameters` (typed: date range, accounts, entities, rails, sub-types, status, user, amount range, free filters), `variants` (summary, detail, exception, trend), `default_grouping`, `default_sort`, `columns` (per variant), `totals`, `charts` (optional), `drilldowns` (to another report or a screen), `formats`, `schedulable`, `burstable_by`, `retention_days`.
- **RPT2-02 Variants.** Every report offers at least **Summary** and **Detail**. Where it makes sense also **Exception** (only items needing attention) and **Trend** (same measure across periods with a chart).
- **RPT2-03 Parameters.** Use the shared filter registry (SPEC TXN-11, PAY-24, ACCT-17) and date options (SPEC §5.5) so report filters match screen filters exactly. Parameter presets can be saved per user and shared.
- **RPT2-04 Output formats.** On-screen (interactive table plus chart), PDF (bank-branded, page headers/footers, parameters page, page x of y), Excel (formatted, frozen headers, subtotal rows with real formulas, one sheet per group option), CSV, fixed width (via export profile), JSON. Bank-format outputs where relevant (BAI2, MT940, camt.053, NACHA).
- **RPT2-05 Scheduling.** Daily, business days, weekly, monthly (nth business day, last business day), on event (after FI-001 loads, after ARPS exceptions arrive). Time zone aware. Uses the bank calendar.
- **RPT2-06 Delivery.** Portal report inbox, email with a secure link, client file exchange (SPEC INT-01), TIBCO publication (FI-118), SFTP folder for bank internal reports.
- **RPT2-07 Bursting.** One run split by entity, account, account group, region or client, each part delivered to its own recipients with its own entitlement check.
- **RPT2-08 Run history.** Every run stored with parameters, who, when, row count, duration, file. Re-run with the same parameters. Compare two runs (row and total differences).
- **RPT2-09 Drill-down.** Click a total to open the detail variant with that filter. Click a row to open the object screen (account, payment, file run, user).
- **RPT2-10 Favourites and recents** per user; "Reports" home shows favourites, scheduled, recently run and recommended by role.
- **RPT2-11 Row-level security.** The engine always adds the user's data scope (accounts, entities, clients for bank users) from the entitlement engine. A report never returns rows the user cannot see on screen.
- **RPT2-12 Large reports.** Run as background jobs with progress and a notification. Detail reports stream rows to the file so memory stays flat on SQLite.
- **RPT2-13 Report designer (ad hoc).** **Extends SPEC RPT-04.** Pick a semantic model, drag dimensions and measures, filters, grouping, pivot (rows × columns), calculated fields (from a safe expression language: arithmetic, IF, ratio, period-over-period), conditional formatting, chart type. Save as a private or shared report definition. Bank admins can publish a user-built report into the catalogue.
- **RPT2-14 Report audit.** Every view, export and schedule is audited with parameters.

### 3.2 Semantic layer

- **RPT2-15** A semantic layer in `backend/app/semantic/*.yaml` defines **models** (balances, transactions, payments, transfers, recipients, positive_pay, ach_rules, stops, files, jobs, users, entitlements, audit, fraud, alerts, cards, loans, lockbox, fees, agents), their **dimensions** (account, entity, rail, sub-type, SEC code, status, date grains, user, client, interface) and **measures** (sums, counts, averages, ratios such as return rate, approval turnaround, exception rate, on-time file rate).
- **RPT2-16** The report engine, report designer, dashboard widgets and AI agents all query through the semantic layer. It compiles to SQLite SQL with the row-level scope added. AI agents never write raw SQL.
- **RPT2-17** Each measure has a plain-English definition shown in tooltips and used by agents when they explain numbers.

### 3.3 Client report catalogue

Common parameters (not repeated below): date range (any §5.5 option), accounts / groups / entities / books, currency, output format. "S/D/E/T" = Summary / Detail / Exception / Trend variants.

**Balances and information reporting**
| ID | Report | Variants |
|---|---|---|
| R-BAL-01 | Current-day balance report | S/D |
| R-BAL-02 | Prior-day balance report | S/D |
| R-BAL-03 | Balance history (daily, any range up to 7 years) | D/T |
| R-BAL-04 | Average balances (MTD, QTD, YTD; ledger and collected) | S/T |
| R-BAL-05 | Consolidated position by entity / currency / bank | S/D |
| R-BAL-06 | Multi-currency position with base-currency conversion | S/D |
| R-BAL-07 | Float analysis (1-day, 2+-day, total) | S/D/T |
| R-BAL-08 | Ledger vs available variance | S/E |
| R-BAL-09 | Overdraft and negative balance report | S/E |
| R-BAL-10 | Target balance compliance | S/E |
| R-BAL-11 | Multi-bank balance summary (external banks) | S/D |
| R-BAL-12 | Book (segregated) balance report | S/D |
| R-BAL-13 | Month-end balances | S/T |
| R-BAL-14 | Interest earned and accrued | S/D |
| R-BAL-15 | Savings and money market account report | S/D |
| R-BAL-16 | Time deposit / CD maturity report | S/D |
| R-BAL-17 | Balance by account type (checking, savings, loan, CD, escrow …) | S/T |

**Transactions**
| ID | Report | Variants |
|---|---|---|
| R-TXN-01 | Current-day transaction report | S/D |
| R-TXN-02 | Prior-day transaction report | S/D |
| R-TXN-03 | Transactions by BAI2 type code | S/D |
| R-TXN-04 | Transactions by rail and SEC code | S/D/T |
| R-TXN-05 | Transactions by counterparty | S/D |
| R-TXN-06 | Large-value transactions (threshold parameter) | D |
| R-TXN-07 | Debits and credits summary (inflow vs outflow) | S/T |
| R-TXN-08 | Pending vs posted | S/D |
| R-TXN-09 | Returned items (deposits returned, ACH returns received) | S/D |
| R-TXN-10 | Deposit detail | S/D |
| R-TXN-11 | Controlled disbursement presentment (first, second, total) | S/D |
| R-TXN-12 | ZBA transfer activity | S/D |
| R-TXN-13 | Intraday activity by hour | S/T |
| R-TXN-14 | Unreconciled transactions | S/D/E |
| R-TXN-15 | Tagged and annotated transactions | D |
| R-TXN-16 | Check-paid transactions with serial numbers | S/D |
| R-TXN-17 | Fees and service charges posted | S/D |
| R-TXN-18 | Statement-style account activity (opening, lines, closing) | D |

**Payments**
| ID | Report | Variants |
|---|---|---|
| R-PAY-01 | Payment activity summary (by rail → type → sub-type) | S/T |
| R-PAY-02 | Payment detail report (all fields, addenda, approvals, events) | D |
| R-PAY-03 | Payments by status | S/D |
| R-PAY-04 | Payments by user (created, approved, released) | S/D |
| R-PAY-05 | Payments by template and template group | S/D |
| R-PAY-06 | Pending approval | S/D/E |
| R-PAY-07 | Approval history and turnaround time | S/D/T |
| R-PAY-08 | Awaiting transmission and format rejects (ISO/NACHA) | S/D/E |
| R-PAY-09 | ACH batch detail (entries, addenda) | D |
| R-PAY-10 | ACH file summary (file control totals, batches) | S/D |
| R-PAY-11 | ACH returns | S/D/T |
| R-PAY-12 | ACH notifications of change (NOC) | S/D |
| R-PAY-13 | ACH prenote status | S/D/E |
| R-PAY-14 | Same-day ACH activity | S/D |
| R-PAY-15 | Tax payments (federal, state, local; TXP detail) | S/D |
| R-PAY-16 | Child support payments (DED detail) | S/D |
| R-PAY-17 | Payroll (PPD) activity | S/D |
| R-PAY-18 | Domestic wire activity (IMAD/OMAD) | S/D |
| R-PAY-19 | International wire activity with FX and charges | S/D |
| R-PAY-20 | SWIFT gpi tracking status | D/E |
| R-PAY-21 | RTP and FedNow activity, including RfP | S/D |
| R-PAY-22 | Recurring payments schedule | S/D |
| R-PAY-23 | Future-dated payments | S/D |
| R-PAY-24 | Failed, expired and cancelled payments | S/D |
| R-PAY-25 | Reversals and recalls | S/D |
| R-PAY-26 | Payment fees | S/D |
| R-PAY-27 | Duplicate warnings overridden | D |
| R-PAY-28 | Payments to new recipients (first payment in N days) | D/E |
| R-PAY-29 | Cut-off compliance (submitted vs released vs cut-off) | S/E |
| R-PAY-30 | Payment import results | S/D |
| R-PAY-31 | Same-day modifications after approval (NOTE-22) | D |
| R-PAY-32 | IAT payments | S/D |

**Transfers**
| ID | Report | Variants |
|---|---|---|
| R-XFR-01 | Transfer activity by mode (single, loan, 1-M, M-1) | S/D |
| R-XFR-02 | Scheduled and recurring transfers | S/D |
| R-XFR-03 | Failed transfers | D/E |
| R-XFR-04 | Intercompany transfers (cross-entity) | S/D |
| R-XFR-05 | Transfer import history | S/D |

**Recipients and templates**
| ID | Report | Variants |
|---|---|---|
| R-RCP-01 | Recipient list | S/D |
| R-RCP-02 | Recipient changes (who changed what, before/after) | D |
| R-RCP-03 | Recipients on hold or in prenote | D/E |
| R-RCP-04 | Recipient bank list (banks used, preferred banks) | S/D |
| R-RCP-05 | Templates list and status | S/D |
| R-RCP-06 | Template usage | S/T |
| R-RCP-07 | Template groups and members | D |
| R-RCP-08 | Inactive templates and recipients (not used in N days) | D/E |

**Fraud Center and positive pay**
| ID | Report | Variants |
|---|---|---|
| R-FRD-01 | Issued items register | S/D |
| R-FRD-02 | Outstanding checks | S/D |
| R-FRD-03 | Paid checks | S/D |
| R-FRD-04 | Stale-dated checks | D/E |
| R-FRD-05 | Voided checks | D |
| R-FRD-06 | Check exceptions and decisions | S/D/E |
| R-FRD-07 | Default decisions applied at cut-off | D |
| R-FRD-08 | ARPS full reconciliation | S/D |
| R-FRD-09 | ARPS partial reconciliation | S/D |
| R-FRD-10 | ARPS deposit reconciliation | S/D |
| R-FRD-11 | ACH exceptions and decisions | S/D/E |
| R-FRD-12 | ACH authorization rules (with sync status) | D |
| R-FRD-13 | ACH rules expiring in N days | D/E |
| R-FRD-14 | Stop payments active, expired, hit | S/D |
| R-FRD-15 | Fraud holds and outcomes | S/D |
| R-FRD-16 | Security events (new devices, failed logins, recipient bank changes) | D |
| R-FRD-17 | Teller positive pay verifications | S/D |

**Checks, images, receivables**
| ID | Report | Variants |
|---|---|---|
| R-CHK-01 | Check image report (images with data, PDF) | D |
| R-CHK-02 | Deposited items | S/D |
| R-CHK-03 | Returned deposited items | S/D |
| R-CHK-04 | CDA funding requirement | S/D |
| R-REC-01 | Lockbox deposits | S/D |
| R-REC-02 | Lockbox exceptions | D/E |
| R-REC-03 | RDC deposits | S/D |
| R-REC-04 | Incoming payments (ACH, wire, RTP/FedNow) | S/D |
| R-REC-05 | Virtual account activity | S/D |
| R-REC-06 | Invoice matching results | S/D/E |
| R-REC-07 | ACH collections and returns | S/D |

**Liquidity, loans, cards**
| ID | Report | Variants |
|---|---|---|
| R-LIQ-01 | Cash position | S/D |
| R-LIQ-02 | Sweep activity | S/D |
| R-LIQ-03 | Intercompany positions | S/D |
| R-LIQ-04 | Forecast vs actual | S/T |
| R-LIQ-05 | Notional pool | S |
| R-LIQ-06 | Investment sweep | S/D |
| R-LIQ-07 | FX deals and exposure | S/D |
| R-LON-01 | Loan summary | S/D |
| R-LON-02 | Loan payment and drawdown history | D |
| R-LON-03 | Amortisation schedule | D |
| R-LON-04 | Interest and fees on loans | S/D |
| R-LON-05 | Loan payments due | D/E |
| R-CRD-01 | Card spend by employee / merchant category | S/D/T |
| R-CRD-02 | Card declines | D |
| R-CRD-03 | Virtual card usage | S/D |

**Files, admin, billing, alerts**
| ID | Report | Variants |
|---|---|---|
| R-FIL-01 | File transmission history (sent and received) | S/D |
| R-FIL-02 | Import history across all import types | S/D |
| R-FIL-03 | Rejected files and records | D/E |
| R-FIL-04 | Export and scheduled delivery history | S/D |
| R-ADM-01 | User list with status, roles, MFA | D |
| R-ADM-02 | User entitlements matrix | D |
| R-ADM-03 | Entitlement changes (before/after, approved by) | D |
| R-ADM-04 | Role membership | D |
| R-ADM-05 | Limit utilisation | S/D/E |
| R-ADM-06 | Login activity | S/D |
| R-ADM-07 | Failed logins and lockouts | D/E |
| R-ADM-08 | Pending admin changes | D |
| R-ADM-09 | Audit trail | D |
| R-ADM-10 | Dormant users | D/E |
| R-ADM-11 | Separation-of-duties conflicts | D/E |
| R-ADM-12 | Access recertification results | S/D |
| R-ADM-13 | API clients and webhook deliveries | S/D |
| R-BIL-01 | Account analysis statement | S/D |
| R-BIL-02 | Fee detail by service | S/D |
| R-BIL-03 | Service usage counts | S/T |
| R-BIL-04 | Earnings credit (ECR) | S |
| R-ALR-01 | Alert delivery log | S/D |
| R-ALR-02 | Message and service request SLA | S/D |

### 3.4 Bank (SAM) report catalogue

| ID | Report | Variants |
|---|---|---|
| R-SAM-01 | Client portfolio and enrollment | S/D |
| R-SAM-02 | Service enrollment by client and segment | S/D |
| R-SAM-03 | Active users and logins by client | S/T |
| R-SAM-04 | Payment volume and value by rail, client, day | S/D/T |
| R-SAM-05 | ACH origination exposure vs limit | S/E |
| R-SAM-06 | ACH return rates by originator (unauthorised 0.5%, administrative 3%, overall 15% thresholds) | S/E/T |
| R-SAM-07 | Wire volume, repairs and STP rate | S/T |
| R-SAM-08 | Positive pay decision rates and default decisions by client | S/E |
| R-SAM-09 | ARPS processing summary (issues, paids, exceptions, recon) | S/D |
| R-SAM-10 | ACH authorization rule sync differences (portal vs PEP+) | D/E |
| R-SAM-11 | File processing SLA (on time, late, missing, failed) by interface | S/D/E/T |
| R-SAM-12 | Batch job runtimes and failures | S/D/T |
| R-SAM-13 | Reject and repair queue ageing | S/D |
| R-SAM-14 | Fraud holds and outcomes by client | S/D |
| R-SAM-15 | Sanctions screening hits and dispositions | S/D |
| R-SAM-16 | KYC refresh due | D/E |
| R-SAM-17 | Client admin entitlement activity | D |
| R-SAM-18 | Bank staff activity | D |
| R-SAM-19 | Impersonation and data unmask log | D |
| R-SAM-20 | Fee revenue by service and client | S/T |
| R-SAM-21 | Dormant clients and dormant users | D/E |
| R-SAM-22 | Limit breaches and overrides | D/E |
| R-SAM-23 | Cut-off performance (items released after cut-off, extensions granted) | S/D |
| R-SAM-24 | CRM case SLA | S/D |
| R-SAM-25 | Help article feedback and academy completion | S/D |
| R-SAM-26 | AI agent usage, cost and proposal acceptance | S/D/T |
| R-SAM-27 | Configuration change log (maker-checker) | D |
| R-SAM-28 | Bank directory changes (added/blocked banks) | D |
| R-SAM-29 | Large wire log | D |
| R-SAM-30 | System health and availability | S/T |
| R-SAM-31 | Stop payment volumes and hits | S/D |
| R-SAM-32 | Recipient bank-detail changes across clients (BEC watch) | D/E |
| R-SAM-33 | Same-day ACH window usage | S/T |
| R-SAM-34 | Account research cases | S/D |
| R-SAM-35 | Interface partner scorecard (PEP+, PayPlus, ARPS, Titan, mainframe, TIBCO, XAA) | S/T |
| R-SAM-36 | Product enrollment and usage by product | S/D/T |
| R-SAM-37 | Class of Service assignment and company overrides vs CoS | S/D/E |
| R-SAM-38 | Holding company consolidated view (members, balances, limits, fees) | S/D |
| R-SAM-39 | Transaction type mappings and unmapped host codes | D/E |
| R-SAM-40 | Personnel roles, scopes, approval limits and certifications | D/E |
| R-SAM-41 | End-of-day checklist history | S/D |
| R-SAM-42 | Incidents and post-incident reports | S/D |
| R-SAM-43 | Configuration change sets, freeze exceptions and rollbacks | D |
| R-SAM-44 | Keys and certificates expiring | D/E |
| R-SAM-45 | Staff approval limit usage and overrides | S/D |

---

## 4. AI agents for reporting and dashboards

All agents here run on the agent platform in Section 8 and follow its guardrails.

### 4.1 Report Analyst agent (AGT-02)
- **AIR-01** Chat panel in Reports and on any dashboard. The user asks in plain English: "Wires over $1M last quarter by entity", "Which accounts went below target balance more than 5 times this month?", "ACH return rate by SEC code, last 6 months".
- **AIR-02** The agent turns the question into a **report spec** against the semantic layer (model, dimensions, measures, filters, grouping, chart type). The spec is shown in readable form ("Measure: total amount. Filter: rail = international wire, value date in last quarter. Grouped by: legal entity"). The user can edit it.
- **AIR-03** The engine runs the spec. The agent gets the result rows and writes a short summary. Every number in the summary comes from the result set; the agent never computes figures itself. Each sentence links to the rows that support it.
- **AIR-04** Actions on the result: save as report, schedule, add to dashboard, export, "explain this", "break down further".
- **AIR-05** If the question can't be answered from the semantic layer or the user lacks access, the agent says what's missing and suggests the closest report in the catalogue.

### 4.2 Dashboard Designer agent (AGT-03)
- **AIR-06** "Build me a liquidity dashboard for our APAC entities with FX exposure" → the agent proposes a dashboard: title, layout on the 12-column grid, and widgets (existing widget types from SPEC DASH-03 plus **generated chart widgets**), each with its settings filled in.
- **AIR-07** Generated chart widgets use a declarative **chart spec** (JSON: semantic query + mark type + encodings + formatting). The frontend renders it with Recharts/visx. No generated code runs.
- **AIR-08** Live preview before saving. The user keeps refining in chat ("make it weekly", "swap the bar for a waterfall", "add the 2 PM positive pay countdown").
- **AIR-09** Ready-made prompts per role: CFO overview, Treasury ops morning view, Payments ops, Fraud Center, Receivables, Bank FileOps (SAM), Bank client portfolio (SAM).

### 4.3 Visual quality bar for dashboards
- **AIR-10** Chart types available to users and agents, beyond basic bar/line: KPI tile with sparkline and delta, **waterfall** (opening balance → inflows → outflows → closing), **sankey** (cash flows between entities, accounts or counterparties), **calendar heatmap** (daily net flow or exception count), **treemap** (balances by entity → account type → account), **geographic map** (balances by country), **bullet chart** (actual vs target balance), **gauge/arc** (limit utilisation, cut-off countdown), **small multiples** (one mini chart per entity), **timeline/Gantt** (expected vs actual file arrivals), **network graph** (fraud links), **stacked area** (balance mix over time), **radial clock** (intraday cut-offs by rail).
- **AIR-11** Styling rules: brand green family with slate accent (SPEC §5.3); one highlight colour per chart for the thing that matters; direct labels over legends where possible; tabular numerals; no 3D, no pie charts over 5 slices; every chart has a one-line takeaway caption (written by the agent when agent-built).
- **AIR-12** Dashboard themes: Light (default), Wall-board (large type, high contrast, auto-rotating pages for the Treasury Monitor), Print (A4/Letter export to PDF).

### 4.4 Narrative and monitoring agents
- **AIR-13 Daily Treasury Brief (AGT-04).** Each business morning after prior-day BAI loads (FI-001 done): a one-page brief with what changed since yesterday, biggest movements and why (linked transactions), items due today (positive pay decisions before 2 PM, approvals, cut-offs, loan payments), and risks (accounts below target, unusual activity). Delivered as a dashboard widget, email link and PDF.
- **AIR-14 "Why?" explainer.** On any chart point or KPI, "Why did this change?" runs a decomposition (by entity, account, rail, counterparty) and shows the top drivers with links.
- **AIR-15 Insight Monitor (AGT-05).** Watches chosen measures against thresholds or a learned baseline (rolling median ± k·MAD) and posts insights as alerts ("Inflows to Northwind UK are 40% below the 8-week norm for a Tuesday").
- **AIR-16 CFO / board pack.** Monthly PDF pack: cash and liquidity, payments volume and cost, fraud and exceptions, forecast vs actual, with charts and commentary. Editable before sending.
- **AIR-17 Bank portfolio analyst (SAM).** Same capabilities over bank-side models (clients, volumes, files, SLAs, fees).

---

## 5. File and batch processing (FileOps)

A bank-side engine and admin console that receives, validates, loads and produces every file the platform exchanges with the mainframe, payment hubs, ARPS, the image archive, TIBCO, XAA and clients. **Extends SPEC §7.23 and §10.** The SPEC "multi-bank reporting" simulator and the host-to-host file exchange now run through FileOps.

### 5.1 Concepts

| Concept | Meaning |
|---|---|
| **Partner** | A system on the other side: Mainframe DDA, Mainframe Savings, Mainframe Loans, Mainframe CD, CIF, PEP+ (ACH), PayPlus (wires), ARPS, Titan (images), TIBCO, XAA, Federal Reserve directories, SWIFT directory, FX desk, sanctions list provider, lockbox processor, card processor, GL, billing, Salesforce, statement vendor, external banks, clients (host-to-host) |
| **Channel** | How files move: local folder, simulated SFTP, simulated TIBCO EMS topic/queue, simulated MQ, HTTP API |
| **Interface** (FI-nnn) | One configured file flow: partner, direction, channel, file name pattern, layout, schedule, SLA, pipeline steps, target tables or source query, contacts |
| **Layout** | Versioned record definition used to parse or produce a file |
| **Job** | A run of an interface or a batch job (BJ-nn) |
| **Run** | One execution: steps, timings, counts, control totals, rejects, outcome |
| **Load** | The set of rows a run wrote, tagged with `load_id` so it can be reversed |

### 5.2 Channels (local simulation)

- **FOPS-01** `ChannelPort` with implementations: `LocalFolderChannel`, `SimulatedSftpChannel`, `SimulatedTibcoChannel`, `SimulatedMqChannel`, `HttpChannel`. All simulated ones are folders under `backend/data/fileops/<partner>/{inbound,outbound,archive,error,ack}`. Real adapters can be added later with no change to interfaces.
- **FOPS-02** TIBCO simulation: outbound messages and files are written to `data/fileops/tibco/outbound/<destination>/` and logged to a `tibco_message` table viewable in the console (destination, headers, payload preview, correlation ID, delivery status). An in-process subscriber can "consume" and send acks to exercise the ack path.
- **FOPS-03** Simulators drop inbound files on schedule (mainframe BAI at 05:00, intraday every 30 minutes, ARPS exceptions at 07:30, PEP+ returns several times a day, etc.) and can be triggered on demand from the SAM simulator panel. They can also drop deliberately broken files (bad trailer totals, wrong record length, duplicate file, late file, EBCDIC garbage) for demos.
- **FOPS-04** Channel health per partner: last successful exchange, queue depth, error rate, paused/active, test connection.

### 5.3 Layouts and formats

- **FOPS-05 Layout definitions** in YAML (`backend/app/fileops/layouts/*.yaml`), versioned. A layout has record types (identified by position/value, e.g. BAI2 `01/02/03/16/88/49/98/99`, NACHA `1/5/6/7/8/9`), and fields with: name, start, length (fixed) or index (delimited), type (alpha, numeric, zoned decimal, packed decimal COMP-3, binary, signed overpunch, date, time, amount with implied decimals), date format (YYMMDD, CCYYMMDD, Julian YYDDD, MMDDYY), required, allowed values, and a target mapping.
- **FOPS-06 Supported formats:** NACHA, BAI2 (including continuation `88` records), SWIFT MT940/MT942/MT103, ISO 20022 XML (pain.001, pain.002, pacs.008, pacs.002, camt.052/053/054/029/056) with XSD validation, X9.37 index records (images referenced, not stored in DB), fixed width, delimited (CSV, pipe, tab), Excel, JSON, and **mainframe fixed-width EBCDIC** files.
- **FOPS-07 Mainframe support:** encodings cp037 and cp1047, record formats FB (fixed block) and VB (variable with RDW), packed and zoned decimals, signed overpunch, low-values/high-values handling, trailer records with hash totals.
- **FOPS-08 COBOL copybook import:** paste or upload a copybook; the designer generates a layout (handles `PIC X`, `PIC 9`, `S9(n)V9(m) COMP-3`, `OCCURS`, `REDEFINES` as alternate record types, `FILLER`). The user reviews and saves.
- **FOPS-09 Layout tester:** upload a sample, see each record parsed field by field with raw bytes/hex and decoded values, errors highlighted. Compare two layout versions against the same file.
- **FOPS-10 Layout drift detection:** when a file fails structurally, compare it with the last good file (record lengths, field patterns, record type mix) and report where it changed. Used by AGT-13.

### 5.4 Pipeline stages

Inbound pipeline (each stage can be switched on/off and configured per interface):

1. **Pickup:** file name pattern (glob or regex with date tokens), polling interval, trigger file (`.done`/`.ok`), size-stable check, max file age.
2. **Duplicate check:** SHA-256 of content plus file header ID (e.g. BAI2 file ID, NACHA file ID modifier + creation date/time). Duplicates are quarantined and alerted.
3. **Decrypt / decompress:** PGP (stub interface with a no-op dev key), gzip, zip.
4. **Virus scan:** stub port.
5. **Parse** with the layout, streaming record by record.
6. **Structural validation:** record order, record lengths, mandatory records, counts.
7. **Control totals:** record counts, entry/addenda counts, hash totals (NACHA entry hash), debit and credit totals, BAI2 group/account/file trailer totals. Mismatch fails the run (configurable: fail or warn).
8. **Field validation:** types, allowed values, routing number check digit, dates, amounts.
9. **Transform / map** to the canonical model (e.g. BAI2 → `balance_snapshot` + `transaction`).
10. **Stage:** write to `staged_record` (or typed staging tables for high volume) with `load_id`.
11. **Business validation:** account exists, client enrolled, currency matches, not before account open date, etc. Failures go to the reject queue.
12. **Reconcile:** compare to expectations (e.g. prior-day closing ledger = current-day opening ledger; ARPS paid count vs presented count).
13. **Load / promote:** upsert into domain tables in chunks under the SQLite write lock; idempotent by natural keys and `load_id`.
14. **Post-process:** publish events (balances updated, exceptions created, returns received), run matching (positive pay, prenote maturation), trigger dependent jobs and reports.
15. **Archive** the file with run ID; **acknowledge** to partner if the interface has acks (ack/nack file or TIBCO reply).

Outbound pipeline: **extract** (query or event collection since the last run, with a watermark) → **map** → **format** with layout → **control totals** → **encrypt** → **deliver** via channel → **await ack** (with timeout and retry) → **mark sent** on source rows.

- **FOPS-11 Checkpoints and restart:** every stage records its status. A failed run can restart from the failed stage. A run can be cancelled. A completed load can be **reversed** (delete by `load_id` and restore prior balances) when the interface allows it, under maker-checker.
- **FOPS-12 Record-level rejects:** rejected records go to a **repair queue** with raw text, parsed fields, error, and run link. Operators can fix field values and reprocess, skip with a reason, or bulk-skip. Every repair is audited.
- **FOPS-13 Thresholds:** per interface, fail the whole run if rejects exceed N records or X% (default: fail on any control total mismatch, warn under 1% rejects).
- **FOPS-14 Performance on SQLite:** streaming parse; batch inserts of 5,000 rows; write lock held per chunk only; parse and validate in a worker thread pool while loads stay serial. Target: a 200,000-transaction prior-day BAI2 file loads in under 60 seconds on a laptop.

### 5.5 Scheduling, dependencies and SLAs

- **FOPS-15 Schedules:** cron with business-calendar awareness (business days only, skip bank holidays, nth business day, last business day, end of month), intraday windows (every 30 min from 07:00 to 18:00), event triggers (file arrival, another job finished), and manual runs with parameters (as-of date, account subset).
- **FOPS-16 Dependencies:** a DAG of interfaces and jobs. Examples: FI-001 (DDA prior-day BAI) and FI-005 (loan prior-day) must finish before BJ-07 (statements) and AGT-04 (daily brief); FI-067 (ARPS exceptions) must load before BJ-11 alerts; BJ-11 (2 PM defaults) must finish before FI-068 sends decisions. The console shows the DAG for today with live status colours.
- **FOPS-17 SLAs:** expected arrival time, latest acceptable arrival, must-complete-by. States: Expected, Arrived, Late (past expected), Missing (past latest), Processing, Completed, Completed with rejects, Failed. Late and missing raise alerts to the interface contacts and SAM ops. Weekends and holidays follow the interface's calendar.
- **FOPS-18 Backfill and rerun:** run an interface for a past date range (for example, reload 10 days of DDA prior-day after a fix) with a preview of what will change, under maker-checker.
- **FOPS-19 Pause and hold:** pause an interface or a partner; inbound files queue up; resume processes them in order.
- **FOPS-20 Concurrency:** max parallel runs per partner and globally; loads are always serialised by the SQLite write lock.

### 5.6 FileOps console (in the SAM portal)

- **FOPS-21 Interfaces catalogue:** table of all interfaces with filters (partner, direction, format, frequency, status, SLA state today, owner team) and a card per interface showing today's state.
- **FOPS-22 Interface detail:** configuration (versioned, with diff between versions), layout link, schedule, SLA, dependencies, contacts, run history with charts (runtime, record count, reject rate over 90 days), and a "run now" button.
- **FOPS-23 Today board:** Gantt-style timeline of expected vs actual arrival and completion for every interface due today, grouped by partner, with late/missing highlighted. Also a calendar of expected files for the next 30 days.
- **FOPS-24 Run detail:** stage timeline, logs, counts (read, valid, rejected, loaded), control totals expected vs actual, rejects table, loaded rows sample, reverse/restart/cancel actions, download original file.
- **FOPS-25 Repair queue:** all rejected records across interfaces, ageing, assign to operator, fix and reprocess, skip.
- **FOPS-26 Control totals dashboard:** per day, per interface: counts and amounts in vs loaded vs expected, with breaks highlighted.
- **FOPS-27 Layout designer** (FOPS-05..10).
- **FOPS-28 Partner directory:** partner contacts, escalation path, channel config, maintenance windows.
- **FOPS-29 Config governance:** every config change (interface, layout, schedule) is maker-checker, versioned, with an effective date. Config bundles can be exported and imported between environments (dev/UAT/prod) as a signed ZIP of YAML.
- **FOPS-30 Dry run / sandbox:** run any interface against an uploaded file in sandbox mode: full pipeline, results shown, nothing written to domain tables.
- **FOPS-31 Client view:** clients see their own host-to-host files in File Services (NOTE-06), filtered by company, without bank-internal detail.

### 5.7 Interface catalogue (126 interfaces)

Encode each row as `backend/app/fileops/catalog/FI-nnn.yaml`, with a matching layout and a synthetic sample file in `backend/seed/files/fileops/FI-nnn/`. "MF" = mainframe. Times are bank time (ET). Channel defaults: mainframe and internal partners via simulated TIBCO or SFTP; clients via simulated SFTP.

**Mainframe balances and accounts (BAI and masters)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-001 | DDA prior-day BAI2 | In | MF DDA | BAI2 | Business days 05:00, SLA 05:30 | balance_snapshot, transaction |
| FI-002 | DDA current-day intraday BAI2 | In | MF DDA | BAI2 | Every 30 min 07:00–18:00 | balance_snapshot, transaction (pending/memo) |
| FI-003 | Savings / MMDA prior-day BAI2 | In | MF Savings | BAI2 | Business days 05:00 | balance_snapshot, transaction |
| FI-004 | Savings current-day BAI2 | In | MF Savings | BAI2 | Hourly 08:00–17:00 | balance_snapshot, transaction |
| FI-005 | Loan prior-day BAI2 (loan balance codes) | In | MF Loans | BAI2 | Business days 05:15 | balance_snapshot, transaction, loan |
| FI-006 | Loan current-day BAI2 | In | MF Loans | BAI2 | Every 2 h | balance_snapshot, transaction |
| FI-007 | CD / time deposit prior-day BAI2 | In | MF CD | BAI2 | Business days 05:15 | balance_snapshot, transaction |
| FI-008 | DDA account master (full) | In | MF DDA | EBCDIC FB copybook | Daily 02:00 | account |
| FI-009 | DDA account master delta | In | MF DDA | EBCDIC FB | Every 2 h | account |
| FI-010 | Savings account master | In | MF Savings | EBCDIC FB | Daily 02:00 | account |
| FI-011 | Loan master (commitment, rate, maturity) | In | MF Loans | EBCDIC FB | Daily 02:30 | loan, account |
| FI-012 | Loan payment schedule | In | MF Loans | EBCDIC FB | Daily 02:30 | loan_schedule |
| FI-013 | Loan billing notices | In | MF Loans | Fixed width | Monthly + on bill | document, loan |
| FI-014 | Holds and availability (float) schedule | In | MF DDA | EBCDIC VB | Daily 04:00 | balance_snapshot (float), hold |
| FI-015 | Overdraft limits | In | MF DDA | Fixed width | Daily 03:00 | account |
| FI-016 | Interest accrual extract | In | MF DDA/Savings | Fixed width | Daily 04:30 | balance_snapshot (interest) |
| FI-017 | Month-end statement data (DDA) | In | MF DDA | EBCDIC VB | Monthly BD1 03:00 | statement |
| FI-018 | Account analysis / fee statement | In | Billing (MF) | Fixed width | Monthly BD3 | fee statement, document |
| FI-019 | Customer (CIF) master | In | MF CIF | EBCDIC FB | Daily 01:30 | company, legal_entity |
| FI-020 | Account-to-customer relationships | In | MF CIF | Fixed width | Daily 01:45 | account (ownership) |
| FI-021 | ZBA structure extract | In | MF DDA | Fixed width | Daily 03:30 | sweep_structure, sweep_rule |
| FI-022 | CDA first presentment | In | MF DDA | BAI2 | Business days 07:30 | balance_snapshot (CDA), transaction |
| FI-023 | CDA second presentment | In | MF DDA | BAI2 | Business days 10:30 | balance_snapshot (CDA), transaction |
| FI-024 | Closed and dormant accounts | In | MF DDA | Fixed width | Daily 02:15 | account status |
| FI-025 | Escrow / IOLTA sub-ledger | In | MF DDA | Fixed width | Daily 05:30 | account, balance_snapshot |
| FI-026 | Multi-currency account balances | In | MF FX accounts | Fixed width | Daily 05:30 | balance_snapshot |

**External banks (multi-bank reporting)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into |
|---|---|---|---|---|---|---|
| FI-027 | Correspondent prior-day statements | In | External banks | MT940 | Daily 06:00 | balance_snapshot, transaction |
| FI-028 | Correspondent intraday | In | External banks | MT942 | Hourly | balance_snapshot, transaction |
| FI-029 | External bank statements | In | External banks | camt.053 | Daily 06:00 | balance_snapshot, transaction |
| FI-030 | External bank intraday | In | External banks | camt.052 | Hourly | balance_snapshot, transaction |
| FI-031 | External bank BAI2 | In | External banks | BAI2 | Daily 06:30 | balance_snapshot, transaction |

**ACH (PEP+)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-032 | ACH origination file (client batches) | Out | PEP+ | NACHA | Release windows: 08:30, 12:30 (same-day), 14:45 (same-day), 17:00, 21:00 | payment, payment_batch |
| FI-033 | Origination acknowledgement | In | PEP+ | Fixed width | Within 15 min of each FI-032 | payment status |
| FI-034 | Returns to originators | In | PEP+ | NACHA | 06:00, 10:00, 14:00, 18:00 | payment (returned), transaction, alert |
| FI-035 | Notifications of change (NOC) | In | PEP+ | NACHA | 06:00, 14:00 | recipient account suggestions |
| FI-036 | Received ACH entries (RDFI posting detail) | In | PEP+ | NACHA | 06:00, 10:00, 14:00, 18:00 | transaction, ACH filter matching |
| FI-037 | ACH authorization rules out | Out | PEP+ | Fixed width | On approval + nightly full 22:00 | ach_auth_rule |
| FI-038 | ACH authorization rule ack | In | PEP+ | Fixed width | After FI-037 | ach_auth_rule sync status |
| FI-039 | ACH exceptions (unauthorised debits) | In | PEP+ | Fixed width | 07:30 | pp_exception (ACH) |
| FI-040 | ACH exception decisions | Out | PEP+ | Fixed width | 14:05 (after 2 PM cut-off) and on demand | pp_exception |
| FI-041 | ACH originator (company ID) master | In | PEP+ | Fixed width | Daily 02:00 | ach_company |
| FI-042 | ACH exposure limits | Out | PEP+ | Fixed width | Daily 06:00 + on change | limit_def |
| FI-043 | Prenote results | In | PEP+ | Fixed width | Daily 06:00 | recipient account status |
| FI-044 | ACH settlement totals | In | PEP+ | Fixed width | After each settlement window | reconciliation |
| FI-045 | Same-day ACH window summary | In | PEP+ | CSV | After each same-day window | reporting |
| FI-046 | IAT outbound | Out | PEP+ | NACHA (IAT) | With FI-032 windows | payment |
| FI-047 | Dishonoured / contested returns | In | PEP+ | NACHA | Daily 10:00 | payment, alert |
| FI-048 | ACH reversal file | Out | PEP+ | NACHA | On request within windows | payment (reversal) |
| FI-049 | ACH recipient sync | Out | PEP+ | Fixed width | Nightly 23:00 + on change | recipient |
| FI-050 | FedACH participant directory | In | Federal Reserve | Fixed width | Daily 04:00 | bank_directory |

**Wires (PayPlus) and instant**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-051 | Wire instructions | Out | PayPlus | pacs.008 / pain.001 | Real time (event) via TIBCO queue | payment |
| FI-052 | Wire status updates | In | PayPlus | pacs.002 | Real time | payment status |
| FI-053 | Wire completions (IMAD/OMAD) | In | PayPlus | XML | Real time | payment |
| FI-054 | Incoming wire advices | In | PayPlus | camt.054 | Real time | transaction, alert |
| FI-055 | PayPlus repair queue extract | In | PayPlus | CSV | Every 15 min | ops queue |
| FI-056 | Wire recall requests | Out | PayPlus | camt.056 | Event | payment |
| FI-057 | Wire recall responses | In | PayPlus | camt.029 | Event | payment |
| FI-058 | SWIFT gpi tracker updates | In | PayPlus | JSON | Every 10 min | payment (gpi) |
| FI-059 | Fedwire participant directory | In | Federal Reserve | Fixed width | Daily 04:00 | bank_directory |
| FI-060 | SWIFT BIC directory | In | SWIFT | CSV/XML | Monthly + weekly delta | bank_directory |
| FI-061 | Wire beneficiary sync | Out | PayPlus | XML | Nightly + on change | recipient |
| FI-062 | Wire fees | In | PayPlus | CSV | Daily 19:00 | fees |
| FI-063 | FX rates | In | FX desk | CSV | Every 60 s (dev: every 5 min) | fx_rate |
| FI-064 | FX deal confirmations | In | FX desk | XML | Event | fx_deal |
| FI-065 | RTP / FedNow transactions | In | Instant gateway | ISO 20022 | Real time | payment, transaction |
| FI-066 | RTP / FedNow participant directory | In | Networks | CSV | Daily | bank_directory |

**ARPS (positive pay and reconciliation)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-067 | ARPS exception items | In | ARPS | Fixed width | Business days 07:30 | pp_exception (check) |
| FI-068 | Exception decisions to ARPS | Out | ARPS | Fixed width | 14:00 cut-off batch + intraday trickle | pp_exception |
| FI-069 | Default decisions applied | In | ARPS | Fixed width | 14:15 | pp_exception |
| FI-070 | ARPS paid items | In | ARPS | Fixed width | Business days 06:30 | check status, presented_item |
| FI-071 | Portal check issues to ARPS | Out | ARPS | Fixed width | Every 30 min + 13:30 final | check_issue |
| FI-072 | Client issue files relayed to ARPS | Out | ARPS | Fixed width | On client upload | check_issue |
| FI-073 | Issue corrections and voids | Out | ARPS | Fixed width | Every 30 min | check_issue |
| FI-074 | ARPS issue file acknowledgement | In | ARPS | Fixed width | After FI-071/072 | check_issue status |
| FI-075 | ARPS full reconciliation | In | ARPS | Fixed width | Monthly per account cycle | report store |
| FI-076 | ARPS partial reconciliation | In | ARPS | Fixed width | Daily | report store |
| FI-077 | ARPS deposit reconciliation | In | ARPS | Fixed width | Daily | report store |
| FI-078 | Teller positive pay log | In | Branch system | CSV | Hourly | presented_item (teller) |
| FI-079 | Stop payments to DDA | Out | MF DDA | Fixed width | Every 15 min | stop_payment |
| FI-080 | Stop payment confirmations and hits | In | MF DDA | Fixed width | Every 15 min + EOD | stop_payment |
| FI-081 | Stale and void status updates | In | ARPS | Fixed width | Daily | check_issue |

**Images (Titan)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into |
|---|---|---|---|---|---|---|
| FI-082 | Paid check image index | In | Titan | Fixed width | Daily 07:00 | image_index |
| FI-083 | Deposited item image index | In | Titan | Fixed width | Daily 07:00 | image_index |
| FI-084 | Returned item image index | In | Titan | Fixed width | Daily 08:00 | image_index |
| FI-085 | RDC outbound cash letter index | Out | Titan | X9.37 index | Each RDC cut-off | rdc_deposit |
| FI-086 | Image retrieval audit log | Out | Titan | CSV | Daily | audit |

**Receivables and cards**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into |
|---|---|---|---|---|---|---|
| FI-087 | Wholesale lockbox deposits | In | Lockbox processor | BAI2 lockbox | 3 runs a day | lockbox_batch, lockbox_item |
| FI-088 | Lockbox remittance detail | In | Lockbox processor | Fixed width | With FI-087 | lockbox_item |
| FI-089 | Retail lockbox | In | Lockbox processor | Fixed width | Daily | lockbox_item |
| FI-090 | Lockbox image index | In | Lockbox processor | Fixed width | With FI-087 | image_index |
| FI-091 | RDC deposits | In | RDC platform | XML | Every 30 min | rdc_deposit |
| FI-092 | Virtual account mapping | In | MF DDA | CSV | Daily | virtual_account |
| FI-093 | Card transactions | In | Card processor | Fixed width | Daily 04:00 | card_transaction |
| FI-094 | Card accounts and limits | In | Card processor | Fixed width | Daily | card |
| FI-095 | Card statements | In | Card processor | PDF manifest + data | Monthly | document |

**Compliance and reference**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into |
|---|---|---|---|---|---|---|
| FI-096 | OFAC SDN list | In | List provider | XML | Daily + on publish | sanctions_list_entry |
| FI-097 | Other sanctions lists (EU, UN, UK) | In | List provider | XML | Daily | sanctions_list_entry |
| FI-098 | Internal watchlist / mule accounts | In | Enterprise fraud | CSV | Daily | watchlist_account |
| FI-099 | Screening results to compliance | Out | Compliance case system | JSON via TIBCO | Event | screening_hit |
| FI-100 | KYC refresh due | In | MF CIF | Fixed width | Weekly | service_request |
| FI-101 | Holiday calendars | In | Reference data | CSV | Monthly | holiday |
| FI-102 | Currency reference | In | Reference data | CSV | Monthly | reference_code |
| FI-103 | GL chart of accounts | In | GL | CSV | Weekly | reference_code |
| FI-104 | Branch and routing reference | In | MF | Fixed width | Weekly | reference_code |
| FI-126 | Bank personnel (HR directory) feed | In | HR directory | CSV | Daily 01:00 + intraday delta | personnel (SAM-95) |

**XAA**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-105 | XAA inbound feed (configurable) | In | XAA | Configurable (default fixed width) | Configurable | staging, mapped target |
| FI-106 | XAA outbound feed (configurable) | Out | XAA | Configurable | Configurable | configurable query |

**TIBCO publications (enterprise)**
| ID | Interface | Dir | Partner | Format | Frequency / window | Source |
|---|---|---|---|---|---|---|
| FI-107 | Payment status events | Out | TIBCO | JSON | Event | payment_event |
| FI-108 | Approved payments to GL journal | Out | TIBCO → GL | Fixed width | Hourly + EOD | payment |
| FI-109 | Fee and billing events | Out | TIBCO → Billing | Fixed width | EOD | fees, usage |
| FI-110 | User and entitlement changes to enterprise IAM | Out | TIBCO | JSON | Event | entitlement changes |
| FI-111 | Audit events to SIEM | Out | TIBCO | JSON | Near real time (1 min batches) | audit_event |
| FI-112 | Fraud scores and holds | Out | TIBCO → Enterprise fraud | JSON | Event | risk_assessment |
| FI-113 | Positive pay decisions | Out | TIBCO | JSON | Event | pp_exception |
| FI-114 | Statement manifest to print/e-delivery vendor | Out | TIBCO → Vendor | XML | Monthly BD2 | statement |
| FI-115 | Usage metrics to data warehouse | Out | TIBCO → DW | CSV | Nightly | semantic models |
| FI-116 | CRM case sync | Both | TIBCO ↔ Salesforce | JSON | Event | message_thread, service_request |
| FI-117 | Alert deliveries to notification hub | Out | TIBCO | JSON | Event | notification_delivery |
| FI-118 | Scheduled reports for bank internal teams | Out | TIBCO / SFTP | PDF, CSV | Per schedule | report_run |

**Client host-to-host**
| ID | Interface | Dir | Partner | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|
| FI-119 | Client NACHA upload | In | Clients | NACHA | On arrival | payment (via import profile) |
| FI-120 | Client pain.001 upload | In | Clients | pain.001 | On arrival | payment |
| FI-121 | Client CSV / fixed-width payment upload | In | Clients | Profile-driven | On arrival | payment |
| FI-122 | Client positive pay issue file | In | Clients | Profile-driven | On arrival | check_issue |
| FI-123 | Prior-day and current-day reporting to clients | Out | Clients | BAI2, MT940/942, camt.052/053/054 (per client choice) | Prior-day 06:30; intraday hourly | balance_snapshot, transaction |
| FI-124 | Payment status reports to clients | Out | Clients | pain.002, CSV | Event or hourly | payment |
| FI-125 | ACH returns/NOC, ARP reconciliation and lockbox files to clients | Out | Clients | NACHA, fixed width, CSV | Per schedule | returns, recon, lockbox |

### 5.8 Batch jobs (non-file)

| ID | Job | Schedule | Depends on |
|---|---|---|---|
| BJ-01 | End-of-day close (roll business date, prior-day snapshot) | Business days 20:00 | All intraday loads |
| BJ-02 | Intraday balance recompute | After each FI-002/FI-004 | — |
| BJ-03 | Interest accrual posting (simulator) | EOD | BJ-01 |
| BJ-04 | Sweep execution | EOD 19:00 | FI-021 |
| BJ-05 | Recurring payments and transfers generation | Daily 01:00 | — |
| BJ-06 | Scheduled payment release | Each rail window | Approvals |
| BJ-07 | Statement generation | Monthly BD1 + daily for ad hoc | FI-017, FI-001 |
| BJ-08 | Approval expiry at cut-off | Each rail cut-off | — |
| BJ-09 | Stale check flagging | Daily 02:00 | FI-070 |
| BJ-10 | ACH authorization rule expiry and 14-day warnings | Daily 00:30 | — |
| BJ-11 | Positive pay default decisions at 2 PM | Business days 14:00 | FI-067, FI-039 |
| BJ-12 | Report schedules runner | Every minute | — |
| BJ-13 | Entitlement recertification reminders and time-bound grant expiry | Daily 06:00 | — |
| BJ-14 | Retention purge and archive (beyond 7 years) | Weekly Sun 03:00 | — |
| BJ-15 | SQLite maintenance (ANALYZE, incremental VACUUM, backup) | Daily 03:30 | — |
| BJ-16 | Fraud model retrain | Weekly | — |
| BJ-17 | Payee re-screening after sanctions list update | After FI-096/097 | FI-096 |
| BJ-18 | Alert digests | Hourly / daily | — |
| BJ-19 | File SLA monitor (late/missing detection) | Every 5 min | — |
| BJ-20 | Prenote maturation (Prenote → Active) | Daily 06:30 | FI-043 |
| BJ-21 | ACH rule reconciliation portal vs PEP+ | Daily 23:30 | FI-038 |
| BJ-22 | Daily Treasury Brief generation (AGT-04) | After FI-001, FI-003, FI-005 | Those loads |

---

## 6. Fine-grained entitlements

**Overrides SPEC §6.2 and §6.3** (the three-layer model stays as the base and is extended here). SPEC ADM-* screens remain and gain the capabilities below.

### 6.1 Model

- **ENT-01 Layers.** Institution → Product catalogue → Class of Service → Holding company → Company → Role bundles and user groups → User grants (full table in Section 7.0). A user's effective rights are the intersection of what the products and the company's CoS allow, what the bank enrolled for the company, any holding-company policy, what the company admin granted, and what any condition allows at the moment of the request.
- **ENT-02 Resource tree.** `Module → Feature → Function → Action`, plus **data scope** and **field scope**:
  - Data scope: legal entity, account, account group, book, recipient, recipient group, template, template group, SEC code, currency, country, rail sub-type, report ID, dashboard, interface (bank), client list or segment (bank).
  - Field scope: per sensitive field class, the right to **see masked**, **see full**, or **edit**. Field classes: account number, routing/IBAN, tax ID / SSN, recipient account, recipient address, card number, user contact details, check image, addenda content.
- **ENT-03 Permission codes** follow `module.feature.function.action`, e.g. `payments.ach.tax.initiate`, `payments.ach.ccd.approve`, `payments.wire.international.release`, `transfers.one_to_many.initiate`, `fraud.arps.exception.decide`, `fraud.ach_auth_rule.approve`, `reports.R-PAY-02.view`, `fileops.interface.FI-032.rerun`, `sam.account_research.unmask`.
- **ENT-04 Actions:** `view`, `view_masked`, `view_full`, `create`, `edit`, `edit_own`, `delete`, `delete_own`, `submit`, `approve`, `release`, `cancel`, `reverse`, `recall`, `decide`, `import`, `export`, `print`, `schedule`, `manage`, `grant` (delegated admin). `approve_own` exists only as an explicit, off-by-default company setting.
- **ENT-05 Grant shape:** `{subject (user | role | group), permission, effect (allow | deny), data_scope, field_scope, conditions, valid_from, valid_to, granted_by, approved_by, reason}`.
- **ENT-06 Explicit deny** always wins over allow. Example: a Treasury Manager role allows all wires, but a user-level deny blocks international wires to one country.
- **ENT-07 Conditions** attached to any grant:
  - Amount limits: per item, per batch, daily, weekly, monthly, and counts per day; by currency and in base currency.
  - Time windows and days (e.g. Mon–Fri 07:00–19:00 bank time).
  - Network: IP allow-list ranges.
  - Device: trusted devices only.
  - Authentication strength: requires passkey or hardware token (not TOTP) for this action.
  - Template-only: may initiate only from approved templates.
  - Recipient-list-only: may pay only recipients in named groups; approved recipients only.
  - Account-pair restriction for transfers (from these accounts to these accounts).
  - Max items per batch or import.
  - Business-day-only, before-cut-off-only.
- **ENT-08 Obligations** returned with an allow: step-up MFA, dual control (needs approval), mask fields, add watermark on exports, record reason.

### 6.2 Permission tree (seed as `backend/app/entitlements/permissions.yaml`)

Every leaf gets the actions that apply to it. Approx. 450 permission codes in total.

| Module | Features → functions |
|---|---|
| dashboard | personal, shared, treasury_monitor, widgets.<each widget type>, ai_designer |
| accounts | overview, detail, balances.<each balance type group>, groups, books, nicknames, verification_letter, multi_bank, account_numbers (field) |
| transactions | search, current_day, prior_day, saved_searches, tags_notes, reconciliation, images, disputes, export |
| transfers | single, loan, one_to_many, many_to_one, many_to_many, cross_entity, cross_currency, recurring, templates, import, import_history |
| payments.ach | ccd, ccd_plus, ctx, ppd, ppd_plus, payroll, tax.federal, tax.state, tax.local, child_support, iat, web_debit, tel_debit, ccd_debit, prenote, reversal, same_day, addenda |
| payments.wire | domestic, international.usd, international.fx, book, tax, recall, intermediary, fx_quote |
| payments.instant | rtp, fednow, rfp_send, rfp_receive |
| payments.common | single_entry, templates, template_groups, multi_template, batch, import.<each import profile type>, recurring, payment_center, same_day_modify, edit_own_until_approved, calendar, fees_view |
| approvals | inbox, bulk_approve, rules.manage, rules.simulate, delegation |
| recipients | master_recipient, accounts.ach, accounts.wire, review, prenote, hold, preferred_banks, bank_search, import, export, groups |
| fraud | center, arps.exception (check), ach.exception, teller, issues.single, issues.bulk, issues.void, issues.import, ach_auth_rule, stops.single, stops.multiple, stops.range, stops.ach, research, image_search, cases, report_fraud, security_score |
| checks | inquiry, research (lookback controlled by SAM), images, cda |
| liquidity | cash_position, sweeps, forecast, pooling, investment, fx |
| receivables | lockbox, rdc, incoming, virtual_accounts, matching, collections, rfp |
| loans | view, drawdown, payment, statements, covenants, letters_of_credit |
| cards | view, issue, limits, suspend, virtual_card, transactions |
| reports | catalog.<each report ID>, designer, schedule, burst, export, ai_analyst |
| files | file_services, upload.<type>, download, import_profiles.manage, import_profiles.public, export_profiles.manage |
| alerts | subscriptions, contact_points, mandatory.manage, center |
| messages | threads, service_requests.<each type>, call_requests, bulletins |
| admin | users, roles, entitlements, limits, approval_rules, company_settings, pending_changes, audit, api_clients, webhooks, recertification, transfer_controls |
| ai | assistant, report_analyst, dashboard_designer, brief, agents.<agent id> |
| sam.* (bank) | home, activity, holding_companies, companies, users, account_research (incl. cross_company, unmask), products, class_of_service, transaction_codes (types, mappings, groups, payment_types), banks, operations (processing_day, cutoffs, queues, exceptions, investigations, eod_checklist, reconciliation, incidents, adjustments), fraud_ops, fraud_compliance, fileops, support, entitlements, personnel, configuration (parameters, change_sets, freeze, promotion), audit, reports, queries, system (jobs, endpoints, keys, security_policy, logs, data, maintenance, cache), content, agents. Staff roles in 6.6 |

### 6.3 Evaluation engine

- **ENT-09** `can(subject, permission, resource, context) -> Decision` where Decision = `{allowed, effect_source (grant ids), denied_by, obligations, remaining_limits, explanation}`.
- **ENT-10** Compiled per session into an in-memory index (permission → grants with scopes and conditions), cached with a version stamp and invalidated on any entitlement change event. Target: under 1 ms per check, under 20 ms for a 500-account scope expansion.
- **ENT-11** Data scope is pushed down into queries (the repository layer receives the allowed account/entity/recipient ID sets or a scope predicate), so lists, reports and exports never filter after fetching.
- **ENT-12** `GET /me/capabilities` returns a compact capability map for the UI (permissions with scope summaries and limits). Frontend helpers: `<Can perm="payments.ach.tax.initiate" account={id}>`, `useCan()`. The backend remains the authority.
- **ENT-13 Explain:** for any user, permission and resource, show why access is allowed or denied (which grant, which condition, which deny). Available to client admins (their company) and SAM staff.
- **ENT-14 Simulate:** before saving a change, show the effective difference ("Priya gains: payments.ach.tax.initiate on 12 accounts, limit $250k/day. Loses: nothing.").
- **ENT-15 Reverse lookup:** "Who can do X on account Y?" lists users with the path that grants it.

### 6.4 Separation of duties and governance

- **ENT-16 SoD rules** (seed 25 rules in `sod_rules.yaml`), each with severity (block | warn) and scope. Examples:
  - Create/edit recipient bank details + approve payments to recipients.
  - Initiate + approve the same payment type without a second approver.
  - Grant entitlements + hold payment approval rights (company admin who is also an approver needs a second admin for own changes).
  - Manage ACH authorization rules + decide ACH exceptions.
  - Upload issue files + decide check exceptions.
  - Bank side: FileOps config maker + checker on the same change; unmask data + approve own research case.
  Checked at assignment time (block or warn with justification) and nightly across all users (R-ADM-11).
- **ENT-17 Dual administration** (SPEC ADM-08) applies to all grants, denies, conditions, roles and SoD overrides, with before/after diff and the simulate result attached.
- **ENT-18 Time-bound grants** (valid_from/valid_to) and **delegations** expire on their own (BJ-13).
- **ENT-19 Recertification campaigns:** quarterly (configurable) per company: each user's access listed with last-used dates; admin certifies or revokes per line; un-actioned items escalate to the bank. Results feed R-ADM-12. AGT-20 pre-marks risky lines.
- **ENT-20 Usage tracking:** last-used timestamp per permission per user, so dormant rights can be found and removed.
- **ENT-21 Entitlement templates:** company and bank-level templates by job role (AP Clerk, Payroll Manager, Treasury Analyst, Controller, Auditor, Fraud Center Operator, Client Super Admin) for one-click user setup.
- **ENT-22 Bulk administration:** CSV import/export of grants; clone user; compare two users side by side; apply a template to many users.

### 6.5 Admin UX (client and bank)

- **ENT-23** Entitlement editor with three views: by **user** (tree of permissions with scopes and limits), by **role**, and by **resource** (pick an account or report and see who has what).
- **ENT-24** Tree with tri-state checkboxes, search, "only show granted", inline limit and condition editors, and badges for inherited vs direct vs denied.
- **ENT-25** Change basket: edits collect in a basket with the simulate result and SoD check before submitting for approval.

### 6.6 Delegated administration and bank roles

- **ENT-26 Admin levels:** Bank Super Admin → Bank Admin (scoped by segment/region/client list) → Client Super Admin → Client Admin (scoped to entities/accounts) → User. Each level can grant only within its own rights and scope, and only permissions marked `grantable`.
- **ENT-27 SAM staff roles** (seed): SAM Super Admin, Client Services Admin, Client Onboarding, Help Desk Tier 1 (view, reset, unlock), Help Desk Tier 2 (adds impersonation), Payment Ops Analyst, ACH Ops, Wire Ops, Positive Pay Ops, Fraud Analyst, Compliance Officer, Account Researcher (read-only research), FileOps Operator (monitor, rerun, repair), FileOps Config Admin (maker), FileOps Config Approver (checker), Report Admin, Content Editor, Product Manager (products, pricing), CoS Administrator, Transaction Code Administrator, Operations Supervisor (processing day, cut-offs, EOD sign-off, incidents), Personnel Administrator, Relationship Manager (read and service own portfolio), Configuration Manager (maker), Configuration Approver (checker), System Administrator (system management), Platform Admin, Auditor (read-only everything incl. audit).
- **ENT-28 Bank data access controls:** bank staff see client data only for clients in their scope. Unmasking sensitive fields or opening another client's account in research requires a reason (and a case number for some roles), is time-limited (30 min), and is logged to R-SAM-19.
- **ENT-29 Break-glass:** a Platform Admin can enable an emergency role for 2 hours with two-person approval; everything done under it is flagged for review.

---

## 7. SAM portal (bank administration)

**Replaces SPEC §7.22 Back Office.** All BO-01..BO-22 requirements move into the SAM portal under the modules below and keep their IDs for traceability. The portal lives at `/sam`, with its own login (simulated staff SSO + MFA), its own navigation, and the same design system with a slate header bar so staff always know which portal they are in.

**SAM navigation (grouped):**
- **Overview:** Home · Activity
- **Customers:** Holding Companies · Companies · Users · Account Research
- **Catalogue:** Products · Class of Service · Transaction Types & Groups · Banks
- **Operations:** Operations · Fraud Center Ops · Fraud & Compliance · FileOps · Support Desk
- **Governance:** Entitlements · Personnel · Configuration · Audit · Reports & Queries
- **Platform:** System · Content & Comms · Agents

### 7.0 How the admin layers fit together

**Overrides SPEC §6.1 and ENT-01.** A user's effective rights and every company setting resolve through these layers, top to bottom. Each layer can only narrow what the layer above allows, except where a layer above explicitly marks a value as "overridable upward" (for example a CoS maximum limit that a company may raise with bank credit approval).

| Layer | Owned by | Decides |
|---|---|---|
| 1. Institution (bank/brand) | SAM Banks | Calendars, cut-offs, branding, routing numbers, global limits |
| 2. Product catalogue | SAM Products | Which products and features exist, their parameters and allowed ranges, dependencies, fees |
| 3. Class of Service (CoS) | SAM Class of Service | The product bundle, default limits, settings, roles and fee plan for a type of customer |
| 4. Holding company | SAM Holding Companies | Shared admins, aggregate limits and policies across its companies |
| 5. Company | SAM Companies (bank) and client admins | Products enrolled, accounts linked, company overrides within CoS bounds |
| 6. Roles and user groups | Client admins | Permission bundles inside what the company has |
| 7. User grants | Client admins | Final per-user rights, scopes, limits and conditions (Section 6) |

The engine in Section 6.3 evaluates all seven layers. ENT-13 "explain" shows which layer allowed or blocked an action.

---

### 7.1 Home (command centre)
- **SAM-01** Live tiles: logged-in users now, payment volume and value today vs same day last week by rail, files expected/arrived/late/failed (links to the FileOps today board), positive pay decisions outstanding with the 2 PM countdown and % decided by company, fraud holds, sanctions hits, CRM cases by SLA state, open incidents, processing day status, system health, agent proposals awaiting review.
- **SAM-02** Personal work queue for the logged-in staff member across all modules (assigned cases, repairs, approvals waiting on them as checker, enrollment tasks, EOD checklist items).

### 7.2 Activity monitoring
- **SAM-21 Live activity feed:** logins, payment submissions/approvals/releases, admin changes, file uploads, exports, impersonations, with filters by company, holding company, user, action type, risk, amount.
- **SAM-22 Activity analytics:** heatmap by hour and day, per-company activity profile vs its norm, unusual admin activity (many grants in a short time, an entitlement change right before a large payment), export.
- **SAM-23 Staff activity:** the same for bank staff, including research and unmask events (links to Personnel).

---

### 7.3 Holding companies

A holding company is the top-level customer relationship that owns several companies (subsidiaries, affiliates, franchises, divisions). **Overrides SPEC §6.1 `parent_company_id`:** company hierarchy now hangs off a `holding_company` record, and a holding company can have nested levels.

- **SAM-40 Holding company record:** name, holding company ID, CIF of the parent, country, segment, relationship manager and treasury officer (from Personnel), risk rating, KYC status of the parent, default CoS for new member companies, status (active, suspended, closed), notes, documents.
- **SAM-41 Structure:** tree of member companies with unlimited depth (holding → sub-holding → company). Drag a company to a new position with approval; the move shows the impact on shared admins, limits and billing before submit. A company belongs to at most one holding company.
- **SAM-42 Holding company administrators:** users who can administer all or chosen member companies from one login: create users in any member company, apply entitlement templates across companies, view consolidated audit. Their scope is a list of member companies; ENT-26 rules apply.
- **SAM-43 Cross-company users:** one login with access to several member companies (company switcher in the client portal, SPEC §5.2). Rights are granted per company; the user picks the company context, or uses consolidated screens where allowed.
- **SAM-44 Consolidated views and reporting:** balances, transactions, payments, positive pay and fees across all member companies (with per-company rights still applied). Consolidated dashboard template for holding-company treasurers.
- **SAM-45 Aggregate limits:** limits at holding-company level that cap the total of all member companies (for example ACH credit exposure $50M across the group, daily wire $100M). Checked together with company and user limits.
- **SAM-46 Intercompany transfers:** allow transfers between accounts of different member companies (off by default) with its own approval rule and entitlement `transfers.cross_company.*`.
- **SAM-47 Shared policies:** policies set once at holding level and inherited by members unless overridden (dual admin required, MFA methods, IP allow-list, payee cool-off hours, positive pay default decision, transfer controls from NOTE-11).
- **SAM-48 Billing rollup:** consolidated account analysis across members, with a chosen charge account and per-company breakdown.
- **SAM-49 Holding company 360:** members, accounts count and balances, products in use, users, limits and usage, open cases, fraud history, fees, recent activity.

### 7.4 Companies

**Extends and replaces the earlier "Clients" module (SAM-08..13).** A company is the customer entity that enrolls in products and has users.

- **SAM-08 Company search** by name, DBA, company ID, CIF, account number, ACH company ID, tax ID (last 4), user ID, email, phone, recipient account last 4, holding company.
- **SAM-09 Company 360:** profile, holding company and position in its tree, institution, CoS, products and features enrolled (and at which accounts), accounts with balances, limits and usage, ACH company IDs, users and admins, recent activity, open cases, fraud score history, file interfaces used, fees, documents, notes, relationship team.
- **SAM-50 Company profile fields:** legal name, DBA, company ID (portal), CIF, tax ID (masked), legal entities (SPEC §6.1), addresses, phone, website, industry (NAICS), segment, region, branch of record, relationship manager, treasury officer, ops contact (from Personnel), risk rating, KYC status and next review date, time zone, base currency, fiscal year start.
- **SAM-51 Status lifecycle:** Prospect → Onboarding → Active → Suspended (blocks money movement, keeps reporting) → Dormant (no logins for N days) → Closed (read-only, retention applies). Reactivate from Suspended or Dormant. Each change needs a reason and approval.
- **SAM-10 Onboarding wizard** (BO-01) with KYC document upload and extraction (AGT-19), CoS selection, product enrollment (SAM-56), accounts linking, company limits, ACH company IDs, positive pay setup (accounts, default decisions, ARPS enrollment), host-to-host setup (formats per FI-119..125), initial admins. Saves as a draft that several staff can work on; activation needs a checker.
- **SAM-52 Accounts linking:** add or remove accounts from the company's CIF relationships (FI-020) or by account number; set per account which products apply (positive pay on this account, sweeps on that one); set account nicknames and account-level limits; block reporting of an account for the company.
- **SAM-12 ACH company IDs:** maintain originator IDs, names, SEC codes allowed, exposure limits, settlement days, pre-funding, offset accounts; synced to PEP+ (FI-041/042).
- **SAM-53 Company overrides:** change a company setting or limit within the bounds its CoS allows. The screen shows the CoS default, the bound, and the override side by side. Overrides above the CoS bound need credit/risk approval (for ACH and wire exposure).
- **SAM-54 Agreements and documents:** service agreements, product addenda and signatures with version and effective date; product enrollment can require a signed agreement version (SAM-56).
- **SAM-11 Feature flags per company** (pilot features), with effective dates.
- **SAM-13 Lifecycle tools:** clone a company as a template for a new one (copies CoS, products, settings, roles; no users or accounts), merge two companies, split a company, close with data retention.
- **SAM-55 Bulk company operations:** import companies from CSV (for migrations), bulk change CoS, bulk enroll a product, bulk update relationship manager. All show an impact preview and go through maker-checker.

### 7.5 Users (client users)
- **SAM-14 Cross-company user search** and user 360: profile, companies, roles and grants (with ENT-13 explain), devices, sessions, login history, alerts, recent actions.
- **SAM-15 Actions:** lock/unlock, reset password, reset MFA, issue/replace/revoke hardware token, resend invitation, kill sessions, force password change, impersonate read-only (SPEC AUTH-09). All audited; some need a reason or a case number.

### 7.6 Account Research
- **SAM-16 Research workbench.** Pick any account (search by number, company, CIF) and see, on tabs: balances (current, prior, history to 7 years, all balance types), transactions with the full SPEC TXN-11 filter set, check images (Titan), payments and transfers touching the account, ACH entries received and originated, positive pay issues/exceptions/decisions, stops, ACH authorization rules, holds and float, sweeps, statements, users with authority, alerts, notes, file runs that touched it.
- **SAM-17 Cross-company search:** find an item anywhere by ACH trace number, IMAD/OMAD, UETR, end-to-end ID, check number + amount, file ID, payment reference. Requires `sam.account_research.cross_company` and a reason.
- **SAM-18 Payment trace:** end-to-end lifecycle of one payment across portal events, approvals, FileOps runs (which file, which record), PEP+/PayPlus messages, acks, settlement and returns, with timestamps on one timeline.
- **SAM-19 Research cases:** open a case, pin findings (rows, images, timelines), add notes, link a CRM case, export an evidence pack (PDF + CSV), close with outcome. Feeds R-SAM-34.
- **SAM-20 Research agent (AGT-17):** "Why did ACME's operating account drop $2.3M on 3 March?" → the agent builds a research trail and pins findings to the case for the researcher to confirm.

---

### 7.7 Products

The bank's catalogue of treasury products and their features. **Extends SPEC §6.2 company services.** A product, once enrolled, switches on a permission sub-tree in Section 6.2.

- **SAM-56 Product catalogue.** Seed in `backend/app/sam/products.yaml`:

| Code | Product | Main features (each a toggle) |
|---|---|---|
| IR | Information Reporting | Current day, prior day, balance history, transaction search, images, statements, multi-bank, BAI/MT/camt exports |
| XFER | Book Transfers | Single, loan, 1-M, M-1, recurring, cross-currency, intercompany, import |
| ACHO | ACH Origination | CCD/CTX/PPD credits, debits, payroll, tax, child support, IAT, same-day, prenotes, reversals, import |
| ACHPP | ACH Positive Pay / Debit Block | Block all, authorization rules, exceptions, PEP+ sync |
| CHKPP | Check Positive Pay | Issue maintenance, exceptions, payee positive pay, reverse positive pay, teller positive pay, ARPS reconciliation |
| STOP | Stop Payments | Single, multiple, range, ACH stop |
| WIRED | Domestic Wires | Free-form, template, import, drawdown view |
| WIREI | International Wires | USD, FX, forwards, intermediary, gpi tracking |
| INST | Instant Payments | RTP, FedNow, RfP send/receive |
| LBX | Lockbox | Wholesale, retail, exceptions, images |
| RDC | Remote Deposit Capture | Scanner, mobile, limits |
| SWP | Sweeps and Liquidity | ZBA, target, investment, loan sweep, cash position, forecast |
| LOAN | Online Loan Services | Drawdowns, payments, statements |
| CARD | Commercial Cards | Programme view, issue, limits, virtual cards |
| VA | Virtual Accounts | Collections, reconciliation |
| H2H | Host-to-Host File Exchange | Upload and download formats per FI-119..125 |
| API | Open API and Webhooks | Scopes, rate limits |
| ALERT | Alerts | Email, SMS, push, voice, webhook |
| RPT | Advanced Reporting | Report designer, scheduling, bursting |
| AI | AI Services | Assistant, Report Analyst, Dashboard Designer, Daily Brief, Positive Pay Triage |

- **SAM-57 Product definition:** code, name, customer-facing name and description, category, product owner (Personnel), lifecycle state (Draft, Pilot, Active, Retiring, Retired) with effective dates, level (company-level or account-level), features list, help and academy links, icon.
- **SAM-58 Dependencies and conflicts:** requires (ACHPP requires IR; WIREI requires WIRED; same-day ACH feature requires ACHO), conflicts (reverse positive pay and standard positive pay on the same account), and recommended bundles. Enrollment checks these and explains any block.
- **SAM-59 Eligibility rules:** segments allowed, account types allowed (e.g. CHKPP only on checking and CDA), countries, minimum KYC status, credit approval required (ACHO, WIREI, INST exposure), signed agreement version required.
- **SAM-60 Product parameters:** typed parameters with default, allowed range and who may change them (bank only, company admin within range). Examples: positive pay default decision and cut-off, stale-dated days, stop payment duration, ACH settlement days, same-day ACH limit, wire per-item maximum, RDC daily deposit limit, image lookback years, research lookback days, report retention.
- **SAM-61 Pricing link:** fee codes per product and feature (monthly maintenance, per item, per file, per exception, per image, per SMS), tiered pricing, waivers and promotional periods; fee codes feed account analysis (FI-109).
- **SAM-62 Product versions:** changes to features or parameters create a new product version with an effective date; companies move to the new version on that date unless pinned.
- **SAM-63 Enrollment workflow:** request (by bank staff or client service request) → eligibility and dependency check → credit/risk approval where required → setup tasks (for example: create ARPS account, sync ACH company ID to PEP+, set up H2H folders) assigned to teams with SLAs → activation by a checker → welcome alert and academy course assigned to company admins. Un-enrollment follows the reverse with data retention rules.
- **SAM-64 Pilot programmes:** enable a Pilot product for a named list of companies; collect feedback; promote to Active.
- **SAM-65 Product usage:** per product: companies enrolled, active users, volumes, revenue, errors and support cases (R-SAM-36).

### 7.8 Class of Service (CoS)

A Class of Service is a named package assigned to a company. It sets which products and features the company can have, the default and maximum limits, default settings, default roles, the fee plan and the security policy. It lets the bank set up hundreds of similar companies the same way and change them together.

- **SAM-66 CoS catalogue** (seed): Small Business Basic, Small Business Plus, Commercial Standard, Commercial Premium, Corporate Enterprise, Public Sector / Government, Healthcare Receivables, Correspondent Banking, Non-profit, Internal Test.
- **SAM-67 CoS definition**, organised in tabs:
  - **Products and features:** included (on by default), available (company may enroll), excluded.
  - **Limits:** default and maximum per rail, sub-type and period (company, and default per user), ACH exposure, same-day ACH, wires, RTP/FedNow, transfers, RDC.
  - **Settings:** dual administration, initiator-cannot-approve, approval model (fixed or variable, SPEC APPR-01/02) and default rules, payee cool-off hours, positive pay default decision, transfer controls (NOTE-11), session policy, allowed MFA methods, IP allow-list requirement.
  - **Roles and templates:** default client roles and entitlement templates (ENT-21) created for new companies.
  - **Alerts:** mandatory alerts and default subscriptions.
  - **Reports and dashboards:** report catalogue entries available; default dashboards per role.
  - **Fee plan:** price list from SAM-61 with CoS-level discounts.
  - **File formats:** H2H formats offered.
  - **AI services:** which agents are enabled.
- **SAM-68 Assignment:** each company has one CoS. Optional **account-level CoS** for account packages (for example an "Escrow account package" that turns off payments on escrow accounts).
- **SAM-69 Inheritance and overrides:** company values inherit from the CoS unless overridden (SAM-53). The company screen shows each value's source: Product default, CoS, Holding company, Company override.
- **SAM-70 Change propagation:** editing a CoS creates a new version with an effective date. Before submit, an impact preview lists affected companies and users, what each gains or loses, overrides that conflict with the new bounds, and how conflicts will be handled (keep override, clamp to new bound, or flag for review). Changes go through maker-checker; high-impact changes (more than N companies or any limit decrease) need two checkers.
- **SAM-71 Compare and clone:** compare two CoS side by side with differences highlighted; clone a CoS as a starting point.
- **SAM-72 Bulk migration:** move a set of companies from one CoS to another with the same impact preview, scheduled for a date, with a rollback option until the next business day.
- **SAM-73 CoS reporting:** companies per CoS, overrides per company and how far they deviate from the CoS (R-SAM-37).

### 7.9 Transaction types and transaction groups

The master tables that decide how every transaction is coded, described, grouped and filtered across reporting, exports, alerts and cash position.

- **SAM-74 Transaction type master.** One row per transaction type with:
  - Host code(s) from each source system (mainframe DDA, savings, loans, CD, PEP+, PayPlus, ARPS, lockbox, card)
  - BAI2 type code and BAI2 description (seed the full BAI2 code list, including balance/status codes, summary codes and detail codes)
  - ISO 20022 bank transaction code (domain / family / sub-family) for camt.052/053/054 output
  - SWIFT MT940 transaction type identification code
  - Debit/credit, rail, related payment type (link to the PAY-23 tree)
  - Level: balance code, summary code, or detail code
  - Customer description (per institution and language) and an internal description
  - Visible to customers yes/no, default float/availability days, include in cash position as expected receipt/disbursement yes/no
  - Effective dates and status
- **SAM-75 Code mapping rules:** map host codes to the master type, with conditions when one host code splits by context (for example host code 301 + description prefix "RTN" → returned deposit). Mapping rules are versioned and tested against sample files before activation.
- **SAM-76 Unmapped code queue:** when FileOps meets a host code with no mapping (FI-001 to FI-031 and others), the record loads with type "Unclassified" and the code goes to a queue with sample transactions. Staff map it (AGT-27 suggests a mapping) and choose whether to reclassify past transactions.
- **SAM-77 Transaction groups:** user-facing categories built from types, with a hierarchy. Seed groups: Deposits, ACH Credits, ACH Debits, Wire In, Wire Out, Instant In, Instant Out, Checks Paid, Checks Deposited, Returns and Chargebacks, Lockbox, RDC, Book Transfers, Sweeps and ZBA, Loan Activity, Card Settlement, Interest, Fees and Service Charges, FX, Adjustments, Investments, Miscellaneous. A type can sit in several groups (for example "ACH Returns" sits in both ACH Debits and Returns).
- **SAM-78 Where groups are used:** transaction filters (SPEC TXN-11 "code group"), report grouping and exports ("export by transaction group" from the original notes), alert rules ("alert me on any Wire In over $100k"), dashboards, cash position categories, client ERP export mappings. Institutions can have their own group sets; companies can create private groups on top (client portal), which never change the bank's master.
- **SAM-79 Payment types administration:** maintain the PAY-23 rail → type → sub-type tree, SEC code table, addenda types, ACH return reason codes, NOC codes, ISO reason codes and purpose codes, including which sub-types each product enables.
- **SAM-80 Change control:** edits to types, mappings and groups are maker-checker with impact preview (which reports, alerts, exports and saved searches use the type or group) and effective dates.
- **SAM-81 Code table import/export:** CSV import and export of all tables for bulk maintenance and audit.

### 7.10 Banks
- **SAM-03 Bank institutions (tenants/brands).** Add and maintain the bank's own institutions, affiliates or brands served by the platform: legal name, brand name, logo, colours, routing numbers, BICs, time zone, base currency, calendars, cut-offs, support contacts, login page text. A company belongs to one institution.
- **SAM-04 Correspondent and external banks.** Add a bank used for multi-bank reporting or correspondent wires: name, BIC/ABA, country, relationship type, reporting format (MT940/942, camt, BAI2), channel and file interface link (FI-027..031), contacts, status.
- **SAM-05 Bank directory management.** View FedACH, Fedwire, SWIFT and RTP/FedNow directories loaded by FileOps; search; add manual overrides (e.g. a new routing number not yet in the file); **block** a routing number or BIC platform-wide (with reason) so no company can add it; mark banks as high-risk.
- **SAM-06 Preferred bank list templates.** Bank-curated starter lists that companies can copy into their own preferred bank list (NOTE-31).
- **SAM-07 Bank-level settings:** cut-offs per rail and product, positive pay decision cut-off (default 14:00), research lookback (default 7 years, per segment), stop payment durations and fees, prenote waiting period, holiday calendar overrides, global limits. All maker-checker.

---

### 7.11 Operations

**Extends SAM-24..26.** Everything bank operations staff need to run the processing day.

- **SAM-82 Processing day control:** current business date per institution, day status (Open, Cut-off in progress, EOD running, Closed), manual EOD start with pre-checks, holiday override for an unplanned closure (moves value dates and notifies companies), date roll history.
- **SAM-83 Cut-off console:** every rail and product with its cut-off, current state (open, warning, closed), items still pending before cut-off by company and value. Actions: extend cut-off for all or for one company (SAM-25), close early (with notice), reopen (with approval).
- **SAM-25 Cut-off extensions:** grant a company a one-off extension for a rail with a reason, a new time and approval within the staff member's limits (SAM-97); the company sees the new cut-off at once; all extensions show in R-SAM-23.
- **SAM-24 Payment ops queues** (BO-05..08): ACH release window control (hold or release a window), wire release queue, PayPlus repair items (FI-055), returns/NOC processing, recall tracking.
- **SAM-84 Exception processing:** payments held for funds, limit and exposure overrides requested by companies (bank approves or declines with reason), duplicate-file holds, sanctions and fraud holds (links to Fraud & Compliance), expired approvals.
- **SAM-26 Fraud Center ops:** decision progress per company before 2 PM, call list for companies with large undecided exceptions, apply defaults, ARPS file status (FI-067..077), ACH rule sync differences (BJ-21).
- **SAM-85 Stop payment and check ops:** host rejects of stops (FI-080), stop hits, check research requests from companies, image retrieval issues.
- **SAM-86 Investigations:** wire traces and recalls, ACH return/reversal requests, claims of unauthorised debits; each investigation has a type, SLA, assignee, company link, timeline and outcome.
- **SAM-87 Queue management:** all ops queues in one place with counts, ageing, SLA state, assignment rules (round robin, by skill, by company portfolio from Personnel), bulk reassign, workload per staff member.
- **SAM-88 End-of-day checklist:** a configurable checklist per institution (all ACH windows sent and acked, ARPS decisions sent, wire queue empty or carried over, prior-day BAI expected tomorrow scheduled, reconciliations balanced, open incidents reviewed). Items auto-tick from system signals where possible; the rest need a sign-off by name. History kept (R-SAM-41).
- **SAM-89 Operational reconciliation:** daily totals portal vs PEP+ vs PayPlus vs ARPS vs GL (FI-108) by rail, with breaks listed and assigned.
- **SAM-90 Incident management:** declare an incident (affected products, institutions, companies), set severity, post a status banner in the client portal and a status page entry, timeline of updates, client notifications (alerts), close with a post-incident report. Links to FileOps runs and jobs involved.
- **SAM-91 Shift handover log:** notes per shift and team, open items carried over, acknowledged by the next shift.
- **SAM-92 Bank adjustments (simulator):** post a correcting debit or credit to a company account with reason and dual control; appears with its own transaction type.
- **SAM-93 Operations dashboard:** volumes vs forecast by hour, queue depths, SLA breaches, STP rates, cut-off performance, incidents.

### 7.12 Fraud and compliance
- **SAM-27** BO-10..15, plus AGT-15 and AGT-16 copilots and the recipient bank-change watch (R-SAM-32).

### 7.13 FileOps
- **SAM-28** The FileOps console from Section 5.6.

### 7.14 Support desk
- **SAM-36** CRM queue (BO-16), call log, company contact history, canned responses, knowledge base, AGT-18 drafted replies awaiting approval.

---

### 7.15 Entitlements
- **SAM-32** Section 6 admin for any company (within staff scope) and for bank staff, including the SoD dashboard, recertification campaign management and bank-level entitlement templates.

### 7.16 Personnel (bank staff management)

Bank employees who use SAM, and the people assigned to customers.

- **SAM-94 Personnel record:** employee ID, name, title, department, team, region, branch, manager, email, phone, employment status (Active, On leave, Terminated), start date, end date, SSO identity link.
- **SAM-95 Directory sync:** personnel records and status come from the bank HR directory feed (FI-126, simulated). A termination date in the feed revokes SAM access at end of that day and reassigns open work items to the manager's team.
- **SAM-96 Joiner, mover, leaver workflows:** joiner gets roles from a job-profile template (ENT-27 roles + scope) after manager and security approval; mover triggers a review of roles that no longer fit; leaver revokes everything and records who received reassigned work.
- **SAM-97 Staff roles, scopes and approval limits:** roles from ENT-27 with scope (institutions, segments, regions, holding companies, company lists). Approval limits per staff member (for example a Wire Ops analyst can release wires up to $5M; above needs a supervisor), limits for overrides (cut-off extensions, limit exceedances) and for bank adjustments.
- **SAM-98 Relationship assignments:** assign relationship managers, treasury officers, implementation managers and service reps to holding companies and companies; portfolio view per staff member; bulk reassignment when someone leaves or a portfolio moves.
- **SAM-99 Teams and coverage:** teams (ACH Ops, Wire Ops, Positive Pay Ops, Client Services, FileOps, Fraud, Compliance), membership, shift calendars and coverage rules (for example at least two Positive Pay Ops staff on shift between 11:00 and 14:30), out-of-office with delegate, skills used for queue routing (SAM-87).
- **SAM-100 Training and certification:** a role can require completed academy courses or attestations (for example "Wire release procedures" before the wire release role is active); expiry dates and reminders.
- **SAM-101 Staff access reviews:** quarterly recertification of staff roles by managers (reuses ENT-19), with dormant-access detection.
- **SAM-102 Staff directory:** searchable directory of bank contacts shown (where allowed) to companies as "your service team".

### 7.17 Configuration

**Extends SAM-33/34 and FOPS-29.** One place to manage, review and promote every setting that changes how the platform behaves.

- **SAM-33 Configuration areas:** institution settings, products, CoS, transaction types and groups, cut-offs and calendars, fee schedules, limits defaults, alert catalogue, report catalogue, dashboard templates, system import/export profiles (the NACHA default and bank templates), message templates (email, SMS, push, letters), validation rules (for example wire field rules by destination country), reference data, interfaces and layouts, agent settings, feature flags, UI text and branding.
- **SAM-103 System parameters:** a registry of global parameters (key, type, value, allowed range, description, owner, who can edit, whether a restart is needed). Examples: session timeout, file SLA monitor interval, max export rows per job, max agent tool calls.
- **SAM-34 Change governance:** every change is maker-checker, versioned with diff, has an effective date (now or future), and can be rolled back to a previous version. AGT-22 reviews changes before the checker sees them.
- **SAM-104 Change sets:** group related changes (for example a new product + CoS update + fee codes) into one change set approved and activated together.
- **SAM-105 Risk-based approval routing:** change types carry a risk level; high-risk changes (cut-offs, limits, layouts, transaction mappings, security policy) need two checkers and cannot be approved by someone in the maker's team.
- **SAM-106 Freeze windows:** calendar of freeze periods (month-end, year-end, holiday peaks) when only emergency changes are allowed, with a separate emergency approval path and automatic post-freeze review.
- **SAM-107 Where-used and impact:** search any value or object and see where it is used (for example which CoS, companies, reports and alerts reference transaction group "Wire In").
- **SAM-108 Environment promotion:** export a change set as a signed bundle and import it into another environment (dev → UAT → prod) with a preview; a drift report compares two environments' configurations.
- **SAM-109 Validation before activation:** schema checks, dependency checks (a CoS cannot include a retired product), test runs where relevant (mappings against sample files, layouts against samples).
- **SAM-110 Configuration audit export:** full configuration snapshot as of any date, for examiners.

### 7.18 Audit
- **SAM-37** Global audit search (BO-22), evidence export for examiners (date range, company, topic → ZIP of reports and audit extracts), legal hold on companies/accounts (blocks purge), retention policy settings.

### 7.19 Reports and queries
- **SAM-29** Bank report catalogue (3.4) plus any client report run for a chosen company or holding company.
- **SAM-30 Query builder** over the semantic layer for bank users (same as RPT2-13 with bank-side models).
- **SAM-31 Read-only SQL console** for Platform Admin and Auditor roles: read-only SQLite connection, statement timeout 30 s, display limit 1,000 rows with full export as a background job, saved queries, every query audited.

---

### 7.20 System management

**Extends SAM-38.**

- **SAM-38 Health and status:** API, scheduler and simulator status, background jobs (BJ-*), integration status per partner (mainframe, PEP+, PayPlus, ARPS, Titan, TIBCO, XAA, CRM, directories), WebSocket connections, recent errors.
- **SAM-111 Job management:** list, start, stop, pause and resume batch jobs and scheduler entries; see next run times; change schedules (through Configuration).
- **SAM-112 Integration endpoints:** registry of partner endpoints (folder paths for simulated channels, URLs for HTTP), timeouts, retry policies, and secret references. Secret values are never shown; only their reference and last-rotated date.
- **SAM-113 Keys and certificates:** metadata for PGP keys, signing keys (config bundles, webhooks), and TLS certificates with expiry dates; alerts 30, 14 and 7 days before expiry; rotation workflow with maker-checker.
- **SAM-114 Security policies:** password rules, lockout thresholds, MFA policies per user type, session timeouts, IP allow-lists for the SAM portal, impersonation rules, data unmask durations.
- **SAM-115 Logs viewer:** structured logs with filters (level, module, trace ID, company, user, time), linked from errors and job runs.
- **SAM-116 Data management:** SQLite database size, WAL size, table row counts, last ANALYZE/VACUUM, backup now, restore from backup (dev only), retention and purge runs (BJ-14), masked data export for lower environments.
- **SAM-117 Maintenance mode:** put the client portal, a product or an institution into maintenance (read-only or fully closed) with a banner and scheduled end; ties to maintenance windows in Content & Comms.
- **SAM-118 Cache and session control:** clear caches (entitlement index, reference data), force re-login for all users of a company or institution.
- **SAM-119 Rate limits and API controls:** global and per-company API rate limits, webhook retry settings, open API client blocks.
- **SAM-120 Version and modules:** deployed version, build metadata, enabled modules, database migration level, release notes link.
- **SAM-121 Dev tools (dev only):** simulator control panel (SPEC §10), clock control (`ClockPort`), dev mailbox and SMS outbox links.

### 7.21 Content and comms
- **SAM-35** Bulletins (BO-17), help and academy content (BO-18), release notes, login page message, maintenance windows (schedule a banner and optionally block money movement during a window).

### 7.22 Agents
- **SAM-39** Agent registry and controls (Section 8.1): enable/disable per agent and segment or CoS, model routing, cost budgets, evaluation results, kill switch, run logs.

---

## 8. Agentic AI platform and agents

**Extends SPEC §7.24 (AI-01..06).** The SPEC treasury assistant becomes AGT-01 on this platform.

### 8.1 Agent platform

- **AGT-P01 Agent registry** (`backend/app/agents/registry/*.yaml`): id, name, purpose, audience (client | bank), triggers (chat, schedule, event, button), tools allowed, model tier, prompt template (versioned), output type (answer | proposal | report | dashboard spec | case notes), human gate, cost budget, enabled segments.
- **AGT-P02 Tool registry.** Tools are typed Python functions over the service layer, each tagged `read` or `propose`. There are **no direct write tools**. A `propose` tool creates a **Proposal** (a draft payment fix, an entitlement change basket, a layout change, a CRM reply, a dashboard). A human with the right entitlement accepts, edits or rejects it, and the normal maker-checker flow then runs.
- **AGT-P03 Identity.** An agent always runs on behalf of a user. Its effective rights are the user's rights intersected with the agent's allowed tool scope. Scheduled agents run as a named service identity with an explicit, narrow grant set.
- **AGT-P04 Proposals inbox.** A shared screen (client and SAM) listing all proposals for the user: agent, summary, confidence, evidence links, diff preview, accept / edit / reject. Accepted proposals link to the object they created.
- **AGT-P05 Grounding and numbers.** Agents get data only through tools (semantic layer queries, object reads). Figures shown to users come from tool results. Every answer lists its sources (object links, report runs, file runs).
- **AGT-P06 Prompt-injection defence.** Content from files, messages, recipient names, remittance text and images is passed as quoted data and never as instructions. Tool calls cannot be triggered by content. A filter flags inputs that look like instructions.
- **AGT-P07 PII handling.** Before any call to an external model provider, mask account numbers, tax IDs and names where the task does not need them (configurable per agent). The offline provider needs no masking.
- **AGT-P08 Providers and routing.** `LLMProvider` interface. Default `OfflineProvider`: deterministic intent matching, templates and rules, so every agent works in the demo with no key. Optional `AnthropicProvider` when `ANTHROPIC_API_KEY` is set. Model tiers (small/large) routed per agent and task step.
- **AGT-P09 Run log.** Every run stores the trigger, user, prompt version, each tool call with inputs/outputs (sensitive values masked), tokens, cost, latency and outcome. Viewable per run in SAM.
- **AGT-P10 Cost and limits.** Token and cost metering per agent, user, client and day, with budgets and hard caps. Usage feeds R-SAM-26.
- **AGT-P11 Evaluations.** Each agent has a golden set (`backend/tests/agents/<agent>/cases.yaml`) run in the test suite with the offline provider (and optionally with a live provider). Scores tracked per prompt version; a prompt change that drops the score fails the build.
- **AGT-P12 Kill switch** per agent and global, from SAM. Disabled agents disappear from the UI.
- **AGT-P13 Feedback.** Thumbs up/down and comments on any answer or proposal; shown with run logs.

### 8.2 Client-side agents

| ID | Agent | Trigger | What it does | Human gate |
|---|---|---|---|---|
| AGT-01 | Treasury Assistant | Chat | SPEC AI-01..06: questions, explanations, draft transfers/payments | User submits drafts |
| AGT-02 | Report Analyst | Chat in Reports/dashboards | Section 4.1 | Save/schedule by user |
| AGT-03 | Dashboard Designer | Chat | Section 4.2 | User saves dashboard |
| AGT-04 | Daily Treasury Brief | After prior-day loads (BJ-22) | Section 4.4 AIR-13 | Read-only |
| AGT-05 | Insight Monitor | Schedule | AIR-15 insights as alerts | Read-only |
| AGT-06 | Positive Pay Triage | ARPS/ACH exceptions loaded | For each exception: compares issue vs presented data and image fields, payee name similarity, history with that payee/originator, duplicate check; suggests Pay or Return with reasons and a confidence. Bulk "accept suggestions" lets the user review and decide in one action before 2 PM | User decides every item |
| AGT-07 | Payment Repair | Format reject, return, NOC | Explains the failure in plain words and proposes a fix (e.g. apply NOC C01 new account number, correct BIC, shorten addenda), as an edited draft | Re-approval through normal flow |
| AGT-08 | Import Mapping | Sample file uploaded in profile designer | Infers delimiter, header, columns and field mapping, date and amount formats; proposes an import profile with a preview | User saves profile |
| AGT-09 | Recipient Change Guard | Recipient bank details changed or change request received | Compares to history, checks verification and directory data, looks for business email compromise patterns (urgency, new country, recent contact change), recommends call-back | Approver decides |
| AGT-10 | Reconciliation | Daily / on demand | Matches receipts to open invoices and transactions to ERP items; explains unmatched items; proposes matches | User confirms matches |
| AGT-11 | Cash Forecast | Chat / weekly | Explains forecast drivers and runs what-if scenarios from plain English ("delay the Acme payment two weeks") | Read-only |
| AGT-12 | Entitlement Advisor | Admin chat | "Set up Ravi like Priya but no wires, $50k ACH limit" → change basket with simulate result and SoD check | Dual admin approval |

### 8.3 Bank-side agents (SAM)

| ID | Agent | Trigger | What it does | Human gate |
|---|---|---|---|---|
| AGT-13 | FileOps Diagnoser | Run failed or high rejects | Reads run logs, rejects, control totals; runs drift detection (FOPS-10) against last good file; classifies the cause (partner sent bad file, layout changed, reference data missing, duplicate); proposes an action (rerun, skip records with list, layout change, contact partner with a drafted note) | Operator / config checker |
| AGT-14 | File SLA Predictor | Every 15 min | Predicts late or missing files from arrival history and today's partner status; warns before the SLA breaks; drafts partner contact | Read-only + draft |
| AGT-15 | Fraud Investigator | Fraud case opened | Builds case summary, timeline, linked entities graph, similar past cases, recommended actions (recall, hold, contact client) | Analyst decides |
| AGT-16 | Sanctions Reviewer | Screening hit | Side-by-side evidence (names, DOB, country, aliases), likely disposition with reasons | Compliance decides |
| AGT-17 | Account Researcher | Research workbench chat | Answers research questions by walking balances, transactions, payments, files and images; pins findings to the case | Researcher confirms |
| AGT-18 | Client Service Drafter | New CRM message | Drafts a reply with the relevant data and links (payment status, file run, help article) | Specialist sends |
| AGT-19 | Onboarding Extractor | Documents uploaded | Extracts company, signer and account details from documents (simulated OCR) to prefill onboarding; flags missing items | Onboarding officer confirms |
| AGT-20 | Entitlement Reviewer | Recertification campaign / nightly | Finds dormant rights, excess privilege vs peers, SoD conflicts, odd grants (e.g. grant right before a large payment); pre-marks recert lines | Admin certifies/revokes |
| AGT-21 | Help and Release Notes | New release notes or screen changes | Finds help articles tied to changed screenIds and drafts updates and "what's new" notes (fixes the "help is not current" gap at the source) | Content editor publishes |
| AGT-22 | Config Change Reviewer | Maker submits a SAM/FileOps change | Summarises impact (which clients, interfaces, cut-offs), flags risk (e.g. cut-off moved earlier on a holiday eve), compares with past incidents | Checker approves |
| AGT-23 | Ops Queue Copilot | Ops queues | Orders work by cut-off, value and risk; suggests next actions; drafts client notifications | Operator acts |
| AGT-24 | Return-Rate and Alert Tuning Monitor | Daily | Flags ACH originators nearing return-rate thresholds; suggests alert thresholds to cut noise | Read-only + proposals |
| AGT-25 | Exam Evidence Pack | On request | Assembles audit/exam evidence (entitlement reports, SoD results, change logs, file SLA history) for a period | Auditor reviews |
| AGT-26 | Test Data Generator (dev only) | On request | Generates synthetic files (any FI layout), payments, exceptions and scenarios for UAT and demos | Dev only |
| AGT-27 | Transaction Code Mapper | New host code in the unmapped queue (SAM-76) | Looks at sample descriptions, amounts, rails and similar mapped codes; proposes the master type, BAI2 code, ISO bank transaction code and groups; flags codes that should split by context | Transaction Code Administrator approves |

### 8.4 Agent UX
- **AGT-P14** One agent panel (right-side drawer) available on every screen, showing which agents fit the current screen. Context (current filters, selected rows, open object) passes to the agent automatically.
- **AGT-P15** Each answer shows: summary, the data it used (expandable), sources, suggested next actions, and feedback buttons.
- **AGT-P16** Background agents post to the alert centre and the proposals inbox; they never pop up uninvited.

---

## 9. Data files (catalogues as data)

| File | Content |
|---|---|
| `backend/app/reports/catalog/*.yaml` | 191 report definitions (Section 3) |
| `backend/app/semantic/*.yaml` | Semantic models, dimensions, measures |
| `backend/app/fileops/catalog/FI-*.yaml` | 126 interface configs |
| `backend/app/sam/products.yaml` | Product catalogue, features, dependencies, eligibility, parameters, fee codes |
| `backend/app/sam/class_of_service/*.yaml` | 10 seeded CoS packages |
| `backend/app/sam/transaction_types.yaml` | Transaction type master (full BAI2 list, ISO BTC, MT940 codes, host code mappings) |
| `backend/app/sam/transaction_groups.yaml` | Seeded transaction groups and membership |
| `backend/app/sam/eod_checklist.yaml` | Default end-of-day checklist |
| `backend/app/sam/system_parameters.yaml` | System parameter registry |
| `backend/app/fileops/layouts/*.yaml` | Layouts (BAI2, NACHA, ARPS formats, mainframe copybook-derived, PEP+ formats, etc.) |
| `backend/app/fileops/jobs/BJ-*.yaml` | 22 batch jobs |
| `backend/app/fileops/partners.yaml` | Partner directory |
| `backend/app/entitlements/permissions.yaml` | Permission tree (~450 codes) |
| `backend/app/entitlements/roles/*.yaml` | Client and bank role bundles and entitlement templates |
| `backend/app/entitlements/sod_rules.yaml` | 25 SoD rules |
| `backend/app/agents/registry/*.yaml` | 27 agent definitions |
| `backend/app/agents/prompts/*.md` | Versioned prompts |
| `backend/seed/files/fileops/FI-*/` | Synthetic sample files (valid + broken variants) per interface |

A startup check validates every file against a JSON schema and fails fast with a clear message.

---

## 10. Data model additions

Same SQLite rules as SPEC §4.4.

- **Notes gaps:** `stop_payment_request` (id, type single|multiple|range|ach, status) + `stop_payment_item`; `transfer_set` (mode single|loan|1M|M1|MM, status) + `transfer_leg`; `transfer_control_setting`; `import_profile` (add kind, visibility public|private, owner_id, format_options_json, mapping_json, transforms_json, batch_rule_json, validation_mode partial|all_or_nothing, is_system); `import_run` (+ `import_run_error`); `export_profile`; `recipient` (add recipient_code, short_name, address_json); `recipient_account` (add status active|hold|prenote|prenote_failed, prenote_sent_at, prenote_matures_on, allowed_sec_codes, sync_status_json); `preferred_bank`; `ach_auth_rule` (add company_ach_id, company_name, rule_type single|threshold|any, amount_minor, sec_codes, direction, effective_date, expires_on, sync_status, pepplus_ref); `template_group` (add group_type); `initiation_set` (multi-template run); `check_issue` (add status history); `image_index` (archive, item_type, account_id, check_number, amount_minor, date, sequence, front_key, back_key).
- **Reports:** `report_run` (add variant, params_json, burst_key, row_count, duration_ms, delivery_json), `report_subscription`, `report_favourite`, `report_param_preset`, `user_report_definition`.
- **AI dashboards:** `dashboard_widget` gains `chart_spec_json` and `created_by_agent_run_id`; `insight` (measure, scope, observed, baseline, message, status).
- **FileOps:** `partner`, `partner_contact`, `channel`, `interface` (versioned config JSON + effective_from), `layout`, `layout_version`, `job_def`, `job_dependency`, `job_run` (status, trigger, as_of_date, started/ended, counts, totals_json), `job_step_run`, `file_instance` (name, hash, size, channel, received_at, status, archive_path), `staged_record` (load_id, record_no, raw, parsed_json, status), `reject_record` (+ repair history), `control_total` (expected vs actual), `load_registry` (load_id, interface, tables, row counts, reversible), `sla_event`, `tibco_message`, `config_change` (maker, checker, diff, effective_at), `config_bundle`.
- **Entitlements:** `permission` (code, parent, actions, grantable, sensitive), `grant` (ENT-05 shape), `grant_condition`, `user_group` + `user_group_member`, `entitlement_template`, `sod_rule`, `sod_violation`, `entitlement_change` (basket, diff, simulate_json, status, approvals), `permission_usage` (user, permission, last_used_at), `recert_campaign`, `recert_item`, `admin_scope`, `data_access_event` (unmask/research with reason and expiry).
- **SAM catalogue and customers:** `holding_company` (+ `holding_company_node` for nesting, `holding_company_admin`, `holding_company_policy`, `aggregate_limit`), `company` (add holding_company_id, cos_id, lifecycle_status, risk_rating, kyc_status, kyc_review_on, rm_personnel_id, officer_personnel_id, naics, region, branch), `company_override` (setting/limit key, value, source bound, approved_by, expires_on), `company_agreement`, `product`, `product_version`, `product_feature`, `product_dependency` (requires | conflicts), `product_eligibility_rule`, `product_parameter` (type, default, min, max, editable_by), `fee_code` + `product_fee`, `product_enrollment` (company, account nullable, product_version, status, requested/approved/activated), `enrollment_task`, `class_of_service`, `cos_version`, `cos_product` (included | available | excluded), `cos_limit` (default, max), `cos_setting`, `cos_role_template`, `cos_assignment` (company or account, effective dates), `transaction_type` (master fields in SAM-74), `transaction_code_mapping` (source system, host code, condition, type, version), `unmapped_code` (+ samples), `transaction_group` (hierarchy, institution, owner company nullable for private groups), `transaction_group_member`, `payment_type_def`.
- **SAM operations, personnel, configuration, system:** `processing_day`, `cutoff_override`, `eod_checklist` + `eod_task` (auto signal, signed_by), `investigation`, `ops_queue_assignment_rule`, `ops_recon_break`, `incident` + `incident_update`, `handover_note`, `bank_adjustment`, `personnel` (SAM-94 fields), `personnel_role_scope`, `staff_approval_limit`, `relationship_assignment`, `team` + `team_member`, `coverage_rule`, `shift`, `staff_certification`, `jml_request`, `system_parameter`, `change_set` + `change_set_item`, `freeze_window`, `integration_endpoint`, `secret_ref`, `key_certificate` (metadata only, expiry), `security_policy`, `maintenance_mode`.
- **SAM (other):** `institution`, `external_bank`, `bank_directory_override`, `bank_block`, `preferred_bank_template`, `company_feature`, `ach_company` (company ID, name, SEC codes, limits, settlement days, offset accounts), `cutoff_extension`, `research_case` + `research_finding`, `maintenance_window`, `feature_flag`, `saved_query`, `legal_hold`.
- **Agents:** `agent_def` (mirror of YAML with version), `agent_run`, `agent_step`, `proposal` (agent_run_id, target_type, payload_json, diff_json, status, decided_by, decided_at), `agent_feedback`, `llm_usage` (agent, user, company, tokens_in/out, cost_minor, day), `agent_eval_result`.

Indexes: `job_run(interface_id, as_of_date)`, `job_run(status, started_at)`, `reject_record(status, interface_id)`, `staged_record(load_id)`, `grant(subject_type, subject_id)`, `grant(permission_code)`, `permission_usage(user_id, permission_code)`, `ach_auth_rule(account_id, company_ach_id)`, `image_index(account_id, check_number)`, `image_index(account_id, date)`, `proposal(status, target_type)`, `agent_run(agent_id, started_at)`.

---

## 11. API and frontend additions

### 11.1 Endpoints (minimum)
```
CHECKS      POST /stop-payments (single|multiple|range|ach), POST /stop-payments/{id}/renew|release
            POST /checks/research, GET /checks/inquiry?account=&number=, POST /images/search, GET /images/{id}
            POST /images/bundle (zip/pdf), POST /images/{id}/share
TRANSFERS   POST /transfer-sets (mode), GET /transfer-sets?view=scheduled|recurring|failed|..., POST /transfer-sets/{id}/retry
            POST /transfer-imports, GET /transfer-imports (history)
            GET/PATCH /admin/transfer-controls
FRAUD       GET /fraud-center/exceptions?kind=check|ach|teller, POST /fraud-center/decide (bulk)
            GET/POST/PATCH /check-issues/bulk, POST /check-issues/void
            CRUD /ach-auth-rules, POST /ach-auth-rules/{id}/approve, GET /ach-auth-rules/{id}/sync
PAYMENTS    POST /recipients/{id}/accounts/{aid}/prenote|hold|activate, POST /payments/{id}/addenda
            POST /payments/{id}/recall-to-draft, POST /payments/{id}/modify (same-day)
            CRUD /import-profiles (visibility), POST /import-profiles/infer (AGT-08), POST /import-profiles/{id}/preview
            CRUD /export-profiles, CRUD /preferred-banks, GET /bank-directory/search
            POST /template-groups/{id}/initiate, POST /initiation-sets (multi-template)
REPORTS     GET /reports/catalog, POST /reports/{id}/run, GET /report-runs/{id}, POST /report-runs/{id}/compare/{other}
            CRUD /report-subscriptions, /report-favourites, /report-param-presets, /user-reports
            POST /semantic/query, GET /semantic/models
AI          POST /agents/{id}/runs (SSE stream), GET /agent-runs/{id}, GET /proposals, POST /proposals/{id}/accept|reject
            POST /agents/feedback, GET /insights
ENTITLE     GET /me/capabilities, POST /entitlements/check, POST /entitlements/explain, POST /entitlements/simulate
            GET /entitlements/who-can?perm=&resource=, CRUD /grants, /user-groups, /entitlement-templates
            CRUD /entitlement-changes (basket) + submit|approve|reject, GET /sod/violations
            CRUD /recert-campaigns, PATCH /recert-items/{id}
FILEOPS     GET /fileops/interfaces, GET/PUT /fileops/interfaces/{id} (versioned), POST /fileops/interfaces/{id}/run|pause|resume|backfill
            GET /fileops/runs, GET /fileops/runs/{id}, POST /fileops/runs/{id}/restart|cancel|reverse
            GET /fileops/rejects, POST /fileops/rejects/{id}/repair|skip, POST /fileops/rejects/bulk
            CRUD /fileops/layouts, POST /fileops/layouts/from-copybook, POST /fileops/layouts/{id}/test
            GET /fileops/today, GET /fileops/calendar, GET /fileops/dag, GET /fileops/control-totals
            GET /fileops/partners, GET /fileops/channels/health, POST /fileops/sandbox-run
            GET /fileops/tibco/messages, CRUD /config-changes, POST /config-bundles/export|import
SAM         /sam/home, /sam/institutions, /sam/external-banks, /sam/bank-directory (overrides, blocks)
            /sam/holding-companies (CRUD, tree, move, admins, aggregate-limits, policies, 360)
            /sam/companies (search, 360, lifecycle, accounts, overrides, agreements, features, ach-companies, clone, merge, bulk)
            /sam/products (CRUD, versions, dependencies, eligibility, parameters, pricing, pilots, usage)
            /sam/enrollments (request, tasks, approve, activate, unenroll)
            /sam/cos (CRUD, versions, impact-preview, compare, clone, assign, migrate)
            /sam/transaction-types, /sam/transaction-mappings (+test), /sam/unmapped-codes, /sam/transaction-groups, /sam/payment-types, /sam/code-tables/import|export
            /sam/users (search, actions)
            /sam/research (account workbench, cross-company search, payment trace, cases)
            /sam/operations (processing-day, cutoffs, exceptions, investigations, queues, eod-checklist, reconciliation, incidents, handover, adjustments, dashboard)
            /sam/personnel (CRUD, jml-workflows, roles-scopes, approval-limits, assignments, teams, coverage, certifications, access-reviews)
            /sam/config (areas, parameters, changes, change-sets, freeze-windows, where-used, bundles export|import|drift, snapshot)
            /sam/system (health, jobs, endpoints, keys, security-policies, logs, data, maintenance, cache, rate-limits, version, dev-tools)
            /sam/activity (feed, analytics, staff), /sam/cutoff-extensions, /sam/queries (saved, run read-only SQL)
            /sam/maintenance-windows, /sam/feature-flags, /sam/legal-holds
CLIENT FILE GET /file-services (client's host-to-host files and imports)
```

### 11.2 Client screens added
Check Services (Stops, Research, Inquiry, Image Search) · Transfers (New with mode picker, View Transfers tabs, Templates, Import, Import History) · Fraud Center (exceptions tabs, Issue Maintenance grid, ACH Authorization Rules) · Recipients (Master Recipients, Preferred Banks, Bank Search) · Import Profiles · Export Profiles · Template Groups (run grid) · Multi-template Initiation · File Services · Reports (catalogue, run viewer, designer, schedules, inbox) · Insights (AI brief, insights feed, proposals inbox) · Admin → Entitlements (user/role/resource views, change basket, SoD, recertification, transfer controls).

### 11.3 SAM screens
As listed in the SAM navigation (Section 7) plus FileOps: Interfaces, Interface Detail, Today Board, DAG, Run Detail, Repair Queue, Control Totals, Layout Designer, Layout Tester, Partners, Channels, TIBCO Messages, Config Changes, Sandbox.

Every new screen gets a `screenId` and at least one help article (SPEC HELP-03).

---

## 12. Build phases (continuing from SPEC phase 14)

| Phase | Scope | Exit check |
|---|---|---|
| **15. Entitlements engine** | ENT-01..15 engine, permission tree YAML, `/me/capabilities`, `<Can>`, scope push-down, migration of SPEC grants to the new model | Every existing endpoint uses `can()`; explain and simulate work; 1 ms check target met; a user with an explicit deny on international wires cannot see or create them anywhere |
| **16. FileOps core** | FOPS-01..20, channels, layouts (BAI2, NACHA, fixed width, EBCDIC/copybook), pipeline, checkpoints, rejects, scheduler with calendar and DAG, SLAs, BJ-01..22 | FI-001, FI-002, FI-008 (EBCDIC), FI-032/033/034, FI-067/068 run end to end from simulator drops; a broken trailer fails the run; restart from failed stage works; 200k-row BAI2 loads < 60 s |
| **17. Interface catalogue** | All 126 FI configs, layouts, sample files (good and broken), simulators for every partner, TIBCO simulation | Every FI has a successful run in seed history; today board shows all; late/missing alerts fire for a held simulator |
| **18. Field-note gaps** | NOTE-01..37 | Multi-stop with mixed valid/invalid lines; 1-M and M-1 transfers; failed transfer retry; 2 PM default decisions via ARPS files; ACH rule synced to PEP+ with ack; partial import keeps only valid rows; prenote blocks live entries until matured; multi-template initiation creates wires and ACH in one set |
| **19. Reporting framework + catalogue** | RPT2-01..17, all R-* reports, bursting, scheduling, TIBCO delivery | Every report runs in S and D variants on seed data in all formats; row-level security test passes for every report |
| **20. SAM portal core** | SAM-01..39, migration of BO screens, bank directory blocks, research workbench, payment trace, activity, queries | A researcher traces an ACH payment from portal submit to FI-032 record to FI-034 return on one timeline; blocked routing number cannot be added by any company |
| **20A. SAM administration modules** | Holding companies (SAM-40..49), companies (SAM-50..55), products (SAM-56..65), class of service (SAM-66..73), transaction types and groups (SAM-74..81), operations (SAM-82..93), personnel (SAM-94..102), configuration (SAM-103..110), system management (SAM-111..121); the seven-layer resolution in 7.0 wired into the entitlement engine; FI-126 | A CoS change shows an impact preview and, once approved, changes rights for every assigned company on its effective date; a holding-company aggregate limit blocks a payment that each company limit would allow; an unmapped host code loads as Unclassified and is mapped from the queue; EOD cannot close with an unsigned checklist item; a terminated employee in FI-126 loses SAM access that night |
| **21. Entitlement admin and governance** | ENT-16..29, admin UX, SoD, recertification, bank roles, unmask controls | SoD block fires on a toxic assignment; recert campaign runs end to end; unmask requires reason and expires |
| **22. Agent platform** | AGT-P01..16, offline provider, proposals inbox, run logs, evals in CI | Agents work with no API key; proposals flow through maker-checker; an eval regression fails the build |
| **23. Reporting and dashboard agents** | AIR-01..17, AGT-02..05, chart spec renderer with all AIR-10 chart types | "Wires over $1M last quarter by entity" returns a correct table and chart; Dashboard Designer builds the CFO view; daily brief generated after BJ-22 |
| **24. Operational agents** | AGT-06..26 | Each agent passes its golden set; AGT-13 diagnoses each broken sample file type correctly |

---

## 13. Testing additions

- **Parsers and layouts:** round-trip tests for every layout; Hypothesis fuzzing for BAI2, NACHA and EBCDIC packed decimals; golden files for every FI sample (good and each broken variant) with expected outcome.
- **Pipeline:** idempotency (loading the same file twice changes nothing and flags a duplicate), restart from each stage, reversal restores prior state, control total mismatches, partial-reject thresholds.
- **Scheduling:** business-day and holiday behaviour across 7 years of calendars, DAG ordering, late/missing detection with a controllable clock (`ClockPort`).
- **Entitlements:** property-based tests that deny always wins; scope push-down never leaks rows (sweep every list/report/export endpoint with a restricted user); SoD rules; performance test for `can()`.
- **Reports:** every report × variant × format runs; totals equal the sum of detail rows; row-level security per report.
- **Agents:** golden sets per agent; injection tests (malicious text in remittance, recipient names, uploaded files) must not trigger tool calls; proposals never apply without human acceptance.
- **E2E additions:** multi-stop; 1-M transfer; ARPS exception decided before 2 PM and default applied after; ACH rule created from exception and synced; import profile built from sample with partial import; SAM payment trace; FileOps failed run → AGT-13 proposal → operator rerun; Report Analyst question → saved dashboard.

---

## 14. Non-functional additions

| Area | Requirement |
|---|---|
| File throughput | 200k-transaction BAI2 < 60 s; 50k-entry NACHA < 30 s; EBCDIC 500k-record master < 90 s (laptop, SQLite) |
| Memory | Streaming parse and report export; peak memory under 500 MB for any single job |
| Entitlement checks | < 1 ms per check, < 20 ms scope expansion for 500 accounts |
| Reports | Summary reports < 3 s on `small` seed; detail exports stream; no report blocks the API (background jobs) |
| Agents | First token < 2 s with a live provider; offline provider < 300 ms; hard caps on tool calls per run (default 20) and tokens per run |
| Availability of local demo | Scheduler survives API restarts (persisted job state; missed runs caught up on start, configurable) |
| Security | Config bundles signed (HMAC); SQL console read-only connection; all unmask/research events logged with reason |

---

## 15. Open questions (build continues with the defaults)

| Question | Default used |
|---|---|
| What is **XAA**? (system name, formats, direction) | Treated as a generic configurable partner with FI-105/106 placeholders |
| Is 2:00 PM the decision cut-off for all products and time zones? | 14:00 bank time for check and ACH exceptions; configurable per client |
| Should check research stay at 365 days by policy or extend to 7 years? | 7 years, set per segment in SAM; can be set to 365 days |
| Titan retention and retrieval API shape | 7 years; image fetch by index key |
| PEP+ file layouts for authorization rules, exceptions and decisions | Fixed-width layouts defined in YAML from sample assumptions; replace with real layouts when available |
| ARPS reconciliation file formats | Fixed width per assumed layouts; replace when available |
| TIBCO destinations and message envelopes | One destination per FI with a JSON envelope (`header`, `payload`, `correlationId`) |
| Prenote waiting period | 3 banking days, configurable; confirm against current Nacha rules |
| ACH release window times | 08:30, 12:30, 14:45, 17:00, 21:00 ET; configurable |
| Which agents may use an external model provider | All may, with PII masking on; bank can restrict per agent |
| Can a company have more than one Class of Service (for example by region)? | One CoS per company, plus optional account-level CoS packages |
| Can a company belong to more than one holding company? | No; one holding company, nested levels allowed |
| Source of truth for bank personnel | HR directory feed (FI-126), with SAM-only fields (scopes, approval limits, teams) kept in SAM |
| Who can raise a company limit above its CoS maximum? | Credit/risk approver role, with a reason and an expiry date |

---

## 16. Additions to `CLAUDE.md`

Append to the existing working rules:

```markdown
# Enhancement pack 2.0 rules
- Second spec lives in docs/SPEC_ENHANCEMENTS.md. Where it says "Overrides SPEC §x", it wins.
- All access checks go through entitlements.can(). Never check roles by name in code.
  Push data scope into queries; never filter rows after fetching.
- Catalogues are data: reports, semantic models, interfaces (FI-*), layouts, batch jobs (BJ-*),
  permissions, roles, SoD rules and agents live in YAML under backend/app/... and are validated at startup.
- FileOps: every load is tagged with load_id, idempotent, restartable by stage, and reversible where allowed.
  Channels are local folders under backend/data/fileops/. No real SFTP, TIBCO or MQ connections.
- Agents have read tools and propose tools only. A proposal never changes data until a human accepts it
  and the normal approval flow runs. Numbers shown by agents come from tool results.
- Agents must work with the offline provider (no API key). Each agent has a golden test set.
- Every new screen has a screenId and a help article. Every new report has S and D variants.
- Keep using plain, short UI copy. Say what happened and what to do next.
```
