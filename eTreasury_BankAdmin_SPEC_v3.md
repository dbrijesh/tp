# eTreasury — Bank Admin (SAM) Future-State Specification

**Date:** 1 Dec 2026 · **Owner:** Brijesh (Hexaware DnS)
**Target builder:** Claude Code
**Builds on:** `docs/SPEC.md`, `docs/SPEC_ENHANCEMENTS.md`, `docs/SPEC_FILEOPS_ADDENDUM.md`, `docs/SPEC_AGENTS.md`, `docs/SPEC_CASH_PROJECTION.md`. Save this file as `docs/SPEC_BANK_ADMIN.md`.
**Stack (unchanged):** React 18 + TypeScript, Python 3.12 + FastAPI, SQLite, runs locally with no Docker. Model calls go through the existing LLM gateway on OpenRouter (`SPEC_AGENTS` GW-*).
**Theme (unchanged):** White and green, primary `#54B848`, gray neutrals. SAM keeps its slate header bar.

---

## 0. How to use this document (instructions for Claude Code)

1. Read the five specs above first, in that order. Everything in them still applies: SQLite rules, money as integer minor units, a simulator for every external system, audit on every change, requirement IDs as the unit of work, `TRACEABILITY.md` kept current, catalogues as YAML validated at startup, agents with read and propose tools only.
2. This document adds to the SAM portal that is already built (`SPEC_ENHANCEMENTS` §6 and §7, phases 15 to 21 and 20A). Do not rebuild what exists. Where a requirement here changes an existing one, it says **"Overrides SPEC_ENHANCEMENTS §x / ID"** or **"Extends ID"**. In those places this document wins.
3. Before you start a phase, run the existing test suite and record the baseline in `TRACEABILITY.md`. Every phase must leave existing tests green.
4. Requirement IDs continue the existing series so nothing collides:
   - `SAM-122` onward for bank admin features
   - `ENT-30` onward for entitlement and policy engine changes
   - `AGT-28` onward for new agents
   - `FI-146` onward for new simulated interfaces
   - `BJ-33` onward for new batch jobs
   - `R-SAM-46` onward for new reports
   - Build phases `26` to `34` (Section 14)
5. Everything stays local. Registries, KYB providers, sanctions lists, TIN matching, e-signature, liveness, device intelligence, the enterprise identity provider, push, SMS, Federal Reserve calendars, the payment hub, core and networks are **simulated** behind ports, with a dev control panel to inject events (a sanctions hit, impossible travel, a late network ack).
6. Keep the bank generic ("Demo Bank" in seed data, "the bank" in copy).
7. Every new screen gets a `screenId` and a help article. Every new report gets S and D variants. Every new agent gets a golden set that runs in replay mode in CI.

---

## 1. What exists today and what this adds

### 1.1 Current SAM capabilities and where they go

The 24 SAM capabilities in the current inventory are already built in some form under `SPEC_ENHANCEMENTS` §7. This table shows what each becomes.

| # | Current capability | Built today as | Future state in this spec |
|---|---|---|---|
| 36 | Company Search and Details | SAM-08, SAM-09, SAM-50 | Customer 360 one-box search, company timeline, health score (§3.2) |
| 37 | Company Users | SAM-14, SAM-15 | Passkeys, adaptive authentication, self-service unlock (§4.1); live session control (§3.3) |
| 38 | Accounts | SAM-52, SAM-16 | Accounts in the 360 search and timeline (§3.2); hierarchy inheritance (§3.4) |
| 39 | Company Activity | SAM-21, SAM-22 | Company timeline on the event store (§2.1, §3.2); admin change risk scoring (§7.2) |
| 40 | Holding Company Search | SAM-40, SAM-49 | Multilevel hierarchy with locations (§3.4) |
| 41 | Subsidiaries | SAM-41 | Acquisition, divestiture and dormancy flows (§3.4) |
| 42 | Holding Company Users | SAM-42, SAM-43 | One identity across entities with inherited rights (§3.4) |
| 43 | Holding Company Activity | SAM-44 | Consolidated timeline and positions (§3.4) |
| 44 | Support Personnel | SAM-94, SAM-95 | Enterprise IdP sign-on, RBAC plus ABAC (§4.2) |
| 45 | Personnel Groups | SAM-97, SAM-99 | Attribute-based scopes; live entitlement explorer replaces static lists (§4.2, §4.3) |
| 46 | Personnel Activity | SAM-23 | Staff actions in the immutable audit log; automatic access certification (§4.2, §7.3) |
| 47 | Enrollment, Reset and Unlock | SAM-10, SAM-15 | Self-service digital onboarding and KYB (§3.1); self-service unlock after document and liveness checks (§4.1) |
| 48 | Operational Reports | SAM-29, R-SAM-* | Self-service analytics, prebuilt dashboards, SQL sandbox (§5.2) |
| 49 | Marketing Campaigns | SAM-35 | Omnichannel engagement engine (§5.1) |
| 50 | Customer Query | SAM-30, SAM-31 | Natural-language search and analytics (§3.2, §5.2) |
| 51 | Batch Monitoring | SAM-28, SAM-24 | Real-time payment flow monitoring with anomaly detection and runbooks (§5.4) |
| 52 | Transactions | SAM-74 to SAM-81 | ISO 20022-aligned transaction taxonomy used by policies (§6.2) |
| 53 | Class of Service | SAM-66 to SAM-73 | Packaged classes of service with client self-service upgrade and prorated billing (§6.1) |
| 54 | Notices and Parameters | SAM-103, SAM-07 | Versioned system parameters, risk-based login policy, retention engine (§6.5) |
| 55 | SAM Logon | SAM portal login (simulated SSO) | Enterprise IdP SSO with phishing-resistant MFA (§4.2) |
| 56 | Role-based Navigation and Site Map | ENT-27 roles | Navigation driven by RBAC plus ABAC; copilot as one entry point (§4.2, §7.1) |
| 57 | Secure Messages | SAM-36 | AI support desk with drafted, evidence-linked replies (§4.3) |
| 58 | Queue Filtering and Message Status | SAM-36, SAM-87 | Unified work queue fed by the event store (§4.3) |
| 59 | Message Lifecycle Actions | SAM-36 | In-app inbox as one channel of the engagement engine (§5.1) |

### 1.2 Future-state capabilities and where they are specified

| Theme | Capability | Section | Main IDs |
|---|---|---|---|
| Client and company lifecycle | Digital onboarding and KYB | 3.1 | SAM-141..154 |
| | Customer 360 | 3.2 | SAM-155..165 |
| | Session intelligence | 3.3 | SAM-166..175 |
| | Enterprise hierarchy | 3.4 | SAM-176..187 |
| Identity, access and support | Client user identity | 4.1 | SAM-188..199 |
| | Bank workforce access | 4.2 | SAM-200..208, ENT-30..33 |
| | AI-assisted support desk | 4.3 | SAM-209..217 |
| Operations, communications and monitoring | Omnichannel engagement engine | 5.1 | SAM-218..229 |
| | Self-service analytics | 5.2 | SAM-230..239 |
| | Scheduling and cut-off management | 5.3 | SAM-240..249 |
| | AIOps and payment flow monitoring | 5.4 | SAM-250..262 |
| Product, entitlement and configuration | Product and pricing studio | 6.1 | SAM-263..274 |
| | Entitlements, limits and approvals as policy | 6.2 | ENT-34..45 |
| | Configuration governance and feature flags | 6.3 | SAM-275..284 |
| | Alerts and notifications framework | 6.4 | SAM-285..294 |
| | System parameters and data retention | 6.5 | SAM-295..306 |
| Cross-cutting | Admin AI copilot | 7.1 | SAM-307..316 |
| | Admin change risk controls | 7.2 | SAM-317..328 |
| | Audit and compliance by design | 7.3 | SAM-329..338 |
| Shared foundations | Event store, search index, risk service, policy core, versioned config core | 2 | SAM-122..140 |

### 1.3 SAM navigation after this spec

**Overrides the SAM navigation list in SPEC_ENHANCEMENTS §7.** New items are in bold.

- **Overview:** Home · **Ask (copilot)** · Activity · **Live Sessions**
- **Customers:** **Customer 360** · Holding Companies · Companies · Users · **Onboarding** · Account Research
- **Catalogue:** **Product & Pricing Studio** (replaces Products) · Class of Service · Transaction Types & Groups · Banks
- **Operations:** **Flow Monitor** · Operations · **Calendar & Cut-offs** · Fraud Center Ops · Fraud & Compliance · FileOps · Support Desk
- **Engagement:** **Campaigns** · **Alerts Catalogue** · Content
- **Governance:** Entitlements · **Policies** · **Entitlement Explorer** · Personnel · **Access Certification** · Configuration · **Feature Flags** · **Change Risk** · Audit · **Evidence Packs** · **Data Retention & Privacy**
- **Insight:** **Analytics** (dashboards, ask, SQL sandbox) · Reports
- **Platform:** System · **Integrations Health** · Agents · **Model Governance**

The command bar (Ctrl/Cmd-K) opens the copilot from any screen.

---

## 2. Shared foundations (build first)

These pieces are used by most of the features that follow. Build them in phase 26 before anything else.

### 2.1 Business event store

- **SAM-122 Event store.** One append-only table `biz_event` that every module writes to through a single `EventPort.publish()` call: `{id, occurred_at, recorded_at, type, actor_type (client_user | staff | agent | system), actor_id, on_behalf_of, company_id, holding_company_id, subject_type, subject_id, channel, session_id, device_id, ip, risk_score, payload_json, correlation_id, causation_id}`.
- **SAM-123 Event catalogue** in `backend/app/events/catalog.yaml`: every event type with its owner module, schema, sensitivity class, retention class (§6.5) and whether it shows on the company timeline. Seed at least these families: `auth.*`, `session.*`, `entitlement.*`, `limit.*`, `approval_rule.*`, `payment.*`, `transfer.*`, `payee.*`, `file.*`, `alert.*`, `case.*`, `campaign.*`, `onboarding.*`, `kyb.*`, `hierarchy.*`, `config.*`, `flag.*`, `fraud.*`, `privacy.*`.
- **SAM-124 Backfill.** On first start after this phase, existing audit rows (SPEC audit, `entitlement_change`, `config_change`, `job_run`, `data_access_event`) are copied into `biz_event` with `source='backfill'` so timelines are complete from day one.
- **SAM-125 Subscribers.** In-process subscribers (no broker): timeline projector, search indexer, risk scorer, alert evaluator, flow monitor, fraud exchange (FI-163). A subscriber failure never blocks the writer; failed deliveries go to `event_delivery_retry` and are retried by BJ-33.
- **SAM-126 Live stream.** `GET /sam/events/stream` (SSE) with filters, used by Live Sessions, Flow Monitor and Home tiles.

### 2.2 Search index

- **SAM-127 One index** in SQLite FTS5 (`search_doc` virtual table, trigram tokenizer for fuzzy matching) covering companies, holding companies, accounts, users, payments, payees, IP addresses, devices, cases and files. Each document carries `entity_type, entity_id, company_id, holding_company_id, title, body, keys` and is updated by the indexer subscriber.
- **SAM-128 Scope at query time.** Results are always filtered by the staff member's data scope from the entitlement engine (ENT-11). Masked fields are indexed only by last 4 digits and hash; full numbers are never stored in the index.
- **SAM-129 Ranking.** Exact key match (account number, payment ID, trace number, UETR) first, then FTS5 rank, then recency. Target under 150 ms for the `medium` seed.

### 2.3 Risk scoring service

- **SAM-130 One `RiskPort`** with named scorers: `session`, `admin_change`, `payee_change`, `payment`, `client_health`. Each scorer returns `{score 0–100, band (low | medium | high | critical), reasons[] with weights, model_version}`.
- **SAM-131 Scorers are rules plus simple statistics** defined in `backend/app/risk/scorers/*.yaml` (feature list, weights, thresholds, band cut-offs). No trained black-box model is needed for the demo. Every score is explainable from its reasons.
- **SAM-132 Model register.** Each scorer version is registered in `model_inventory` (§7.1 SAM-314) with owner, purpose, inputs, validation date and approval, so model risk governance covers rules-based scorers as well as LLM agents.

### 2.4 Policy core

- **SAM-133 Policy evaluation core** used by approvals, session rules, admin change controls and alert routing. Policies are versioned YAML or JSON documents with `when` (conditions over typed facts), `then` (effects and obligations) and `priority`. The engine is a small Python evaluator. Do not add OPA or any external engine.
- **SAM-134 Fact providers** supply typed facts at evaluation time: amount (minor units and base currency), rail, ISO 20022 transaction family, payee age in days, payee country, channel, device trust, session risk, admin change risk, user tenure, time of day in bank time, business day flag, company segment and CoS tier.
- **SAM-135 Policy test harness.** Every policy has test cases (`given facts → expected decision`) stored with it; a policy cannot be activated unless its tests pass (ties to SAM-109).
- **SAM-136 Decision log.** Every policy decision writes `policy_decision` (policy id and version, facts hash, decision, obligations) so the support desk and copilot can explain it later.

### 2.5 Versioned configuration core

- **SAM-137 Generic versioned store.** One `config_object` + `config_version` pair for every configurable thing added in this spec (policies, campaigns, calendars, parameters, products, price plans, alert definitions, retention rules, runbooks, flags). Each version has state (`draft`, `in_review`, `approved`, `scheduled`, `active`, `superseded`, `rolled_back`), maker, checkers, effective time and a JSON body validated by its schema. **Extends SAM-34 and SAM-104** so existing change sets can include these objects.
- **SAM-138 Diff.** Structural JSON diff with a readable summary used by the side-by-side compare screen (§6.3).
- **SAM-139 Effective-dated reads.** `ConfigPort.get(kind, key, as_of)` returns the version active at that time, so simulations and audits can replay any past date.
- **SAM-140 Immutable audit hook.** Every state change of a config version writes to the audit chain (§7.3).

---

## 3. Client and company lifecycle

### 3.1 Digital onboarding and KYB

**Extends SAM-10 (onboarding wizard) and AGT-19.** Today onboarding is bank-driven. This adds a client self-service path and automated Know Your Business checks, both feeding the same onboarding case.

- **SAM-141 Self-service enrollment.** A public page at `/onboard` (no login) where a prospect business starts an application: legal name, EIN, entity type, state of formation, address, website, industry, expected products, expected monthly volumes by rail, primary contact. Email and phone are verified by one-time code (dev mailbox and SMS outbox). The applicant then gets an applicant login limited to their application.
- **SAM-142 Onboarding case.** Every application, self-service or bank-started, becomes an `onboarding_case` with a stage pipeline: Application → Identity & KYB → Documents → Products & CoS → Credit & Risk approval → Agreements & e-sign → Setup tasks → Activation. A case links to the company record created in `Prospect` status (SAM-51).
- **SAM-143 Business registry lookup.** Query the simulated registry (FI-146) by name, state and file number. Show registered name, status (active, dissolved, suspended), formation date, registered agent and officers. Mismatches with the application are flagged for review.
- **SAM-144 Beneficial ownership.** Collect owners with 25% or more ownership and one control person, with name, date of birth, address and identification number (masked after entry). Cross-check with the simulated ownership provider (FI-147). Missing or inconsistent owners block the stage until resolved or waived with reason.
- **SAM-145 Sanctions screening.** Screen the business, its trade names, owners, control person and authorised signers against the simulated sanctions list (FI-148) using fuzzy name matching (token sort ratio plus date of birth and country where available). Hits go to the existing compliance review queue (SAM-27, AGT-16). Re-screen all active parties nightly against list changes (BJ-34).
- **SAM-146 TIN validation.** Name and EIN match via the simulated TIN matching service (FI-149). Results: match, no match, not issued, invalid. No match blocks activation.
- **SAM-147 KYB decision.** A KYB result per case combines registry, ownership, sanctions, TIN and an industry risk rating into a risk rating (low, medium, high) with reasons. High risk routes to enhanced due diligence (extra documents and a compliance sign-off). AGT-30 drafts the summary for the reviewer.
- **SAM-148 Document collection.** A document checklist driven by entity type, products and risk rating (`backend/app/onboarding/doc_rules.yaml`): formation documents, operating agreement, signer IDs, board resolution, W-9. The applicant uploads to the checklist; AGT-19 extracts fields and flags mismatches; staff accept or reject each item with a reason the applicant can see.
- **SAM-149 E-signature.** Agreements (SAM-54) are sent through the simulated e-sign provider (FI-150) as one envelope per signer set. Status (sent, viewed, signed, declined) updates the case by webhook. Signed PDFs and the signature certificate are stored against `company_agreement`.
- **SAM-150 SLA timers.** Each stage has a target duration by segment (`onboarding_sla.yaml`), paused while waiting on the client. Timers show amber at 75% and red when breached, and breaches raise an alert to the case owner and their manager.
- **SAM-151 Shared status tracker.** The same stage view is shown to the RM in SAM and to the applicant in the client portal, with plain-language next steps ("We need your board resolution"). Internal notes and risk reasons are never shown to the applicant.
- **SAM-152 Setup tasks.** On approval, setup tasks from SAM-63 are generated (ARPS account, PEP+ company ID sync, H2H folders, initial admins with passkey enrollment invitations) and tracked on the case.
- **SAM-153 Activation.** A checker activates the company. Activation is blocked until every stage is complete or waived by someone with `sam.onboarding.waive`.
- **SAM-154 Periodic review.** KYB is repeated on the company's review date (SAM-50 `kyc_review_on`) by BJ-35, which opens a lightweight review case reusing the same checks.

### 3.2 Customer 360

**Extends SAM-08, SAM-09, SAM-14, SAM-21 and SAM-49.**

- **SAM-155 One search box** at the top of every SAM screen. It searches company, account, user, payment, payee, IP and device through the index (SAM-127). Results are grouped by type with the best match first.
- **SAM-156 Fuzzy matching.** Trigram matching tolerates typos and word order ("Nortwind Trading" finds "Northwind Trading LLC"). Numbers match on exact, last 4 digits or partial prefix as appropriate.
- **SAM-157 Natural-language search.** A query in plain words ("wires over 1 million from Acme last week that are still pending") is parsed by AGT-28 into structured filters, shown as editable chips before the search runs. If parsing fails, the plain text search runs instead.
- **SAM-158 Company timeline.** A single scrolling timeline of every event for a company from the event store: logins, entitlement and limit changes, payments and approvals, alerts sent, service cases, campaign touches, onboarding steps, file runs, hierarchy changes. Filters by family, user, risk band and date. Each event opens its object.
- **SAM-159 Timeline grouping.** Consecutive similar events collapse ("42 ACH payments approved by Priya between 09:10 and 09:40"). High-risk events are never collapsed.
- **SAM-160 Client health score.** A score per company from four parts, each 0–100 with reasons: **adoption** (active users vs licensed, logins per week, use of self-service), **product usage** (products used vs enrolled, volume trend vs 90-day baseline), **fraud risk** (fraud cases, payee changes, admin change risk, positive pay exceptions), **attrition risk** (volume decline, balance decline, complaints, unresolved cases, contract renewal date). Weights in `backend/app/risk/scorers/client_health.yaml`. Computed nightly (BJ-36) and on demand.
- **SAM-161 Next best product.** For each company, up to three product suggestions from rules: eligible (SAM-59) and not enrolled, used by at least 40% of peers in the same segment and size band, and supported by an observed need (for example many manual check payments suggests ACH Origination; many positive pay returns suggests payee positive pay). Each suggestion shows its reason and links to an enrollment request (SAM-63) or a campaign (§5.1).
- **SAM-162 RM view.** RMs see their portfolio (SAM-98) as a list sorted by health score change, with the main driver for each move.
- **SAM-163 Holding company 360.** SAM-49 gains the timeline and a health roll-up (weighted by revenue).
- **SAM-164 User 360.** SAM-14 gains the user's timeline, devices, sessions, passkeys and risk history.
- **SAM-165 Reports.** R-SAM-46 Client health portfolio (S/D), R-SAM-47 Next best product suggestions and outcomes (D).

### 3.3 Session intelligence

**Extends SAM-15 (kill sessions) and SAM-118 (force re-login).**

- **SAM-166 Live sessions view.** All active client sessions with user, company, start time, last activity, device (type, OS, browser, trusted or new), location (city and country from the IP reference, FI-153), and scores for device risk, location risk, behaviour risk and bot risk, plus an overall session risk. Updates live from the event stream.
- **SAM-167 Session detail.** The event trail for the session, the risk reasons, and the policy decisions taken (step-ups, blocks).
- **SAM-168 Terminate.** End one session, all sessions of a user, all sessions of a company, or all sessions matching a risk rule (for example every session with bot risk over 80 in the last hour). Bulk termination shows the count and a sample first, needs a reason, and above 50 sessions needs a second staff approval.
- **SAM-169 Signals.** The simulated device intelligence provider (FI-152) returns: device fingerprint, emulator, remote access tool active, VPN or proxy, rooted or jailbroken device, automation framework detected. The frontend sends behaviour features (typing cadence, pointer movement entropy, paste on sensitive fields, navigation speed) every 30 seconds.
- **SAM-170 Impossible travel.** Two events for one user from places farther apart than could be travelled at 900 km/h in the time between them.
- **SAM-171 Hijack detection.** Device fingerprint or IP block changes inside a session, or a session token used from two devices.
- **SAM-172 Session policies.** Policies on the policy core (SAM-133) decide automatic actions: allow, step-up (passkey or push), restrict (view-only for the rest of the session), or terminate and lock. Seed policies: impossible travel → terminate and lock pending review; remote access tool during payment approval → step-up and block release; emulator → restrict; hijack → terminate all user sessions.
- **SAM-173 Client notice.** When a session is ended or restricted, the user sees a plain message and what to do next. Company admins get an alert.
- **SAM-174 Dev injection.** The dev panel can inject each signal into a chosen live session to demo the response.
- **SAM-175 Reports.** R-SAM-48 Session risk events and actions taken (D).

### 3.4 Enterprise hierarchy

**Extends SAM-40 to SAM-49.**

- **SAM-176 Node types.** The hierarchy has three node types: **parent** (holding or sub-holding), **subsidiary** (a company that enrolls and has users) and **location** (a site, store or division under a subsidiary, used to scope accounts, users, limits and reporting). Unlimited depth.
- **SAM-177 Inheritance down the tree.** Entitlement templates, limits, approval policies and security policies set at any node apply to every node below it. Each value shows its source node. **Extends SAM-47** (which covered policies only) to entitlements, limits and approval rules.
- **SAM-178 Overrides.** A lower node can override an inherited value only within the bound the upper node allows ("may tighten", "may loosen up to X", "locked"). The engine evaluates the tree as part of the seven-layer resolution (SPEC_ENHANCEMENTS §7.0) with location as an extra scope inside layer 5.
- **SAM-179 One identity across entities.** A user has one login and one set of credentials across all entities they serve. Rights are still per entity. Consolidated views (SAM-44) gain consolidated positions and a consolidated payment centre where the user can approve items from several entities in one list, each checked against that entity's rights.
- **SAM-180 Acquisition.** Bring an existing company (or a whole holding structure) under a parent: map its roles to the parent's templates, preview the rights each user gains or loses, choose which inherited policies apply from day one, and schedule the move for an effective date.
- **SAM-181 Divestiture.** Split a subtree out to a new or existing parent: choose which users, accounts, templates, payees and recurring payments go with it, cut shared admins' access to the divested entities on the effective date, and keep history read-only for the former parent for the retention period.
- **SAM-182 Dormancy.** A node with no logins and no money movement for a configurable period (default 180 days) is marked dormant (BJ-37). Dormant nodes keep reporting but block new payments until reactivated with approval.
- **SAM-183 Offboarding with automatic cleanup.** Closing a node, or a user leaving it, runs a cleanup plan: disable users, revoke passkeys, push devices and hardware tokens, end sessions, deactivate templates and template groups, cancel recurring and future-dated payments and transfers, archive payee lists, remove delegations, end API clients and webhooks. The plan is shown as a preview with counts, needs approval, runs as a job and ends with a cleanup certificate listing what was done.
- **SAM-184 Hierarchy change preview.** Every move, acquisition, divestiture or close shows impact before submit: users affected, rights gained and lost, limits and aggregate limits changed, billing changes, open payments affected.
- **SAM-185 Hierarchy timeline.** Hierarchy events appear on every affected company's timeline.
- **SAM-186 Hierarchy import.** CSV import of a full structure for migrations, validated and previewed.
- **SAM-187 Reports.** R-SAM-49 Hierarchy changes and cleanup certificates (D).

---

## 4. Identity, access and support operations

### 4.1 Client user identity

**Extends SPEC AUTH-* and SAM-15. Overrides SAM-15 for hardware token issue.**

- **SAM-188 Passkeys.** FIDO2/WebAuthn passkeys as the main sign-in and approval factor, using the `webauthn` Python package and the browser WebAuthn API. Relying party id is `localhost` in dev. Users can register several passkeys and name them. Platform and roaming authenticators are both allowed.
- **SAM-189 Mobile push.** A simulated authenticator app (a separate page at `/dev/authenticator` that pairs with a user by QR code) receives push approvals with number matching (FI-155). Approvals show payment details for transaction signing.
- **SAM-190 Passwordless.** New users enroll a passkey on first login from their invitation. Passwords stay available only as a fallback a company can turn off.
- **SAM-191 Hardware token sunset.** New hardware token issue is blocked after a configurable date. Existing tokens keep working until the company's sunset date. SAM shows token holders by company, and a migration campaign (§5.1) invites them to enroll a passkey. R-SAM-50 tracks adoption and remaining tokens.
- **SAM-192 Device binding.** A passkey or push device is bound to the user and recorded as a trusted device. ENT-07 "trusted devices only" now checks this binding.
- **SAM-193 Continuous adaptive authentication.** Every sensitive request (payment approve and release, payee bank change, entitlement change, limit change, export of sensitive data) asks the session risk scorer and the policy core. The answer can be allow, step-up with passkey, step-up with push, or block. The decision and reasons are logged.
- **SAM-194 Behavioural biometrics.** The behaviour features from SAM-169 are compared to the user's own baseline (rolling 30 sessions). A large deviation raises behaviour risk. Baselines are per user and per device type.
- **SAM-195 Self-service unlock and reset.** A locked-out user can unlock or reset by: verifying email and phone codes, photographing a government ID and taking a selfie with a liveness check through the simulated provider (FI-151), and matching the ID name to the user record. On success they enroll a new passkey. Failure routes to the support desk with the evidence attached. Company admins can turn self-service off.
- **SAM-196 Recovery limits.** After self-service recovery, high-risk actions (payee bank changes, limit increases, releases over a threshold) are held for 24 hours by policy.
- **SAM-197 ENT-07 update.** The "authentication strength" condition gains values `passkey`, `push_number_match` and `any_phishing_resistant`. **Overrides ENT-07** where it named hardware tokens as the strong factor.
- **SAM-198 SAM actions.** SAM-15 gains: revoke one passkey, revoke all passkeys, unpair push device, send passkey enrollment invitation, and view authentication history. Issue hardware token is removed after the sunset date.
- **SAM-199 Reports.** R-SAM-50 Authenticator adoption and token sunset (S/D), R-SAM-51 Self-service recovery attempts and outcomes (D).

### 4.2 Bank workforce access

**Extends SAM-94 to SAM-101, ENT-26 to ENT-29. Overrides the simulated SAM login in SPEC_ENHANCEMENTS §7.**

- **SAM-200 Enterprise SSO.** SAM signs staff in through OpenID Connect against a simulated enterprise identity provider (FI-154, a small local OIDC issuer under `backend/app/sim/idp/`). Staff MFA is a passkey. Local SAM passwords are removed.
- **SAM-201 SCIM provisioning.** The simulated IdP pushes users and groups through a SCIM 2.0 endpoint (`/scim/v2/Users`, `/scim/v2/Groups`). Group membership maps to ENT-27 roles through `idp_group_map.yaml`. The HR feed (FI-126) remains the source for employment status; SCIM is the source for identity.
- **SAM-202 Roles plus attributes.** Staff access is RBAC (ENT-27 roles) narrowed by attributes. See ENT-30 to ENT-33.
- **SAM-203 Navigation from rights.** The SAM menu and site map are built from `/me/capabilities`. Staff see only what they can use.
- **SAM-204 Automatic access certification.** A nightly scan (BJ-38) flags: **orphaned** accounts (no matching HR record or terminated), **dormant** accounts and permissions (no use in 90 days, from ENT-20), **excess** rights versus peers in the same job profile, **toxic** combinations (SoD rules), and **expired** training certifications (SAM-100). Flags open certification items for the manager. Orphaned accounts are disabled automatically after 24 hours if not claimed.
- **SAM-205 Certification campaigns.** **Extends SAM-101.** Managers certify per line with evidence (last used, peer comparison, risk). Un-actioned lines escalate after 5 business days and are revoked after 10.
- **SAM-206 Just-in-time elevation.** Staff can request a time-boxed elevated role (for example Help Desk Tier 2 for one hour on one company) with reason and case number; approval by policy; automatic expiry. **Extends ENT-29.**
- **SAM-207 Staff session controls.** Staff sessions are subject to the same session intelligence (§3.3), with stricter seed policies (managed device required, bank network or VPN required for unmask actions).
- **SAM-208 Reports.** R-SAM-52 Staff access certification results (D/E), R-SAM-53 Just-in-time elevations (D).

**Entitlement engine changes:**

- **ENT-30 Staff attributes.** Staff subjects carry attributes: region, segment, institution, team, clearance level, employment status, on-shift flag (from SAM-99), device managed flag, network zone, training complete flags.
- **ENT-31 Resource attributes.** Client resources carry attributes: segment, region, risk rating, sensitivity class, holding company, VIP flag.
- **ENT-32 Attribute rules.** Grants to staff can carry attribute conditions (`resource.region == subject.region`, `subject.on_shift == true`, `resource.vip == false or subject.clearance >= 3`). Evaluated by the policy core inside `can()`. Explain (ENT-13) shows which attribute rule passed or failed.
- **ENT-33 Performance.** Attribute rules are compiled with the session index (ENT-10). The 1 ms per check target still holds.

### 4.3 AI-assisted support desk

**Extends SAM-36, ENT-13, ENT-15 and AGT-18.**

- **SAM-209 Ask why.** In the support desk and user 360, staff can ask questions like "Why can't Priya approve this wire?" AGT-29 traces the answer through: entitlement grants and denies (ENT-13), the seven layers and hierarchy inheritance, limits and remaining headroom, approval policy and where the item sits in it, conditions (time, device, auth strength), session risk decisions, and recent changes from the event store in the last 30 days. The answer lists each check as passed or failed with links, and ends with the smallest change that would let the action through and who can make it.
- **SAM-210 Fix as proposal.** When the cause is a missing grant or limit, AGT-29 can draft an entitlement change basket (ENT-25) for the client admin or bank admin to approve. It never applies the change itself.
- **SAM-211 Live entitlement explorer.** A visual explorer with three starting points: a user (what can they do, where, up to what amount), a resource (an account, payee, report: who can do what on it), or a permission (who has it across a company or holding company). Shows inherited versus direct versus denied with the source of each. Filters by entity, location, rail, amount.
- **SAM-212 Point-in-time.** The explorer can show rights as of any past date, using effective-dated grants and the config core (SAM-139).
- **SAM-213 Exportable access reviews.** Any explorer view exports as a signed access review (PDF and CSV) with the date, scope, generating user and a hash. **Replaces** the static user setup report and support personnel lists: R-ADM user setup reports and SAM personnel list exports are redirected to explorer exports.
- **SAM-214 Unified work queue.** Secure messages, service requests, call requests, onboarding tasks and certification items appear in one queue with filters and status (SAM-87 rules apply).
- **SAM-215 Drafted replies with evidence.** AGT-18 replies now attach the evidence they used (explorer snapshot, payment trace, policy decision) so the client sees why.
- **SAM-216 Knowledge gaps.** Questions the agent could not answer are grouped weekly into suggested help articles for the content editor.
- **SAM-217 Reports.** R-SAM-54 Support desk questions, resolution time and agent assist rate (S/D).

---

## 5. Operations, communications and monitoring

### 5.1 Omnichannel client engagement engine

**Extends SAM-35 (bulletins, content) and replaces the Marketing Campaigns capability.**

- **SAM-218 Campaign object.** A campaign has: name, purpose (service notice, regulatory notice, product offer, adoption nudge, migration such as token sunset), audience, channels, content per channel, start and expiry, frequency cap, priority, owner, compliance status and goal metric.
- **SAM-219 Audience builder.** Rules over company and user facts: segment, CoS tier, products enrolled or not, health score band, next best product, region, role, last login, authenticator type. Saved audiences can be reused. A preview shows company and user counts and a sample list before submit.
- **SAM-220 Channels.**
  - In-portal banner (top of page, dismissible or sticky)
  - Interstitial (full-screen once after login, with acknowledge button; for regulatory notices it can require acknowledgement before continuing)
  - In-app inbox (the secure message centre)
  - Mobile push (FI-155)
  - Email and SMS (dev mailbox and SMS outbox, FI-156)
- **SAM-221 Placement rules.** Banners and interstitials can target screens by `screenId` (for example show an ACH same-day offer on the ACH entry screen only).
- **SAM-222 Frequency caps and quiet hours.** Per campaign (for example at most once a day, three times in total) and globally per user across all campaigns (for example no more than two marketing touches per week). User quiet hours and channel preferences (§6.4) are respected; regulatory notices can override quiet hours but never opt-outs required by law.
- **SAM-223 Template library.** Reusable templates per channel with variables (`{{company.name}}`, `{{user.first_name}}`, `{{product.name}}`), brand styles, and approved disclaimers. Templates are versioned config objects.
- **SAM-224 Agent drafting.** AGT-31 drafts campaign copy for each channel from a short brief, within template limits (SMS 160 characters, push title 40), and proposes an audience. Drafts are proposals; a person edits and submits.
- **SAM-225 Compliance approval.** Every campaign goes through maker → compliance checker (role `Compliance Officer` or new `Marketing Compliance`) before it can be scheduled. The checker sees all channel renderings, the audience size and the disclaimers. Changes after approval send it back for review.
- **SAM-226 Scheduling and delivery.** BJ-39 activates and expires campaigns, and sends push, email and SMS in batches. Every touch writes a `campaign.*` event on the company timeline.
- **SAM-227 Measurement.** Impressions, clicks, dismissals, acknowledgements, conversions (enrollment requested, passkey enrolled, feature first used) per channel and segment. Conversion window per campaign.
- **SAM-228 Pause and kill.** Pause one campaign or all marketing campaigns at once (for example during an incident). Service and regulatory notices are separate and stay on.
- **SAM-229 Reports.** R-SAM-55 Campaign performance (S/D), R-SAM-56 Regulatory notice acknowledgement (D/E).

### 5.2 Self-service analytics

**Extends SAM-29, SAM-30, AIR-17 and the semantic layer (RPT2-15 to RPT2-17, SPEC_AGENTS SQ-*). Overrides SAM-31 (read-only SQL console).**

- **SAM-230 Governed semantic layer for the bank.** Add bank-side models if not already present: `clients`, `adoption`, `payment_volumes`, `fee_revenue`, `exceptions`, `returns`, `files`, `sessions`, `campaigns`, `onboarding`, `support`. Each measure has a plain definition and an owner. These are the only source for dashboards and natural-language questions.
- **SAM-231 Prebuilt dashboards.** Seed five SAM dashboards, each scoped to the viewer's portfolio:
  - **Adoption:** active users, passkey adoption, products per client, feature first use
  - **Payment volumes:** count and value by rail and day, same-day share, instant share, top clients
  - **Fee revenue:** by product, fee code, segment, waivers
  - **Exceptions:** positive pay and ACH exceptions, decision rate before 2 PM, defaults applied
  - **Returns:** ACH return rates by originator and reason, unauthorised return rate against thresholds
- **SAM-232 Ask in plain words.** Staff ask questions in natural language; the existing Report Analyst on bank models (AIR-17) answers with a table and chart and shows the semantic query it ran. No raw SQL is generated by agents.
- **SAM-233 SQL sandbox.** **Replaces SAM-31.** SQL is allowed only in the sandbox:
  - A separate read-only SQLite connection opened with `mode=ro` and an authorizer callback (`sqlite3.Connection.set_authorizer`) that allows reads only on `sbx_*` views and denies every other table, `ATTACH`, `PRAGMA` writes and functions not on an allow list.
  - `sbx_*` views expose curated tables with **PII masking** done by registered SQL functions (`mask_acct()`, `mask_tin()`, `mask_name()`), so raw values are never returned.
  - **Row-level security** by joining every view to a temporary table `sbx_scope(company_id)` filled at connection open from the staff member's data scope.
  - Statement timeout 30 s, 1,000 rows on screen, full export as a background job with watermark.
- **SAM-234 Query audit.** Every sandbox query records the user, SQL text, hash, row count, duration, columns returned and export flag. Queries that touch sensitive views need a reason. R-SAM-57 lists them.
- **SAM-235 Unmask in sandbox.** Not possible. Staff who need full values use Account Research with the unmask flow (ENT-28).
- **SAM-236 Saved queries and promotion.** Saved sandbox queries can be shared within a team. A Report Admin can promote a query into a governed semantic measure or catalogue report after review.
- **SAM-237 Dashboard builder.** Staff can build personal dashboards from semantic measures with Dashboard Studio (SPEC_AGENTS DS-*).
- **SAM-238 Freshness.** Every dashboard shows data as-of time and source loads.
- **SAM-239 Reports.** R-SAM-57 Sandbox query audit (D/E).

### 5.3 Intelligent scheduling and cut-off management

**Extends SAM-07, SAM-82, SAM-83, SAM-25 and the FileOps calendar.**

- **SAM-240 One calendar.** A single business calendar service for ACH, same-day ACH (each window), wires (domestic and international), RTP, FedNow, checks (image cash letter and positive pay decision cut-off) and book transfers. Each rail has operating hours, windows, cut-offs and settlement rules per institution. All screens and FileOps schedules read from this service.
- **SAM-241 Automatic holiday loads.** Federal Reserve holidays and operating schedules arrive through FI-157; other countries' holidays (for international wires and FX) through FI-158, seeded with the `holidays` Python package for at least US, CA, GB, EU TARGET2 days, IN, MX, JP, AU, SG, HK. New loads land as a draft calendar version and need approval before activation.
- **SAM-242 Bank-specific closures.** Add unplanned closures (weather, system outage) for one institution or region as a calendar change with an effective time.
- **SAM-243 Impact simulation.** Before any calendar or cut-off change is released, the simulator lists:
  - clients affected, with contacts
  - warehoused and future-dated payments whose value date or send date moves
  - recurring payment and transfer schedules that would fall on a closed day and how they roll
  - FileOps interfaces and batch jobs whose schedules move (from the DAG)
  - positive pay decision windows affected
  - cash projection runs affected (SPEC_CASH_PROJECTION)
  It shows the before and after time for each item. AGT-32 summarises the impact and drafts the client notice.
- **SAM-244 Release.** A calendar change is released through maker-checker with the impact report attached. On release, the engagement engine sends the drafted notice to affected clients (if the checker approved it).
- **SAM-245 Cut-off console.** **Extends SAM-83.** Live countdown per rail and window, items pending by client and value, predicted items still to arrive (from same weekday history), and one-click extend for one client or all with approval limits (SAM-97).
- **SAM-246 Client view.** Clients see one cut-off calendar for the rails they have, with today's next cut-off in the payment screens.
- **SAM-247 Calendar API.** `GET /calendar/next-business-day?rail=&from=`, `GET /calendar/cutoff?rail=&date=`, used by every module. Remove any hard-coded dates or holiday lists elsewhere in the code.
- **SAM-248 Calendar audit.** Every calendar version, who approved it and the impact report are kept and exportable for examiners.
- **SAM-249 Reports.** R-SAM-58 Calendar and cut-off change history with impact (D).

### 5.4 AIOps and real-time payment flow monitoring

**Extends SAM-24, SAM-28 (FileOps console), SAM-38, SAM-90 and SAM-93. Replaces Batch Monitoring as a separate screen.**

- **SAM-250 Flow tracking.** Every file and every payment carries a `flow_id`. Each hop writes a flow event: portal submit → approvals → payment hub accept (FI-159) → sanctions and fraud screening → core posting (FI-160) → network send → network ack and settlement (FI-161) → returns or recalls. File flows add receive → parse → validate → load hops from FileOps.
- **SAM-251 Flow Monitor screen.** A live map of the hops per rail with counts in flight, throughput per minute, latency percentiles (p50, p95) per hop, and reject and return rates. Click a hop to see items waiting there. Click an item to open the payment trace (SAM-18).
- **SAM-252 Stuck item detection.** An item that has not moved past a hop within its expected time (per rail and hop, from config) is flagged as stuck and listed with age.
- **SAM-253 Anomaly detection.** Every few minutes (BJ-40) compare volume, latency and reject rate per rail, hop, client and interface against a baseline for the same weekday and time slot (rolling median ± k·MAD, as in AIR-15). Anomalies above threshold raise an ops alert with the measure, expected range and observed value.
- **SAM-254 SLA breach prediction.** For each cut-off and file SLA, project whether pending items will clear in time from current throughput. Alert when the projected completion passes the cut-off minus a safety margin, before the breach happens.
- **SAM-255 Runbooks.** Runbooks in `backend/app/aiops/runbooks/*.yaml` with trigger conditions and steps. Step types: `retry` (resend a message or rerun a stage), `reroute` (send through an alternate channel or rail where allowed), `hold` (pause a queue, window or client), `release`, `notify` (ops team, client, partner), `open_incident`, `wait_for`. Each step has a risk level.
- **SAM-256 Runbook execution.** Low-risk steps can run automatically if the runbook says so and a policy allows it (for example retry an unacknowledged message once). All other steps run as a proposal that an operator approves. Every step writes events and is reversible where the step type supports it.
- **SAM-257 Incident correlation.** Alerts within a time window that share a component, partner, interface, rail or client are grouped into one candidate incident with a probable cause (AGT-33). The operator accepts it into SAM-90 incident management or dismisses it.
- **SAM-258 Integrations health.** A panel for every simulated partner with status, last message, error rate and latency, fed by the same flow events. **Extends SAM-38.**
- **SAM-259 Simulated faults.** The dev panel can slow a hop, drop acks, raise reject rates or take a partner down, so each alert, prediction and runbook can be demoed.
- **SAM-260 Client-facing status.** When an incident affects a rail, the client portal status banner (SAM-90) is suggested automatically for the operator to confirm.
- **SAM-261 Post-incident report.** Built from the incident timeline, flow data and runbook steps, drafted by AGT-33 for review.
- **SAM-262 Reports.** R-SAM-59 Flow SLA and latency by rail and hop (S/D), R-SAM-60 Anomalies, runbook runs and outcomes (D).

---

## 6. Product, entitlement and system configuration

### 6.1 Product and pricing studio

**Extends SAM-56 to SAM-73. Replaces the Products screen with the studio.**

- **SAM-263 No-code product catalogue.** Build and edit products in the UI with no YAML editing: product → config types → subtypes → features, each with parameters (SAM-60), dependencies (SAM-58), eligibility (SAM-59) and permission sub-tree link (ENT-02). YAML stays the seed and export format.
- **SAM-264 Feature bundles.** Named bundles of features across products (for example "Payables Essentials" = ACH CCD credits + domestic wires + check positive pay) that can be added to a class of service or sold on their own.
- **SAM-265 Lifecycle.** States Draft → Pilot → Live → Retired (map SAM-57 Active to Live and Retiring to a Live version with an end date). Pilot uses feature flags (§6.3) for the named pilot group. Retiring a product shows enrolled companies and a migration plan.
- **SAM-266 Packaged classes of service.** Seed three client-facing tiers on top of the existing CoS model: **Essentials**, **Growth**, **Premium**, each with included bundles, limits, users, AI services and a monthly price. Existing CoS records map to a tier or stay as bank-assigned special CoS (Public Sector, Correspondent and so on).
- **SAM-267 Client self-service upgrade and downgrade.** In the client portal, a Super Admin can compare tiers, see the price difference and what changes, and switch. Upgrades that need credit approval (higher limits) start an approval request; others take effect immediately or at the next billing cycle as the client chooses. Downgrades show which features and users will be lost and need confirmation; data stays accessible read-only per retention.
- **SAM-268 Prorated billing.** A tier change mid-cycle creates prorated charges and credits by day, posted as fee lines to account analysis (FI-109, FI-162).
- **SAM-269 Pricing models.** Price plans support flat monthly, **tiered** (per item price by volume band, either all-units or incremental), **usage-based** (per item, per file, per API call, per active user) and **bundle** prices with included quantities and overage. Waivers and promotional periods (SAM-61) stay.
- **SAM-270 Fee simulation.** For one client or a segment, compute what they would pay under a proposed price plan or tier using their last 3 or 12 months of usage, compared with what they paid. Show winners and losers and total revenue impact. AGT-34 explains the drivers.
- **SAM-271 Billing feed.** Usage counters per client, product and fee code are produced daily (BJ-41) and exported to account analysis and billing (FI-162). Totals reconcile to the fee revenue dashboard.
- **SAM-272 Versioned prices.** Price plans are config objects with effective dates and maker-checker. A price change notifies affected clients through the engagement engine with the notice period from parameters.
- **SAM-273 Studio governance.** Product and pricing changes need Product Manager as maker and a second Product Manager or Finance approver as checker; changes that raise client prices also need Compliance.
- **SAM-274 Reports.** R-SAM-61 Tier mix and upgrade/downgrade flows (S/D), R-SAM-62 Fee simulations and price changes (D).

### 6.2 Entitlements, limits and approvals as policy

**Extends ENT-01 to ENT-29 and SPEC APPR-*. Overrides the fixed and variable approval rule models (SPEC APPR-01/02) by running them on the policy core.**

- **ENT-34 Approval policies.** Approval requirements are policies on the policy core (SAM-133). A policy decides the number of approvers (single, dual, triple), who may approve (roles, groups, named users), order (any order or sequential), and extra obligations (step-up, callback, hold time).
- **ENT-35 Policy facts for approvals.** Amount and base-currency amount, rail and ISO 20022 transaction family (ENT-40), payee age in days, payee bank changed in last N days, payee country risk, channel (portal, mobile, file, API), initiator's session risk, admin change risk on the company in last 24 hours, template or free-form, business day and time.
- **ENT-36 Seed policies** in `backend/app/policies/approvals/*.yaml`, for example:
  - Wires under $50k from template: single approval.
  - Wires $50k–$1M, or any wire to a payee younger than 30 days: dual approval.
  - Wires over $1M, or session risk high, or file channel over $5M: triple approval with one approver from the treasury officer group and a passkey step-up.
  - Any payment to a payee whose bank details changed in the last 7 days: dual approval plus callback task.
- **ENT-37 Migration.** Existing company approval rules are converted to equivalent policies by a migration script with a test case per old rule proving the same outcome.
- **ENT-38 Policy editor.** Client admins edit their company's policies inside bounds set by CoS and hierarchy (they can tighten, and loosen only where allowed). Bank admins edit bank-wide policies. Both get the test harness (SAM-135) and a "what would happen" simulator against the last 90 days of payments.
- **ENT-39 Limits as policy.** Per-item, daily and periodic limits remain as conditions (ENT-07). Policies can add dynamic limits (for example lower a user's daily wire limit by half while session risk is high).
- **ENT-40 ISO 20022-aligned taxonomy.** Transaction groups and types (SAM-74 to SAM-78) gain a canonical key `domain.family.subfamily` from the ISO 20022 Bank Transaction Code list (for example `PMNT.ICDT.DMCT` for domestic credit transfers, `PMNT.RCDT.ESCT` for received credit transfers). Permissions, policies, limits and reports reference this key so one rule covers the same kind of payment across rails. Payment types (PAY-23) map to it; unmapped types fail validation.
- **ENT-41 Fraud lock.** A deny grant type `fraud_lock` that the fraud module (FI-163) or a fraud analyst can place on a user, company or permission with reason and expiry. It wins over every allow and shows in explain as "Locked by fraud: case F-123".
- **ENT-42 Hierarchy inheritance.** Policies set at a parent apply to all nodes below (SAM-177) with the same override bounds.
- **ENT-43 Explain for policies.** ENT-13 shows the policy and version that decided an approval requirement and the facts used.
- **ENT-44 Performance.** Policy evaluation for one payment under 5 ms; batch evaluation for a 10,000-item file under 3 s.
- **ENT-45 Reports.** R-SAM-63 Approval policy decisions and overrides (D).

### 6.3 Configuration governance and feature flags

**Extends SAM-33, SAM-34, SAM-104 to SAM-110 and SAM-11.**

- **SAM-275 Everything versioned.** Every configurable object in SAM (existing areas in SAM-33 plus everything in this spec) is stored through the versioned config core (SAM-137).
- **SAM-276 Side-by-side compare.** Compare any two versions of an object, or the same object in two environments, with changed fields highlighted and a plain summary ("Same-day ACH window 3 cut-off moved from 14:45 to 14:30").
- **SAM-277 One-click rollback.** Roll back an object or a whole change set to the previous active version. Rollback is itself a change with a reason and, for high-risk types, a checker. The impact preview runs before rollback as well.
- **SAM-278 Promotion across environments.** **Extends SAM-108.** Three local environment profiles (`dev`, `uat`, `prod`) run as separate SQLite files. A change set exported from one is imported into the next with a preview, signature check and drift report. Promotion history is kept.
- **SAM-279 Feature flag service.** **Replaces SAM-11.** A flag has key, description, owner, type (boolean, variant, percentage), default, targeting rules and expiry date. Targeting by institution, client segment, CoS tier, named pilot group, company list, user role and percentage rollout (stable hashing on company id).
- **SAM-280 Staged rollout.** A rollout plan for a flag: pilot group → 10% of a segment → 50% → 100%, with a hold between stages and automatic pause if a linked health measure (error rate, support cases, anomaly) crosses a threshold.
- **SAM-281 Flag usage.** Backend `flags.is_on(key, ctx)` and frontend `useFlag(key)`. Each evaluation is counted (sampled) so stale flags can be found. Flags past expiry are listed for cleanup (BJ-42).
- **SAM-282 Kill switch.** Any flag can be turned off everywhere in one action with a reason; this needs no checker but writes a high-priority audit entry and notifies the owner.
- **SAM-283 Change calendar.** A calendar view of scheduled config activations, flag stages and freeze windows (SAM-106).
- **SAM-284 Reports.** R-SAM-64 Flag rollouts and kill switch use (D), R-SAM-65 Rollbacks and promotion history (D).

### 6.4 Alerts and notifications framework

**Extends SPEC alerts (ALT-*) and the alert centre.**

- **SAM-285 Event-driven alert catalogue.** Alert definitions in `backend/app/alerts/catalog.yaml` and editable in SAM: key, name, trigger event type(s) from the event store, filter conditions, audience (the user who acted, company admins, approvers, holders of a permission), message templates per channel, severity, and category.
- **SAM-286 Bank-mandated alerts.** Alerts marked mandatory cannot be turned off by clients (for example new device sign-in, payee bank details changed, user added, limit increased, entitlement changed, password or passkey reset, session terminated for risk). Clients can choose the channel but not opt out.
- **SAM-287 Subscribable alerts.** Optional alerts users choose, with thresholds (balance below, wire in over, payment returned, file rejected, approval waiting more than N hours, transaction group alerts from SAM-78).
- **SAM-288 Delivery preferences.** Per user and alert: channels (in-app, email, SMS, push, webhook for API clients), with fallback order if a channel fails.
- **SAM-289 Quiet hours.** Per user in their time zone. Non-urgent alerts are held until quiet hours end. Severity critical and mandatory security alerts ignore quiet hours.
- **SAM-290 Digests.** Users can get selected alerts as an hourly or daily digest instead of one by one.
- **SAM-291 Deduplication and throttling.** The same alert for the same subject inside a window is merged with a count.
- **SAM-292 Delivery tracking.** Every alert records each channel attempt and result. Failures retry with backoff and then fall back.
- **SAM-293 Alert impact preview.** Before activating a new or changed alert definition, show how many alerts it would have sent in the last 30 days and to whom.
- **SAM-294 Reports.** R-SAM-66 Alert volumes, delivery success and opt-outs (S/D).

### 6.5 System parameters and data retention

**Extends SAM-103, SAM-114, SAM-116, SAM-37 (legal hold) and BJ-14 (purge). Covers Notices and Parameters.**

- **SAM-295 Risk-based login policy.** Session timeouts by risk band and user type, idle timeout, absolute timeout, device trust duration, new-device rules, geo rules (allowed countries per company, blocked countries bank-wide, travel notice), concurrent session limits. Stored as versioned parameters, evaluated through the policy core.
- **SAM-296 Business parameters as versioned settings.** Billing parameters (cycle day, proration method, minimum charge), payment parameters (prenote days, payee cool-off, same-day limits), contact information shown to clients, exit paths (logout landing page, timeout landing page) and deep links (to help, academy, partner sites, status page). Each is a typed parameter with owner, allowed range, effective date and maker-checker.
- **SAM-297 Notices.** Login page notices and system notices move to the engagement engine as service notices (§5.1) and keep their current placements.
- **SAM-298 Data classes.** A data classification catalogue (`backend/app/retention/data_classes.yaml`): for example `payment_record`, `audit_log`, `session_log`, `behaviour_features`, `kyb_document`, `id_document_image`, `liveness_selfie`, `marketing_profile`, `support_conversation`, `agent_run_log`, `sandbox_query_log`. Each table and event type is tagged with one class; a startup check fails if any table is untagged.
- **SAM-299 Retention rules by class and jurisdiction.** A rule gives retention period, trigger (created, account closed, relationship ended), action at end (purge, anonymise, archive), and jurisdiction (US federal, state overrides, CA, EU/UK for non-US subsidiaries). Where several apply, the longest retention wins unless a privacy rule requires earlier deletion of a specific field; conflicts are shown for review.
- **SAM-300 Legal hold.** **Extends SAM-37.** Holds on a company, account, user, case or data class with reason, requester, and review date. Held data is skipped by every purge and anonymise run.
- **SAM-301 Automated purge.** BJ-43 runs retention in dry-run and real mode. A real run deletes or anonymises records, writes counts per class, and produces a **certificate of destruction**: a PDF listing run id, rule versions, data classes, record counts, time range, hash of the deleted keys list, and the approvers, signed with the platform signing key (SAM-113).
- **SAM-302 Privacy requests.** A workflow for access, correction and deletion requests from client users and individuals (for example beneficial owners): intake, identity verification (reuse FI-151), discovery across data classes (AGT-35 drafts the inventory), legal and retention check, fulfilment (export package or deletion plan), response letter, and closure. SLA timers per jurisdiction.
- **SAM-303 Data map.** A screen showing each data class, where it lives (tables, files, logs), retention rule, legal holds and record counts.
- **SAM-304 Lower environments.** Masked exports (SAM-116) use the data class tags to decide what to mask.
- **SAM-305 Parameter history.** Every parameter has its full version history and can be shown as of any date (SAM-139).
- **SAM-306 Reports.** R-SAM-67 Retention runs and destruction certificates (D/E), R-SAM-68 Privacy requests and SLA (S/D).

---

## 7. Cross-cutting capabilities

### 7.1 Admin AI copilot

**Builds on the agent platform (SPEC_ENHANCEMENTS §8, SPEC_AGENTS gateway, runtime and fact store).**

- **SAM-307 One entry point.** "Ask" in the SAM header and Ctrl/Cmd-K on every screen open AGT-28, the Admin Copilot. It knows the current screen and selected object. It covers four kinds of request:
  - **Search:** "find Northwind's users who approved wires yesterday"
  - **Explain:** "why was this payment held?", "what changed on Acme's entitlements this week?"
  - **Summarise:** "summarise this company for my call", "what happened in ACH ops today?"
  - **Act:** "set up the new Growth tier for these 12 companies", "extend wire cut-off for Acme by 30 minutes"
- **SAM-308 Routing.** The copilot routes to the right specialist agent or tool (AGT-29 for access questions, AGT-17 for account research, Report Analyst for numbers) and keeps one conversation.
- **SAM-309 Draft plan for actions.** For an act request the copilot builds a **plan**: numbered steps, each mapped to a propose tool, with the objects affected, the expected result, the approvals each step will need, and the risk score of the whole plan (SAM-317). Nothing runs until a person approves the plan.
- **SAM-310 Plan execution.** On approval, each step creates its normal proposal or change (entitlement basket, config change, cut-off extension) and goes through its usual maker-checker. The person who approved the plan is the maker. The plan view shows each step's live status.
- **SAM-311 Evidence and reasoning.** Every answer and recommendation shows the evidence used (objects, events, query results with fact ids from the fact store), the reasoning in short steps, the confidence, and what it could not check. Numbers only come from tool results.
- **SAM-312 Rights.** The copilot acts with the staff member's rights intersected with its own tool scope (AGT-P03). It cannot see or propose anything the person could not do by hand.
- **SAM-313 Recommendation log.** Every recommendation is stored with its evidence, the person's decision (accepted, edited, rejected) and the outcome, for model risk review.
- **SAM-314 Model governance.** A model inventory covering every LLM agent and every risk scorer (SAM-132): purpose, owner, model and prompt version, data used, limits, validation evidence (golden set scores), approval date, monitoring measures (acceptance rate, override rate, error reports) and next review date. A model or prompt change needs approval from the model owner and a second reviewer before going live.
- **SAM-315 Guardrails.** Prompt-injection handling (AGT-P06), PII masking for external providers (AGT-P07), hard caps on tool calls, and refusal to act on instructions found inside data.
- **SAM-316 Reports.** R-SAM-69 Copilot usage, plan approvals and recommendation outcomes (S/D).

### 7.2 Admin change risk controls

**Extends SAM-22 (unusual admin activity), ENT-16, ENT-17 and AGT-20.**

- **SAM-317 Risk score on every admin change.** Every client admin and bank admin change (user added, role or grant changed, limit changed, approval policy changed, payee added or bank details changed, contact details changed, API client added, authentication reset) gets an admin change risk score from the `admin_change` scorer. Features: change type sensitivity, size of change (for example limit increase ratio), actor tenure and recent recovery, session risk, new device, time of day, company's normal admin pattern, and preceding changes in the last 24 hours.
- **SAM-318 Sequence rules.** Policies watch sequences of events per company over a sliding window. Seed rules:
  - New admin user → new payee or payee bank change → limit increase, within 24 hours
  - Authentication reset → contact details change → payment release, within 4 hours
  - Dual admin turned off → entitlement change → large payment, within 48 hours
  - Several users granted wire release in one hour at a company that rarely changes rights
- **SAM-319 Holds and callbacks.** A matching sequence or a critical score places a hold on the latest change and any payments it enables, opens a callback task for the bank (call the client on a number on file before the change), and alerts company admins through mandatory alerts. The hold releases when the callback is recorded as verified, or the change is reversed if the client denies it.
- **SAM-320 Friction by band.** Low risk: no extra step. Medium: step-up. High: second admin approval even where dual admin is off. Critical: hold and callback.
- **SAM-321 Change risk screen.** A queue of held changes and open callbacks with the sequence that triggered them, the timeline, and actions (verify, reverse, escalate to fraud).
- **SAM-322 Fraud module link.** Admin events and change risk scores are published to the planned ACH, check and wire fraud module through FI-163 (simulated as an in-process adapter plus a JSON lines file for later integration).
- **SAM-323 Fraud signals in.** The fraud module (or the simulator) can send signals back: lock a user, a company or a permission (ENT-41), raise approval requirements for a company for N days, or require callback on all payee changes. Each signal shows on the company timeline and in explain.
- **SAM-324 Cash-flow forecasting admin settings.** A SAM settings screen for the cash projection module (SPEC_CASH_PROJECTION): data sources allowed (portal history, ERP feeds, AR/AP uploads, multi-bank), forecast horizons offered (intraday, 14-day, 13-week, 12-month), client options (which segments or tiers get the module, scenario and optimiser features, model defaults, opt-in for bank visibility per CUI-08), and stress template publishing. Stored as versioned parameters.
- **SAM-325 Tuning.** Weekly report of holds, callbacks, confirmed fraud and false positives per rule; AGT-36 proposes threshold changes as policy versions.
- **SAM-326 Client view.** Company admins see their own company's held changes and the reason in plain words.
- **SAM-327 Bank staff changes.** Bank-side admin changes are scored the same way; high-risk staff changes need a second staff approver from another team (SAM-105).
- **SAM-328 Reports.** R-SAM-70 Admin change risk holds, callbacks and outcomes (D), R-SAM-71 Fraud signals received and actions (D).

### 7.3 Audit and compliance by design

**Overrides SPEC audit storage and SAM-37 audit search storage. Extends AGT-25.**

- **SAM-329 Immutable audit log.** All audit entries go to `audit_entry` with: sequence number, timestamp, actor, on behalf of, action, object type and id, before and after (or a reference for large bodies), **reason**, **approved by** (with approval record id), session id, ip, device, correlation id, `prev_hash` and `hash` (SHA-256 over the canonical JSON of the entry plus `prev_hash`).
- **SAM-330 Append only.** SQLite triggers reject UPDATE and DELETE on `audit_entry`. The application database user has no other way to write it. Retention for audit data is handled by archiving sealed segments, never by deleting rows in place.
- **SAM-331 Daily seal.** BJ-44 computes a Merkle root of the day's entries, signs it with the platform signing key, stores it in `audit_seal`, and writes it to an export folder (standing in for external write-once storage).
- **SAM-332 Verification.** A verify job and a SAM screen recompute the chain and seals for any range and report any break with the first bad sequence number. The verify result is part of every evidence pack.
- **SAM-333 Who, what, when, why, with whose approval.** Every write endpoint must supply a reason code (free text optional) for sensitive changes, and the approval id when the change went through maker-checker. A lint test fails if a sensitive endpoint can write without a reason.
- **SAM-334 Control library.** `backend/app/compliance/controls.yaml` maps controls to evidence queries. Seed with FFIEC IT Examination Handbook areas (information security, authentication and access, operations, business continuity, audit) and SOC 2 Trust Services Criteria common criteria (for example CC6.1–CC6.3 logical access, CC6.6–CC6.8 threats and changes to access, CC7.2–CC7.4 monitoring and incident response, CC8.1 change management). Compliance staff confirm and extend the mapping.
- **SAM-335 Evidence packs on demand.** **Extends SAM-37 and AGT-25.** Choose a framework, controls, period and scope; the pack builder runs each control's evidence queries and assembles a ZIP: cover sheet, control-by-control index, reports (access reviews, certification results, SoD violations, change sets with approvals, flag changes, retention certificates, incident reports, session terminations), audit extracts with chain verification, and a manifest with file hashes. AGT-25 writes the narrative per control for the auditor to review.
- **SAM-336 Auditor access.** The Auditor role gets read-only access to evidence packs, audit search and the explorer, all time-boxed per engagement.
- **SAM-337 Continuous control checks.** A daily job (BJ-45) runs a subset of control tests (for example no orphaned staff accounts, all high-risk changes had two checkers, chain verifies) and raises a control exception when one fails.
- **SAM-338 Reports.** R-SAM-72 Audit chain verification and seals (D), R-SAM-73 Evidence packs produced (D), R-SAM-74 Control test results and exceptions (S/D).

---

## 8. Agents added or extended

All agents follow the platform rules (AGT-P01 to AGT-P16) and the SPEC_AGENTS gateway, fact store and replay cassettes. Each has a golden set.

| ID | Agent | Trigger | What it does | Human gate |
|---|---|---|---|---|
| AGT-28 | Admin Copilot | Ask bar, Ctrl/Cmd-K | Search, explain, summarise and act across SAM (§7.1); parses natural-language search (SAM-157); builds draft plans for actions | Person approves the plan; each step goes through its normal approval |
| AGT-29 | Access Explainer | "Why can't…" questions in support desk and user 360 | Traces entitlements, hierarchy, limits, approval policy, conditions, session decisions and recent changes; proposes the smallest fix (SAM-209, SAM-210) | Admin approves any change basket |
| AGT-30 | KYB Reviewer | KYB checks complete on an onboarding case | Summarises registry, ownership, sanctions and TIN results, flags inconsistencies, suggests a risk rating and missing documents | Onboarding officer and compliance decide |
| AGT-31 | Campaign Drafter | Campaign brief | Drafts copy per channel inside template limits, suggests audience and caps, checks disclaimers are present | Maker edits; compliance approves |
| AGT-32 | Calendar Impact Analyst | Calendar or cut-off change drafted | Summarises the impact simulation, highlights high-value or time-critical items, drafts the client notice | Checker approves change and notice |
| AGT-33 | Flow Incident Correlator | Anomaly or stuck-item alerts | Groups related alerts, suggests probable cause and runbook, drafts the post-incident report | Operator accepts incident and runbook steps |
| AGT-34 | Pricing Analyst | Fee simulation run | Explains revenue impact drivers, finds clients hit hardest, suggests waivers or transition periods | Product manager decides |
| AGT-35 | Privacy Request Assistant | Privacy request opened | Discovers data for the subject across data classes, drafts the inventory, flags retention and legal hold conflicts, drafts the response letter | Privacy officer decides |
| AGT-36 | Change Risk Tuner | Weekly | Reviews holds, callbacks and outcomes; proposes rule and threshold changes as policy versions | Fraud/risk owner approves |
| AGT-19 | Onboarding Extractor (extended) | Documents uploaded on onboarding case | Adds checklist matching and mismatch flags against registry and ownership data | Onboarding officer confirms |
| AGT-20 | Entitlement Reviewer (extended) | Certification scan | Adds staff access (orphaned, dormant, excess, toxic) with peer comparison | Manager certifies |
| AGT-25 | Exam Evidence Pack (extended) | Evidence pack request | Writes control narratives over the evidence queries (SAM-335) | Auditor reviews |

Client health score and next best product (SAM-160, SAM-161) are rules-based and need no agent. AGT-28 can explain them.

---

## 9. Simulated interfaces and batch jobs

### 9.1 Interfaces (all simulated, each with good and broken samples)

| ID | Interface | Direction | Shape |
|---|---|---|---|
| FI-146 | Business registry lookup | Out/in | HTTP JSON simulator; seeded with 300 businesses incl. dissolved and name-mismatch cases |
| FI-147 | Beneficial ownership data | Out/in | HTTP JSON; owners and control persons with conflicts for some seeds |
| FI-148 | Sanctions list | In | Daily file (CSV in a SDN-like layout: name, aliases, DOB, country, program); delta file for re-screening |
| FI-149 | TIN matching | Out/in | HTTP JSON; match, no match, not issued, invalid |
| FI-150 | E-signature | Out/in | Envelope create API + webhook callbacks (sent, viewed, signed, declined); signed PDF generated locally |
| FI-151 | ID document and liveness | Out/in | Upload images, returns document fields, liveness pass/fail and face match score; dev controls force outcomes |
| FI-152 | Device intelligence | Out/in | JS stub returns fingerprint and signals; dev panel injects emulator, remote access tool, VPN, automation |
| FI-153 | IP geolocation reference | In | Monthly CSV of IP ranges to city/country/ASN, seeded with ranges used by the session simulator |
| FI-154 | Enterprise IdP (OIDC + SCIM) | In/out | Local OIDC issuer with login page, JWKS, token endpoint; SCIM push of users and groups |
| FI-155 | Mobile push gateway | Out/in | Delivers to the simulated authenticator page; approval responses back |
| FI-156 | Email and SMS gateway | Out | Dev mailbox and SMS outbox with delivery receipts and forced failures |
| FI-157 | Federal Reserve calendar | In | Yearly holiday and operating schedule file per rail |
| FI-158 | International holiday calendars | In | Generated from the `holidays` package into a yearly file per country |
| FI-159 | Payment hub flow events | In | Accept, reject, screening results per payment with flow_id |
| FI-160 | Core posting events | In | Posted, rejected, pending per payment and per file batch |
| FI-161 | Network acknowledgements | In | FedACH, Fedwire, RTP, FedNow acks, settlement and returns (simulated timings and faults) |
| FI-162 | Billing usage feed | Out | Daily usage and fee lines per client and fee code to account analysis (adds to FI-109) |
| FI-163 | Fraud module exchange | Out/in | Admin events and risk scores out; locks and raised controls in (JSON lines) |

### 9.2 Batch jobs

| ID | Job | Schedule |
|---|---|---|
| BJ-33 | Event delivery retry | Every minute |
| BJ-34 | Sanctions re-screen of active parties | Daily after FI-148 load |
| BJ-35 | Periodic KYB review cases | Daily |
| BJ-36 | Client health score and next best product | Nightly |
| BJ-37 | Dormancy detection for hierarchy nodes and users | Nightly |
| BJ-38 | Staff and client access certification scan | Nightly |
| BJ-39 | Campaign activation, expiry and delivery batches | Every 5 minutes |
| BJ-40 | Flow anomaly detection and SLA prediction | Every 2 minutes |
| BJ-41 | Usage counters and billing feed | Daily |
| BJ-42 | Stale feature flag report | Weekly |
| BJ-43 | Retention purge and anonymise (dry run and real); extends BJ-14 | Daily |
| BJ-44 | Audit seal | Daily at end of day |
| BJ-45 | Continuous control checks | Daily |
| BJ-46 | Alert digests | Hourly and daily |
| BJ-47 | Session behaviour baseline refresh | Nightly |

---

## 10. Data files (catalogues as data)

| File | Content |
|---|---|
| `backend/app/events/catalog.yaml` | Event types, schemas, sensitivity, retention class, timeline flag |
| `backend/app/risk/scorers/*.yaml` | `session`, `admin_change`, `payee_change`, `payment`, `client_health` scorers |
| `backend/app/policies/approvals/*.yaml` | Seed approval policies with test cases |
| `backend/app/policies/session/*.yaml` | Seed session policies with test cases |
| `backend/app/policies/admin_change/*.yaml` | Sequence rules and friction bands |
| `backend/app/onboarding/stages.yaml`, `doc_rules.yaml`, `onboarding_sla.yaml` | Onboarding pipeline, document checklist rules, SLA targets |
| `backend/app/hierarchy/cleanup_plan.yaml` | Offboarding cleanup steps |
| `backend/app/identity/idp_group_map.yaml` | IdP group to SAM role mapping |
| `backend/app/engagement/templates/*.yaml` | Channel templates and disclaimers |
| `backend/app/calendar/rails.yaml` | Rails, windows, cut-offs, settlement rules |
| `backend/app/aiops/hops.yaml`, `runbooks/*.yaml` | Flow hops with expected times; runbooks |
| `backend/app/sam/tiers.yaml`, `bundles.yaml`, `price_plans/*.yaml` | Essentials, Growth, Premium tiers; bundles; price plans |
| `backend/app/sam/iso_btc.yaml` | ISO 20022 bank transaction code list (domain, family, subfamily) |
| `backend/app/alerts/catalog.yaml` | Alert definitions with mandatory flag |
| `backend/app/retention/data_classes.yaml`, `rules.yaml` | Data classes and retention rules by jurisdiction |
| `backend/app/compliance/controls.yaml` | FFIEC and SOC 2 control mapping to evidence queries |
| `backend/app/sam/system_parameters.yaml` | Extended with login policy, billing, contact, exit path and deep link parameters |

---

## 11. Data model additions

Same SQLite rules as SPEC §4.4. Money in integer minor units. All new tables carry `created_at`, `created_by` and, where editable, `version`.

- **Foundations:** `biz_event` (fields in SAM-122), `event_delivery_retry`, `search_doc` (FTS5, trigram), `risk_score` (scorer, subject, score, band, reasons_json, model_version, at), `policy` + `policy_version` (body_json, tests_json, state), `policy_decision`, `config_object` + `config_version`, `model_inventory`.
- **Onboarding and KYB:** `onboarding_case` (company_id, channel self|bank, stage, status, owner, sla_json), `onboarding_stage_event`, `applicant_user`, `kyb_check` (type registry|ownership|sanctions|tin, request_json, result_json, status), `beneficial_owner` (name, dob_enc, id_number_enc, ownership_pct, is_control_person), `sanctions_hit` (+ disposition), `onboarding_document` (checklist_item, status, reason, extracted_json), `esign_envelope` + `esign_signer`.
- **Customer 360:** `client_health` (company_id, as_of, adoption, usage, fraud_risk, attrition_risk, overall, reasons_json), `nbp_suggestion` (company_id, product_code, reason, status, outcome).
- **Sessions and identity:** `session` (add device_id, ip, geo_json, risk_json, restricted flag, ended_reason), `device` (fingerprint_hash, type, os, browser, first_seen, trusted, bound_user_id), `session_signal`, `behaviour_baseline`, `passkey` (credential_id, public_key, sign_count, transports, name, created, last_used, revoked), `push_device`, `hardware_token` (add sunset_on), `recovery_attempt` (+ evidence refs).
- **Workforce:** `idp_identity` (subject, personnel_id), `scim_group`, `staff_attribute`, `resource_attribute`, `jit_elevation`, `cert_flag` (type orphaned|dormant|excess|toxic|training, subject, evidence_json, status).
- **Hierarchy:** `holding_company_node` (add node_type parent|subsidiary|location), `inherited_setting` (node_id, key, value_json, bound locked|tighten|loosen_to), `hierarchy_change` (type move|acquire|divest|close|dormant, plan_json, impact_json, status, effective_at), `cleanup_run` + `cleanup_item` + certificate ref.
- **Support:** `support_question` (text, answer_json, agent_run_id, resolved), `access_review_export` (scope_json, as_of, file_ref, hash).
- **Engagement:** `campaign`, `campaign_version`, `audience` (rules_json), `campaign_channel_content`, `campaign_touch` (user, channel, at, outcome), `frequency_counter`, `message_template`.
- **Analytics:** `sandbox_query_log`, `sandbox_saved_query`, `dashboard` (bank-side templates seeded).
- **Calendar and AIOps:** `calendar_version`, `calendar_day` (rail, date, open, windows_json), `calendar_change_impact`, `flow_event` (flow_id, hop, status, at, latency_ms, detail_json), `flow_item_state`, `anomaly`, `sla_prediction`, `runbook`, `runbook_run` + `runbook_step_run`, `incident_candidate`.
- **Product and pricing:** `config_type`, `config_subtype`, `feature_bundle` + `bundle_feature`, `tier`, `price_plan` + `price_tier_band`, `tier_change` (company, from, to, requested_at, effective_at, proration_json, status), `usage_counter` (company, fee_code, day, qty), `fee_simulation`.
- **Policies and entitlements:** `grant` (add grant_type normal|fraud_lock, attribute_rules_json), `iso_btc` (domain, family, subfamily, description), `transaction_type` (add iso_btc_key).
- **Config and flags:** `feature_flag` (replace existing; add type, targeting_json, rollout_plan_json, expires_on, owner), `flag_evaluation_sample`, `environment_promotion`.
- **Alerts:** `alert_definition` (+ version; mandatory flag), `alert_subscription`, `delivery_preference`, `quiet_hours`, `alert_delivery` (attempts), `digest_queue`.
- **Parameters and retention:** `system_parameter` (add version history via config core), `data_class`, `table_data_class`, `retention_rule`, `retention_run` + `retention_run_class`, `destruction_certificate`, `privacy_request` + `privacy_request_task`.
- **Change risk and fraud:** `admin_change_score`, `sequence_match`, `change_hold` (+ callback record), `fraud_signal`.
- **Copilot and governance:** `copilot_plan` + `copilot_plan_step`, `recommendation` (agent_run_id, evidence_json, decision, outcome).
- **Audit:** `audit_entry` (fields in SAM-329; replaces the previous audit table, old rows migrated into the chain in order), `audit_seal`, `control` (from YAML), `control_test_run`, `evidence_pack` (+ manifest).

Indexes (minimum): `biz_event(company_id, occurred_at)`, `biz_event(type, occurred_at)`, `biz_event(session_id)`, `flow_event(flow_id, at)`, `flow_event(hop, status, at)`, `risk_score(subject_type, subject_id, at)`, `policy_decision(subject_type, subject_id)`, `campaign_touch(user_id, at)`, `audit_entry(seq)` unique, `audit_entry(object_type, object_id)`, `session(company_id, ended_at)`, `usage_counter(company_id, day)`.

---

## 12. API additions

```
EVENTS      GET /sam/events?company=&type=&from=&to=, GET /sam/events/stream (SSE), GET /sam/companies/{id}/timeline
SEARCH      GET /sam/search?q=&types=, POST /sam/search/nl (returns parsed filters + results)
ONBOARD     POST /onboard/applications (public), POST /onboard/verify-contact, GET/PATCH /onboard/applications/{id} (applicant)
            /sam/onboarding (cases list, case detail, stage actions, waive, kyb/run, kyb/{check}/decide, documents/{id}/accept|reject,
            esign/send, activate), POST /sim/esign/webhook
HEALTH      GET /sam/companies/{id}/health, GET /sam/portfolio/health?rm=, GET /sam/companies/{id}/nbp
SESSIONS    GET /sam/sessions/live, GET /sam/sessions/{id}, POST /sam/sessions/terminate (by session|user|company|rule, preview=true)
IDENTITY    POST /auth/passkeys/register/options|verify, POST /auth/passkeys/login/options|verify, DELETE /me/passkeys/{id}
            POST /auth/push/challenge, POST /sim/authenticator/respond, POST /auth/recovery/start|document|liveness|complete
            POST /auth/step-up (method), /sam/users/{id}/passkeys (list, revoke), /sam/tokens/sunset
WORKFORCE   GET /sam/oidc/login, GET /sam/oidc/callback, /scim/v2/Users, /scim/v2/Groups
            /sam/certification (flags, campaigns, items), POST /sam/jit-elevations (request, approve, end)
SUPPORT     POST /sam/support/ask, GET /sam/explorer?user=|resource=|perm=&as_of=, POST /sam/explorer/export
HIERARCHY   POST /sam/hierarchy/{node}/acquire|divest|move|close (preview=true), GET /sam/hierarchy/{node}/inherited
            GET /sam/cleanup-runs/{id} (+ certificate)
ENGAGE      CRUD /sam/campaigns (+ submit, approve, reject, pause, kill), POST /sam/audiences/preview, CRUD /sam/templates
            POST /sam/campaigns/{id}/draft (AGT-31), GET /me/inbox, POST /me/campaign-touches/{id}/ack|dismiss|click
ANALYTICS   GET /sam/dashboards, POST /sam/sandbox/query, GET /sam/sandbox/views, CRUD /sam/sandbox/saved
CALENDAR    GET /calendar/next-business-day, GET /calendar/cutoff, GET /calendar/rails, CRUD /sam/calendar/versions
            POST /sam/calendar/versions/{id}/simulate, POST /sam/calendar/versions/{id}/release
AIOPS       GET /sam/flows/summary, GET /sam/flows/hops/{hop}/items, GET /sam/flows/{flow_id}, GET /sam/anomalies
            GET /sam/sla-predictions, CRUD /sam/runbooks, POST /sam/runbooks/{id}/run, POST /sam/runbook-steps/{id}/approve
            GET /sam/incident-candidates, POST /sam/incident-candidates/{id}/accept|dismiss
STUDIO      CRUD /sam/studio/products|config-types|subtypes|bundles|tiers|price-plans, POST /sam/studio/fee-simulations
            GET /tiers (client), POST /tier-changes (client), GET /tier-changes/{id}/proration
POLICY      CRUD /policies (+ versions, tests/run, simulate?days=90, activate), POST /policies/evaluate (dev),
            GET /iso-btc, POST /sam/fraud-locks, DELETE /sam/fraud-locks/{id}
CONFIG      GET /sam/config/{kind}/{key}/versions, GET /sam/config/compare?a=&b=, POST /sam/config/{kind}/{key}/rollback
            POST /sam/config/promote (bundle), CRUD /sam/flags (+ rollout start|advance|pause, kill)
ALERTS      CRUD /sam/alert-definitions (+ impact-preview), GET/PUT /me/alert-preferences, GET/PUT /me/quiet-hours
PARAMS      CRUD /sam/parameters (versioned), GET /sam/data-map, CRUD /sam/retention-rules, POST /sam/retention/run?dry_run=
            GET /sam/destruction-certificates/{id}, CRUD /sam/privacy-requests (+ tasks, discover, fulfil)
COPILOT     POST /sam/copilot/ask (SSE), POST /sam/copilot/plans/{id}/approve|reject, GET /sam/copilot/plans/{id}
            GET /sam/model-inventory, PATCH /sam/model-inventory/{id}
CHANGERISK  GET /sam/change-holds, POST /sam/change-holds/{id}/callback|verify|reverse|escalate, GET /sam/fraud-signals
            GET/PUT /sam/settings/cash-forecasting
AUDIT       GET /sam/audit (search), POST /sam/audit/verify?from=&to=, GET /sam/audit/seals
            GET /sam/controls, POST /sam/evidence-packs (framework, controls, period, scope), GET /sam/evidence-packs/{id}
SIM/DEV     /sim/registry, /sim/ownership, /sim/tin, /sim/liveness, /sim/device-intel, /sim/idp, /sim/push,
            /dev/inject/session-signal, /dev/inject/flow-fault, /dev/inject/fraud-signal
```

---

## 13. Screens

**SAM (new):** Ask (copilot conversation and plan view) · Customer 360 search results · Company timeline (tab on Company 360) · Client health portfolio · Live Sessions · Session detail · Onboarding pipeline · Onboarding case · Hierarchy change wizard (acquire, divest, move, close) · Cleanup run · Access Certification · JIT elevations · Entitlement Explorer · Support Ask · Campaigns list · Campaign editor with channel previews · Compliance review · Template library · Analytics dashboards · SQL Sandbox · Calendar & Cut-offs (calendar, versions, impact simulation) · Flow Monitor · Hop detail · Anomalies · Runbooks · Incident candidates · Integrations Health · Product & Pricing Studio (catalogue, bundles, tiers, price plans, fee simulation) · Policies (list, editor, tests, simulate) · Fraud locks · Config compare and rollback · Feature Flags (list, targeting, rollout) · Change calendar · Alerts Catalogue · Parameters · Data Map · Retention rules and runs · Privacy requests · Change Risk queue · Cash Forecasting settings · Audit verify · Controls · Evidence Packs · Model Governance.

**Client portal (new or changed):** Self-service onboarding (public) and applicant status tracker · Passkey enrollment and management · Push device pairing · Self-service unlock and reset · Session ended or restricted notice · Plans and tiers (compare, upgrade, downgrade, proration) · Approval policies editor (admin) · Alert preferences with quiet hours and digests · Inbox with campaign messages · Banners and interstitials · Held change notice (admin) · Cut-off calendar.

**Dev:** Simulated authenticator · Dev injection panel (session signals, flow faults, fraud signals, KYB outcomes, liveness outcomes) · Simulated IdP login.

Every screen follows the existing design system: white background, `#54B848` for primary actions and positive states, gray for structure, no thick coloured side or top bars on cards. Live screens (Live Sessions, Flow Monitor) use the same components with a subtle pulse on changed rows.

---

## 14. Build phases (continuing after phase 25)

Phases 26 and 27 can start once SPEC_ENHANCEMENTS phases 20A and 21 and SPEC_AGENTS phase A2 are done. Each phase ends with the existing tests green plus its own exit checks.

| Phase | Scope | Exit check |
|---|---|---|
| **26. Foundations** | SAM-122..140: event store with backfill, search index, risk service, policy core with test harness, versioned config core; SAM-329..333 immutable audit chain with migration of existing audit rows | Every existing write path publishes an event; a company timeline shows backfilled history; search finds a payment by UETR and a company by a misspelt name in under 150 ms; an UPDATE on `audit_entry` fails; tampering with one row is caught by verify at the right sequence number |
| **27. Lifecycle** | §3.1 onboarding and KYB (FI-146..150, BJ-34, BJ-35, AGT-30), §3.2 Customer 360 (BJ-36), §3.4 hierarchy (BJ-37) | A prospect applies on `/onboard`, passes registry, ownership, sanctions and TIN checks, signs by e-sign and is activated by a checker; a sanctions hit stops the case; SLA timers turn red on breach; health scores and next best product show for every seeded company; acquiring a company previews and then applies inherited limits; closing a location produces a cleanup certificate with cancelled recurring payments |
| **28. Identity and sessions** | §4.1 passkeys, push, adaptive auth, self-service recovery (FI-151, FI-155); §3.3 session intelligence (FI-152, FI-153, BJ-47); §4.2 workforce SSO, SCIM, RBAC plus ABAC, certification, JIT (FI-154, BJ-38, ENT-30..33) | A user signs in and approves a wire with a passkey on localhost; a push approval with number matching works from the simulated authenticator; injecting impossible travel terminates and locks the session; a remote access tool during approval forces step-up and blocks release; staff sign in through the simulated IdP; an orphaned staff account is flagged and disabled after 24 hours; ABAC stops a staff member from opening a client outside their region; `can()` still meets 1 ms |
| **29. Support and copilot core** | §4.3 support desk, explorer and exports (AGT-29); §7.1 copilot search, explain and summarise (AGT-28), model inventory | "Why can't Priya approve this wire?" returns the failing check and the smallest fix as a draft basket; explorer shows rights as of 30 days ago; an access review export verifies by hash; the copilot answers search and explain questions with evidence links and fact ids |
| **30. Operations** | §5.3 calendar and cut-offs (FI-157, FI-158, AGT-32); §5.4 AIOps (FI-159..161, BJ-40, AGT-33) | Every module reads business days from the calendar service and no hard-coded holiday list remains; moving a same-day ACH cut-off shows affected clients, recurring payments and FileOps jobs before release; a simulated slow network ack raises an SLA prediction before the cut-off; a retry runbook step runs automatically and a hold step waits for approval; correlated alerts become one incident candidate |
| **31. Products, policy and alerts** | §6.1 studio, tiers, proration, pricing, simulation (FI-162, BJ-41, AGT-34); §6.2 ENT-34..45 approval policies and ISO 20022 taxonomy; §6.4 alerts framework (BJ-46) | A product built in the studio with no YAML edit can be piloted and enrolled; a client upgrades from Essentials to Growth mid-cycle and sees a correct prorated fee line; every old approval rule migrates with a passing equivalence test; a wire to a 10-day-old payee needs dual approval by policy; a fraud lock blocks release and shows in explain; a mandatory alert cannot be turned off by a client; quiet hours hold a non-urgent alert |
| **32. Engagement and analytics** | §5.1 engagement engine (FI-156, BJ-39, AGT-31); §5.2 analytics, dashboards, SQL sandbox | A passkey migration campaign reaches token holders by banner, inbox and email, respects frequency caps and records conversions; a campaign cannot be scheduled without compliance approval; the five dashboards load for an RM's portfolio; a sandbox query against a base table is refused; masked columns never return raw values; a staff member never sees rows outside their scope |
| **33. Governance, flags, parameters and retention** | §6.3 compare, rollback, promotion, flag service (BJ-42); §6.5 parameters, data classes, retention, legal hold, destruction certificates, privacy requests (BJ-43, AGT-35) | Rolling back a change set restores the previous versions and runs the impact preview; a staged flag rollout pauses itself when its health measure crosses the threshold; a startup check fails if a table has no data class; a retention run skips held accounts and issues a signed certificate; a deletion request completes end to end within its SLA |
| **34. Change risk, fraud link, evidence and copilot actions** | §7.2 change risk, sequence rules, holds and callbacks, fraud exchange (FI-163), cash forecasting settings (AGT-36); §7.3 seals, controls, evidence packs (BJ-44, BJ-45, AGT-25); §7.1 copilot act mode with draft plans | New admin → new payee → limit increase within 24 hours places a hold and opens a callback; a fraud signal from the simulator locks a company's wire release; a copilot plan to move 12 companies to Growth runs only after approval and each step shows its normal checker; an SOC 2 CC6 evidence pack builds with a verified audit chain and a manifest of hashes |

---

## 15. Testing additions

- **Event store:** every write endpoint publishes exactly one event of a catalogued type (sweep test across all routes); subscriber failure does not fail the write; backfill is idempotent.
- **Audit chain:** property tests that any change to any field of any entry breaks verification at that entry; seals verify; migration preserves order and count.
- **Policy core:** each policy's own test cases; property tests that adding a stricter policy never reduces approvals needed; old-to-new approval rule equivalence over 10,000 generated payments.
- **Entitlements and ABAC:** attribute rules never widen RBAC rights; fraud lock beats every allow; hierarchy inheritance respects locked and tighten-only bounds; scope leakage sweep repeated with staff attribute scopes.
- **Identity:** WebAuthn registration and login with a virtual authenticator (Playwright `addVirtualAuthenticator` through CDP); sign count regression is rejected; recovery path cannot skip liveness.
- **Sessions:** each injected signal produces the expected policy action; bulk termination preview count equals the number terminated.
- **KYB:** golden onboarding cases (clean, dissolved entity, sanctions hit, TIN mismatch, missing owner, high-risk industry) reach the expected stage and decision.
- **Calendar:** seven years of Federal Reserve holidays; rolling of recurring payments around holidays matches expected dates; impact simulation lists match a brute-force recomputation.
- **AIOps:** fault injection scenarios trigger the right anomaly, prediction and runbook; auto-run steps never exceed their allowed risk level.
- **Pricing:** proration by day across month lengths and leap years; tiered all-units and incremental pricing against hand-calculated tables; billing feed totals equal dashboard totals.
- **Engagement:** frequency caps under concurrent delivery; quiet hours by time zone; opt-out rules.
- **SQL sandbox:** authorizer blocks every non-`sbx_` table, `ATTACH`, write statements and disallowed functions; fuzz with a list of known SQLite escape attempts.
- **Retention:** dry run and real run produce the same counts; held data is untouched; certificate hash matches deleted keys.
- **Agents:** golden sets for AGT-28..36 in replay mode; injection tests with instructions hidden in company names, campaign briefs, uploaded documents and support messages; no agent applies a change without human acceptance.
- **E2E:** self-service onboarding to activation; passkey login and wire approval; session hijack response; "why can't" with fix; calendar change with notice; flow incident with runbook; tier upgrade with proration; change risk hold and callback; evidence pack build.

---

## 16. Non-functional additions

| Area | Requirement |
|---|---|
| Event store | Publish under 2 ms per event; timeline of 10,000 events loads first page under 300 ms |
| Search | Under 150 ms on `medium` seed, scope filtered |
| Policy evaluation | Under 5 ms per payment; 10,000-item file under 3 s |
| Session scoring | Under 20 ms per sensitive request including policy decision |
| Flow monitor | Events visible on screen within 2 s of the simulator emitting them |
| Anomaly detection | A full pass over all rails and hops under 5 s on `medium` seed |
| Audit | Verification of 1 million entries under 60 s |
| Sandbox | 30 s statement timeout; read-only connection; no query can write or attach |
| Privacy | PII never sent to an external model unless the agent's masking setting allows it; liveness selfies and ID images stored encrypted with a local key and purged by retention |
| Accessibility | New screens meet WCAG 2.2 AA; live tables announce changes politely, without stealing focus |

---

## 17. Open questions (build continues with the defaults)

| Question | Default used |
|---|---|
| Which KYB, sanctions, TIN, e-sign and liveness vendors will the bank use? | Generic simulators behind ports; replace adapters later |
| Ownership threshold for beneficial owners | 25% plus one control person; configurable |
| When do hardware tokens stop being issued, and when do existing ones stop working? | Issue stops at phase 28 go-live; existing tokens work for 12 months; configurable per company |
| Can companies keep passwords as a fallback? | Yes by default; company admin can turn off |
| Which jurisdictions apply to retention for non-US subsidiaries? | US federal defaults, plus CA and UK/EU rule sets seeded for demo |
| Who approves marketing campaigns? | Compliance Officer role; a new Marketing Compliance role can be assigned |
| Can automatic runbook steps act without a person? | Only steps marked low risk and allowed by policy (retry once, notify); all others need approval |
| Tier prices and contents for Essentials, Growth and Premium | Placeholder prices in `tiers.yaml`; product team to confirm |
| Proration method | Daily, actual days in the billing cycle |
| Which ACH, check and wire fraud module will receive admin events? | Planned internal module; simulated by FI-163 JSON lines until defined |
| Control mapping for FFIEC and SOC 2 | Seed mapping in `controls.yaml`; compliance confirms before first exam use |
| Should clients see their own health score? | No; RMs and bank staff only |
| Model provider for copilot and agents | OpenRouter through the existing gateway, with PII masking; replay mode for tests and demos |

---

## 18. Additions to `CLAUDE.md`

Append to the existing working rules:

```markdown
# Bank admin future-state rules
- Bank admin spec lives in docs/SPEC_BANK_ADMIN.md. Where it says "Overrides" or "Extends", it wins.
- Every write publishes one catalogued event through EventPort.publish(). No module writes its own activity table.
- Every audit entry goes through the audit chain. Never UPDATE or DELETE audit_entry. Sensitive writes need a reason code.
- Approval requirements, session actions, admin change friction and alert routing are policies on the policy core.
  Never hard-code thresholds in services. Every policy ships with test cases.
- All new configurable objects use the versioned config core (draft, review, approve, schedule, activate, rollback).
- Business days and cut-offs come only from the calendar service. No holiday lists or cut-off times in code.
- Risk scores come from RiskPort scorers defined in YAML and always carry reasons.
- Feature checks use flags.is_on() / useFlag(). Every flag has an owner and an expiry date.
- Every table and event type has a data class. A new table without one fails startup.
- SQL from staff runs only in the sandbox (read-only, sbx_* views, masking, scope table, audited).
- Copilot actions are draft plans. A person approves the plan, then each step goes through its normal approval.
- Every agent answer shows its evidence. Numbers come from tool results and are stored in the fact store.
- External identity, KYB, sanctions, liveness, push, calendars, payment hub, core, networks and fraud module are simulated.
- Plain, short UI copy. Say what happened, why, and what to do next.
```

---

## 19. Traceability summary

Add these rows to `TRACEABILITY.md` as each phase completes.

| Future-state capability | Requirement IDs | Phase | Agents | Interfaces and jobs | Reports |
|---|---|---|---|---|---|
| Digital onboarding and KYB | SAM-141..154 | 27 | AGT-19, AGT-30 | FI-146..150, BJ-34, BJ-35 | — |
| Customer 360 | SAM-155..165 | 26, 27 | AGT-28 | BJ-36 | R-SAM-46, 47 |
| Session intelligence | SAM-166..175 | 28 | — | FI-152, FI-153, BJ-47 | R-SAM-48 |
| Enterprise hierarchy | SAM-176..187, ENT-42 | 27 | — | BJ-37 | R-SAM-49 |
| Client user identity | SAM-188..199 | 28 | — | FI-151, FI-155 | R-SAM-50, 51 |
| Bank workforce access | SAM-200..208, ENT-30..33 | 28 | AGT-20 | FI-154, BJ-38 | R-SAM-52, 53 |
| AI-assisted support desk | SAM-209..217 | 29 | AGT-18, AGT-29 | — | R-SAM-54 |
| Omnichannel engagement | SAM-218..229 | 32 | AGT-31 | FI-155, FI-156, BJ-39 | R-SAM-55, 56 |
| Self-service analytics | SAM-230..239 | 32 | Report Analyst | — | R-SAM-57 |
| Scheduling and cut-offs | SAM-240..249 | 30 | AGT-32 | FI-157, FI-158 | R-SAM-58 |
| AIOps and flow monitoring | SAM-250..262 | 30 | AGT-33 | FI-159..161, BJ-40 | R-SAM-59, 60 |
| Product and pricing studio | SAM-263..274 | 31 | AGT-34 | FI-162, BJ-41 | R-SAM-61, 62 |
| Entitlements and approvals as policy | ENT-34..45 | 31 | — | FI-163 | R-SAM-63 |
| Configuration governance and flags | SAM-275..284 | 33 | AGT-22 | BJ-42 | R-SAM-64, 65 |
| Alerts framework | SAM-285..294 | 31 | — | BJ-46 | R-SAM-66 |
| System parameters and retention | SAM-295..306 | 33 | AGT-35 | BJ-43 | R-SAM-67, 68 |
| Admin AI copilot | SAM-307..316 | 29, 34 | AGT-28 | — | R-SAM-69 |
| Admin change risk controls | SAM-317..328, ENT-41 | 34 | AGT-36 | FI-163 | R-SAM-70, 71 |
| Audit and compliance by design | SAM-329..338 | 26, 34 | AGT-25 | BJ-44, BJ-45 | R-SAM-72..74 |
| Shared foundations | SAM-122..140 | 26 | — | BJ-33 | — |
