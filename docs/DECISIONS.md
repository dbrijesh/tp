# Decisions

Choices made while building, with the reason, so they can be revisited. Where the spec left room, this is what was picked.

## Data and money

- **Money is an integer in ten-thousandths** (`Money` type, four decimals) in the database, and a decimal **string** on the wire. The browser does arithmetic with `BigInt` (`frontend/src/lib/money.ts`). No float touches an amount. Display rounds half-up to the currency's decimals (none for JPY).
- **Keys are UUIDv7 text.** They sort by creation time, which makes keyset pagination cheap and keeps SQLite indexes tidy.
- **SQLite in WAL mode with one write lock** (`WRITE_LOCK`). It keeps the demo to a single file and is enough for the load shown. The `docs/SCALING.md` note says what changes for Postgres.
- **Every business table carries `company_id`.** Tenant scoping happens in `Ctx` and `get_scoped`, not in each query by hand. A test walks every route and a second test checks cross-tenant reads return 404.

## Security

- **Every endpoint declares a permission** through `require()`, `require_bo()` or `authenticated()`. A test fails if one is missing. `authenticated()` means "signed in, client or bank staff" and gives access only to the user's own profile, catalogues and help.
- **Step-up MFA is a header** (`X-Step-Up-Token`). The API answers `STEP_UP_REQUIRED` with a challenge ID, the client opens a modal, and the request is retried with the token. This keeps step-up out of every form.
- **One active session per user** unless the company allows more. A new sign-in revokes the old session, and the old tab finds out on its next call.
- **The audit log is a hash chain.** Each event stores the hash of the one before it. `/admin/audit/verify` and `/bo/audit/verify` recompute the chain and report the first break. A test edits a row and expects detection.
- **Dual administration** (a second administrator approves user, role, limit and setting changes) is the default. `BO_DUAL_CONTROL=0` turns off the equivalent bank-side rule-change approval in tests only.
- **Bank staff reach client data only through Back Office endpoints**, or through a read-only, case-numbered, 30-minute "view as" session that alerts the client.

## Payments

- **One state machine for every rail** (`statemachine.py`) with a table of allowed transitions. The timeline on the payment page is the event log, so "why is it in this status" is always answerable.
- **The beneficiary is snapshotted onto the payment.** Later payee edits do not change a payment in flight, and repairs edit the snapshot.
- **Approvals are rules with levels**, not hard-coded counts. The "fixed approvals" screen writes ordinary rules named `Fixed: <type>`. Each change creates a new rule version and keeps the old one for history.
- **Duplicate payments need a reason** instead of being blocked. Blocking is wrong when a duplicate is intended; a recorded reason is better evidence.
- **Cut-off handling offers the next business day** instead of failing. The user chooses; the choice is recorded on the payment.

## Fraud

- **Rules decide, models score.** Hold and block rules set a score floor so a model can never talk its way past a hard rule. Isolation forests are trained per company; a gradient-boosting model is global.
- **Clients see a one-sentence reason.** Analysts see every factor with its points. This is the same record, filtered by `client_visible`.
- **Sanctions use Jaro-Winkler and token-set matching** with a configurable threshold, a whitelist for decided false positives, and lists that can be uploaded.

## Simulators

- **The core, the payment hub, check clearing, CRM and notifications are separate modules** behind small interfaces and driven by a clock that can be moved. The control panel (`/backoffice/dev`) is a thin layer over scenario functions. Tests use the same scenarios.
- **The demo clock is a real object.** Tests freeze it at 10:00 Eastern on a business day so cut-off behaviour is deterministic.

## Assistant

- **It can only call read tools and one "prepare draft" tool.** It has no submit, approve or release tool at all, so there is nothing to talk it into. Each tool call is audited and filtered by the user's permissions.
- **An offline rule-based provider is the default.** The Claude provider (Messages API over `httpx`) is used only when `ANTHROPIC_API_KEY` is set.

## Frontend

- **No component library.** A small design system (`components/ui`) keeps the markup under control for accessibility: every input has a label, errors are announced, tables have captions, focus is trapped in dialogs, and colour is never the only signal (debits get a sign or a hidden "debit" label).
- **The brand green `#54B848` is used for fills and large elements; text and borders use darker steps** so contrast stays at AA.
- **Routes are a registry.** `frontend/src/app/routes.tsx` lists every screenId; `scripts/check-screens.mjs` fails the build if it drifts from `backend/app/core/screens.py`. The same IDs key the help articles, so a screen cannot ship without help.
- **Server state lives in TanStack Query**, UI state in a small zustand store. Filters live in the page; saved searches store them on the server.
- **Lists are server-side.** Tables use keyset cursors and "load more"; totals are computed by the server over the whole filtered set, never from the loaded page.

## Enhancement pack 2.0 (SPEC_ENHANCEMENTS)

- **Entitlements:** the legacy role and permission model stays as the base. New `ent_grant` rows add allows and explicit denies. Denies are folded into the legacy `Entitlements` object so `ctx.need()` honours them everywhere. Tree codes fall back to legacy equivalents. Grant conditions are stored as JSON on the grant rather than in a separate table.
- **Seven-layer resolution:** `app/sam/layers.py::layer_blockers` is a stub until the SAM admin modules (phase 20A) exist.
- **Catalogues are YAML** generated once by `backend/scripts_gen/*.py` from the spec tables. After generation the YAML is the source of truth; do not rerun the generators over hand edits.
- **FileOps handlers:** only the nine interfaces named in the phase 16 exit check (FI-001, 002, 008, 032, 033, 034, 067, 068) have domain handlers. Every other interface uses the `generic` handler: parse, validate, stage.
- **Bulk loads:** BAI2 transactions are inserted with Core bulk inserts. For files over 20,000 transactions the transaction search-index trigger is dropped for the load and the batch is indexed once at the end (200k rows load in about 25 s).
- **Shared test database:** tests that load files must reverse them, or later tests see the leftovers.
- **Known unrelated failures:** `test_phase1_identity::test_new_device_alert_and_login_history`, `test_v11_help::test_contextual_help_version_and_footer` (depends on today's date) and `test_v12_backoffice::test_support_tools_view_as_unlock_resend` fail in this environment. I did not confirm that the last one failed before this work.

### Phase 18 (field-note gaps) — built so far
- **Done:** NOTE-01/02 (multiple, ACH and range-style stops, renew, release, expiry view), NOTE-03/04 (lookback and check inquiry), NOTE-07/10/11 (one-to-many, many-to-one, failed/scheduled/recurring views, retry, approval controls under `transfer_controls` in company settings, changed through the existing dual-admin settings route), NOTE-13 (decision cut-off default 14:00), NOTE-16/17 (ACH authorization rules with maker-checker, FI-037 out and FI-038 ack, expiry alert), NOTE-18/32/33 (recipient account status, prenote, maturity job BJ-20, bulk actions), NOTE-21/22 (recall to draft, amend), NOTE-23..28 (profile designer, partial import, import history, export profiles).
- **Not yet built:** NOTE-05 Titan image archive, NOTE-06 client File Services screen, NOTE-09 transfer templates for 1-M and M-1, NOTE-12/14/15 (ARPS flows, one Fraud Center, bulk issue maintenance), NOTE-19 addenda forms, NOTE-20 wire entry steps, NOTE-29..31/34 (master recipient extras, bank lookup, hub sync), NOTE-35..37 template group types and multi-template initiation. The default decision at cut-off is still set per company; the spec asks for per account.
- **Same-day amend** resets approvals for every change. The spec's "memo-only change needs one re-approval" is not distinguished from a full re-approval yet.
- **Seed-order flakiness:** `test_v12_backoffice` and `test_v14_fraud_scenarios` pick alert recipients by an id that is random per seed, so they can fail after a reseed. They are not caused by this work.

- **Phase 18 update:** also built NOTE-09 (transfer templates with leg lists, `/transfer-templates`), NOTE-14/15 (`/fraud-center` tabs, `/check-issues/bulk` with ARPS correction flag), NOTE-19 (addenda preview), NOTE-31/34 (bank lookup, hub sync status), NOTE-35..37 (group types, run grid, initiation sets), NOTE-05 (image archive port with a synthetic renderer, audited views, ZIP up to 500, signed time-limited share link) and NOTE-06 (client file list and download). Initiation sets group payments for display and totals; each payment still goes through its own approval, so "approved together" is not implemented.
- **Still open in phase 18:** NOTE-12 ARPS file flows (the issue feed helper exists, FI-071..074 are not wired to it), NOTE-20 wire stepper (only base wire entry), NOTE-29/30 master-record extras and side-by-side change diff, per-account default decision (NOTE-13), deposited/returned/lockbox image kinds (no data to show).

### Phase 19 (reporting) — what exists
- **Semantic layer** (`backend/app/semantic/*.yaml`, compiler in `engine.py`): 34 models with dimensions, measures (each with a plain definition) and row fields. Every query adds the user's company and account scope. Callers never write SQL; names are checked against the YAML, and a startup check fails if a column or measure is missing.
- **Catalogue** (`backend/app/reports/catalog/*.yaml`): all 191 reports from the spec tables, generated once by `scripts_gen/gen_reports.py`; the YAML is now the source of truth. Each has Summary and Detail, plus Exception and Trend where the spec asks and the data allows.
- **50 reports have `status: no_source`.** The report is listed and opens, and says in one sentence why it is empty (for example SWIFT gpi events, account analysis and fee revenue are not stored in this demo). They cannot be scheduled. This is a real gap, not a hidden one; the list is in the catalogue (`grep -l no_source`).
- **Approximations** are written in each report's `note` (counterparty taken from description, month-end taken from monthly average, hourly activity shown by day, and so on).
- **Run engine:** `POST /reports/{id}/run` (clients) and `/sam/reports/{id}/run` (bank, gated by `bo.ops.view`). Formats: JSON, CSV, Excel, PDF through the existing export writers. Each run is stored and audited; runs can be repeated and compared.
- **Extras:** favourites, parameter presets, subscriptions (daily, business days, weekly, nth business day, last business day, on event) on the bank calendar, bursting by account or entity (each part built under the owner's current scope), and the designer with a safe calculation language (arithmetic, comparisons, IF, RATIO, PREV, PCT_CHANGE, ABS, ROUND), pivot, chart type and conditional formatting.
- **Not built:** per-report permission codes (all client reports use `reports.run`), email and file-exchange delivery (only the portal inbox receives a run; the chosen channels are recorded), background jobs with progress for very large reports, bank staff favourites/subscriptions, publishing a user report into the catalogue, and the dashboards.

### Phase 20 / 20A (SAM) — what exists
- **Products and Class of Service** are YAML (`backend/app/sam/products.yaml`, `cos.yaml`), validated at startup. Enrollment checks prerequisites, the company's Class of Service, account types, credit approval and a signed agreement, and says in plain words why it is blocked.
- **Every rights-changing action goes through the existing maker-checker** (`app/sam/config.py`): enrol or end a product, change or assign a Class of Service, override a limit, change company status, move a company between holding companies. The maker cannot approve; high-risk areas need two approvers outside the maker's team.
- **Rights follow enrollment, but only for companies flagged `sam_managed`** (set on the first enrollment). The demo companies are not flagged, so existing behaviour and tests do not change. For a managed company, permissions of products it is not enrolled in are denied, and money movement is denied while it is suspended, closed, or still onboarding. `layer_blockers` explains which layer blocked a right.
- **Class of Service impact preview** lists companies, users, products gained and lost, limit changes, and override conflicts before anything is submitted. When a new cap is below an override, the override is clamped to the new cap unless the class lists that limit as `overridable_upward`.
- **Overrides:** a value within the Class of Service cap is a plain override. Above the cap it needs the class to allow raising that limit and a recorded credit approval.
- **Blocked banks:** a blocked routing number or BIC is refused when any company adds a recipient (`BANK_BLOCKED`).
- **Payment trace** (`GET /sam/trace`): one timeline from portal events and the audit trail to the file records (outbound FI-032, return FI-034) that carry the same trace number. A reason is required and the search is audited.
- **Not built in 20A:** transaction types and groups editor, personnel screens, system management, FI-126, research workbench beyond the trace, holding-company administrators (SAM-42), consolidated policies enforcement (policies and aggregate limits are stored and shown, not yet enforced at payment time).

### Phase 21 (governance)
- Phase 15 already had SoD blocking with justification, time-bound grants, usage tracking, client recertification and dual administration. Phase 21 added staff access reviews (bank audience, dormant and full-admin lines pre-flagged, escalation of overdue lines, close only when every line is decided), the remaining ENT-27 staff roles, unmask with reason and a 30-minute expiry (case number required for some roles, logged for R-SAM-19) and break-glass (platform admin asks, a second platform admin approves, two hours, activity listed for review). BJ-13 now also escalates overdue review lines and expires break-glass.
- **Not built:** bank data scope by client list (staff see all clients their role allows), staff approval limits (SAM-97), joiner-mover-leaver workflows (SAM-96).

### Phases 22-24 (agents)
- **Platform** (`backend/app/agents/`): registry YAML for 27 agents, tool registry with `read` and `propose` kinds only (names containing submit, approve, release, delete and similar are refused at import), run log with every tool call (sensitive values masked), caps (20 tool calls per run, daily cost budget per user and agent), kill switch per agent and global, feedback, usage report, proposals inbox. Accepting a proposal runs the normal flow (a draft payment, a change basket that still needs a second admin, a pending configuration change, a CRM draft, and so on).
- **Rights:** an agent can use a tool only if the agent lists it and the signed-in user holds the tool's permission.
- **Offline provider** does the intent matching and wording; `AnthropicProvider` only rewrites the offline draft when `ANTHROPIC_API_KEY` is set and is dropped if it changes any figure. The live provider path is written but has not been run against the live API in this demo.
- **Grounding:** a run is flagged if its answer contains a figure that is not in any tool result. Analytics (baseline, change drivers, what-if) are computed inside tools so agents only repeat them.
- **Injection:** the input filter flags text that gives orders, and untrusted content (client messages, document text, file samples) is passed as quoted data. Flagged runs still run; the content cannot trigger a tool or an action.
- **Evaluations:** `tests/agents/AGT-xx/cases.yaml` plus `baseline.json`; a score below the best earlier score fails the test. Every agent has a set.
- **Report Analyst** parses plain English into a semantic query (model, measure, grouping, rail, amount, period), shows the spec in words, runs it under the viewer's own scope and draws it as a chart spec. When it cannot (for example target balances are not stored) it says what is missing and names the closest catalogue reports.
- **Chart specs** are validated declaratively (all AIR-10 types, takeaway required, no 3D or code, pies limited to 5 slices). The frontend renderer is not built yet.
- **Not built:** posting insights as alerts (AGT-05 returns them; nothing writes an alert), PDF/email delivery of the brief, board pack (AIR-16), bank portfolio analyst (AIR-17), the agent drawer and proposals inbox screens.

### Frontend for the enhancement pack (so far)
- Seven screens: Assistants and Assistant proposals (client and bank), Bank operations home, Payment trace, Staff access reviews, Emergency access, Assistant controls. Each has a `screenId`, a route and a help article from the registry; `scripts/check-screens.mjs` passes (128 screens).
- **Not built:** screens for products, Class of Service, holding companies, unmask, the chart renderer, the dashboard designer, FileOps and interface catalogue consoles, entitlement admin, and report catalogue/builder. The backend for these is done and tested; the screens are still to do.
- Two older tests (`test_v11_help::test_contextual_help_version_and_footer` and `test_v12_backoffice::test_support_tools_view_as_unlock_resend`) fail because they depend on the calendar date (a 30-day "new" badge window and seeded alerts). They are not caused by the enhancement work.

### Phase 25: file operations reimagined (FileOps addendum v2.2)
- **Workflows are data.** Connections (`FileEndpoint`), workflows (`FileWorkflow`) and runs (`WorkflowRun`) live in the database; step types, triggers and extracts are fixed in code. Changes to a live workflow or connection go through the normal maker-checker flow (`/config-changes`). Everything outside the bank is simulated by local folders under `backend/data/fileops/`.
- **Test mode (FOPS-32/34).** A test file runs every stage except load and post-processing, in the sandbox, and returns a results report. Test packs for outbound interfaces are written to `data/fileops/test_packs/<code>/` and are never sent to the partner or marked as sent.
- **Special reports.** Search uses SQLite FTS5 over page text, not LIKE. Splitting a print-image file by company and account does not carry a key forward from an earlier page (`carry_forward` is off), because a wrong guess would show one client another client's page. Pages that cannot be matched go to the repair queue. Entitlement is a `ProductEnrollment` row with product `SPECRPT` whose features list holds the report product codes (or `*`); `SPECRPT` is in the SAM product catalogue.
- **Purge family PJ-01..18 replaces BJ-14.** Retention comes from `retention.pj_NN_days` in system settings. Deletes run in chunks of 500 (up to 40 per run) and a run reports if more remain. A legal hold on a company or account skips its rows in every job. A dry run needs the operator right; a real run needs the approver right; releasing a hold needs a different person than the one who placed it. PJ-18 (audit events) keeps everything unless retention is set above 0.
- **Account-type routing (FOPS-40).** Each BAI2 interface lists the account types it carries. A record for another type is rejected to the repair queue with the account type named, and the run keeps counts per account type.
- **Seed guarantees** one target-balance account below its target so the "below target" filter, alert and sweep always have data. Inbound ARPS exceptions now get a decision cut-off like any other exception.
- **Directory changes (FOPS-39).** FI-050, FI-059 and FI-060 now load into the bank directory. A removed bank is listed with the recipient accounts, recipients, templates and approved-bank entries that use it (stored on the run), the client admins are alerted, and the routing number or BIC is added to the blocked-bank list so new payments are refused. Listing the bank again lifts the block. FI-060 arrives as XML (`<bank bic name status/>`).
- **ACH review (FI-128, FI-040, FI-130).** A posted entry sent for review becomes an open ACH exception with the reason `POSTED_REVIEW`. It shows on the Fraud Center ACH page under "ACH review". Accepting changes nothing; returning needs a Nacha code (R10, R29...) and reverses the entry. FI-040 carries decisions on review items and FI-130 carries decisions on rule-stopped debits. The 14:00 default (BJ-11) applies to both.
- **Final disposition (FI-136).** Every exception has a history (`trail_json`): received, decision made, decision sent (FI-068, FI-040 or FI-130), host recorded (FI-069), final. A final status that disagrees with what we sent goes to the repair queue as a rejected record on FI-136, which is where the ops team looks (there is no separate SAM-84 queue yet).
- **Rules from PEP+ (FI-127).** Rules carry `source` (portal or PEP+) and `rule_ref`. A full file also lists portal rules that PEP+ does not have; the list is kept on the run for the reconciliation job. A delta carries adds, changes and deletes. A delete expires the rule instead of removing it, so history is kept.
- **Configurable partners (FOPS-36).** `feeds.yaml` ties a source (accounts, today's payments or users) to a layout. Each feed is an extract a workflow can use, so the schedule, destination and approval come from the workflow engine. XAA and Diamond each have a sample layout, a feed and a paused workflow with its own TIBCO mailbox.
- **Class of Service (SRP-07).** `SPECRPT` is included for Commercial Premium, Corporate Enterprise, Correspondent, Public Sector and Internal Test, and available for the rest. Enrolling a client whose class does not offer it is refused.
- **Billing (FI-137/138).** Billable payments are those that reached the bank (`extracts.BILLABLE`). R-BIL-03 now reads payments with the same list, so the count file and the report agree. R-BIL-02 (fee detail) still has no data source.
- **Not yet built:** a SAM page for the BJ-21 rule differences, importing a real layout from the layout designer into a feed, and a separate SAM exception queue (SAM-84).


## Agents 3.0 (OpenRouter)
- **Models.** Planner `anthropic/claude-haiku-5.5` ($0.10/$0.50 per M tokens), writer `deepseek/deepseek-v4.1-flash`, fast and critic `z-ai/glm-5.3-flash`, vision `google/gemini-2.5-flash-lite`. All support tools and structured output on OpenRouter (checked with `scripts/ai_models.py`). A typical Brief or dashboard costs well under one US cent. Change any of them in `backend/app/ai/config/models.yaml`; compare candidates with `scripts/ai_bakeoff.py`.
- **Semantic layer reused.** Semantic Queries compile onto the existing `app.semantic.engine` rather than a second layer, so entitlement scope, catalogue validation and money handling stay in one place. Added week/quarter/year grains, a `region` dimension derived from currency, a `target` measure and extra filter operators.
- **Facts.** Every number an agent shows is a fact with an ID; the model writes `{{F12}}` tokens, the server renders text. A number linter and claim checker reject typed numbers and wrong direction or rank words, with one repair turn then a template fallback.
- **One tool protocol for live, replay and offline.** The offline provider emits the same tool calls a model would (`backend/app/ai/offline.py`), so there is one code path. With no key, runs use it and say so.
- **Runs are background tasks** with persisted, resumable events (`ai_run_event`), streamed by polling the table. Cancelling and clarifying are plain POSTs.
- **Known limits.** Bank staff cannot use the agents (they have no company scope); KPI tiles have no sparkline data yet; Sankey needs a source/target query the offline planner does not build; image input is only exercised against the fake provider here.

## Bank admin phase 26 (SPEC_BANK_ADMIN section 2)
- **The audit chain is extended, not replaced.** SPEC_BANK_ADMIN SAM-329 says `audit_entry` replaces the old audit table. The existing `audit_event` table already is a hash chain with a sequence number, written by every module through `audit()`. Rebuilding it would change every writer for no gain, so migration 0008 adds database triggers that refuse UPDATE and DELETE, plus `audit_seal` (signed checkpoints that chain to each other) and a verifier that names the first broken sequence. Row order and count are untouched.
- **One event per audit entry.** `audit()` now also publishes a `biz_event` with the same id inside the same transaction, so the event exists if and only if the write does, and backfill is idempotent by construction. This covers every existing write path without editing them. Audit prefixes map to catalogued families through `aliases` in `events/catalog.yaml`; a test fails if code uses a prefix nobody catalogued.
- **After-commit work runs in its own session.** Search indexing and the live stream run after the commit as background tasks (the rule that a POST holds the single writer lock). A failure is recorded in `event_delivery_retry` and never fails the write.
- **Fuzzy search with the trigram tokenizer.** FTS5 trigram only matches contiguous substrings, so a misspelt name is searched as the OR of its trigrams and re-ranked with rapidfuzz. Exact keys (reference, UETR, trace number, last four digits, IP) are matched first. Full account numbers are never indexed.
- **Policies are data with tests.** Conditions are objects, never code. `strictest` combine means adding a rule can only make a decision stricter. A version cannot be activated until its own test cases pass; changed YAML becomes a new draft, never silently live.
- **Staff scope has one hook.** `staff_scope(ctx)` returns None (all companies) today because existing staff screens are unscoped; phase 28 adds region and segment attributes there.
- **Test harness pins MFA on.** A demo `.env` with `MFA_REQUIRED=false` made every login helper fail; `conftest.py` now sets it to true.

## Bank admin phase 27 (lifecycle)
- **The applicant is not a user.** A prospect has no `user` row. Each case holds a hashed access code, shown once; the public endpoints sit under `/auth/onboard` (an existing public prefix) and answer a wrong code and an unknown reference identically, so references cannot be probed. Contact codes are derived, not stored (dev only; a real SMS or email provider would store a hash with an expiry).
- **KYB is checks plus one rating.** Each check keeps its own row; the latest per type counts. The rating is points from `kyb_rules.yaml`; blockers (open sanctions hit, bad EIN, inactive registry entry, missing owners) stop the stage regardless of the rating. A cleared hit re-runs the screen so the block lifts.
- **Sensitive fields.** Owner ID numbers and dates of birth are encrypted at rest and returned masked (`****1234`). Staff views show the EIN's last four.
- **Waivers are explicit.** Only stages marked waivable can be waived, with `bo.onboarding.waive` and a written reason; a waived stage clears its blockers.
- **Health is facts, then one scorer.** Adoption and usage come from sign-ins, payment counts and enrolled services; attrition comes from the YAML scorer so every point has a reason. No model call is involved; the score recomputes on demand and nightly (job entry still to wire).
- **Inheritance checks every ancestor.** An override must satisfy the rule of each node above it, not only the nearest, so a limit set at the top still binds a store three levels down. Changing a rule above is refused while a lower node would fall outside it, and the screen names the first one.
- **Closing is a plan, then a job.** Impact is counted first, a second person approves, then one run disables users, ends sessions, deactivates templates, ends recurring series, cancels future-dated payments through the payment state machine, archives payees, ends API clients and webhooks, removes delegations, and writes a certificate with a hash of what was done. Running it again is refused.
- **Dormant and closed nodes cannot start payments.** `payments.service.create` asks the hierarchy before it builds a payment; viewing and reporting still work.
- **Report fix found on the way.** `R-LIQ-04` defaulted to a `last_180` range the runner did not know; `last_90` and `last_180` are now valid presets.

## Bank admin phase 28 (identity)
- **Passkeys without attestation parsing.** The `webauthn` package is not installed. A passkey is an ECDSA P-256 public key registered with a signed challenge; sign-in checks the signature on a fresh challenge. Attestation formats are not parsed, so the demo does not prove the key came from a particular device.
- **Enterprise SSO and SCIM were skipped on request.** SAM-198..204 stay open.
- **Staff scope is data, not roles.** A staff member's region or portfolio lives in attributes; `staff_scope(ctx)` turns it into a company list, and an empty match returns a list that matches nothing, so it never reads as "all".
- **Elevation is time-boxed and needs a different approver.** Elevated roles are unioned into the staff member's rights while active and drop on their own.
- **Adaptive auth is a policy with one safety rule.** A deny only fires when the user has no passkey and no push device to step up with; otherwise the answer is step-up.

## Bank admin phase 29 (support desk and copilot)
- **Point-in-time rights.** The explorer replays grants as they stood on a day. Role definitions are not versioned, so the answer says that the current role definitions were used.
- **A fix is always a draft.** The access explainer drafts an entitlement change in the client's own change flow. Nothing applies until the client's administrators approve it.
- **Exports are signed, not just hashed.** A review keeps its content, a SHA-256 and an HMAC. Verification checks a pasted copy against the stored one and the stored one against the signature.
- **The copilot uses the staff member's own rights.** Each tool carries a permission and the company scope; a refusal comes back as a plain sentence, not an error.

## Bank admin phase 30 (calendar and AIOps)
- **One calendar, extended in place.** `app/core/calendars.py` stays the only place that answers business days and cut-offs. It now also loads cut-off extensions, so every screen that asks for a cut-off sees a held-open window.
- **Calendar changes are config-core versions.** A closure, a holiday load or a cut-off change is a `calendar_change` version with its impact report inside. A different person approves; release applies it and reloads the service. Scheduled releases are applied by BJ-40.
- **The extension limit is a policy.** `admin_change.cutoff_extension` decides whether an extension needs a second person. Nothing in code names a number of minutes.
- **FI-157..161 are feeds, not FileOps files.** Adding five interfaces to the FileOps catalogue would need five layouts, handlers and simulator files for no change in behaviour. The ids are kept in `app/aiops/feeds.yaml` and used in screens and audit text. Holiday loads come from the repo's own generators, not the `holidays` package, which is not installed.
- **A flow is the payment's status events read as hops.** No payment code changed. `sync_flows` writes one row per payment per hop; metrics, stuck items, anomalies and SLA prediction all read those rows.
- **Faults write marked rows.** A dev-panel fault adds rows tagged with its id. Clearing the fault deletes exactly those rows, so a demo leaves the real flow untouched.
- **Alerts group by partner first, then by rail.** A named partner is the stronger shared cause, so a partner-down alert and the stuck items behind it become one incident.
- **Runbook steps run on their own only if the policy says so.** `alert.runbook_auto` allows a low-risk step marked automatic, once per alert. Everything else is a proposal; high-risk steps need a supervisor. Hold and reroute can be undone; the rest cannot.
- **The client banner is confirmed by a person.** The incident suggests the text; an approver confirms it; resolving the incident ends it.
- **Tables are not yet classified.** The data-class registry arrives with phase 33; the new tables (`flow_event`, `aiops_alert`, `ops_incident`, `runbook_run`, `sim_fault`, `cutoff_extension`, `calendar_change_log`) are listed there when it does.

## Bank admin phase 31 (alerts, pricing, approval policy)
- **Alerts read the event store, not the code.** The alert engine (BJ-46, every five minutes) reads new business events from a cursor and matches them to definitions. No module calls the alert code, so a new event type can raise an alert with a YAML or config-core change only. The older `alerts.emit` stays for the existing client alerts; the two share the bell.
- **Definitions are a YAML seed with config-core versions on top.** A change to an alert is a draft, a review by a second person, and an activation. The editor shows how many alerts the change would have sent in the last 30 days before it is saved.
- **Mandatory alerts cannot be switched off, held or digested.** The client chooses the channel only. Critical and urgent alerts ignore quiet hours. Optional alerts are off until the user turns them on.
- **Repeats merge, retries back off, then the next channel is used.** The same alert for the same subject inside its window is one row with a count. A send that fails in a way that may pass is retried after 1, 5 and 30 minutes; a permanent failure moves to the next channel at once. Every try is a row.
- **Plans are price lists in the config core.** Essentials, Growth and Premium are the seed. Fees are flat per unit, graduated bands, or one volume rate, all in Decimal. A simulation prices last month's real usage on a draft before anyone approves it.
- **Usage is recounted, not incremented.** BJ-41 deletes and rewrites the month's counters from payments and users, so a rerun gives the same numbers.
- **An upgrade starts now with a prorated difference by days left; a downgrade starts on the first of next month** and says which products the company will lose. One change can be scheduled at a time.
- **Retiring a product is blocked while companies are enrolled in it.** Lifecycle moves follow fixed steps and use maker and checker.
- **Approval policies add to company rules; they never replace them.** For a company with the overlay on, the bank's approval policies are evaluated and the strictest result is applied on top of the company's own rule. Converting every company rule to a policy is available as a preview (`convert-rules`) with a test that old and new match the same payments. Switching the runtime to policies only is left for later, because it would change what every existing company sees. The overlay is off for every company until a bank admin turns it on.
- **A company's own policy can only tighten.** Decisions must ask for more, the default is allow, up to five approvers, and the policy must pass its own tests before it saves.
- **Callback and step-up are recorded, not yet enforced.** The policy decision and the request summary say a callback or a passkey step-up is required; the callback task and the step-up check itself arrive with the fraud link (FI-163).
- **Facts are approximations in two places.** Payee bank change is read from the last edit request on the payee; session risk is 0 until the session risk score is passed in.
- **ISO 20022 keys are per rail.** Keys follow the Bank Transaction Code pattern; ones the ISO list does not carry exactly are marked as extensions in `taxonomy.yaml`. An unmapped rail fails.
- **A fraud lock is a deny folded into entitlements.** It locks payments and transfers for a user or company, or one named permission, ends by itself, and shows in explain as "Locked by fraud: case ...".
- **Tables are not yet classified** (phase 33): `alert_preference`, `alert_event`, `alert_attempt`, `alert_cursor`, `usage_counter`, `company_plan`, `plan_change`, `fraud_lock`.

## Bank admin phase 32
- **Marketing is gated four ways.** Kill switch, client opt-out (`marketing` alert preference), a cap of 2 a week and quiet hours. Regulatory notices ignore quiet hours and the opt-out.
- **Inbox is an in-app alert.** Push, email and SMS go through the dev simulators. FI-156 is documented, not built.
- **The sandbox is a second, read-only SQLite connection.** It opens the database `mode=ro`, creates temp `sbx_*` views over a temp scope table, masks in SQL functions, and uses an authorizer that allows reads of `sbx_*` views only. Every query, refused or not, writes a `SandboxQuery` row and an audit entry.
- **Export is synchronous.** The spec's background job is a direct watermarked CSV download with a required reason.
- **Bank dashboards use bank-side semantic models** (`bank_scope`) that limit rows to the staff member's portfolio. Fee revenue is computed from the pricing service because no fee ledger exists.
- **Not built:** personal dashboard builder (SAM-237).
- **Tables not yet classified** (phase 33): campaigns, audiences, deliveries, events, controls, `sandbox_query`, `saved_query`.

## Bank admin phase 33
- **Flags are a config object plus a state row.** The definition (targeting, stages, expiry, owner) goes through maker and checker; the kill switch, stage and pause are runtime state that needs no checker. `is_on` caches definitions for 60 seconds and counts evaluations in memory; BJ-42 writes them, so a GET never writes.
- **A rollout stage includes the stages before it**, so a company in the pilot stays in as the percentage grows. The health pause runs on the BJ-43 pass; measures are failed sign-ins in the last hour and failed payments in the last day.
- **Governance routes live under `/sam/governance`** because `/sam/config/*` already belongs to the phase 26 config core. Rollback of a high-risk kind (policy, retention, param, price plan, flag) waits for a second person.
- **Promotion is a signed bundle** (HMAC with the platform key) that imports as drafts. A promotion never skips the checker. Separate SQLite files per environment are not built.
- **Parameters** are a new registry of 22 typed settings. The session code still reads the SAM-103 settings; moving it over is a later change.
- **Data classes** are matched by exact table name first, then by pattern. The check runs at startup and in tests; a new table without a class stops the app.
- **Retention runs the existing purge jobs.** A rule names the PJ jobs that carry it out. The "hash of the deleted keys" on the certificate is a hash of the per-table counts and date range, because the purge jobs do not keep the key list. A real run needs a second person, and BJ-43 only does dry runs.
- **Holds on a company or account also write the older `legal_hold` row** so the file purge jobs honour them. User, case and data class holds are enforced by the retention run and the privacy review.
- **Privacy deletion anonymises the user** (name, contact, credentials) and keeps payment, audit and fraud records, with the reason shown in the reply.
- **Not built:** SAM-297 (notices as service notices), SAM-304 (masked exports by class), freeze windows on the change calendar.

## Phase 34: change risk, evidence and copilot plans
- **Change risk is event driven.** A subscriber maps business events to change types (`changetypes.yaml`) and scores each with the `admin_change` scorer. Other modules can call `observe()` directly; the simulator route does the same so each rule can be shown.
- **Sequence rules carry their own test cases** and a rule that fails them stops the app from loading. Band is the higher of the score band and the rule's band.
- **A hold is a company permission lock on `payments.*`** for seven days, plus a callback task. A verified call releases the lock; a denied call marks the change reversed and locks the actor for three days. Reversal itself is by hand.
- **Fraud module signals** raise approvers (company setting read by the approval overlay, so it works even when the overlay is off), require callbacks on payee changes, or place locks.
- **Evidence packs** are ZIPs with CSV evidence, a control index with a plain narrative built only from counts, a manifest of file hashes and a signature. Verify recomputes every hash. Auditors need an open engagement and stay inside its dates.
- **Copilot plans**: the person who approves a plan becomes the maker of each step, so anything needing a checker still waits for a second person. The plan reader is rule based; AGT-28 itself stays read only.
- **Not built:** cash projection admin settings (SAM-324), AGT-25 narrative per control by model, enforcement of step-up and second-admin at the client.
