# eTreasury Platform — FileOps Addendum 2.2

**Version:** 2.2 · **Date:** 4 Nov 2026 · **Owner:** Brijesh (Hexaware DnS)
**Target builder:** Claude Code
**Builds on:** `docs/SPEC.md` (v1.1) and `docs/SPEC_ENHANCEMENTS.md` (v2.1). Save this file as `docs/SPEC_FILEOPS_ADDENDUM.md`.
**Stack (unchanged):** React 18 + TypeScript, Python 3.12 + FastAPI, SQLite, local run with no Docker. All partners simulated.

---

## 0. How to use this document (instructions for Claude Code)

1. This addendum extends **Section 5 (FileOps)** of `SPEC_ENHANCEMENTS.md`. Every rule there applies: pipeline stages, `load_id`, restart and reversal, maker-checker on config, catalogue as YAML, sample files (good and broken) per interface.
2. New interfaces continue the numbering: **FI-127 to FI-142**. New batch jobs: **BJ-23 to BJ-26**. New purge jobs: **PJ-01 to PJ-18**. New requirements: **FOPS-32 to FOPS-40** and **SRP-01 to SRP-12** (special reports).
3. Some existing interfaces get a **host file name** and a clarified role. Those edits are listed in Section 3. Apply them to the existing YAML files.
4. Where a note was hard to read, the interpretation is stated, and the open question is listed in Section 9. Build with the stated default.
5. Build this as **phase 25** (Section 8), after phase 17 (interface catalogue) and phase 19 (reporting).

---

## 1. Coverage check against the field notes

| # | Note | Status in v2.1 | What this addendum does |
|---|---|---|---|
| 1 | Inbound: authorized data from PEP+ to eTreasury | **Partial.** Outbound rules (FI-037) and acks (FI-038) exist. No inbound feed of the rules PEP+ holds | Adds **FI-127** ACH authorization data from PEP+ (full and delta) |
| 2 | ACH review post — ACH positive pay | **Partial.** FI-039 covers unauthorised-debit exceptions only | Adds **FI-128** ACH review/post items (posted entries for client review) |
| 3 | Standard format to eTreasury | **Gap** | Adds **FI-129** PEP+ standard-format ACH activity extract |
| 4 | ACH auth exceptions — test data, payment files | **Partial.** FI-040 is one combined decision file. No test-file handling | Splits decisions: **FI-130** ACH authorization exception decisions; adds **FOPS-32..34** test-file mode for payment and decision files |
| 5 | ACH positive pay exception (decision file) — outbound | **Covered** by FI-040 | FI-040 renamed "ACH positive pay review decisions" and linked to FI-128 |
| 6 | Special reports — misc reports (report products): PEP+, ACH, EDI, account analysis statements, etc. | **Gap.** Only FI-013 and FI-018 exist as documents | Adds a **Special Reports** module (SRP-01..12) and **FI-131..FI-135** |
| 7 | These flow via TIBCO | **Partial.** Channel not fixed per interface | Sets channel = TIBCO for FI-127..FI-140 and the edited ones (Section 3) |
| 8 | SMS/ARP decision files: PPDEC02, PPEXC02 inbound; ISO2 outbound; final disposition | **Partial.** FI-067/068/069 exist without host names; no final disposition file | Adds host file names to FI-067/068/069; adds **FI-136** final disposition |
| 9 | Billing — service → AA outbound; count → outbound; BOFCBILLSVC2 | **Partial.** FI-109 is an event feed only | Adds **FI-137** billing service file (BOFCBILLSVC2) and **FI-138** billing count file to Account Analysis |
| 10 | ABA / SWIFT | **Covered** by FI-050, FI-059, FI-060 | Adds host file names and a weekly full refresh rule (Section 3) |
| 11 | Activities — alerts, future-dated, secure messages, purge jobs | **Partial.** BJ-06, BJ-14, BJ-18 exist; no secure message jobs; purge is one job | Adds **BJ-23..BJ-26** and a full purge job family **PJ-01..PJ-18** |
| 12 | Diamond outbound | **Gap** | Adds **FI-139** Diamond outbound (configurable, like XAA) |
| 13 | State of user extract | **Partial.** FI-110 sends change events only | Adds **FI-140** daily full user state extract |
| 14 | Checking, IMMA, savings, loan (BAI by account type) | **Mostly covered.** FI-001..007 cover checking, savings/MMDA, loan, CD | Adds **FI-141/142** for IMMA prior-day and current-day as separate host files; sets account-type routing rules (FOPS-40) |

---

## 2. New interfaces (FI-127 to FI-142)

Each row becomes `backend/app/fileops/catalog/FI-nnn.yaml` with a layout and synthetic samples under `backend/seed/files/fileops/FI-nnn/` (one good file, plus broken variants: bad trailer, duplicate, wrong record length, unknown account, late file).

| ID | Interface | Dir | Partner / channel | Host file name | Format | Frequency / window | Loads into / from |
|---|---|---|---|---|---|---|---|
| FI-127 | ACH authorization data from PEP+ (full + delta) | In | PEP+ via TIBCO | ACHAUTH (configurable) | Fixed width | Full nightly 01:00; delta every 2 h | ach_auth_rule (source = PEP+), rule reconciliation |
| FI-128 | ACH review/post items for ACH positive pay | In | PEP+ via TIBCO | ACHREVPOST (configurable) | Fixed width | Business days 07:00 and 12:00 | pp_exception (kind = ach_review) |
| FI-129 | PEP+ standard-format ACH activity | In | PEP+ via TIBCO | ACHSTD (configurable) | PEP+ standard format (fixed width) | After each settlement window | ach_entry (originated and received), transaction enrichment |
| FI-130 | ACH authorization exception decisions | Out | PEP+ via TIBCO | ACHAUTHDEC (configurable) | Fixed width | 14:05 batch + intraday trickle | pp_exception (kind = ach_auth) |
| FI-131 | PEP+ special reports | In | PEP+ via TIBCO | per report product | Print-image text / PDF / CSV | Per report schedule | special_report (SRP) |
| FI-132 | ACH special reports (returns, NOC, settlement, exposure, originator reports) | In | PEP+ / ACH ops via TIBCO | per report product | Print-image text / CSV | Daily and per window | special_report |
| FI-133 | EDI reports (EDI 820 remittance, 822 account analysis, translation reports) | In | EDI translator via TIBCO | per report product | X12 + print-image text | Daily / on arrival | special_report, remittance_detail |
| FI-134 | Account analysis statements | In | Account Analysis (AA) via TIBCO | AASTMT (configurable) | Print-image text / PDF + data | Monthly BD3 | special_report, fee statement (links FI-018) |
| FI-135 | Miscellaneous special reports | In | Any host via TIBCO | per report product | Print-image text / PDF / CSV | Per schedule | special_report |
| FI-136 | Positive pay final disposition | In | SMS/ARP via TIBCO | PPFINDISP (configurable) | Fixed width | Business days 15:00 (after decisions processed) | pp_exception (final status), check status |
| FI-137 | Billing service file to Account Analysis | Out | AA via TIBCO | **BOFCBILLSVC2** | Fixed width | Daily 22:00 + month-end | product_enrollment, cos_assignment, fee_code |
| FI-138 | Billing count (volume) file to Account Analysis | Out | AA via TIBCO | BOFCBILLCNT (configurable) | Fixed width | Daily 22:30; month-end final | usage counts per company, account and fee code |
| FI-139 | Diamond outbound | Out | Diamond via TIBCO | configurable | Configurable (default fixed width) | Configurable | configurable query |
| FI-140 | State of user extract (full snapshot) | Out | TIBCO → security / IAM / audit | USERSTATE (configurable) | CSV or fixed width | Daily 02:00 | user, grant, mfa_factor, session, login_event |
| FI-141 | IMMA prior-day BAI2 | In | MF (money market) via TIBCO | configurable | BAI2 | Business days 05:15 | balance_snapshot, transaction |
| FI-142 | IMMA current-day BAI2 | In | MF (money market) via TIBCO | configurable | BAI2 | Hourly 08:00–17:00 | balance_snapshot, transaction |

### 2.1 Behaviour notes for the new interfaces

- **FI-127 ACH authorization data from PEP+.** PEP+ is treated as the system of record for ACH authorization rules. Rules created or changed directly in PEP+ (for example by bank ops) appear in the portal marked "Source: PEP+". Rules created in the portal and sent by FI-037 are matched by rule reference. Differences (missing either side, amount, SEC code, expiry or company ID mismatch) go to the BJ-21 reconciliation list in SAM. A delta file only carries adds, changes and deletes since the last extract.
- **FI-128 ACH review/post items.** Entries that PEP+ has already posted to an account enrolled in ACH review (post-pay review). They appear in the Fraud Center under a new tab **"ACH review"** (extends NOTE-14). The client can accept or return each item before the review cut-off (default 14:00, same as NOTE-13). Return reasons follow Nacha return codes (for example R10, R29). Decisions go out on FI-040.
- **FI-129 PEP+ standard format.** Gives full ACH detail (company ID, entry description, trace numbers, addenda) for ACH reporting, research (SAM-16/18) and transaction enrichment when BAI2 detail is thin.
- **FI-130 vs FI-040.** FI-130 carries decisions on **authorization exceptions** (debits blocked by an ACH filter rule, FI-039). FI-040 carries decisions on **ACH review/post items** (FI-128). Both use the same Fraud Center screen and the same 2 PM default logic (BJ-11).
- **FI-136 Final disposition.** After decisions are processed, SMS/ARP sends the final outcome per item: paid, returned (with reason), default applied, or exception cleared by the bank. The portal updates each exception to its final state and shows "Final" in the Fraud Center history. A mismatch between the decision sent and the final disposition creates an ops item in SAM (SAM-84).
- **FI-137 BOFCBILLSVC2.** One record per company and account per billable service: product/feature code, fee code, CoS, enrollment start/end dates, status, charge account. Sent daily with changes and in full at month-end.
- **FI-138 Billing counts.** One record per company, account, fee code and business date: item counts (ACH entries, wires, positive pay items, exceptions decided, images viewed, SMS alerts sent, files transmitted, reports delivered, stops placed, etc.). Counts come from the semantic layer measures so they match the R-BIL reports.
- **FI-140 State of user extract.** Full snapshot of every client and staff user: user ID, company, status, created date, last login, failed attempts, locked flag, MFA methods, token serials (masked), roles, entitlement summary hash, admin flag, last entitlement change. Used by the bank's security team for access reviews. Contains no passwords or secrets.
- **FI-139 Diamond** and **FI-105/106 XAA** share one "configurable partner" pattern: the bank defines layout, schedule and source query in SAM through FileOps config, under maker-checker.

---

## 3. Changes to existing interfaces

| ID | Change |
|---|---|
| FI-039 | Rename "ACH authorization exceptions (unauthorised debits blocked by filter rules)". Decisions now go on FI-130 |
| FI-040 | Rename "ACH positive pay review decisions". Source items are FI-128 |
| FI-067 | Partner "SMS/ARP". Host file name **PPEXC02**. Channel TIBCO |
| FI-068 | Partner "SMS/ARP". Host file name **ISO2** (outbound decision file). Channel TIBCO |
| FI-069 | Partner "SMS/ARP". Host file name **PPDEC02** (decisions recorded on the host: defaults applied plus decisions entered by bank ops or branches). Inbound. Channel TIBCO |
| FI-050, FI-059 | Host file names configurable. Weekly full refresh plus daily delta. A routing number that disappears from the directory is flagged on every recipient account that uses it |
| FI-060 | SWIFT BIC directory: monthly full plus weekly delta. Same "disappeared BIC" flag |
| FI-109 | Stays as the real-time billing event stream. Batch billing to Account Analysis now uses FI-137 and FI-138 |
| FI-018 | Linked to FI-134 so the account analysis statement is also available under Special Reports |
| FI-110 | Stays as change events. Daily full snapshot is FI-140 |
| FI-001..007, FI-141/142 | Account-type routing rules apply (FOPS-40) |
| All of FI-127..FI-140, FI-067..069 | Channel = simulated TIBCO (SPEC_ENHANCEMENTS FOPS-02) |

---

## 4. New FileOps requirements

- **FOPS-32 Test-file mode.** Any inbound client or partner file can be marked as a test: by a test indicator in the file (for example the NACHA file header test flag where used, a configurable record field), by a file-name prefix (`TEST_`), or by the client choosing "Test file" on upload. Test files run the full pipeline in sandbox mode (FOPS-30): parse, validate, control totals, business checks and a results report, and they never load into domain tables or go to PEP+/PayPlus.
- **FOPS-33 Test results back to the sender.** The results report (accepted and rejected records with reasons) goes to the client's File Services screen and, for host-to-host clients, as a response file (FI-124 format). Partners get an ack/nack in their usual format.
- **FOPS-34 Partner test data packs.** For each outbound interface (for example FI-037, FI-040, FI-068, FI-130, FI-137, FI-138), SAM can generate a test file from seed data or from AGT-26, marked as test, for partner integration testing. Test runs are kept apart in run history with a "Test" badge.
- **FOPS-35 Host file names.** Every interface config carries `host_file_name` (exact or pattern with date tokens such as `PPEXC02.D{YYMMDD}`), shown in the console and searchable. Operators can find a run by host file name.
- **FOPS-36 Configurable partners.** One reusable pattern for partners whose formats are not fixed yet (XAA, Diamond): layout from the layout designer, source query from the semantic layer or a saved query, schedule, channel and destination, all under maker-checker. Seed one sample layout each.
- **FOPS-37 Print-image report parsing.** Parse mainframe print-image text reports: ASA carriage control in column 1 (`1` new page, `0` double space, `-` triple space, `+` overprint), page headers, and key extraction rules (regex or fixed positions) to find company ID, account number, report date and report product code on each page. Used by Special Reports (SRP-03).
- **FOPS-38 Report splitting.** One inbound report file holding many companies is split by the extracted keys into one report instance per company (and per account where the key exists), each indexed for search and entitlement checks. Pages with no key go to the repair queue.
- **FOPS-39 Directory change impact.** When FI-050/059/060 remove or change a bank, list affected recipient accounts, templates and payee approvals, alert the client admins, and block new payments to removed routing numbers or BICs.
- **FOPS-40 Account-type routing.** BAI2 files from each host (checking/DDA, IMMA, savings/MMDA, loan, CD) map to account types (SPEC ACCT-16). An account number that appears in a file for the wrong account type, or is unknown, goes to the repair queue with the file and account type shown. The interface detail screen shows counts per account type per run.

---

## 5. Special Reports (report products)

Pre-built reports produced by host systems (PEP+, ACH operations, EDI translator, Account Analysis, mainframe) and delivered to companies through the portal. This is a separate module from the on-demand reports in `SPEC_ENHANCEMENTS.md` Section 3.

- **SRP-01 Report product catalogue** (`backend/app/sam/report_products.yaml`): product code, name, description, source system and interface (FI-131..135, FI-013, FI-018), format (print-image, PDF, CSV, X12), frequency, split key (company, account), retention (default 7 years), required product enrollment (for example ACH special reports need ACHO), fee code for delivery.
- **SRP-02 Seed report products:** ACH return detail, ACH NOC report, ACH settlement report, ACH originator activity summary, ACH exposure report, ACH prenote report, ACH authorization rule listing (from PEP+), PEP+ file acknowledgement report, PEP+ rejected batch report, EDI 820 remittance report, EDI 822 account analysis report, EDI translation error report, account analysis statement, account analysis service detail, positive pay final disposition report, ARP reconciliation reports (link FI-075..077), loan billing notice, interest statement, and "Miscellaneous" for anything not yet catalogued.
- **SRP-03 Ingestion:** inbound report files are parsed with FOPS-37, split with FOPS-38, stored as files under `backend/data/files/special_reports/`, and indexed in a `special_report` table (product, company, account, report date, pages, size, source run).
- **SRP-04 Client screen "Special Reports":** list with filters (report product, account, date range with SPEC §5.5 presets, read/unread), viewer for print-image text (monospace, page navigation, find in report, page breaks kept), PDF viewer, CSV preview, download single or bulk ZIP, print.
- **SRP-05 Search inside reports:** full-text search across a company's special reports (SQLite FTS5) by account number, amount, trace number or text.
- **SRP-06 Entitlements:** permission `reports.special.<product_code>.view` with account scope; a user only sees pages for accounts they can see.
- **SRP-07 Enrollment:** report products are enrolled per company in SAM (as features of products in SAM-56 or as their own items), included or available per Class of Service (SAM-67).
- **SRP-08 Availability alert:** new alert type "Special report available" per product.
- **SRP-09 Conversion:** print-image reports can be downloaded as PDF (rendered with page layout kept). EDI 820/822 also show a readable table view.
- **SRP-10 SAM view:** bank staff see delivery status per report product per company, missing reports (expected but not received, from the interface SLA), and reports in the repair queue.
- **SRP-11 Billing:** report deliveries count toward FI-138 billing counts.
- **SRP-12 Retention and purge** under PJ-11.

---

## 6. New batch jobs

| ID | Job | Schedule | Depends on |
|---|---|---|---|
| BJ-23 | Secure message housekeeping: auto-close resolved threads after N days, expire shared documents (SPEC MSG-07), archive closed threads | Daily 01:30 | — |
| BJ-24 | Scheduled alert evaluation: balance and target alerts after each BAI load, loan due reminders, ACH rule expiry warnings, recurring and future-dated payment reminders | After FI-001..007, FI-141/142 loads; daily 06:00 | Those loads |
| BJ-25 | Future-dated payment warehouse: move items due today into release queues, re-check limits, entitlements and recipient status (hold/prenote) before release, alert on any that fail | Business days 00:30 and before each rail window | BJ-05 |
| BJ-26 | Billing extract build for FI-137/138 (aggregate usage counts, enrollment changes) | Daily 21:45; month-end final | All day's activity |

---

## 7. Purge job family

**Replaces the single BJ-14.** Each purge job has its own retention (set in SAM Configuration, SAM-103), runs in small chunks under the SQLite write lock, respects legal holds (SAM-37), writes a purge log (counts per table, oldest and newest purged dates), and can run in dry-run mode that only reports what would be removed.

| ID | Data | Default retention |
|---|---|---|
| PJ-01 | Expired sessions, refresh tokens, step-up challenges | 30 days |
| PJ-02 | Login events and device history | 2 years |
| PJ-03 | In-app alerts (read and archived) | 13 months |
| PJ-04 | Notification delivery log and dev outbox | 13 months (dev outbox: 30 days) |
| PJ-05 | Secure message attachments past expiry | At expiry |
| PJ-06 | Closed secure message threads | 7 years |
| PJ-07 | Export job files | 7 days |
| PJ-08 | Report run output files | 90 days (definitions and run metadata kept 7 years) |
| PJ-09 | Payment import files and import errors | 13 months (import run summary kept 7 years) |
| PJ-10 | FileOps staging records and reject records (resolved) | 90 days |
| PJ-11 | FileOps archived files and special report files | 7 years |
| PJ-12 | TIBCO message log | 13 months |
| PJ-13 | Agent run logs and tool call payloads | 13 months (usage totals kept 7 years) |
| PJ-14 | Balances, transactions, statements, payments | 7 years |
| PJ-15 | Check images index entries | 7 years |
| PJ-16 | Draft payments and drafts never submitted | 90 days |
| PJ-17 | Cancelled and deleted users' personal data (masking, keeping audit references) | 7 years after closure |
| PJ-18 | Audit events | Never purged by default (bank can set 10 years) |

---

## 8. Build phase

| Phase | Scope | Exit check |
|---|---|---|
| **25. FileOps addendum** | FI-127..142, Section 3 edits, FOPS-32..40, SRP-01..12, BJ-23..26, PJ-01..18 | A rule created in PEP+ arrives on FI-127 and shows in the portal as "Source: PEP+"; an ACH review item from FI-128 is returned before 2 PM and goes out on FI-040; a test NACHA file runs end to end with results and loads nothing; PPEXC02 → decision → ISO2 → PPDEC02 → final disposition (FI-136) shows the full trail on one exception; BOFCBILLSVC2 and the count file match R-BIL-02/03 totals; a multi-company print-image report splits into per-company Special Reports with only entitled pages visible; every purge job runs in dry-run and real mode and skips accounts under legal hold |

Tests to add: layouts and golden files for every new FI; print-image parsing with ASA control characters; split-by-key with missing keys; test-file isolation (assert zero rows in domain tables); billing count totals equal semantic-layer measures; purge respects retention and legal hold.

---

## 9. Open questions (build continues with the defaults)

| Question | Default used |
|---|---|
| What is **"SMS"** in "SMS/ARP"? (host system name for positive pay) | Treated as the name of the ARP host; partner shown as "SMS/ARP" |
| Direction of **PPDEC02**: decisions from the host to eTreasury, or from eTreasury to the host? | Inbound (host-recorded decisions and defaults); ISO2 is the outbound decision file |
| What is **"ACH review post"** exactly: post-pay review of all debits, or only items flagged by PEP+? | Items PEP+ flags for review on enrolled accounts |
| What is **Diamond**? (system, format, data) | Configurable partner placeholder, FI-139 |
| Is the fourth BAI account type **IMMA** (insured money market)? The note reads "IMBA" | Treated as IMMA with its own host files FI-141/142 |
| "ACH auth exec — test data, payment files": separate authorization exception decision file, plus test files? | Yes: FI-130 for decisions, FOPS-32..34 for test files |
| Exact host file names other than PPEXC02, PPDEC02, ISO2 and BOFCBILLSVC2 | Configurable placeholders as listed in Section 2 |
| Account Analysis count file: per item type per day, or monthly totals? | Daily per company, account and fee code, with a month-end final file |
