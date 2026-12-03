# eTreasury Platform — Prototype Build Specification

**Version:** 1.1 · **Date:** 2 Oct 2026 · **Owner:** Brijesh (Hexaware DnS)
**Target builder:** Claude Code
**Stack:** React 18 + TypeScript (frontend), Python 3.12 + FastAPI (backend), SQLite (single local file)
**Runtime:** Runs locally on a laptop with no Docker. One command starts backend and frontend (or two terminals).
**Theme:** White and green, primary `#54B848`

**Changes in 1.1:** SQLite in place of PostgreSQL; no Docker, Redis, Celery or MailHog (in-process equivalents); exhaustive filter catalogues for transactions (§7.5A), account types (§7.4A), date options (§5.5) and payments by rail and sub-type (§7.7A).

---

## How to use this document (instructions for Claude Code)

1. Read the whole document before writing code. Sections 3 to 6 define the foundation that every module depends on.
2. Build in the phase order given in Section 13. Do not start a phase until the previous phase passes its acceptance checks.
3. Every module in Section 7 lists: screens, functional requirements (numbered `MOD-xx`), business rules, and acceptance criteria. Treat each numbered requirement as a checklist item. Keep a `docs/TRACEABILITY.md` file that maps every requirement ID to the files and tests that implement it.
4. All external systems (core banking, Fedwire, SWIFT, ACH operator, RTP/FedNow, OFAC lists, Salesforce, email, SMS) are **simulated** inside the backend. Section 10 defines the simulators. Nothing calls a real external service.
5. When something is unspecified, pick the behaviour a commercial bank treasury product would have, write the decision in `docs/DECISIONS.md`, and keep going.
6. Ship working software at the end of every phase: seeded SQLite database, app starts locally with the run scripts in Section 4.3, passing tests. Do not add Docker files.
7. The bank brand in the UI is a placeholder ("Demo Bank" with a configurable name and logo). Do not use any real bank's name, logo or wording.

---

## 1. Purpose and scope

Build a full-featured commercial eTreasury (cash management) portal prototype that a bank offers to its business clients (corporates, mid-market companies, small businesses, public entities) and to a limited set of retail/B2C use cases. It must let a client company:

- See balances and transactions across hundreds of accounts in one place
- Move money: internal transfers, book transfers, ACH, domestic wires, international SWIFT wires, instant payments (RTP/FedNow), tax and child-support payments
- Control who can do what through entitlements, limits and approval workflows
- Protect itself from fraud: check positive pay, ACH positive pay, payee positive pay, behavioural fraud scoring, sanctions screening
- Manage liquidity: sweeps, cash concentration, cash positioning, forecasting
- Manage checks, deposits, receivables and loans
- Receive alerts, run reports, export data, and talk to the bank through secure messages and service requests
- Learn the product through an in-app academy and contextual help

It also includes a **Bank Back Office** console for bank staff: client onboarding, entitlement setup, payment operations, fraud operations, message handling and platform configuration.

### 1.1 Out of scope for the prototype
- Real connectivity to any payment network or core banking system (all simulated)
- Real money movement, real KYC vendor calls, real card issuing
- Production-grade HSM/key management (use local libraries with clear TODO markers)

---

## 2. Source notes and how they map to this spec

The notes below were captured while walking through an existing treasury app. Each is mapped to the module that covers it. Items marked **GAP** are weaknesses observed in the existing app that this prototype must fix.

| # | Note (as captured) | Interpretation | Covered in |
|---|---|---|---|
| 1–2 | Treasury monitor | Real-time treasury overview / cash position monitor | 7.3 Dashboard, 7.12 Liquidity |
| 3 | Customer – dev | Customer environments (dev/UAT/prod) and customer profile | 7.22 Back Office |
| 4 | Loan / accounts (companies) | Loan and deposit accounts per company / legal entity | 7.4 Accounts, 7.15 Loans |
| 5 | Views / widgets | Saved views and dashboard widgets | 7.3 Dashboard |
| 6, 16 | Transfer (internal transfer) | Internal account-to-account transfers | 7.6 Transfers |
| 7, 15 | Shortcut widget / manage / view alerts; shortcut against each | Quick-action shortcuts on widgets and on every account row | 7.3, 7.4 |
| 8, 11, 12, 34 | eLearning / help, video tutorials, academy, alerts guide | Learning centre with video tutorials, courses, guides | 7.20 Help & Academy |
| 9 | Customer – reset | User password / MFA / token reset | 7.2 Security, 7.21 Admin |
| 10 | Refresh account balance / transactions | On-demand refresh of balances and transactions | 7.4 |
| 13 | 6.17 customer see | Release/version visible to customer, "what's new" | 7.20 |
| 14 | Help (is not current) — **GAP** | Help content must be versioned and kept in sync with releases | 7.20 |
| 17 | View alerts (check positive pay) | Positive pay exceptions surface as alerts | 7.10, 7.18 |
| 18, 35 | Manage alert delivery – email settings; delivery method | Per-alert delivery channel preferences | 7.18 |
| 19 | Customize dashboard (whatever screen they want to see) | Drag-and-drop dashboard and landing page choice | 7.3 |
| 20, 23, 25 | Manage banks (add bank for payments), approval of bank, first-time setup for new bank | Beneficiary bank / counterparty management with approval | 7.9 Payees |
| 21–22 | SWIFT international transfer | Cross-border wires (MT103 / pacs.008) with FX | 7.7 Payments |
| 24 | System admin can add users | Company administrator user management | 7.21 |
| 26–28 | Message dashboard; create message / call; message specialist – Salesforce | Secure messaging and service requests routed to bank specialists (CRM integration) | 7.19 |
| 29 | Alerts | Alerts centre | 7.18 |
| 30–31 | Payment; one-time payment | Ad-hoc payments | 7.7 |
| 32–33 | Configurable variable approvers vs fixed approval system | Both approval models must be supported | 7.8 Approvals |
| 36 | No SMS/text notification — **GAP** | Add SMS and push as delivery channels | 7.18 |
| — | SAM | Secure Access Manager: entitlements and roles | 6, 7.21 |
| 37 | Accounts: manage accounts, authority, current day, prior day | Account management, account-level authority, current-day and prior-day reporting | 7.4 |
| p3 | Current / opening / closing / 1-day float | Balance types incl. ledger, available, collected, 1-day and 2+-day float | 7.4 |
| p3 | Multiple accounts, 100s of checking accounts | Must scale to 1,000+ accounts per client | 7.4, 12 |
| p3 | No aggregate view — **GAP** | Aggregate views by entity, currency, account group, bank | 7.4 |
| p3 | Search last 30/60/90 | Date presets plus custom ranges | 7.5 |
| p3 | Pending / posted transactions, cheque number | Transaction status and check-number search | 7.5 |
| p3 | CDA | Controlled disbursement accounts with presentment reporting | 7.4, 7.11 |
| p3 | Loan | Loan accounts | 7.15 |
| p3 | 7 years of options | 7-year history retention and search | 7.5, 12 |
| p3 | Multiple separated | Separate books / entities / segregated reporting | 7.4 |
| p3 | SWIFT, multiple books | MT940/942 and camt.053/052 reporting; multi-bank accounts | 7.4, 7.17 |
| p3 | Export big functionality: transaction group, amount, transaction codes | Rich export with BAI2 type codes, grouping, totals | 7.17 |
| p4 | Transaction search back only a year, only 200 results — **GAP** | Search 7 years, paginate unlimited results, server-side | 7.5 |
| p4 | No saved search — **GAP** | Saved and shared searches | 7.5 |
| p4 | Import payments | Bulk payment file import | 7.7 |
| p4 | Holiday calendar – 7 years | Business-day calendar per rail and currency, 7 years | 7.7, 7.22 |
| p4 | Payment centre (only send): pending, search, payment type, reverse txns, reverse payments, reject, delete, advanced search | Payment Centre work queue | 7.7 |
| p4 | View payment history | Payment history and audit trail | 7.7 |
| p4 | Awaiting transmission – ISO layer rejecting | ISO 20022 validation and transmission status, with repair | 7.7 |
| p4 | PayPlus | Payment hub (simulated) | 10 |
| p4 | Recurring payments | Recurring schedules | 7.7 |
| p4 | Bulletins | Bank bulletins / announcements | 7.19 |
| p4 | Summary / detailed report | Report variants | 7.17 |
| p5 | Payment templates: CCD, child support, tax | ACH template types incl. CCD, PPD, CTX, IAT, child support (DED), tax (TXP) | 7.7 |
| p5 | Wires, ACH | Rails | 7.7 |
| p5 | Both B2B / B2C | Corporate and consumer payees and SEC codes | 7.7, 7.9 |

### 2.1 Capability domains added beyond the notes
Fraud management, sanctions screening, ACH positive pay and debit blocks, payee positive pay, instant payments, FX, liquidity and sweeps, cash forecasting, receivables and lockbox, remote deposit capture, check services (stop payments, images), virtual accounts, commercial cards, statements and documents, host-to-host file exchange, open API and webhooks, ERP connectors, AI treasury assistant, full audit, bank back-office console.

---

## 3. Design principles

1. **Aggregate first.** Every list of accounts or transactions can be grouped and totalled by legal entity, account group, currency, bank and account type. A user with 800 accounts should never need to open accounts one at a time.
2. **No hidden limits.** All searches are server-side, paginated and exportable. No 200-row caps. History back 7 years.
3. **Dual control everywhere money or permissions change.** Anything that moves money, adds a payee, changes a limit or changes an entitlement can be put under approval.
4. **Every action audited.** Who, what, when, from where, before and after values.
5. **Explain status.** Every payment, file and exception shows its current status, the full lifecycle timeline, and the reason for any rejection in plain words.
6. **Shortcuts on everything.** Each account row, each widget and each transaction has a context menu with the next likely actions (transfer from, pay from, view statement, set alert, stop payment).
7. **Help that matches the release.** Help articles are tied to the release version and screen ID so they cannot drift.
8. **Accessible and fast.** WCAG 2.2 AA. Pages render first data in under 1.5 s on seeded data.

---

## 4. Technology stack

### 4.1 Frontend
| Concern | Choice |
|---|---|
| Build | Vite 5, React 18, TypeScript 5 (strict) |
| Routing | React Router 6 (data routers) |
| Server state | TanStack Query 5 |
| Client state | Zustand (UI prefs, session) |
| Forms | React Hook Form + Zod (schemas mirror backend Pydantic models; generate TS types from OpenAPI with `openapi-typescript`) |
| Tables | TanStack Table 8 with virtualisation (`@tanstack/react-virtual`); server-side sort/filter/paginate; column chooser, pinning, grouping, totals row |
| Charts | Recharts (plus `visx` if a chart type is missing) |
| Dashboard grid | `react-grid-layout` |
| Styling | Tailwind CSS 3 with design tokens (Section 5); Radix UI primitives for accessible menus, dialogs, tabs, popovers |
| Icons | `lucide-react` |
| Dates/money | `date-fns`, `date-fns-tz`; money handled as string decimals from API and formatted with `Intl.NumberFormat` |
| i18n | `react-i18next` (en-US default; structure ready for es, fr) |
| Real-time | Native WebSocket client with reconnect, consuming `/ws` events |
| File upload | `react-dropzone` |
| Video | HTML5 video player for academy tutorials |
| Testing | Vitest + React Testing Library; Playwright for E2E; `axe-core` accessibility checks |
| Mocking in dev | MSW only for component tests; the app runs against the real backend |

### 4.2 Backend
| Concern | Choice |
|---|---|
| Framework | FastAPI (async), Uvicorn |
| Models/validation | Pydantic v2 |
| ORM / migrations | SQLAlchemy 2.0 (async) + Alembic (use `render_as_batch=True` so ALTER TABLE works on SQLite) |
| Database | SQLite 3 via `aiosqlite`, one file at `backend/data/etreasury.db`. See 4.4 for the rules that keep it fast and portable. |
| Cache / pub-sub / locks | In-process: `cachetools` TTL caches, an `asyncio` event bus for domain events and WebSocket fan-out, `asyncio.Lock` per key for critical sections |
| Background jobs | APScheduler (`AsyncIOScheduler`) running inside the API process for schedules (cut-offs, recurring payments, multi-bank file drops, sweeps, end of day, report schedules). Long jobs (big exports, large imports, seeding) run as `asyncio` tasks tracked in a `job` table with progress, so the UI can poll or receive WebSocket progress events. |
| Auth | OAuth2 password flow + JWT access (15 min) and rotating refresh tokens (httpOnly cookie); TOTP MFA (`pyotp`); WebAuthn passkeys (`webauthn` lib) as optional second factor |
| Password hashing | Argon2id (`argon2-cffi`) |
| File formats | Own parsers/generators for NACHA, BAI2, CSV; `lxml` + XSD validation for ISO 20022 (pain.001, pain.002, pacs.008, pacs.002, camt.052/053/054); SWIFT MT103/MT940/MT942 text builders and parsers |
| PDF | WeasyPrint for statements, advices and reports |
| Excel | `openpyxl` |
| Search | SQLite FTS5 virtual tables for transaction descriptions, counterparty names, payees and help articles; fuzzy name matching in Python with `rapidfuzz` |
| Fraud ML | scikit-learn (IsolationForest + gradient boosting) trained on synthetic data at seed time; rules engine in Python |
| AI assistant | Provider-agnostic LLM client interface; default implementation uses a local stub that answers from tool calls; optional Anthropic API key via env |
| Email | Simulated: messages written to a `dev_outbox` table (and `.eml` files under `backend/data/mail/`), viewable at `/dev/mailbox` in the app |
| SMS / push / voice | Simulated gateways writing to the same `dev_outbox` table, viewable at `/dev/sms-outbox` |
| File storage | Local folder `backend/data/files/` (statements, images, exports, uploads) behind a `FileStore` interface |
| Testing | pytest, pytest-asyncio, httpx AsyncClient, factory-boy, Hypothesis for parsers |
| Lint/format | ruff, mypy (strict on `app/`) |

### 4.3 Running locally (no Docker)
Prerequisites: Python 3.12, Node.js 20+. Nothing else to install (no database server, no Redis, no Docker).

Provide both `scripts/*.sh` (macOS/Linux) and `scripts/*.ps1` (Windows PowerShell) with the same names:

| Script | What it does |
|---|---|
| `setup` | Creates `backend/.venv`, installs Python deps (`pip install -e backend[dev]`), runs `npm install` in `frontend/`, copies `.env.example` to `.env` if missing |
| `migrate` | `alembic upgrade head` |
| `seed` | Runs `python -m app.seed --scale small` (accepts `--scale medium|large` and `--reset`) |
| `dev-backend` | `uvicorn app.main:app --reload --port 8000` (scheduler and simulators start inside this process) |
| `dev-frontend` | `npm run dev` on port 5173 with a Vite proxy for `/api` and `/ws` to port 8000 |
| `dev` | Starts both (uses `concurrently` from npm) |
| `test` | `pytest` then `npm test` |
| `e2e` | Starts both servers against a fresh test database, runs Playwright |
| `reset` | Deletes `backend/data/` and re-runs migrate and seed |

First run: `scripts/setup`, `scripts/migrate`, `scripts/seed`, `scripts/dev`, then open `http://localhost:5173`. Put these steps at the top of `README.md`.

`.env.example` keys: `DATABASE_URL=sqlite+aiosqlite:///./data/etreasury.db`, `SECRET_KEY`, `FERNET_KEY`, `ENV=dev`, `BANK_TZ=America/New_York`, `SIMULATOR_TICK_SECONDS=120`, `SEED_SCALE=small`, `ANTHROPIC_API_KEY=` (optional). On first start, if `SECRET_KEY` or `FERNET_KEY` is empty, generate them and write them to `.env`.

### 4.4 SQLite rules
SQLite is the store for now. Write the code so a later move to PostgreSQL only needs a new `DATABASE_URL` and a migration pass.
- On every connection set: `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA cache_size=-200000; PRAGMA temp_store=MEMORY;`
- One writer at a time: route all writes through a single `asyncio` write lock in the unit-of-work so background jobs and API requests never hit `database is locked`. Reads run concurrently.
- **Money:** a custom SQLAlchemy type `Money` that stores amounts as integer minor units (`BIGINT`, e.g. cents × 100 for 4-decimal precision) plus a `currency` column, and returns `Decimal`. Never store money as REAL/float. Totals use `SUM` on the integer column.
- **Dates and times:** a custom `UTCDateTime` type storing ISO-8601 UTC text; business dates stored as `YYYY-MM-DD` text so range filters use the index.
- **UUIDs:** stored as 16-byte BLOB or 36-char text via a portable type; pick one and use it everywhere.
- **JSON columns:** SQLAlchemy `JSON` type (SQLite JSON1 functions are available for filtering).
- **Arrays** (tags, channels, reason codes): JSON arrays, or a child table where you need to filter on them (tags → `transaction_tag` table).
- **No partitions:** instead, composite indexes on the columns used by filters and sorts (Section 8.2), and keyset (cursor) pagination so deep pages stay fast.
- **Full-text:** FTS5 tables kept in sync by triggers.
- **Row isolation:** no database row-level security in SQLite, so the repository layer is the only guard. Every repository method takes a `TenantContext` and adds `company_id` to every query. A test sweeps all repositories to prove company A cannot read company B.
- **Backups:** `scripts/backup` copies the DB with the SQLite online backup API.

---

## 5. Visual design system

### 5.1 Brand tokens
| Token | Value | Use |
|---|---|---|
| `--brand-500` | `#54B848` | Primary buttons, active nav, focus accents, positive values |
| `--brand-600` | `#45A03A` | Primary hover |
| `--brand-700` | `#378A2E` | Pressed, text on light green (AA contrast) |
| `--brand-50` | `#F1F9EF` | Selected rows, active nav background |
| `--brand-100` | `#DDF1D9` | Badges, chips |
| `--brand-200` | `#B9E3B2` | Chart secondary |
| `--surface` | `#FFFFFF` | Page and cards |
| `--surface-muted` | `#F7F9F7` | App background behind cards, table header |
| `--border` | `#E3E8E2` | Card and input borders |
| `--text` | `#1C2B1A` | Primary text |
| `--text-muted` | `#5E6B5C` | Secondary text |
| `--danger` | `#D64545` | Errors, debits in red when user enables it, rejects |
| `--warning` | `#E3A008` | Pending approval, cut-off warnings |
| `--info` | `#2F80ED` | Informational |

Note: white text on `#54B848` fails AA for small text. Primary buttons use `--brand-700` text-on-white for small labels or white text at 600 weight 15px+ on `--brand-600`. Run contrast checks in CI.

Dark mode: not required. Build tokens so it can be added.

### 5.2 Layout
- **Top bar** (white, 64 px): bank logo left, global search (accounts, payees, payments, transactions, help), company switcher (for users with access to several client companies), alerts bell with count, messages icon with count, help "?" opening contextual help, user menu.
- **Left nav** (white, 248 px, collapsible to 72 px icon rail): Dashboard, Accounts, Transactions, Transfers, Payments, Approvals, Payees, Fraud & Positive Pay, Liquidity, Checks, Receivables, Loans, Cards, Statements & Documents, Reports & Exports, Files, Alerts, Messages, Academy & Help, Administration. Active item: green left bar 3 px, `--brand-50` background, `--brand-700` text. Items hidden when the user lacks entitlement.
- **Content**: max width 1600 px, 24 px gutters, cards with 12 px radius, 1 px border, no heavy shadows.
- **Responsive**: works down to 375 px wide. Below 1024 px the nav becomes a drawer and tables switch to card lists with key fields.

### 5.3 Visual character
Keep it clean and dense. Bank users scan numbers, so:
- Tabular numerals (`font-variant-numeric: tabular-nums`), right-aligned amounts, currency code beside the amount.
- Font: Inter (Google Fonts).
- Status chips: green (completed/approved), amber (pending/awaiting approval), blue (in progress/transmitted), red (rejected/failed/exception), grey (draft/cancelled).
- Charts in the green family with one contrasting accent (slate `#334155`) for comparisons.
- Empty states with a one-line explanation and the obvious next action.

### 5.4 Shared components to build first
`AppShell`, `NavRail`, `TopBar`, `PageHeader` (title, breadcrumbs, primary action, secondary actions), `DataTable` (server-side, virtualised, column chooser, grouping, totals, saved views, export button, row context menu), `FilterBar` (chips + advanced drawer), `DateRangePicker` (presets: Today, Yesterday, Current day, Prior day, Last 7/30/60/90 days, MTD, QTD, YTD, Last year, Custom up to 7 years), `AmountInput` (currency-aware, no floats), `AccountPicker` (searchable, grouped by entity, shows available balance), `PayeePicker`, `StatusChip`, `Timeline` (lifecycle events), `ApprovalPanel`, `MfaChallengeDialog`, `ConfirmDialog`, `KpiCard`, `WidgetFrame`, `EmptyState`, `FileDropzone`, `Toast`, `Drawer`, `Stepper` (for wizards), `HelpLink` (opens the article tied to the current screen ID).

### 5.5 Date options catalogue (used by every date filter in the app)
The shared `DateRangePicker` offers all of these. Each screen picks which apply, but transactions, payments, balances, reports and exports offer the full list.

**Which date to filter on** (a dropdown beside the range, options vary by screen):
- Transactions: posted date, value date (effective), as-of/report date, pending expected-posting date, check issue date (when matched), check paid date
- Payments: created date, submitted date, approved date, value/effective date, settlement date, transmitted date, completed date, returned date, last updated date
- Positive pay: issue date, presented date, decision date, decision cut-off date
- Statements/documents: statement period, document date

**Relative presets:**
Current day (intraday), Prior day, Today, Yesterday, Last business day, Last 2 business days, Last 5 business days, This week, Last week, Week to date, Last 7 days, Last 14 days, Last 30 days, Last 60 days, Last 90 days, Last 120 days, Last 180 days, Last 365 days, Month to date, Last month, Last 3 months, Last 6 months, Quarter to date, Last quarter, Year to date, Last year, Fiscal year to date, Last fiscal year (uses the company fiscal year setting), Last 2 years, Last 3 years, Last 5 years, Last 7 years (full retention).

**Absolute options:** single date, date range (from–to), specific month (month picker), specific quarter, specific year, specific statement period.

**Forward-looking presets** (payments, scheduled items, forecasts, recurring series, loan due dates): Tomorrow, Next business day, Next 7 days, Next 30 days, Next 90 days, This month (remaining), Next month, Custom future range.

**Rules:**
- Business-day presets use the bank calendar (6.5).
- Range limit: 7 years back for history. No other cap.
- Time-of-day filter for current-day views (e.g. received after 10:00 ET).
- The chosen preset is stored by name in saved searches, so "Last 30 days" stays relative when the search is reopened.
- Weekend/holiday toggle: include or exclude non-business days in charts and daily totals.

---

## 6. Platform foundation

### 6.1 Tenancy model
- **Bank** (single in the prototype, configurable name/logo/colours)
- **Client Company** (a customer of the bank). May have a parent and child companies (corporate hierarchy).
- **Legal Entity** (one or more per company; each has tax ID, address, country)
- **Account** (belongs to one legal entity; may be at Demo Bank or at another bank for multi-bank reporting)
- **Account Group** (user-defined grouping, e.g. "West region payroll")
- **User** (belongs to one company; may be granted access to other companies in the same hierarchy)
- **Bank Staff User** (back-office; separate role set)

All client data rows carry `company_id`. Enforce row-level isolation in the repository layer (SQLite has no row-level security; see 4.4).

### 6.2 Entitlements (SAM — Secure Access Manager)
Three-layer model:
1. **Company services**: what the bank has enabled for the company (e.g. ACH origination on, international wires off), with company-level limits (daily ACH credit limit, daily wire limit, per-transaction limit, exposure limit for ACH by settlement days).
2. **Roles**: bundles of permissions. Seed these system roles: Company Administrator, Treasury Manager, Payment Initiator, Payment Approver, Payment Releaser, Viewer / Information Reporting only, Positive Pay Decisioner, Receivables Clerk, Auditor (read-only including audit log), Card Administrator. Company admins can create custom roles.
3. **User grants**: per user, per service, per account, per action, with user-level limits. Actions: `view`, `initiate`, `edit`, `approve`, `release`, `cancel`, `decision`, `export`, `admin`.

Rules:
- A user can never receive more than the company has. A company admin can never grant beyond what they hold, except where they are explicitly marked "can grant".
- Entitlement changes go through dual admin approval when the company has "dual administration" turned on (default on).
- Account-level authority (note 37 "authority"): per account, which users can view, transfer from, pay from, and decision positive pay.
- Every API endpoint declares its required permission via a dependency (`require("payments.wire.initiate", account_id=...)`). The frontend reads `/me/entitlements` to hide or disable UI, but the backend is the authority.

### 6.3 Limits
Limit types at company, user and account level: per transaction, daily, weekly, monthly, by rail (book, ACH credit, ACH debit, domestic wire, international wire, RTP, FedNow), by SEC code, by currency. Limit checks happen at initiation, at approval and at release. Show remaining limit in the payment form.

### 6.4 Audit
Append-only `audit_event` table: `id, occurred_at, company_id, actor_user_id, actor_type (client|bank|system), impersonated_by, ip, user_agent, device_id, session_id, action, object_type, object_id, before_json, after_json, outcome, reason`. Hash-chained (each row stores SHA-256 of previous row hash + own payload) so tampering is detectable; provide a verify endpoint. Audit viewer in Admin and Back Office with filters and export.

### 6.5 Business calendars
- Calendar per rail and per currency (USD-Fedwire, USD-ACH, USD-RTP (24x7x365), USD-FedNow (24x7x365), plus EUR-TARGET2, GBP, CAD, INR, JPY, AUD, CHF, SGD, CNY, MXN at minimum).
- Seed 7 years of holidays (3 past, current, 3 future) for US Federal Reserve and the listed currencies (best-effort lists, editable in Back Office).
- Cut-off times per rail and product, in bank time zone (America/New_York default), editable in Back Office.
- Functions: `is_business_day`, `next_business_day`, `effective_date_for(rail, requested_date)`, `cutoff_status(rail, now)`.

### 6.6 Money and FX
- All amounts as `Decimal`, stored as integer minor units with the `Money` type (4.4), rounded per ISO 4217 minor units on display and on transmission.
- FX rate service (simulated): indicative rates updating every 60 s with small random walk; firm quotes valid 30 s with spread by client tier; deal booking returns a deal reference.

### 6.7 Real-time events
WebSocket `/ws` per session, fed by the in-process event bus. Events: `balance.updated`, `transaction.posted`, `payment.status_changed`, `approval.requested`, `alert.created`, `message.received`, `file.processed`, `fraud.case_updated`, `positive_pay.exception_created`. Frontend invalidates relevant TanStack Query keys on events.

### 6.8 Error and status vocabulary
Standard error body: `{ "error": { "code": "LIMIT_EXCEEDED", "message": "Plain-language message", "details": {...}, "trace_id": "..." } }`. Maintain `docs/ERROR_CODES.md` with every code and its user-facing text.

Payment status machine (shared by all rails):
`DRAFT → PENDING_APPROVAL → APPROVED → PENDING_RELEASE (if separate releaser) → SCHEDULED (future-dated) → SCREENING (sanctions + fraud) → ON_HOLD (fraud/sanctions review) → VALIDATING (ISO/NACHA format) → AWAITING_TRANSMISSION → TRANSMITTED → ACKNOWLEDGED → COMPLETED`
Side exits: `REJECTED_BY_APPROVER`, `REJECTED_BY_BANK`, `FORMAT_REJECTED` (repairable), `CANCELLED`, `DELETED` (drafts only), `RETURNED` (ACH return / wire return), `REVERSED`, `RECALLED`, `EXPIRED` (approval not completed before cut-off on the value date).
Every transition writes a `payment_event` with actor, timestamp, reason and payload.

---

## 7. Functional modules

Requirement IDs are stable. Use them in commit messages, tests and `TRACEABILITY.md`.

### 7.1 Sign-in, session and device

**Screens:** Login, MFA challenge, Forgot password, First-login setup (set password, enrol MFA, accept terms), Session timeout warning, Device management (in profile).

- **AUTH-01** Login with company ID + user ID + password. Rate-limit by IP and by user (5 failures → 15-minute lock; Back Office can unlock).
- **AUTH-02** MFA required on every login: TOTP app, WebAuthn passkey, or simulated hardware token (6-digit code shown in a dev "token viewer"). Email one-time code allowed only as fallback if the company enables it.
- **AUTH-03** Step-up MFA for high-risk actions: approving/releasing payments above a configurable threshold, adding or editing payees, changing entitlements, changing alert contact details, exporting full transaction history.
- **AUTH-04** First-login wizard: set password (min 12 chars, breach check against a bundled list of common passwords), enrol MFA, set security phrase (shown on login page to detect phishing), pick landing page, accept terms (versioned).
- **AUTH-05** Session: idle timeout 15 minutes with 2-minute warning dialog; absolute timeout 12 hours; single active session per user by default (company setting can allow multiple).
- **AUTH-06** Device fingerprint (browser, OS, screen, timezone, IP geolocation from a bundled sample DB). New device triggers an alert to the user and adds risk to fraud scoring.
- **AUTH-07** Self-service password reset with MFA proof; admin reset (note 9 "customer reset") of password, MFA enrolment and locked status, under dual admin approval if enabled.
- **AUTH-08** Login history visible to the user (last 90 days) and to admins.
- **AUTH-09** Impersonation for bank support staff ("view as user"), read-only, time-boxed 30 min, requires a case number, banner shown, audited.

### 7.2 Profile and preferences
- **PREF-01** Display name, contact email, mobile number (verified by code), time zone, date format, number format, language.
- **PREF-02** Landing page choice (any top-level screen or a saved dashboard).
- **PREF-03** Default account, default date range, show debits as negative or in red.
- **PREF-04** Manage devices and passkeys; sign out other sessions.
- **PREF-05** Notification preferences shortcut (deep link into 7.18).

### 7.3 Dashboard and treasury monitor

**Screens:** Dashboard (multiple named dashboards per user), Widget gallery, Treasury Monitor (full-screen live view).

- **DASH-01** Users can create several dashboards, name them, set one as default, and share one with other users in the company (read-only copy).
- **DASH-02** Drag, drop and resize widgets on a 12-column grid. Layout saved server-side per user.
- **DASH-03** Widget gallery (each widget has settings: accounts or groups, date range, currency, chart/table toggle):
  1. Cash position summary (total ledger / available by currency, converted total in base currency)
  2. Balances by legal entity / account group / bank (stacked bar)
  3. Account list with balances (top N or a chosen group) with row shortcuts
  4. Intraday balance trend (today vs same day last week)
  5. 30/60/90-day balance history
  6. Cash forecast (next 13 weeks, see 7.12)
  7. Pending approvals (count and list, approve inline after MFA)
  8. Payments in flight (by status)
  9. Upcoming scheduled and recurring payments
  10. Positive pay exceptions due today with cut-off countdown
  11. Fraud alerts and open cases
  12. Recent alerts
  13. Unread secure messages and open service requests
  14. Controlled disbursement presentment (first/second presentment totals)
  15. Loan summary (outstanding, next payment, available credit)
  16. FX rates watchlist
  17. Cut-off clock (per rail, green/amber/red)
  18. Quick actions (configurable shortcut tiles: new transfer, new wire, new ACH from template, upload file, stop payment, decision exceptions, new message)
  19. Bank bulletins
  20. Academy: recommended next lesson
  21. Top counterparties (payments out / receipts in, last 30 days)
  22. Cards spend summary
- **DASH-04** Every widget has a header menu: refresh, settings, open full screen, export data, remove.
- **DASH-05** "Treasury Monitor" (notes 1–2): full-screen, auto-refreshing view designed for a wall screen or second monitor. Shows global cash position, movements since opening, large-value receipts and payments streaming in, exceptions, and cut-off clocks. Updates via WebSocket.
- **DASH-06** Default dashboards seeded per role (Treasury Manager, Payment Initiator, Approver, Viewer).
- **DASH-07** Refresh button on dashboard and on each widget re-pulls from the core simulator (note 10).

### 7.4 Accounts and information reporting

**Screens:** Accounts overview, Account detail, Account groups, Multi-bank accounts, Balance history, Current-day report, Prior-day report, Account settings (nickname, visibility).

- **ACCT-01** Accounts overview handles 1,000+ accounts: virtualised table, server-side paging, sort and filter by entity, group, bank, account type, currency, status, balance ranges.
- **ACCT-02** **Aggregate view (GAP fix):** group rows by legal entity, account group, bank, currency or account type with subtotals and grand total in base currency. Toggle between list, grouped, and tree (company → entity → account).
- **ACCT-03** Account types: checking/DDA, savings, money market, ZBA master and sub-accounts, controlled disbursement (CDA), lockbox, escrow, IOLTA/trust, loan (see 7.15), time deposit/CD, virtual accounts (7.14), foreign currency accounts, accounts at other banks (multi-bank).
- **ACCT-04** Balance types per account: ledger (opening and closing), current ledger, current available, collected, opening available, closing available, 1-day float, 2+-day float, total float, hold amount, overdraft limit, interest accrued, average ledger and average collected (MTD, YTD), plus for CDA: first presentment, second presentment, total presentment, and funding requirement. Balance codes map to BAI2 type codes (010, 015, 040, 045, 072, 074, 075, 100, 400, etc.) and are shown in a tooltip.
- **ACCT-05** Current-day vs prior-day reporting (note 37): toggle at page level. Current day shows intraday activity and latest balances with "as of" timestamp. Prior day shows final balances and all posted transactions for the previous business day.
- **ACCT-06** On-demand refresh (note 10) per account and for all accounts; shows last refreshed time and source (core, BAI file, MT940/942, camt).
- **ACCT-07** Row shortcuts (notes 7, 15): context menu and inline icon buttons on every account row: View transactions, Transfer from, Transfer to, Pay from (wire/ACH/RTP), View statement, Set balance alert, Stop payment (checking), Decision positive pay (if enrolled), Export, Add to group, Rename.
- **ACCT-08** Account detail page: header with balances, a 90-day balance chart, transactions tab, statements tab, alerts tab, services tab (what services this account is enrolled in: positive pay, ACH filter, sweeps, lockbox), users tab (who has authority on this account), details tab (routing/ABA, SWIFT BIC, IBAN where relevant, opened date, interest rate, branch).
- **ACCT-09** Account groups: user-defined and company-shared groups; any account may be in several groups.
- **ACCT-10** Multi-bank reporting: accounts at other banks loaded from MT940/MT942, BAI2 and camt.052/053 files (via 7.23 file exchange simulator). Marked with the source bank name and last update time.
- **ACCT-11** Separate books / segregated views (note "multiple separated"): user can define "books" (sets of accounts reported separately with their own base currency and access list).
- **ACCT-12** Account nicknames per user and per company. Masked account numbers (last 4) by default; reveal full number with entitlement, audited.
- **ACCT-13** Balance history up to 7 years with daily granularity; chart and table; export.
- **ACCT-14** Account verification letter (PDF) and account details sharing (generate a signed PDF with account and routing number for a counterparty).
- **ACCT-15** Account opening and closure requests as service requests (7.19) with document upload; status tracked.

### 7.4A Account types, views and filters catalogue

**ACCT-16 Account types** (stored as `account_type` + `account_subtype`; every type appears as a filter option and a grouping key):

| Category | Types |
|---|---|
| Demand deposit | Commercial checking (DDA), analysed checking, interest-bearing checking, small business checking, payroll account, operating account, disbursement account, concentration/master account |
| Structured | ZBA master, ZBA sub-account, target balance sub-account, controlled disbursement (CDA), controlled disbursement funding account, lockbox (wholesale), lockbox (retail), deposit-only account, positive-pay-only account |
| Savings and investment | Business savings, money market deposit (MMDA), time deposit / CD, sweep investment (money market fund), repo sweep, ECR (earnings credit) account |
| Fiduciary | Escrow, IOLTA, trust, client funds / segregated, tenant security deposit, public funds (collateralised) |
| Credit | Term loan, revolving line of credit, commercial mortgage, equipment loan, letter of credit (view), overdraft line, commercial card account |
| Foreign currency | Foreign currency DDA per currency (EUR, GBP, CAD, INR, JPY, AUD, CHF, SGD, CNY, MXN), multi-currency account (one number, many currency balances) |
| Virtual | Virtual account (child of a physical account), virtual account for collections, virtual account for payments-on-behalf-of |
| External | Account at another bank (reported via BAI2 / MT940 / MT942 / camt) |
| Consumer (B2C) | Personal checking, personal savings (for B2C users and sole proprietors) |

**ACCT-17 Account attribute filters** (all combinable): account type and subtype, legal entity, company (parent/child), account group, book, bank (Demo Bank or external bank name), currency, country, status (open, dormant, frozen, closed, pending open), relationship role (master, sub-account, standalone), services enrolled (positive pay, payee positive pay, reverse positive pay, ACH filter, ACH block, sweeps, lockbox, RDC, CDA, investment sweep, e-statements), balance ranges per balance type, overdrawn yes/no, below/above target balance, interest-bearing yes/no, opened date range, last activity date range, my authority on the account (view / transfer / pay / decision), nickname or number search (last 4 or full if entitled), tags.

**ACCT-18 Account views** (switchable on the Accounts screen, each saveable as a named view):
1. List (flat table)
2. Grouped (by entity, group, bank, currency, type, country, book) with subtotals
3. Tree (company → legal entity → master → sub-accounts)
4. Cards (tiles with balance and sparkline, good for small portfolios and mobile)
5. Balance matrix (accounts as rows, last N business days as columns)
6. Currency summary (one row per currency, converted base total)
7. Structure map (sweep/ZBA hierarchy as a visual tree with amounts on links)
8. Current day vs prior day side by side
9. Exceptions view (overdrawn, below target, frozen, positive pay exceptions pending)

**ACCT-19 Balance type selector:** user chooses which balance columns to show from the ACCT-04 list; default set per role.

### 7.5 Transactions and search

**Screens:** Transactions (all accounts), Transaction detail drawer, Saved searches, Check image viewer.

- **TXN-01** **Search scope (GAP fix):** 7 years of history. No result cap. Server-side cursor pagination; page size 50/100/250/500; "Export all results" runs as a background job for large sets.
- **TXN-02** Filters: accounts / groups / entities / books, date presets (current day, prior day, last 7/30/60/90, MTD, QTD, YTD, custom), status (pending, posted, memo-posted, reversed), debit/credit, amount range or exact, transaction type, BAI2 type code, bank reference, customer reference, check number or check range, payee/payer name (fuzzy), description text, rail (ACH, wire, RTP, FedNow, book, check, card, lockbox, RDC), currency.
- **TXN-03** **Saved searches (GAP fix):** save a filter set with a name; mark as personal or shared with the company; set one as default; schedule a saved search to be emailed as a report (7.17).
- **TXN-04** Pending vs posted shown as tabs and as a status column; pending items show expected posting date.
- **TXN-05** Transaction detail drawer: all fields, BAI2 code and description, bank and customer reference, addenda (ACH), remittance info (wire/RTP/ISO), check image front and back (simulated images generated with Pillow), related payment link (if originated in the portal), dispute/inquiry button that opens a service request pre-filled.
- **TXN-06** Grouping and totals: group by date, account, type code, counterparty, rail; totals and counts per group; grand totals for the full result set (computed server-side, not just the current page).
- **TXN-07** Column chooser, column order, width, and density saved per user per screen.
- **TXN-08** Bulk actions on selected rows: export, tag, add note, create dispute.
- **TXN-09** Tags and notes on transactions (company-shared), searchable, useful for reconciliation.
- **TXN-10** Reconciliation helper: mark transactions as reconciled; filter unreconciled; match to uploaded ERP open items (CSV) by amount and reference with a confidence score.

### 7.5A Transaction views and filters catalogue

**TXN-11 Transaction filter catalogue.** Every filter below is available in the advanced filter drawer, can be combined with AND, supports multi-select where it makes sense, and is saveable (TXN-03). Common ones are pinned as chips in the filter bar.

| Group | Filters |
|---|---|
| Scope | Accounts (multi), account groups, legal entities, companies in hierarchy, books, banks (Demo Bank / each external bank), account types and subtypes (ACCT-16), currencies, countries |
| Dates | Any date field and any preset from 5.5 |
| Status | Pending, memo-posted, posted, reversed, returned, held, float (collected later), rejected |
| Direction | Debits, credits, both |
| Amount | Exact, range (min–max), greater than, less than, round amounts only, amount in base currency vs account currency |
| Rail / channel | Book transfer, internal transfer, ACH, domestic wire (Fedwire), international wire (SWIFT), RTP, FedNow, check paid, check deposited, RDC deposit, branch deposit, cash deposit/withdrawal, ATM, lockbox, card settlement, loan, sweep, interest, fee, FX, adjustment, return, zero-balance transfer |
| Rail sub-type | ACH SEC code (CCD, CCD+, CTX, PPD, PPD+, IAT, WEB, TEL, ARC, BOC, POP, RCK, CIE, ENR, ACK, ATX, COR/NOC, DNE), ACH addenda type (TXP tax, DED child support, remittance, none), ACH same-day vs standard, wire type (customer, bank-to-bank, drawdown, return), instant (credit transfer, RfP payment, return) |
| Transaction type | BAI2 type code (full code list with description search, e.g. 165 Preauthorized ACH credit, 195 Incoming money transfer, 475 Check paid, 495 Outgoing money transfer), BAI2 code group (ACH, wire, check, lockbox, deposit, sweep, loan, fees, investment, miscellaneous), bank's own transaction category |
| References | Bank reference, customer reference, end-to-end ID, UETR, IMAD/OMAD, ACH trace number, ACH company ID, ACH company entry description (e.g. PAYROLL, TAX PYMT), batch number, file name, lockbox number, deposit ticket number |
| Checks | Check number, check number range, serial missing, check with image available, positive pay status (matched, exception paid, exception returned), stop payment hit |
| Counterparty | Payee/payer name (fuzzy), counterparty account last 4, counterparty bank (ABA/BIC), counterparty country, originator company name/ID (ACH), ultimate debtor/creditor |
| Text | Description contains, remittance contains, addenda contains (FTS5 search) |
| Origination | Originated in this portal yes/no, initiated by user, template, recurring series, imported file, via API |
| Reconciliation | Reconciled / unreconciled, tagged with, has note, matched to invoice, dispute open |
| Risk | Fraud score band, flagged by user, part of a fraud case |
| Multi-bank | Source format (core, BAI2, MT940, MT942, camt.052, camt.053, camt.054), file received date |

**TXN-12 Transaction views** (switch at top of the Transactions screen; each saveable as a named view with its filters and columns):
1. All activity (flat list)
2. Current-day activity (intraday, with time received and running available balance)
3. Prior-day activity (final, posted)
4. Pending only
5. Debits and credits split (two panes with their own totals)
6. Grouped by account with opening/closing balance per account
7. Grouped by BAI2 type code with count and total per code
8. Grouped by rail / SEC code
9. Grouped by counterparty
10. Grouped by date (daily totals and running balance)
11. Statement-style view (single account, opening balance, lines, closing balance)
12. Checks view (paid checks with thumbnails, filter by number range)
13. Deposits view (deposited items, returned deposits)
14. Large-value view (threshold set by user)
15. Calendar heatmap (activity volume or net flow per day)
16. Charts view: inflow vs outflow by day/week/month, top counterparties, mix by rail
17. Reconciliation view (unreconciled first, with match suggestions)

**TXN-13 Sort options:** any column, plus multi-column sort (e.g. account then posted date then amount).

**TXN-14 Columns available** (column chooser): every field on the transaction record (Section 8) including both balance-impact columns (running ledger, running available when single account), BAI2 code and description, ACH company name/ID/entry description, SEC code, addenda, trace number, UETR, check number, image icon, tags, notes, reconciled flag, related payment reference.

**TXN-15 Quick filter chips** on top of the table: Debits, Credits, ACH, Wires, Checks, RTP/FedNow, Pending, Over $X (user-set), Unreconciled, With notes. Clicking a chip toggles it.

### 7.6 Transfers

**Screens:** New transfer, Multi-transfer (bulk grid), Transfer templates, Scheduled & recurring transfers, Transfer history.

- **XFER-01** Internal transfer between the company's own accounts at Demo Bank (notes 6, 16), immediate or future-dated; same-currency and cross-currency (with FX quote).
- **XFER-02** Book transfer to another Demo Bank client's account (payee must be on the approved payee list).
- **XFER-03** Multi-transfer grid: enter up to 500 transfers in a spreadsheet-like grid, paste from Excel, validate row by row, submit as one batch.
- **XFER-04** Loan transfers: drawdown from a line of credit to a deposit account; payment from deposit to loan (principal, interest, or both). See 7.15.
- **XFER-05** Recurring transfers: frequency (daily business days, weekly, bi-weekly, semi-monthly, monthly on day N or last business day, quarterly, annually), start date, end date or count, holiday rule (move before/after).
- **XFER-06** Templates for repeat transfers; template use can be entitled separately from free-form entry.
- **XFER-07** Transfers follow the approval rules in 7.8 and limits in 6.3.
- **XFER-08** Real-time posting for internal transfers to the core simulator; balances update instantly via WebSocket.
- **XFER-09** Cut-off handling: after cut-off, offer next business day or cancel; show reason clearly.

### 7.7 Payments

**Screens:** Payment Centre (work queue), New payment (single), Payment templates, Template groups, Batch / bulk payments, Import payments, Recurring payments, Payment detail, Payment history, Tax payment, Child support payment, Payment calendar.

#### 7.7.1 Rails and types
| Rail | Types / formats | Notes |
|---|---|---|
| Book | Internal, book to other client | Instant |
| ACH | CCD, CCD+, CTX (with 820 / remittance addenda), PPD, PPD+, IAT, WEB (B2C debits with authorisation), TEL, ARC/BOC not needed. Credits and debits. Same-day ACH and standard. | NACHA file generation |
| ACH tax | CCD+ with TXP addenda (federal EFTPS-style and state tax formats) | Template type "Tax" |
| ACH child support | CCD+ with DED addenda | Template type "Child support" |
| Domestic wire | Fedwire (simulated ISO 20022 pacs.008 for Fedwire) | Drawdown requests out of scope |
| International wire | SWIFT MT103 and ISO 20022 pacs.008 via CBPR+; USD or foreign currency; charges OUR/SHA/BEN; intermediary bank; purpose codes; regulatory reporting fields per country | FX quote for non-USD |
| Instant | RTP and FedNow credit transfers, request-for-payment (RfP) send and receive | 24x7x365, amount limits per network |
| Check | Commercial check issuance (printed by bank) and integration with positive pay issue file | Simulated |

- **PAY-01** **Single payment** (notes 30–31 one-time payment): stepper form — debit account, payee (from list or one-time payee if entitled), amount and currency, value date, rail auto-suggestion (cheapest that meets the date) with manual override, purpose/remittance, attachments (invoice PDFs), review, submit. Show fees estimate, FX rate, cut-off status, remaining limit.
- **PAY-02** **Templates** (page 5): types Wire domestic, Wire international, ACH CCD, ACH PPD, ACH CTX, ACH IAT, Tax, Child support, RTP, FedNow. Templates are "repetitive" (only amount and date editable) or "semi-repetitive" (more fields editable as configured). Template creation and edits go through approval. Template groups let users run a payroll-like set in one go.
- **PAY-03** **B2B and B2C** (page 5): payees flagged as business or consumer; SEC code and required fields adjust (PPD/WEB for consumers, CCD/CTX for businesses).
- **PAY-04** **Batch / bulk payments:** ACH batch with many entries; wire batch (up to 200 wires in one approval); grid entry with paste from Excel.
- **PAY-05** **Import payments** (page 4): upload NACHA, CSV (with user-defined column mapping saved as an import profile), ISO 20022 pain.001.001.09, and fixed-width. Steps: upload → parse → validate (format, routing number check digit, IBAN checksum, BIC format, limits, duplicates against last 30 days) → preview with errors per row → fix inline or reject rows → submit for approval. Import profiles reusable. Large files (50,000 rows) processed in background with progress.
- **PAY-06** **Recurring payments** (page 4): same frequency options as XFER-05; each occurrence generated N days ahead into the approval queue or auto-approved if the series was approved with that option.
- **PAY-07** **Payment Centre** (page 4, "only send"): one work queue for all outbound payments with tabs: Drafts, Pending my approval, Pending others' approval, Scheduled, In process, Awaiting transmission, Completed, Rejected/Returned, All. Columns: reference, type, rail, debit account, payee, amount, currency, value date, status, created by, approvals done/required, last update. Actions (by entitlement and status): view, edit, copy, approve, reject (with reason), release, cancel, delete (drafts), recall (wire/RTP after transmission → sends recall request), reverse (ACH reversal within NACHA 5-banking-day window, for duplicate or erroneous entries; creates reversing entries), print/PDF advice.
- **PAY-08** **Search and advanced search** in the Payment Centre: all fields, amount ranges, date types (created, value, transmitted), payee, template, batch ID, file name, ISO message ID, UETR (for SWIFT gpi), IMAD/OMAD (Fedwire), trace number (ACH). Saved searches as in TXN-03.
- **PAY-09** **Awaiting transmission and ISO validation** (page 4 "ISO layer rejecting"): every outbound message is built and validated against the XSD and business rules before transmission. Failures move the payment to `FORMAT_REJECTED` with the exact field and a plain-English fix hint ("Creditor agent BIC must be 8 or 11 characters; you entered 9"). User can repair and resubmit; repair re-triggers approval only if a money-relevant field changed (amount, account, payee, date).
- **PAY-10** **Payment hub simulator** ("PayPlus" note): all rails route through a simulated payment hub that returns acks, rejects (with ISO reason codes, e.g. AC01, AM04, RR04), returns (ACH R01–R85 subset), and gpi status updates. See Section 10.
- **PAY-11** **Payment history and tracking** (page 4): full lifecycle timeline per payment; SWIFT gpi tracker view showing each bank hop, fees deducted and credit confirmation; ACH return and NOC (notification of change) handling with suggested payee updates.
- **PAY-12** **Holiday calendar** (page 4, 7 years): payment calendar view showing holidays per rail/currency, cut-offs, and the user's scheduled payments by date.
- **PAY-13** **Tax payments:** federal (EFTPS-style TXP addenda: tax type code, period, amounts by sub-category) and state (selectable state formats, seeded with 5 states). Pre-built tax type codes lookup.
- **PAY-14** **Child support payments:** DED addenda fields (case ID, employee name, SSN masked, pay date, medical support indicator, FIPS code, termination indicator).
- **PAY-15** **International specifics:** IBAN required for IBAN countries; local clearing code for others (sort code, BSB, IFSC, CLABE, transit number); intermediary bank optional; purpose code list by country (e.g. India, UAE, China requirements); charges option; beneficiary address required for CBPR+; FX quote with 30-second countdown; ability to book a forward FX contract and use it.
- **PAY-16** **Instant payments:** RTP and FedNow; network limit validation; immediate confirmation or reject; receive Request for Payment from counterparties into an RfP inbox (approve → pays, decline → sends decline).
- **PAY-17** **Duplicate detection:** warn when same payee + amount + date (± 3 days) exists; require reason to override.
- **PAY-18** **Fees:** fee schedule per rail and client tier (Back Office maintained); shown before submit; fee transactions posted on completion.
- **PAY-19** **Payment advices:** PDF advice for each payment; email advice to payee optional (simulated).
- **PAY-20** **Positive pay issue integration:** checks issued through the portal auto-create issue records (7.10).
- **PAY-21** **Exposure limits for ACH:** company exposure limit across settlement days (credits: amount × days to settlement), checked at release.
- **PAY-22** **Pre-funding:** company setting requires available balance ≥ amount at release for certain rails; otherwise payment holds for funds until cut-off.

### 7.7A Payment type taxonomy and Payment Centre filters

**PAY-23 Payment type tree.** Payments are classified as Rail → Type → Sub-type. This tree drives the "New payment" menu, template types, entitlements (a user can be entitled to e.g. ACH → Tax only), limits, approval rules, the Payment Centre filters and reports. Store `rail`, `payment_type`, `payment_subtype` on every payment and template.

| Rail | Type | Sub-types |
|---|---|---|
| **Book / transfer** | Internal transfer | Same currency, cross-currency |
| | Book transfer | To another Demo Bank client |
| | Loan | Drawdown, loan payment (principal / interest / fees / split) |
| | Card | Card balance payment |
| **ACH credit** | Corporate (B2B) | CCD, CCD+ (remittance addenda), CTX (EDI 820 addenda) |
| | Consumer (B2C) | PPD, PPD+ |
| | Payroll | PPD direct deposit (payroll), payroll batch from template group |
| | Tax | Federal tax (TXP, EFTPS-style), state tax (TXP state formats), local tax |
| | Child support | DED addenda (CCD+) |
| | Vendor / supplier | CCD+ or CTX with invoice remittance |
| | Expense reimbursement | PPD |
| | International ACH | IAT (outbound) |
| | Same-day vs standard | Flag on every ACH sub-type |
| | Pre-note | Zero-dollar prenotification for any SEC code |
| **ACH debit (collections)** | Corporate | CCD debit, CTX debit |
| | Consumer | PPD debit, WEB debit (internet authorised), TEL debit (phone authorised) |
| | Reversal | Reversal of a prior ACH file/batch/entry |
| **Domestic wire (Fedwire)** | Customer transfer | Standard, with remittance (Fedwire ISO extended remittance) |
| | Bank transfer | To a financial institution |
| | Drawdown | Drawdown request (view only in prototype) |
| | Tax wire | Federal tax by wire |
| **International wire (SWIFT)** | USD wire | MT103 / pacs.008 in USD |
| | FX wire | Foreign currency with spot quote, with forward contract |
| | Charges | OUR / SHA / BEN (attribute, filterable) |
| | Cover / serial | Direct, via intermediary bank |
| **Instant** | RTP | Credit transfer, payment against RfP, return of funds |
| | FedNow | Credit transfer, payment against RfP, return of funds |
| | Request for Payment (out) | RTP RfP, FedNow RfP |
| **Check** | Issued check | Bank-printed commercial check, official/cashier's check request |
| **Card** | Virtual card | Single-use supplier payment |

Entry modes (attribute on every payment, filterable): single free-form, from template, template group run, batch (grid), file import, recurring occurrence, API, AI-assistant draft.

**PAY-24 Payment Centre filters.** Every field below is filterable, combinable and saveable (same mechanics as TXN-03):

| Group | Filters |
|---|---|
| Classification | Rail (multi), type, sub-type (from the PAY-23 tree as a checkable tree, e.g. tick "ACH → Tax" and "Wire → International → FX"), SEC code, addenda type (TXP, DED, remittance, EDI 820), same-day ACH flag, B2B / B2C, credit / debit, domestic / international, currency, destination country |
| Status | Every status in 6.8 individually, plus groups: Needs action (drafts, pending my approval, format rejected, on hold for funds), In flight, Done, Problems (rejected, returned, expired, recalled) |
| Approval | Pending my approval, pending others, approved by me, rejected by me, approval level, approval rule matched, number of approvals done/required |
| People | Created by, approved by, released by, cancelled by, my items only |
| Accounts | Debit account(s), account group, legal entity, book |
| Payee | Payee name (fuzzy), payee type, payee account last 4, beneficiary bank (ABA/BIC/name), beneficiary country, new payee (first payment), payee in cool-off |
| Amount | Exact, range, over/under, in base currency |
| Dates | Any payment date field and any preset in 5.5 (including future ranges for scheduled items) |
| Source | Entry mode (above), template name, template group, recurring series, file import name, batch ID, API client |
| References | Payment reference, customer reference, end-to-end ID, ISO message ID, UETR, IMAD/OMAD, ACH trace number, ACH batch number, ACH company entry description, file name |
| Exceptions | Return reason code (R01…R85), NOC code (C01…C13), ISO reject reason code (AC01, AM04, RR04 …), format-rejected field, fraud hold, sanctions hold, funds hold |
| Risk | Fraud score band, flagged, linked to fraud case |
| Fees / FX | Fee amount range, FX deal reference, FX vs same-currency |

**PAY-25 Payment Centre views** (tabs from PAY-07 plus switchable layouts, each saveable): flat list, grouped by rail → type → sub-type with counts and totals, grouped by status, grouped by value date (calendar), grouped by debit account, grouped by payee, batch view (batches with expandable entries), file view (imports with row results), approval queue view (by level), cut-off view (items due before each rail's cut-off today with countdown), charts (volume and value by rail/sub-type over time, return rates by SEC code).

**PAY-26 New payment launcher** shows the PAY-23 tree filtered by the user's entitlements, with search ("tax", "child support", "CCD") and recent/favourite types pinned.

**PAY-27 Templates screen filters:** rail, type, sub-type, SEC code, repetitive/semi-repetitive, status (pending approval, active, suspended), payee, debit account, created by, last used date, template group membership.

### 7.8 Approvals and workflow engine

Supports both models from the notes (32–33).

- **APPR-01** **Fixed approval system:** per company, per payment type: N approvals required (0–5), optional separate release step.
- **APPR-02** **Configurable variable approvers:** rule builder with conditions on amount bands, rail, currency, debit account or group, payee (new vs existing), country, template vs free-form, and initiator. Each rule outputs an ordered or unordered list of approval levels, each level being "any K of these users/roles". Example: wires over $1M to a new payee need 1 Treasury Manager then 1 CFO.
- **APPR-03** Initiator cannot approve own item (configurable per company; default on). Same user cannot approve twice.
- **APPR-04** Approval inbox in Approvals screen and in Payment Centre, filterable; bulk approve with one MFA challenge (step-up applied once per bulk action with the total shown).
- **APPR-05** Approvals required also for: payee creation and edits, template creation and edits, user and entitlement changes, limit changes, positive pay decisions above threshold (optional), alert contact changes (optional), file imports.
- **APPR-06** Approval expiry: items not fully approved by the rail cut-off on the value date go to `EXPIRED` with notification; user can re-date.
- **APPR-07** Delegation: approver can set an out-of-office delegate for a date range (must already hold approval permission).
- **APPR-08** Approval notifications by alert channel; approvers see a reason field and attachments.
- **APPR-09** Rule simulator: admin enters a sample payment and sees which rule matches and who would need to approve.
- **APPR-10** All rule changes versioned and under dual admin approval.

### 7.9 Payees, beneficiary banks and counterparties

**Screens:** Payees list, Payee detail, Add/edit payee wizard, Bank directory lookup, Payee approvals.

- **PAYEE-01** Payee record: name, type (business/consumer), addresses, contact email (for remittance advice), tax ID optional, accounts (multiple: ACH, domestic wire, international, RTP, FedNow), default rail, tags, status (pending approval, active, suspended, deleted).
- **PAYEE-02** **Manage banks / add bank for payments** (notes 20, 23, 25): when a payee uses a bank not yet used by the company, the bank is added to the company's "approved counterparty banks" list, which needs separate approval (first-time setup for a new bank). Bank lookup from a seeded directory: ABA routing numbers (Fedwire / ACH participation flags), SWIFT BICs with name/address/country, IBAN validation.
- **PAYEE-03** Payee creation and any change to account details require approval (APPR-05) and step-up MFA.
- **PAYEE-04** **Payee account verification:** simulated account validation service returns match / partial match / no match on name and account (covers "confirmation of payee" style checks). Result stored and shown to approvers.
- **PAYEE-05** **Bank detail change protection:** a change to a payee's bank details puts the payee into a 24-hour cool-off (configurable) during which payments to the new details are held, and sends alerts to admins. This targets business email compromise.
- **PAYEE-06** Sanctions screening at payee creation and on each list update (7.13.4).
- **PAYEE-07** Import payees from CSV; export payees.
- **PAYEE-08** Payee usage stats: last paid, total paid YTD, number of payments.
- **PAYEE-09** Inbound payers list (auto-built from receipts) for ACH debit authorisation and positive pay rules.

### 7.10 Positive pay and payment fraud prevention (client-facing)

**Screens:** Positive Pay overview, Check issue upload, Manual issue entry, Exceptions (checks), ACH positive pay exceptions, ACH filters / debit blocks, Authorised ACH originators, Decision history, Positive pay reports.

- **PP-01** **Check positive pay:** clients submit issue files (CSV, fixed-width; mapping profiles) or enter issues manually. Fields: account, check number, amount, issue date, payee name (for payee positive pay), void flag. Issued checks via portal create issues automatically.
- **PP-02** Presented checks (from simulator) are matched against issues: number, amount, payee name (fuzzy), stale-dated, duplicate presentment, void presented, no-issue. Mismatches become exceptions.
- **PP-03** **Reverse positive pay** option per account: all presented items are listed for review.
- **PP-04** **Exception decisioning:** Pay or Return with a return reason; view check image; bulk decision; decision cut-off (e.g. 11:00 ET) with countdown; default decision if no action (pay or return, per account setting). Decisions can require approval above an amount.
- **PP-05** **Teller-line positive pay:** branch encashment checks verified in real time against issues (simulated API).
- **PP-06** **ACH positive pay / ACH debit block / filter:** per account choose block all debits, allow all, or allow only authorised originators (by Company ID, with max amount, SEC codes, and expiry). Unauthorised debits create exceptions to Pay or Return (R29). Credits can be blocked too.
- **PP-07** Exceptions raise alerts (note 17) through the alert engine with the configured channels.
- **PP-08** Reports: issued-item register, outstanding checks, paid checks, stale checks, exception decisions with who and when.
- **PP-09** Stale-dated and void management: void an issued check; automatic stale flag after N days (configurable, default 180).

### 7.11 Check services
- **CHK-01** Stop payment: single check or range, amount optional, reason, duration (6 or 12 months), auto-renew option; fee shown; status visible; cancel stop.
- **CHK-02** Check inquiry: search paid checks by number/range/amount/date; view images (front/back) and print.
- **CHK-03** Check reorder request (service request).
- **CHK-04** Controlled disbursement reporting: first and second presentment, funding requirement, early-morning notification; CDA funding transfer shortcut.
- **CHK-05** Deposit corrections and returned deposited items list with images.

### 7.12 Liquidity and cash management

**Screens:** Cash position, Sweeps, Cash concentration structures, Notional pooling view, Cash forecast, Investment sweeps.

- **LIQ-01** **Cash position worksheet:** for today, opening available + expected receipts (lockbox, ACH credits expected, incoming wires) − expected disbursements (CDA presentment, scheduled payments, ACH debits) = projected closing. Editable manual adjustments. Group by entity/currency/bank. Shows target balance and surplus/deficit per account.
- **LIQ-02** **Sweeps:** ZBA (zero balance to master), target balance, threshold sweeps, bi-directional (fund deficits from master), loan sweep (excess pays down revolver; deficit draws), investment sweep (to money market fund). Visual structure editor showing master and sub-accounts as a tree with sweep rules on each link. Sweeps execute in end-of-day batch in the simulator and post transactions.
- **LIQ-03** Sweep history and intercompany position report (who owes whom after sweeps across legal entities).
- **LIQ-04** **Cash forecasting:** 13-week rolling forecast per entity and currency built from history (seasonal model using statsmodels exponential smoothing), scheduled payments, recurring items and manual entries. Show forecast vs actual variance. Scenario toggles (e.g. delay a large payment).
- **LIQ-05** Notional pooling view (multi-currency, read-only reporting with interest optimisation estimate).
- **LIQ-06** Investment sweep / money market: balances, yield, purchase/redemption history (simulated fund).
- **LIQ-07** FX: rates watchlist, quote and book spot, view forward contracts and maturities, FX exposure by currency.

### 7.13 Fraud management, risk and compliance

This is a full module with a client-facing part and a bank-facing part (Back Office 7.22.4).

#### 7.13.1 Real-time fraud scoring
- **FRD-01** Every payment, payee change, login and entitlement change is scored 0–1000 before it can proceed. Score combines:
  - Rules engine (configurable in Back Office): velocity (count/amount per hour/day vs history), new payee + large amount, first payment to a new country, payee bank detail changed in last N days, after-hours initiation vs user's normal window, new device or IP geo jump (impossible travel), round-amount patterns, amount just under approval threshold (structuring), duplicate payment, beneficiary account on internal mule list, payee name/account mismatch from verification, unusual currency for this client, initiator and approver same IP/device.
  - ML anomaly model: IsolationForest per company on features (amount z-score, hour, day, rail, payee age, country, device age) trained at seed time on synthetic history.
  - Behavioural signals: typing cadence and mouse movement captured as coarse metrics on the payment form (simulated, privacy-preserving aggregates).
- **FRD-02** Outcomes by score band: allow, allow + alert, step-up MFA, hold for review (`ON_HOLD`), block. Bands configurable.
- **FRD-03** Each score has an explanation: list of contributing factors with points and a one-sentence plain-English reason. Shown to bank fraud analysts in full and to client approvers in summary ("This payee's bank details changed 2 days ago").
- **FRD-04** Client-side controls: company can set its own extra rules (e.g. hold all international wires over $250k for call-back confirmation).
- **FRD-05** Call-back verification workflow: held payments create a task for the bank to call a registered contact; outcome recorded (confirmed / not confirmed) and payment released or cancelled.

#### 7.13.2 Fraud cases
- **FRD-06** Cases created from holds, positive pay patterns, client reports ("I think this is fraud" button on any payment or transaction), or analyst action. Case fields: type (BEC, account takeover, check fraud, ACH fraud, insider, mule), severity, linked payments/transactions/users/payees, timeline, notes, attachments, status (open, investigating, client contacted, recovered, closed-loss, closed-no-loss), loss and recovery amounts.
- **FRD-07** Client view of cases affecting them, with secure messaging thread.
- **FRD-08** Recall / recovery actions from a case: wire recall (MT192 / camt.056 simulated), RTP return request, ACH reversal or R10 unauthorised return guidance.

#### 7.13.3 Account takeover protection
- **FRD-09** Session risk: new device, IP reputation (bundled list), geolocation change, unusual navigation (e.g. straight to payee edit after login). High session risk forces step-up MFA or blocks money movement for the session.
- **FRD-10** Out-of-band confirmation: for held items, the registered user gets a push/SMS/email (simulated) to confirm or deny.

#### 7.13.4 Sanctions and compliance
- **FRD-11** Sanctions screening against seeded lists (synthetic OFAC SDN-style, EU, UN, UK lists with fictional names) for payees, payment parties (debtor, creditor, intermediary bank, ultimate parties) and free-text remittance. Fuzzy matching (Jaro-Winkler + token set) with configurable threshold; matches create alerts for the bank compliance queue; true match → block and freeze; false positive → release with documented reason and optional whitelist.
- **FRD-12** Country risk table (high-risk, sanctioned, embargoed) driving holds and extra fields.
- **FRD-13** Large cash and structuring monitoring summary for bank compliance (reporting only).
- **FRD-14** Client KYC refresh reminders and document requests (service request type).

#### 7.13.5 Fraud dashboard (client)
- **FRD-15** Fraud & Positive Pay landing: open exceptions, held payments, recent risk events (new devices, payee changes), security score for the company (MFA coverage, dual control on, payee cool-off on, positive pay coverage of accounts) with recommendations.

### 7.14 Receivables
- **REC-01** **Lockbox:** daily deposit reports, item-level detail with remittance (invoice numbers), check and remittance images, exceptions (unmatched, missing remittance) for client decisioning, export to ERP formats (CSV, BAI2 lockbox records).
- **REC-02** **Remote deposit capture (RDC):** upload check images (front/back) or use a simulated scanner; amount entry (CAR/LAR mismatch simulated); deposit to account; duplicate detection; deposit status and limits.
- **REC-03** **Incoming payments:** list of incoming ACH, wires, RTP/FedNow with remittance info and payer; filters; export.
- **REC-04** **Virtual accounts:** create virtual account numbers under a physical account per customer/invoice; incoming credits auto-tagged; reconciliation report per virtual account.
- **REC-05** **Receivables matching:** upload open invoices (CSV); match receipts by amount, reference, payer; manual match; unmatched queue; post results export.
- **REC-06** **ACH debit origination (collections)** for B2C/B2B with stored authorisations (WEB/PPD/CCD) and pre-notes.
- **REC-07** **Request for Payment** sent via RTP/FedNow to payers with expiry and status.

### 7.15 Loans and credit
- **LOAN-01** Loan accounts (term loans, revolving lines of credit, letters of credit view-only): outstanding principal, available credit, rate, accrued interest, maturity, next payment due, payment history, rate index.
- **LOAN-02** Drawdown request on a revolver to a deposit account (subject to approval and cut-off); same-day if before cut-off.
- **LOAN-03** Loan payment (principal, interest, fees, or split), one-time or recurring.
- **LOAN-04** Loan statements and amortisation schedule (term loans).
- **LOAN-05** Covenant reporting upload (service request with document).
- **LOAN-06** Letters of credit: list and status, amendment request (service request).

### 7.16 Commercial cards
- **CARD-01** Card programme overview: cards, limits, spend MTD, statement balance.
- **CARD-02** Card list per employee; issue (request), suspend, unsuspend, close; change limit (approval); merchant category blocks.
- **CARD-03** Card transactions with filters and export; flag suspicious.
- **CARD-04** Virtual card for a one-time supplier payment (simulated single-use number).
- **CARD-05** Statement and payment of card balance from a deposit account.

### 7.17 Statements, documents, reports and exports

**Screens:** Statements, Documents (notices, tax forms, advices), Report library, Report builder, Scheduled reports, Export centre.

- **RPT-01** Monthly and ad-hoc statements PDF per account; 7-year archive; bulk download as ZIP; analysis (fee) statements.
- **RPT-02** Documents: payment advices, notices of change, returned item notices, tax forms (1099-INT), bank notices; searchable; read/unread.
- **RPT-03** Standard report library (each in **summary** and **detailed** variants, page 4):
  - Balance summary (current day, prior day, date range)
  - Transaction detail
  - Cash position
  - Payment activity by rail, status, user
  - Pending approvals
  - ACH returns and NOCs
  - Wire activity with gpi status
  - Positive pay issued, paid, outstanding, exceptions and decisions
  - Stop payments
  - Lockbox deposits
  - Sweep activity and intercompany positions
  - Loan summary
  - Fees / account analysis
  - User entitlements matrix
  - User activity / audit
  - Limit utilisation
  - FX deals
  - Fraud holds and outcomes
- **RPT-04** Report builder: pick data source (balances, transactions, payments, positive pay, audit), columns, filters, grouping, totals, sort; save; share.
- **RPT-05** Scheduled reports: daily/weekly/monthly at a time; deliver to portal inbox, email (secure link, not attachment), or file exchange (7.23).
- **RPT-06** **Export centre (big export functionality, page 3):** export any table or report in CSV, Excel (with formatting and totals), PDF, BAI2, MT940, MT942, camt.053, camt.052, camt.054, QuickBooks (QBO/IIF), and a JSON API format. Export options: group by transaction group / type code / account / date; include subtotals by amount; include BAI2 transaction codes and descriptions; include addenda/remittance; date range up to 7 years. Large exports run in background, show progress, notify when ready, download available for 7 days.
- **RPT-07** Export templates saved per user (columns, format, grouping).
- **RPT-08** Every report shows generated-at time, filters applied, data as-of, user.

### 7.18 Alerts and notifications

**Screens:** Alerts centre (inbox), Alert subscriptions, Delivery settings, Contact points, Alerts guide.

- **ALRT-01** Alert catalogue (each with configurable thresholds where relevant):
  - Balance: above/below threshold, overdraft, available balance drop by X%
  - Transactions: credit or debit over amount, specific counterparty, specific BAI code, check cleared (by number), returned deposit
  - Payments: submitted, needs my approval, approved, rejected, released, transmitted, completed, returned, NOC received, format-rejected, held by fraud, recalled, recurring payment upcoming, cut-off approaching with unapproved items
  - Positive pay: exceptions waiting, decision deadline approaching, default decision applied
  - ACH filter: blocked debit
  - Fraud/security: login from new device, failed logins, password changed, MFA changed, payee bank details changed, user added, entitlements changed, admin action
  - Liquidity: sweep executed, forecast variance > X%
  - Loans: payment due in N days, rate change
  - Cards: transaction over amount, declined
  - Files: received, processed, rejected
  - Messages: new message, service request status change
  - Bulletins: new bank bulletin
  - Statements: statement available
- **ALRT-02** **Delivery methods (fix for "no SMS"):** in-app, email, SMS, mobile push (simulated), voice call (simulated), and webhook (for client systems). Per alert, choose one or more channels. Quiet hours per user for non-critical alerts. Critical security alerts cannot be switched off.
- **ALRT-03** Contact points: users register emails and phone numbers; each verified by code; changes trigger an alert to the old contact (fraud protection).
- **ALRT-04** Company admins can set mandatory alerts for all users or roles.
- **ALRT-05** Alerts centre: list with filters (type, severity, read/unread, date), mark read, archive, deep link to the related object, bulk actions.
- **ALRT-06** Alerts guide (note 34): in-app guide page listing each alert, what triggers it, recommended setting, linked to Academy.
- **ALRT-07** Delivery log per alert (sent, delivered, failed with reason) visible to the user and to Back Office.
- **ALRT-08** Alert rules evaluated by event consumers in the worker, deduplicated within a time window.

### 7.19 Messages, service requests and bulletins

**Screens:** Message centre (dashboard), New message, Conversation thread, Service requests, New service request, Request a call, Bulletins.

- **MSG-01** **Message dashboard** (note 26): inbox, sent, drafts, archived; unread counts; filter by topic and status.
- **MSG-02** **Create message / request call** (note 27): pick topic (payments, positive pay, account services, technical support, fraud, billing, loans, other), subject, body, attachments (PDF, images, CSV up to 10 MB each, virus-scan stub), related object link (payment, account, transaction). "Request a call" captures phone, preferred time window and time zone.
- **MSG-03** **Routing to specialists** (note 28): messages create a case in the simulated CRM (Salesforce-like) with queue by topic; a bank specialist answers from Back Office; status sync back (New, Assigned, In progress, Waiting on client, Resolved, Closed). Provide a `CrmConnector` interface with `SimulatedCrm` implementation and a stub `SalesforceCrm` class with the method signatures and field mapping documented.
- **MSG-04** Service request catalogue with dynamic forms: add/remove account services, open/close account, change authorised signers, order checks, stop payment renewal, wire recall/trace, ACH return request, statement copy, address change, card requests, user token request, positive pay enrolment, sweep setup, KYC document update. Each request has an SLA and status tracker.
- **MSG-05** Satisfaction rating on resolved cases.
- **MSG-06** **Bulletins** (page 4): bank-wide or targeted (by segment/company) announcements with priority, start/end dates, read tracking; important ones show as banner on login.
- **MSG-07** Secure document exchange inside threads with expiry.

### 7.20 Academy, help and release notes

**Screens:** Academy home, Course, Lesson player, Help centre, Article, Contextual help panel, What's new.

- **HELP-01** **Academy** (notes 8, 11, 12): courses by role (Getting started, Administrators, Payments, Positive Pay, Liquidity, Fraud awareness, Reporting). Lessons are video (seed with placeholder MP4s generated locally or a configurable URL list), interactive walkthroughs, or articles. Track progress, completion, quizzes with pass mark, and certificates (PDF).
- **HELP-02** **Guided walkthroughs:** in-app product tours anchored to UI elements (build a small tour engine keyed by `data-tour-id`).
- **HELP-03** **Contextual help (fix for "help is not current"):** every screen has a `screenId`. The help panel loads articles tagged with that `screenId` and the current release version. CI check fails if any screen in the route registry has no help article, or if an article references a removed `screenId`.
- **HELP-04** **Release version visible** (note 13 "6.17"): footer and "What's new" page show current version (from build metadata); release notes per version with screenshots; "new" badges on changed features for 30 days.
- **HELP-05** Help search with typo tolerance across articles, FAQs and glossary (BAI codes, SEC codes, ISO reason codes, return codes).
- **HELP-06** Article feedback (helpful / not helpful + comment) visible to Back Office content editors.
- **HELP-07** Back Office content editor: create/edit articles (Markdown), tag by screenId, version, publish/unpublish.

### 7.21 Client administration

**Screens:** Users, User detail, Add user wizard, Roles, Entitlements matrix, Limits, Approval rules, Company settings, Admin approvals queue, Audit log, Security settings.

- **ADM-01** **System admin can add users** (note 24): add user wizard — profile, login ID, contact points, role(s), account access, service entitlements, limits, approval levels, MFA method; submit for second admin approval if dual admin on; user receives activation email (simulated) with one-time link.
- **ADM-02** Edit, suspend, unsuspend, delete user; reset password; reset MFA; unlock (note 9); clone user from another user.
- **ADM-03** Roles: view system roles, create custom roles from permission tree, assign.
- **ADM-04** **Entitlements matrix:** grid of users × services/accounts with checkboxes and filters; bulk edits; diff preview before submit.
- **ADM-05** Limits management at company (view only, set by bank) and user levels.
- **ADM-06** Approval rule builder (APPR-02) with simulator (APPR-09).
- **ADM-07** Company settings: dual administration, initiator-cannot-approve, payee cool-off hours, default positive pay decision, session policy, allowed MFA methods, IP allow-list (optional), mandatory alerts, base currency, fiscal year, data retention display.
- **ADM-08** Admin approval queue for all pending admin changes with before/after diff.
- **ADM-09** Audit log (6.4) for the company with filters and export.
- **ADM-10** Entitlement review campaign: quarterly reminder; admin confirms or revokes each user's access; report kept.
- **ADM-11** Company profile: legal entities, addresses, authorised signers (view), service agreements (documents).
- **ADM-12** API credentials management for host-to-host and open API (7.23): create client ID/secret, scopes, IP allow-list, rotate, revoke; webhooks registration.

### 7.22 Bank Back Office console

Separate app area at `/backoffice` with its own login (staff SSO simulated), own nav, same design system with a slate header to make it visually distinct.

#### 7.22.1 Client onboarding and servicing
- **BO-01** Client company onboarding wizard: company profile, legal entities, KYC documents (upload, checklist), accounts linking (from core simulator), services enablement, company limits, initial administrators (two by default), billing tier, environment flag (note 3: dev / UAT / prod tenants for client testing). Activation sends admin invitations.
- **BO-02** Client 360 view: profile, accounts, services, users, recent activity, open cases, fraud score history, fees.
- **BO-03** Service changes, limit changes, and admin resets under maker-checker (two bank staff).
- **BO-04** Support tools: view-as-user (AUTH-09), reset tokens, unlock users, resend invitations.

#### 7.22.2 Payment operations
- **BO-05** Operations queues: wires awaiting bank release (over threshold), format rejects needing repair, held for funds, held for fraud, sanctions hits, ACH files awaiting release, returns and NOCs to process, recalls.
- **BO-06** Manual actions: release, reject, repair (with client notification), warehouse, force-complete (simulator only), re-send.
- **BO-07** Cut-off and calendar management (6.5), fee schedules, FX spreads per tier, network limits.
- **BO-08** Payment hub monitor: message volumes per rail, ack latency, reject rates, queue depths.

#### 7.22.3 Positive pay operations
- **BO-09** Load presentment files (simulated), monitor client decisioning progress before cut-off, apply defaults at cut-off, generate return files.

#### 7.22.4 Fraud and compliance operations
- **BO-10** Fraud alert queue with score, factors, linked entities graph (client, users, devices, payees, accounts) rendered as a network graph.
- **BO-11** Case management (FRD-06) with assignment, SLA timers, escalation, notes, outcome, loss/recovery.
- **BO-12** Rule management: create/edit rules with conditions, score weights, actions; test against last 30 days of data (backtest shows how many items would have been hit); versioning; maker-checker.
- **BO-13** Model monitoring: score distribution, hold rate, false-positive rate from case outcomes, drift indicator; retrain button (retrains IsolationForest on current synthetic data).
- **BO-14** Sanctions queue: potential matches with side-by-side comparison, decision (true/false positive) with reason, whitelist management, list update upload.
- **BO-15** Mule account and watch lists management.

#### 7.22.5 Messaging and content
- **BO-16** Specialist workspace: CRM queue view (from simulated CRM), reply to client messages, schedule calls, change status, internal notes, canned responses.
- **BO-17** Bulletins authoring and targeting.
- **BO-18** Help and Academy content management (HELP-07), release notes publishing.

#### 7.22.6 Platform configuration and monitoring
- **BO-19** Brand settings: bank name, logo, primary colour (default `#54B848`), login page message.
- **BO-20** Reference data: bank directory (ABA/BIC), country table, currency table, purpose codes, BAI2 code table, SEC code table, ISO reason codes, return codes, tax type codes.
- **BO-21** System health page: API latency, job queue depth, simulator status, last BAI load, WebSocket connections.
- **BO-22** Global audit search across all clients.

### 7.23 Integration: file exchange, open API, ERP

- **INT-01** **Host-to-host file exchange (simulated SFTP):** a "Files" screen and backend inbox/outbox per company. Clients upload payment files (NACHA, pain.001, CSV), positive pay issue files, and receive reports (BAI2, MT940/942, camt.052/053/054, pain.002 status reports, ACH return files). Show file status: received, validated, processing, processed, partially rejected, rejected — with row-level errors.
- **INT-02** **Open API** for clients (documented in the same OpenAPI spec under `/api/v1/open/*`): balances, transactions, payment initiation, payment status, positive pay issues, decisions. OAuth2 client credentials with scopes. Rate limiting per client.
- **INT-03** **Webhooks:** subscribe to events (payment status, transaction posted, exception created, alert); signed with HMAC-SHA256; retry with exponential backoff; delivery log; test-send button.
- **INT-04** **ERP connectors (simulated):** export formats and mappings for SAP (pain.001 / camt.053), Oracle, NetSuite, QuickBooks, Xero; "connected apps" page showing connection status.
- **INT-05** **Accounting reconciliation feed:** daily camt.053 per account delivered to file exchange and API.

### 7.24 AI treasury assistant

A chat panel available from the top bar.

- **AI-01** Natural-language questions answered through tool calls against the platform's own APIs, scoped by the user's entitlements: "What's my total available balance in EUR across all entities?", "Show wires over $500k pending approval", "Why was payment PAY-2026-001234 rejected?", "Which checks are waiting for a positive pay decision today?".
- **AI-02** Explain screens: "What does 1-day float mean?" with links to glossary and Academy.
- **AI-03** Draft actions with confirmation: "Create a transfer of $250k from Operating to Payroll tomorrow" fills the transfer form and leaves it as a draft for the user to review and submit. The assistant can never submit, approve or release.
- **AI-04** Fraud explainer: for any held item, produce the plain-language explanation from FRD-03 factors.
- **AI-05** Implementation: `AssistantService` with an LLM provider interface. Default provider is a deterministic intent-matcher (regex + keyword) mapped to tools so the prototype works offline. Optional `AnthropicProvider` used when `ANTHROPIC_API_KEY` is set. Every assistant tool call is audited.
- **AI-06** Answers cite the data they used (links to accounts, payments, reports).

---

## 8. Data model

Use UUID primary keys (`uuid7` for time ordering, stored with the portable UUID type in 4.4), `created_at`, `updated_at`, `created_by`, `version` (optimistic locking) on every mutable table. Money: `Money` type (integer minor units) + `currency` text(3). Soft delete via `deleted_at` where noted. Column types are described generically below; map them with the SQLite rules in 4.4 (arrays → JSON or child tables, JSON → JSON type).

### 8.1 Core entities (minimum set)

**Tenancy and identity**
- `bank` (id, name, logo_url, primary_color, timezone, base_currency)
- `company` (id, bank_id, parent_company_id, name, short_code, segment, tier, status, environment[dev|uat|prod], base_currency, settings_json)
- `legal_entity` (id, company_id, name, tax_id, country, address_json)
- `user` (id, company_id nullable for bank staff, user_type[client|bank], login_id, display_name, email, mobile, status, password_hash, timezone, locale, landing_page, last_login_at, failed_attempts, locked_until)
- `user_company_access` (user_id, company_id) — cross-company access in a hierarchy
- `mfa_factor` (id, user_id, type[totp|webauthn|hw_token|email_otp], secret_enc, credential_json, label, created_at, last_used_at)
- `device` (id, user_id, fingerprint_hash, label, first_seen, last_seen, trusted)
- `session` (id, user_id, device_id, ip, geo_json, created_at, last_seen_at, revoked_at, risk_score)
- `login_event`

**Entitlements and limits**
- `service` (code, name, category) — seed full catalogue
- `company_service` (company_id, service_code, enabled, config_json)
- `permission` (code, description, service_code)
- `role` (id, company_id nullable for system roles, name, description, is_system)
- `role_permission` (role_id, permission_code)
- `user_role` (user_id, role_id)
- `user_grant` (id, user_id, permission_code, account_id nullable, scope_json)
- `limit_def` (id, scope[company|user|account], scope_id, rail, sec_code nullable, currency nullable, per_txn, daily, weekly, monthly)
- `limit_usage` (limit_def_id, period_key, used_amount)
- `pending_admin_change` (id, company_id, change_type, payload_json, diff_json, requested_by, status, approvals_json)

**Accounts and reporting**
- `account` (id, company_id, legal_entity_id, bank_name, is_external, account_number_enc, account_number_last4, routing_number, bic, iban, account_type, currency, nickname, status, opened_at, interest_rate, overdraft_limit, parent_account_id (ZBA), cda_flag)
- `account_group`, `account_group_member`, `book`, `book_account`
- `balance_snapshot` (account_id, as_of, balance_type_code (BAI2), amount, source)
- `transaction` (id, company_id, account_id, posted_date, value_date, status[pending|posted|memo|reversed], dc[debit|credit], amount, currency, bai_type_code, rail, description, bank_ref, customer_ref, check_number, counterparty_name, counterparty_account, addenda_text, remittance_json, related_payment_id, image_front_key, image_back_key, reconciled, tags[]) — indexes in 8.2, FTS5 on description/counterparty
- `transaction_note`
- `saved_search` (id, company_id, owner_user_id, screen, name, filters_json, shared, is_default)
- `saved_view` (table column layouts)
- `statement` (id, account_id, period_start, period_end, file_key)

**Payments**
- `payee` (id, company_id, name, type[business|consumer], address_json, email, tax_id, status, cool_off_until, tags[], verification_json)
- `payee_account` (id, payee_id, rail_set[], account_number_enc, last4, routing_number, bic, iban, local_clearing_code, bank_name, bank_country, intermediary_bic, currency)
- `approved_bank` (company_id, bank_identifier, identifier_type[aba|bic], status)
- `bank_directory` (identifier, type, name, address, country, ach_participant, wire_participant, rtp_participant, fednow_participant)
- `payment` (id, company_id, reference, rail, payment_type, payment_subtype, entry_mode, sec_code, same_day_ach, addenda_type, debit_account_id, payee_id, payee_account_id, one_time_payee_json, amount, currency, debit_amount, debit_currency, fx_deal_id, value_date, effective_date, purpose_code, remittance_text, charges[OUR|SHA|BEN], status, batch_id, template_id, recurring_series_id, file_import_id, risk_score, risk_factors_json, iso_message_id, uetr, imad, omad, trace_number, fees_json, created_by, submitted_at, completed_at)
- `payment_addenda` (payment_id, type[TXP|DED|CTX|PPD+], fields_json)
- `payment_event` (payment_id, at, from_status, to_status, actor, reason, payload_json)
- `payment_batch` (id, company_id, rail, type, count, total, status)
- `payment_template`, `template_group`, `template_group_member`
- `recurring_series` (id, kind[payment|transfer], schedule_json, next_run_date, end_rule_json, status)
- `file_import` (id, company_id, kind, format, filename, file_key, status, rows_total, rows_ok, rows_error, profile_id, errors_json)
- `import_profile` (column mapping definitions)
- `fx_quote`, `fx_deal`
- `rfp_request` (request for payment in/out)

**Approvals**
- `approval_rule` (id, company_id, object_type, priority, conditions_json, levels_json, version, active)
- `approval_request` (id, object_type, object_id, rule_id, levels_json, status)
- `approval_action` (request_id, level, user_id, action[approve|reject], reason, at, mfa_event_id)
- `delegation` (from_user_id, to_user_id, start, end)

**Positive pay, checks**
- `check_issue` (id, account_id, check_number, amount, issue_date, payee_name, void, stale, source)
- `presented_item` (id, account_id, check_number, amount, presented_date, payee_name_ocr, image keys, channel[clearing|teller])
- `pp_exception` (id, presented_item_id or ach_entry_ref, kind[check|ach], reason_codes[], status[open|paid|returned|defaulted], decision_by, decision_at, return_reason, cutoff_at)
- `ach_filter_rule` (account_id, mode[block_all|allow_all|allow_listed], originator_company_id, max_amount, sec_codes[], expires_at)
- `stop_payment` (id, account_id, check_from, check_to, amount, reason, expires_at, status)

**Liquidity, receivables, loans, cards**
- `sweep_structure`, `sweep_rule` (master_account_id, sub_account_id, type, target, threshold, direction, schedule)
- `sweep_execution`
- `forecast_entry` (company_id, entity_id, currency, date, category, amount, source[model|scheduled|manual])
- `lockbox_batch`, `lockbox_item`
- `rdc_deposit`, `rdc_item`
- `virtual_account`
- `open_invoice`, `receivable_match`
- `loan` (account_id, type, principal, available_credit, rate, index, maturity, next_due_date, next_due_amount)
- `loan_schedule`
- `card`, `card_transaction`, `card_program`

**Fraud and compliance**
- `risk_assessment` (id, object_type, object_id, score, band, factors_json, model_version, rules_version, at)
- `fraud_rule` (id, name, conditions_json, weight, action, version, active)
- `fraud_case` (id, company_id, type, severity, status, assignee_id, loss_amount, recovered_amount, summary)
- `fraud_case_link`, `fraud_case_note`
- `sanctions_list_entry` (list_name, name, aliases[], country, dob, type)
- `screening_hit` (id, object_type, object_id, entry_id, score, status, decided_by, reason)
- `watchlist_account` (mule list)

**Alerts, messages, content**
- `alert_type` (code, category, severity, configurable_params_json, mandatory)
- `alert_subscription` (user_id, alert_type_code, params_json, channels[], quiet_hours_json)
- `contact_point` (user_id, type[email|sms|push|voice|webhook], value, verified_at)
- `alert` (id, user_id, company_id, type_code, severity, title, body, link, read_at, archived_at)
- `notification_delivery` (alert_id, channel, status, error, at)
- `message_thread` (id, company_id, topic, subject, status, crm_case_id, related_object_json)
- `message` (thread_id, author_id, author_type, body, attachments[])
- `service_request` (id, company_id, type, form_json, status, sla_due_at, crm_case_id)
- `call_request`
- `bulletin` (id, title, body_md, priority, audience_json, start_at, end_at)
- `bulletin_read`
- `help_article` (id, slug, title, body_md, screen_ids[], version_from, version_to, status)
- `course`, `lesson`, `lesson_progress`, `quiz`, `quiz_attempt`, `certificate`
- `release_note` (version, date, body_md)

**Dashboards, reports, integration, audit**
- `dashboard` (id, owner_user_id, name, is_default, shared, layout_json)
- `dashboard_widget` (dashboard_id, widget_type, settings_json, position_json)
- `report_definition`, `report_schedule`, `report_run` (status, file_key)
- `export_job` (id, user_id, source, filters_json, format, status, progress, file_key, expires_at)
- `file_exchange_item` (id, company_id, direction[in|out], kind, format, filename, file_key, status, errors_json)
- `api_client` (id, company_id, client_id, secret_hash, scopes[], ip_allow[], status)
- `webhook_subscription`, `webhook_delivery`
- `business_calendar`, `holiday` (calendar_code, date, name), `cutoff` (rail, product, time, tz)
- `fee_schedule`, `reference_code` (code tables)
- `audit_event` (6.4)
- `assistant_conversation`, `assistant_message`, `assistant_tool_call`

### 8.2 Data retention and indexing
Transactions, balances, statements, payments and audit: 7 years searchable. Seed at least 13 months of dense history and 7 years of sparse history (statements and month-end balances) so the 7-year search works.

SQLite indexes to create (minimum):
- `transaction`: (company_id, posted_date, id), (account_id, posted_date, id), (company_id, value_date), (company_id, bai_type_code, posted_date), (company_id, rail, posted_date), (company_id, amount_minor), (account_id, check_number), (company_id, status, posted_date), (company_id, reconciled, posted_date); FTS5 table on description, counterparty_name, addenda_text, remittance text
- `payment`: (company_id, status, value_date), (company_id, rail, payment_type, payment_subtype, value_date), (company_id, debit_account_id, value_date), (company_id, payee_id), (company_id, created_at), (company_id, sec_code), unique (company_id, reference), uetr, trace_number
- `balance_snapshot`: (account_id, as_of, balance_type_code)
- `audit_event`: (company_id, occurred_at), (object_type, object_id)

Grand totals for a filtered set (TXN-06) run as a separate `SUM/COUNT` query that the UI loads in parallel with the first page. Run `ANALYZE` after seeding. Check every heavy query with `EXPLAIN QUERY PLAN` in tests to confirm it uses an index.

---

## 9. API design

- REST, JSON, base path `/api/v1`. OpenAPI generated by FastAPI and committed to `docs/openapi.json`; frontend types generated from it in CI.
- Cursor pagination: `?limit=100&cursor=...`; responses `{ "items": [...], "next_cursor": "...", "total": 12345, "totals": {...} }`. `total` and `totals` computed server-side for the full filtered set.
- Filtering: query params for simple filters; `POST /.../search` with a JSON filter body for complex search.
- Idempotency: all POSTs that create money movement accept `Idempotency-Key` header; repeated keys return the original response.
- Concurrency: `If-Match` with resource `version` on updates; 409 on conflict.
- Step-up MFA: endpoints that need it return `401` with `{"error":{"code":"STEP_UP_REQUIRED","details":{"challenge_id":"..."}}}`; client completes `/auth/step-up/{challenge_id}` and retries with `X-Step-Up-Token`.

### 9.1 Endpoint catalogue (minimum)

```
AUTH        POST /auth/login, /auth/mfa/verify, /auth/refresh, /auth/logout
            POST /auth/password/forgot, /auth/password/reset, /auth/step-up/{id}
            GET/POST/DELETE /auth/mfa/factors, /auth/webauthn/register|authenticate
ME          GET /me, /me/entitlements, /me/sessions, /me/devices, /me/login-history
            PATCH /me/preferences
DASHBOARD   CRUD /dashboards, /dashboards/{id}/widgets; GET /widgets/{type}/data
ACCOUNTS    GET /accounts (filters, group_by), /accounts/{id}, /accounts/{id}/balances
            GET /accounts/{id}/balance-history, POST /accounts/refresh
            CRUD /account-groups, /books; PATCH /accounts/{id}/nickname
            GET /accounts/{id}/verification-letter (PDF)
TXNS        POST /transactions/search, GET /transactions/{id}, /transactions/{id}/images
            POST /transactions/{id}/notes, /transactions/tags, /transactions/reconcile
            CRUD /saved-searches
TRANSFERS   CRUD /transfers, POST /transfers/bulk, CRUD /transfer-templates
PAYMENTS    CRUD /payments, POST /payments/search, POST /payments/{id}/submit|approve|reject|release|cancel|recall|reverse|repair|copy
            GET /payments/{id}/events, /payments/{id}/advice (PDF), /payments/{id}/gpi
            CRUD /payment-templates, /template-groups, POST /template-groups/{id}/run
            CRUD /payment-batches, /recurring-series
            POST /payment-imports (upload), GET /payment-imports/{id}, POST /payment-imports/{id}/submit
            CRUD /import-profiles
            POST /fx/quotes, POST /fx/deals, GET /fx/rates, GET /fx/deals
            GET/POST /rfp (request for payment in/out)
            GET /calendars, /calendars/{code}/holidays, /cutoffs, POST /calendars/effective-date
APPROVALS   GET /approvals (inbox), POST /approvals/bulk
            CRUD /approval-rules, POST /approval-rules/simulate, CRUD /delegations
PAYEES      CRUD /payees, /payees/{id}/accounts, POST /payees/{id}/verify, POST /payees/import
            GET /bank-directory/lookup?aba=|bic=|iban=, CRUD /approved-banks
POSPAY      CRUD /check-issues, POST /check-issues/upload, GET /pp-exceptions, POST /pp-exceptions/decide (bulk)
            CRUD /ach-filters, GET /pp-reports/{type}
CHECKS      CRUD /stop-payments, POST /checks/search, GET /cda/presentment
LIQUIDITY   GET /cash-position, PATCH /cash-position/adjustments
            CRUD /sweep-structures, /sweep-rules, GET /sweep-executions, /intercompany-positions
            GET /forecast, POST /forecast/entries, POST /forecast/scenarios
RECEIVABLES GET /lockbox/batches, /lockbox/items, POST /lockbox/exceptions/decide
            POST /rdc/deposits, GET /rdc/deposits; GET /incoming-payments
            CRUD /virtual-accounts; POST /open-invoices/upload; GET/POST /receivable-matches
LOANS       GET /loans, /loans/{id}, /loans/{id}/schedule; POST /loans/{id}/drawdown, /loans/{id}/payment
CARDS       GET /cards, /cards/{id}/transactions; POST /cards (request), /cards/{id}/suspend|close|limit
            POST /virtual-cards
FRAUD       GET /risk/{object_type}/{id}; CRUD /fraud-cases (client view); POST /fraud/report
            GET /security-score
REPORTS     GET /reports/library, POST /reports/run, CRUD /report-definitions, /report-schedules
            GET /report-runs/{id}; CRUD /export-jobs, GET /export-jobs/{id}/download
            GET /statements, /documents
ALERTS      GET /alerts, PATCH /alerts/{id}, POST /alerts/bulk
            GET /alert-types, CRUD /alert-subscriptions, CRUD /contact-points, POST /contact-points/{id}/verify
MESSAGES    CRUD /message-threads, POST /message-threads/{id}/messages
            CRUD /service-requests, GET /service-request-types, POST /call-requests
            GET /bulletins, POST /bulletins/{id}/read
HELP        GET /help/articles?screen_id=&version=, /help/search, /release-notes
            GET /academy/courses, /academy/lessons/{id}, POST /academy/progress, /academy/quiz-attempts
ADMIN       CRUD /admin/users, POST /admin/users/{id}/reset-password|reset-mfa|unlock|suspend
            CRUD /admin/roles, GET/PATCH /admin/entitlements (matrix), CRUD /admin/limits
            GET/PATCH /admin/company-settings, GET /admin/pending-changes, POST /admin/pending-changes/{id}/approve|reject
            GET /admin/audit, CRUD /admin/api-clients, /admin/webhooks
FILES       GET /files (inbox/outbox), POST /files/upload, GET /files/{id}, /files/{id}/download
OPEN API    /open/v1/balances, /open/v1/transactions, /open/v1/payments, /open/v1/positive-pay/*
ASSISTANT   POST /assistant/messages (streams via SSE), GET /assistant/conversations
BACKOFFICE  /bo/companies (onboarding, 360), /bo/ops/queues, /bo/ops/payments/{id}/actions
            /bo/pospay, /bo/fraud/alerts, /bo/fraud/cases, /bo/fraud/rules (+backtest), /bo/fraud/models
            /bo/sanctions/hits, /bo/watchlists, /bo/crm/queue, /bo/bulletins, /bo/content
            /bo/reference/*, /bo/calendars, /bo/cutoffs, /bo/fees, /bo/fx-spreads, /bo/branding
            /bo/health, /bo/audit
DEV         /dev/mailbox, /dev/sms-outbox, /dev/token-viewer, /dev/simulator/* (only when ENV=dev)
WS          /ws
```

---

## 10. Simulators (all inside the backend, module `app/simulators/`)

Each simulator has a clear interface so a real adapter could replace it later.

| Simulator | Behaviour |
|---|---|
| **Core banking** (`CoreBankingPort`) | Holds ledger for Demo Bank accounts. Posts transactions, computes ledger/available/collected/float balances, holds, overdrafts, interest accrual. Generates realistic intraday activity every few minutes in dev (configurable): payroll debits, card settlements, lockbox credits, incoming wires, check presentments, fees. End-of-day job closes the business day, rolls balances, runs sweeps, produces prior-day data and statements on month end. |
| **Payment hub** ("PayPlus" style, `PaymentHubPort`) | Accepts validated ISO/NACHA messages. Returns ack in 1–5 s, completion in configurable delay per rail (book/RTP/FedNow seconds, wires minutes, ACH next settlement window). Injects failures by configurable rates and by magic amounts for demos: amount ending `.13` → AC01 incorrect account; `.14` → AM04 insufficient funds; `.66` → sanctions hit; `.99` → format reject on a chosen field. ACH returns R01, R02, R03, R04, R10, R16, R29 and NOCs C01, C02, C03 with configurable rates and days. |
| **SWIFT gpi** | Generates UETR, tracker events across 1–3 intermediary banks with fee deductions and final credit confirmation. MT192/camt.056 recall responses (accepted/rejected). |
| **Check clearing** | Generates daily presented items against issues with a mix of clean matches and exceptions (amount altered, payee altered, no issue, duplicate, stale, void). Generates check images with Pillow (synthetic check layout with MICR line). |
| **ACH inbound** | Generates inbound ACH debits and credits from a set of originators, some unauthorised for ACH filter demos. |
| **Multi-bank reporting** | Drops BAI2, MT940/942 and camt.053 files for "other bank" accounts into the file exchange inbox daily. |
| **FX** | Rates random walk around seeded mid-rates; quotes; deals; forwards. |
| **Account verification** | Returns match / close match / no match deterministically from payee data (with a seeded "mismatch" list). |
| **Sanctions lists** | Synthetic lists with fictional names; includes near-match names for false-positive demos. |
| **CRM** (`CrmConnector`) | Case creation, assignment to queues, status changes, replies from Back Office. Stub `SalesforceCrm` with field mapping comments. |
| **Notification gateways** | Email, SMS, push and voice write to the `dev_outbox` table (email also as `.eml` files), visible at `/dev/mailbox` and `/dev/sms-outbox`; webhooks actually POST to registered URLs (and a local echo endpoint). |
| **Hardware token** | Per-user TOTP shown in `/dev/token-viewer`. |
| **Lockbox and RDC** | Daily lockbox batches with remittance; RDC accepts uploaded images and processes after a delay with occasional CAR/LAR mismatch. |
| **Cards** | Card transactions stream for issued cards. |

A **Simulator control panel** at `/dev/simulator` (dev only) lets a presenter trigger scenarios on demand: run end of day, present checks now, inject fraud scenario X, send inbound wire, return an ACH payment, push gpi update, drop multi-bank file, advance clock by one business day.

### 10.1 Demo fraud scenarios (one-click from the control panel)
1. Positive pay mismatch (altered amount)
2. Beneficiary bank details swapped then large payment (BEC)
3. Duplicate wire
4. Sanctions near-match on payee
5. Velocity spike (20 payments in 10 minutes)
6. Structuring just under approval threshold
7. New payee + large international wire
8. FX anomaly (unusual currency for client)
9. Payment to known mule account
10. After-hours login from new device and new country, then payee edit

Each produces the full trail: risk score with factors, hold, alert, case, Back Office queue item, and the client-side view.

---

## 11. Seed data

`scripts/seed` creates a coherent demo world. Use Faker with a fixed seed so data is repeatable.

- Bank: "Demo Bank", base USD, timezone America/New_York, brand colour `#54B848`.
- **Companies (5):**
  1. *Northwind Holdings* — large corporate, parent with 3 subsidiaries, 9 legal entities across US, UK, Germany, India, Singapore; **850 accounts** (hundreds of checking accounts as in the notes), incl. ZBA structures, CDA accounts, lockboxes, 6 foreign currency accounts, 12 external accounts at 3 other banks, 2 term loans, 1 revolver; all services on.
  2. *Greenfield Logistics* — mid-market, 40 accounts, ACH payroll, wires, positive pay, cards.
  3. *Harbor Health Partners* — healthcare, lockbox-heavy receivables, virtual accounts.
  4. *Maple Street Bakery* — small business, 3 accounts, basic services, single admin (dual admin off) to show the simple path.
  5. *City of Riverton* — public entity, tax and child-support payments, reverse positive pay.
- **Users:** per company, one user per seeded role, plus 20 extra users for Northwind. Predictable logins documented in `README` (e.g. `northwind / admin1 / Demo!2026pass`), MFA via dev token viewer.
- **Bank staff:** ops analyst, fraud analyst, compliance officer, specialist, content editor, platform admin.
- **History:** 13 months of dense daily transactions plus 7 years of monthly statements and month-end balances. Scale is set with `--scale`:
  - `small` (default, ~200k transactions, seeds in under 3 minutes, DB around 150 MB)
  - `medium` (~1M transactions)
  - `large` (~3M transactions, for performance testing)
  Seed with bulk inserts in large transactions (`executemany` in chunks of 5,000 inside one write transaction per chunk) and create indexes after loading.
- **Coverage rule for seed data:** every account type in ACCT-16, every rail/type/sub-type in PAY-23, every SEC code, every payment status, every BAI2 code group, and every TXN-11 filter value must have at least a few seeded rows, so each filter returns results in the demo.
- **Payments:** 5,000 historical payments across all rails and statuses, 150 payees (mix of B2B and B2C, domestic and international), 40 templates incl. tax and child support, 10 recurring series, sample import files in `/seed/files/` (valid and invalid NACHA, pain.001, CSV).
- **Positive pay:** issues for 60 days; 25 open exceptions due today.
- **Fraud:** 3 open cases, 12 held payments, trained model.
- **Alerts/messages:** 200 alerts, 30 message threads at different statuses, 5 bulletins.
- **Academy:** 7 courses, 35 lessons (placeholder videos generated with ffmpeg as coloured title cards with captions, or skip video and use a configurable URL list), 60 help articles covering every `screenId`, release notes for versions 6.15, 6.16, 6.17 (current) to mirror the note "6.17".
- **Reference data:** 500 bank directory entries (fictional but valid-format ABAs and BICs), full ISO country and currency lists, BAI2 type codes (full list), SEC codes, ISO 20022 reason codes, ACH return/NOC codes, tax type codes, purpose codes for 10 countries, holidays for 7 years.

---

## 12. Non-functional requirements

| Area | Requirement |
|---|---|
| Performance (SQLite, `small` seed, typical laptop) | Accounts overview with 850 accounts renders in < 1.5 s. Transaction search returns first page in < 500 ms; full-set totals in < 1.5 s. On the `large` seed: first page < 1 s, totals < 3 s. Dashboard initial load < 2 s. |
| Scale target (documented, not load-tested in prototype) | 10k companies, 5M accounts, 1B transactions/yr. Write `docs/SCALING.md` describing the later move to PostgreSQL (partitions, read replicas, Redis, a separate job worker). |
| Security | OWASP ASVS L2 controls where practical: input validation, output encoding, CSRF protection for cookie-based refresh, strict CSP, secure headers, rate limiting, secrets via env, account numbers encrypted at rest (Fernet with key from env), PII masking in logs, no secrets in frontend bundle. Dependency scanning (`pip-audit`, `npm audit`) in CI. |
| Privacy | Masking of SSNs and account numbers in UI and exports unless entitled. Data export of a user's own data. |
| Accessibility | WCAG 2.2 AA; keyboard navigation for all flows; focus visible (green 2 px outline); screen-reader labels on all icon buttons; axe checks in Playwright. |
| Reliability | Idempotent payment creation; outbox table for events (written in the same SQLite transaction, dispatched by the in-process bus); scheduler jobs retry with backoff; failed jobs listed in a Back Office "failed jobs" view with retry button. |
| Observability | Structured JSON logs with trace_id; OpenTelemetry instrumentation (console exporter by default); `/health` and `/ready`; Prometheus metrics endpoint. |
| Time | All server times UTC; display in user time zone; business dates in bank time zone. A controllable clock service (`ClockPort`) so the simulator can advance time for demos and tests. |
| Browser support | Latest Chrome, Edge, Firefox, Safari. |
| Internationalisation | All UI strings in translation files; currency and date formats by locale. |

---

## 13. Build plan (phases for Claude Code)

Each phase ends with: migrations applied, seed updated, tests green, `docs/TRACEABILITY.md` updated, and a short `docs/PHASE_NOTES.md` entry.

| Phase | Scope | Exit check |
|---|---|---|
| **0. Scaffold** | Monorepo, run scripts (4.3) for macOS/Linux and Windows, SQLite setup with pragmas, `Money`/`UTCDateTime`/UUID types, write lock, FastAPI skeleton, APScheduler and event bus, React shell with theme tokens and AppShell, lint/type/test commands, OpenAPI type generation, `ClockPort`, error model, audit writer | `scripts/setup` + `scripts/dev` on a clean machine shows the login page in the green/white theme; no Docker anywhere |
| **1. Identity & entitlements** | AUTH-01..09, PREF-*, tenancy, SAM roles/grants/limits, `require()` dependency, Admin users/roles basic (ADM-01..03), dev token viewer | Admin creates a user under dual approval; new user completes first-login and MFA |
| **2. Accounts & transactions** | Core banking simulator, reference data, seed (scale=small), ACCT-* incl. 7.4A, TXN-* incl. 7.5A, date options (5.5), saved searches and views, check images, export (CSV/Excel) | 850-account aggregate view with grouping/totals; every TXN-11 filter and TXN-12 view returns seeded data; 7-year search with no cap; saved search works |
| **3. Dashboard** | DASH-*, widget framework, 22 widgets, Treasury Monitor, WebSocket events | User builds and saves two dashboards; monitor updates live when simulator posts |
| **4. Transfers & payments core** | Calendars, cut-offs, FX simulator, XFER-*, PAY-01..03, PAY-07, PAY-08, PAY-12, PAY-17..19, PAY-23..27 (type tree, Payment Centre filters and views, launcher), payee management PAYEE-*, approval engine APPR-*, payment hub simulator | Wire and ACH go end-to-end with variable approval rule and complete; payee with new bank needs approval; Payment Centre filter by "ACH → Tax" and "ACH → Child support" returns the seeded items |
| **5. Payments advanced** | PAY-04..06, PAY-09..11, PAY-13..16, PAY-20..22, imports, ISO/NACHA/MT builders and validators, recurring, gpi, returns/NOCs, RfP | Import invalid pain.001 → row errors shown; repair flow; ACH return updates payment; tax and child support templates generate valid addenda |
| **6. Positive pay & checks** | PP-*, CHK-*, clearing simulator | 25 exceptions decisioned in bulk before cut-off; default applied after cut-off; ACH filter blocks unauthorised debit |
| **7. Fraud & compliance** | FRD-*, rules engine, ML model, sanctions screening, cases, BO fraud console (BO-10..15), demo scenarios | All 10 scenarios produce score, factors, hold, alert, case |
| **8. Alerts, messages, bulletins** | ALRT-*, MSG-*, CRM simulator, notification gateways incl. SMS | Alert delivered by email + SMS + in-app; message routed to specialist and answered from Back Office |
| **9. Liquidity, receivables, loans, cards** | LIQ-*, REC-*, LOAN-*, CARD-* | Sweep structure executes at EOD; forecast shows variance; lockbox exceptions decisioned; revolver drawdown posts |
| **10. Reports, statements, files, integrations** | RPT-*, INT-*, all export formats, scheduled reports, file exchange, open API, webhooks | BAI2 and camt.053 exports validate; webhook delivered with valid signature; scheduled report arrives |
| **11. Academy, help, release notes** | HELP-*, tour engine, help coverage CI check | CI fails when a screen lacks help; version 6.17 shown with release notes |
| **12. Back Office complete** | BO-01..09, BO-16..22, onboarding wizard, ops queues, branding | New company onboarded end-to-end and its admin logs in |
| **13. AI assistant** | AI-* | Assistant answers the four sample questions offline and drafts a transfer |
| **14. Hardening** | Seed scale=large, performance tuning, accessibility pass, security headers, E2E suite, demo script | NFR targets met on large seed; Playwright suite green |

---

## 14. Testing strategy

- **Backend unit tests:** calendars and effective dates, limit checks, approval rule matching, status machine transitions (property-based: no illegal transitions), money rounding, NACHA/BAI2/ISO/MT builders and parsers (round-trip with Hypothesis), sanctions fuzzy matching, fraud rules, sweep calculations.
- **Golden files:** sample NACHA, pain.001, pacs.008, camt.053, BAI2, MT103, MT940 outputs committed under `tests/golden/` and validated against XSDs (bundle the XSDs in `app/formats/xsd/`).
- **API tests:** every endpoint for happy path, entitlement denial (403), tenant isolation (company A can never see company B), validation errors.
- **Frontend unit tests:** components and forms (validation, amount handling).
- **E2E (Playwright)**, at minimum:
  1. Login with MFA → dashboard
  2. Aggregate accounts view with grouping and export
  3. Transaction search 7 years, save search, reuse
  4. Create international wire with FX quote → approval by second user → completion with gpi
  5. Import ACH file with errors → repair → submit
  6. Positive pay exception decisioning
  7. Admin adds user with dual approval
  8. Fraud scenario 2 (BEC) → hold → Back Office releases/cancels
  9. Alert subscription with SMS → trigger → appears in dev outbox
  10. Message to specialist → reply from Back Office
  11. Customize dashboard and set landing page
  12. Academy lesson completion and certificate
- **Accessibility:** axe on every route in E2E.
- **Coverage target:** 80% backend lines on `app/domain` and `app/formats`.

---

## 15. Repository layout

```
etreasury/
├── CLAUDE.md                 # working rules for Claude Code (see Section 17)
├── README.md                 # run instructions, demo logins, demo script
├── scripts/                  # setup, migrate, seed, dev, dev-backend, dev-frontend, test, e2e, reset, backup (.sh and .ps1)
├── .env.example
├── docs/
│   ├── SPEC.md               # this document
│   ├── TRACEABILITY.md
│   ├── DECISIONS.md
│   ├── ERROR_CODES.md
│   ├── SCALING.md
│   ├── PHASE_NOTES.md
│   ├── DEMO_SCRIPT.md
│   └── openapi.json
├── backend/
│   ├── pyproject.toml
│   ├── data/                 # created at runtime: etreasury.db, files/, mail/ (git-ignored)
│   ├── alembic/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/             # config, security, db (SQLite engine, pragmas, write lock, custom types), clock, audit, errors, ws, event bus, scheduler, file store
│   │   ├── auth/
│   │   ├── entitlements/
│   │   ├── domain/           # one package per module: accounts, transactions, transfers, payments,
│   │   │                     # approvals, payees, pospay, checks, liquidity, receivables, loans,
│   │   │                     # cards, fraud, sanctions, alerts, messaging, help, academy, reports,
│   │   │                     # exports, files, integrations, dashboards, admin, backoffice, assistant
│   │   │   └── <module>/     # models.py, schemas.py, repository.py, service.py, router.py, tasks.py
│   │   ├── formats/          # nacha, bai2, iso20022 (+xsd), swift_mt, csv_profiles, pdf
│   │   ├── simulators/
│   │   ├── workers/          # APScheduler job definitions and long-running task runner
│   │   └── seed/
│   └── tests/
└── frontend/
    ├── package.json
    ├── src/
    │   ├── app/              # router, providers, AppShell, route registry with screenIds
    │   ├── theme/            # tokens.css, tailwind config
    │   ├── components/       # shared design-system components (5.4)
    │   ├── features/         # one folder per module mirroring backend
    │   ├── api/              # generated types + query hooks
    │   ├── lib/              # money, dates, ws client, entitlements helper
    │   ├── i18n/
    │   └── backoffice/
    └── e2e/
```

---

## 16. Acceptance criteria (prototype is "done" when)

1. Every requirement ID in Section 7 is implemented, linked in `TRACEABILITY.md`, and covered by at least one test or E2E step.
2. Every GAP from Section 2 is visibly fixed: aggregate views, 7-year uncapped search, saved searches, SMS alerts, help tied to version and screen. Every filter in ACCT-17, TXN-11 and PAY-24, every view in ACCT-18, TXN-12 and PAY-25, and every date option in 5.5 works against seeded data.
3. On a clean laptop with only Python 3.12 and Node 20: `scripts/setup`, `scripts/migrate`, `scripts/seed`, `scripts/dev` gives a working demo with all seeded companies and logins, on macOS, Linux and Windows. No Docker, database server or Redis required.
4. All 10 fraud scenarios run from the simulator control panel and show the full trail on both client and Back Office sides.
5. All file formats in RPT-06 and PAY-05 generate and parse, and validate against XSDs where XSDs exist.
6. UI uses the white and `#54B848` theme consistently, passes axe checks, and works at 375 px width.
7. `docs/DEMO_SCRIPT.md` contains a 20-minute walkthrough covering: treasury monitor, aggregate accounts, transaction search, international wire with variable approvals, file import with ISO repair, positive pay decisioning, a BEC fraud scenario, alert by SMS, specialist messaging, liquidity sweeps and forecast, Academy, and the AI assistant.

---

## 17. Seed content for `CLAUDE.md`

Create this file at repo root in Phase 0:

```markdown
# Working rules
- Spec lives in docs/SPEC.md. Requirement IDs (e.g. PAY-07) are the unit of work.
- Build phases in order (SPEC §13). Do not skip exit checks.
- Backend: FastAPI + SQLAlchemy 2 async + Pydantic v2. One package per module under app/domain.
  Each module: models.py, schemas.py, repository.py (tenant-scoped), service.py (business rules), router.py, tasks.py.
- Database is SQLite (aiosqlite) at backend/data/etreasury.db. Follow SPEC §4.4: pragmas, single write lock,
  Money stored as integer minor units, no float, no Postgres-only SQL. Keep it portable to Postgres later.
- Runs locally with scripts/ (SPEC §4.3). Do not add Docker, Redis, Celery or any external service.
  Background work uses APScheduler and asyncio tasks inside the API process.
- Filters, views and date options must match the catalogues in SPEC §5.5, §7.4A, §7.5A and §7.7A exactly.
  Keep them in shared registries (backend/app/core/filters.py, frontend/src/lib/filters.ts) so every screen uses the same definitions.
- Every router endpoint declares a permission with `require(...)`. No endpoint without one (except auth/health).
- Money is Decimal end to end. Never use float for amounts. API sends amounts as strings.
- Every state change on money, payees, entitlements or limits writes an audit_event.
- All external systems go through ports in app/simulators. No real network calls.
- Frontend: TypeScript strict, TanStack Query for server state, generated API types only (no hand-written DTOs).
- Use design tokens from src/theme/tokens.css. Primary colour #54B848. No inline hex colours in components.
- Every routed screen has a screenId registered in src/app/routes.ts and at least one help article.
- Tables: use the shared DataTable with server-side paging. Never cap results.
- Write tests with the feature. Update docs/TRACEABILITY.md in the same change.
- When unsure, choose standard commercial-banking behaviour and record it in docs/DECISIONS.md.
- UI copy: plain, short, specific. Say what happened and what to do next.
```

---

## Appendix A. Glossary (seed for help centre)

- **BAI2**: bank file format for balance and transaction reporting; type codes identify balance and transaction kinds.
- **CDA**: controlled disbursement account; checks presented once or twice a day early, so the client knows the day's funding need in the morning.
- **ZBA**: zero balance account; sub-account swept to zero against a master account each day.
- **Float (1-day, 2+-day)**: deposited funds not yet collected, by expected days to availability.
- **SEC code**: ACH Standard Entry Class (CCD, CTX, PPD, WEB, IAT, TEL…).
- **TXP / DED addenda**: ACH addenda formats for tax payments and child-support deductions.
- **Positive pay**: matching presented checks against an issue file; mismatches become exceptions for the client to pay or return.
- **Payee positive pay**: also matches the payee name.
- **Reverse positive pay**: client reviews all presented items.
- **ACH debit block / filter**: blocks or limits ACH debits to authorised originators.
- **ISO 20022**: XML message standard (pain.001 initiation, pacs.008 interbank credit, camt.053 statement, camt.052 intraday report, camt.054 debit/credit notification, pain.002 status).
- **MT103 / MT940 / MT942**: SWIFT FIN messages for customer transfers, end-of-day statements and intraday reports.
- **UETR**: unique end-to-end transaction reference used by SWIFT gpi tracking.
- **IMAD / OMAD**: Fedwire input and output message accountability data.
- **NOC**: ACH notification of change; tells the originator to correct payee details.
- **RfP**: request for payment on RTP/FedNow.
- **Dual control / maker-checker**: one person enters, another approves.
- **BEC**: business email compromise; fraudster impersonates a supplier or executive to redirect payments.

## Appendix B. Open questions to confirm with the client (build continues with stated defaults)

| Question | Default used |
|---|---|
| Which currencies and countries must international wires support at launch? | 12 currencies listed in 6.5 |
| Positive pay decision cut-off time? | 11:00 ET, default decision Return |
| Payee bank-change cool-off period? | 24 hours |
| Separate release step after approval? | Configurable per company, off by default |
| SMS provider and opt-in rules? | Simulated; explicit opt-in per number |
| History retention beyond 7 years? | No |
| Should B2C users get a separate simplified portal? | Same portal with a simplified role and dashboard |
| CRM of record for specialists? | Salesforce (simulated connector with real field mapping stubs) |
