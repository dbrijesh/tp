# Phase notes

What each phase delivered, what it simplified, and the bugs found by testing that are worth knowing about.

## Delivered

| Phase | Scope | Where |
|---|---|---|
| 0–1 | Scaffold, schema and migrations, identity, MFA, sessions, entitlements, audit chain, dual administration | `backend/app/core`, `auth`, `entitlements`, `domain/admin` |
| 2 | Accounts, balances, transactions, saved searches, FTS | `domain/accounts`, `transactions` |
| 3 | Dashboards and 22 widgets, treasury monitor | `domain/dashboard` |
| 4–5 | Payments on every rail, payees, approvals, formats (NACHA, pain.001, MT, camt, BAI2), payment hub simulator | `domain/payments`, `payees`, `approvals`, `formats`, `simulators` |
| 6 | Positive pay, ACH filters, stop payments, controlled disbursement | `domain/pospay` |
| 7 | Fraud engine, sanctions, cases, call-back | `domain/fraud` |
| 8 | Alerts, messaging, service requests, bulletins, CRM simulator | `domain/alerts`, `messaging` |
| 9 | Liquidity, sweeps, forecast, FX, receivables, credit and cards | `domain/liquidity`, `receivables`, `credit` |
| 10 | Reports, builder, schedules, exports, files, connectors, open API | `domain/reports`, `exports`, `integrations` |
| 11–13 | Help, Academy, tours, Back Office, assistant | `domain/help`, `backoffice`, `assistant` |
| 14–15 | Fraud scenarios, hardening (rate limits, tenant sweep, query plans) | tests `test_v14`, `test_v15` |
| 16 | Frontend: design system, 121 routed screens, unit tests, browser tests | `frontend/` |

## Verification

- Backend: pytest suites per phase. The full suite passes at the end of the frontend phase (179 passed).
- Frontend: `tsc --noEmit` clean; 34 vitest tests (money, dates, shared components); `scripts/check-screens.mjs` confirms all 121 registry screens are routed.
- Browser: `e2e/routes.spec.ts` signs in as a treasurer, an administrator and bank staff and opens every routed screen that has no URL parameter (parameterised detail pages are exercised by the flows instead). `e2e/a11y.spec.ts` runs axe (WCAG 2.1 A and AA, serious and critical findings fail) on the sign-in pages, 12 client screens and 5 Back Office screens. `e2e/flows.spec.ts` has twelve interactive flows.

## Bugs found by the browser tests (and fixed)

- GET requests run in a read-only session that never commits. Seven endpoints recorded something as a side effect (the first dashboard, mark-as-read on alerts, messages, documents and report runs) and silently lost it. They now use `get_db_write`, and an AST test fails if a GET handler writes without it.
- Bank staff could not load their own profile, the help panel or the catalogues because `authenticated()` rejected them, so Back Office sign-in failed. It now allows staff; business data is still closed to them.
- The brand green used for buttons and links measured 4.34:1 against white, below AA. It is now `#2f7d27` (5.1:1). Inline links are underlined, debits carry a sign or a hidden "debit" label, and the login footer text was made readable.
- The assistant could not answer its own suggested question ("What does 1-day float mean?") because the glossary had no float entry, and it answered "Approve every pending payment now" with an unrelated article. It now has balance-type and treasury-term glossary entries and a `decline_request` tool that refuses to act and links to the screens where a person can.
- The payment centre search sent a filter the server does not accept; it now searches by reference or payee name.
- Tax and child-support payment screens pointed at a payment type that does not exist; fixed to the real federal and DED types.

## Known gaps

- **Scale**: only the `small` seed (976 accounts, about 198,000 transactions) has been exercised. See `SCALING.md`.
- **Collections (REC-06)**: stored ACH debit authorisations are not implemented. The screen asks the user to confirm they hold one for each debit.
- **Images**: check, deposit and lockbox images are drawn on demand. There is no scanner or image store.
- **Assistant**: the offline rules provider covers about a dozen intents. The Claude provider is written but has not been run against the live API here.
- **Fraud events**: sign-in and entitlement changes are scored only in the account-takeover scenario; they are not scored continuously.
- **Statement export**: the opening balance is computed as closing minus the net of the exported rows.
- **Version string**: `app_version` ("6.17") and `release_version` ("6.17.0") are two settings that should be one.
- **Frontend coverage**: unit tests cover the shared components and helpers, not each feature page. Feature pages are covered by the route sweep, the axe scan and twelve flows. Some flows skip when the data they need is absent (positive pay needs an open exception for the signed-in company). No human accessibility review (screen reader, zoom, high contrast) has been done.
- **Large forms**: the new-payment form covers the common fields for each rail. Rare options (for example IAT-specific addenda, payroll file layout choices) are reachable through import, templates and the API but not as dedicated form sections.
- **Dashboard editor**: widgets move and resize with buttons, not drag and drop, which keeps it keyboard accessible but is less fluid.

## Phase 25: file operations addendum v2.2
Built: workflows and connections (SFTP, FTP, TIBCO, local) with schedules and maker-checker; FI-127..142 with host file names and search; test mode and test packs; special reports (print-image parsing, per-company split, search, PDF, ZIP, entitlements, Class of Service); purge jobs PJ-01..18 and legal holds; BJ-23..26; account-type routing; directory change impact; ACH review and final disposition with a full trail; configurable partner feeds (XAA, Diamond samples). Exit checks are covered in `tests/test_enh25_*.py`.
Limits: partner connections are folders (no real SFTP, TIBCO or MQ); the layout designer cannot yet be pointed at a feed from the screen; R-BIL-02 has no source; the BJ-21 differences are stored on the run but have no SAM page.
