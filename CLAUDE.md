# Working in this repository

An eTreasury portal prototype: FastAPI + async SQLAlchemy (SQLite) backend, React + TypeScript frontend, everything outside the app simulated. `README.md` has run instructions and demo logins; `docs/SPEC.md` is the requirement source; `docs/DECISIONS.md` explains choices.

## Commands (Windows; `.sh` twins exist)
- `scripts\setup.ps1`, `scripts\migrate.ps1`, `scripts\seed.ps1`, `scripts\dev.ps1`
- Backend tests: `cd backend; .\.venv\Scripts\python.exe -m pytest tests -q` (the first run seeds a shared test database and takes a few minutes)
- Frontend: `cd frontend; npm run typecheck`, `npm test` (vitest, then the screen-registry check), `npm run e2e`
- Browser tests against a throw-away demo: `scripts\e2e.ps1`
- Regenerate docs: `backend\.venv\Scripts\python scripts\gen_docs.py`

## Rules that tests enforce
- Every endpoint declares access with `require()`, `require_bo()` or `authenticated()`. Add a permission when you add an endpoint.
- Every business row carries `company_id`; fetch by ID with `get_scoped`.
- GET requests use a read-only session. If a GET must record something, depend on `get_db_write`; a test fails otherwise.
- Money is an integer in ten-thousandths in the database and a decimal string over the wire. Never use floats for amounts.
- Every screen has a `screenId` in `backend/app/core/screens.py`, a route in `frontend/src/app/routes.tsx` and a help article. `scripts/check-screens.mjs` fails on drift.
- A TOTP code works once per 30-second step and a user has one active session; tests that sign the same user in twice must expect the first session to be revoked.

## Conventions
- Match the surrounding style. Backend lines are long and comments explain why. Frontend pages are dense but typed; shared UI lives in `frontend/src/components/ui`.
- Do not put secrets in the repo. `.env` is generated on first start.
- Keep the user-facing language plain. Errors say what happened and what to do.

## Gotchas
- The e2e database is `backend/data/e2e.db`; the dev database is `backend/data/etreasury.db`. Reseed with `python -m app.seed --reset --scale small`.
- Vite needs the `@` alias (set in `vite.config.ts`); tsconfig paths alone are not enough.
- Bank staff sign in at `/backoffice/login` and use `/backoffice/*` routes.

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


# Agents spec 3.0 rules
- Spec: docs/SPEC_AGENTS.md. It overrides AGT-02, AGT-03, AIR-01..12 and AGT-P08 in SPEC_ENHANCEMENTS.
- All LLM calls go through backend/app/ai/gateway (OpenRouter). Never call a provider SDK directly.
  Model slugs, prompts, limits and budgets live in config (backend/app/ai/config/models.yaml, backend/app/ai/prompts/); never hard-code them.
- The model never writes numbers shown to users. Numbers are facts; text uses {{F#}} tokens.
  Keep the number linter and claim checker strict and tested (tests/ai/test_safety.py).
- Agents read data only through the Semantic Query compiler (backend/app/ai/sq.py), which applies entitlement scope.
  No raw SQL from model output, ever.
- Send aggregates only, capped rows, pseudonymised names in strict mode. Never send account numbers,
  tax IDs or emails. Keep redaction tests green.
- Dashboards and Recipes refresh without model calls.
- Every feature must work in offline and replay modes. Record cassettes for demos.
- Prompts are versioned files; any prompt change runs the golden set (tests/ai/test_golden.py, scripts/ai_bakeoff.py).
- Visual reference: docs/mockups/*.html (standalone) and SPEC_AGENTS section 10A. Match them; use tokens.
- A POST handler holds the single writer lock for the whole request. Anything that starts its own write session (agent runs, refresh) must be a background task or a GET.

# Cash projection rules (SPEC_CASH_PROJECTION.md)
- The cash engine (backend/app/cash/engine) does all maths. Agents only set levers and explain results with fact tokens.
- Every projected movement is a flow with a layer. The pattern baseline learns only from history not explained by other layers.
- Reconcile at every level: opening + flows = closing, in every simulated path. Keep that test green.
- Store seeds; runs must be reproducible.
- Slider reruns use the fast deterministic path (< 300 ms); Monte Carlo follows in the background.
- Optimiser output is a proposal. Never execute; never defer payroll, taxes or debt service.
- Visual reference: docs/mockups/CashFlowStudio.html.

# Bank admin future-state rules
- Bank admin spec lives in docs/SPEC_BANK_ADMIN.md. Where it says "Overrides" or "Extends", it wins.
- Every write publishes one catalogued event through EventPort.publish(). No module writes its own activity table.
  `audit()` already does this: one audit entry, one `biz_event` with the same id. A new audit prefix must be added to backend/app/events/catalog.yaml (a test fails otherwise).
- Every audit entry goes through the audit chain. Never UPDATE or DELETE audit_event (database triggers refuse it). Sensitive writes need a reason code.
- Approval requirements, session actions, admin change friction and alert routing are policies on the policy core (backend/app/policy).
  Never hard-code thresholds in services. Every policy ships with test cases and cannot be activated until they pass.
- All new configurable objects use the versioned config core (draft, review, approve, schedule, activate, rollback): backend/app/policy/configcore.py.
- Business days and cut-offs come only from the calendar service. No holiday lists or cut-off times in code.
- Risk scores come from RiskPort scorers defined in YAML (backend/app/risk/scorers) and always carry reasons.
- Feature checks use flags.is_on() / useFlag(). Every flag has an owner and an expiry date.
- Every table and event type has a data class. A new table without one fails startup.
- SQL from staff runs only in the sandbox (read-only, sbx_* views, masking, scope table, audited).
- Copilot actions are draft plans. A person approves the plan, then each step goes through its normal approval.
- Every agent answer shows its evidence. Numbers come from tool results and are stored in the fact store.
- External identity, KYB, sanctions, liveness, push, calendars, payment hub, core, networks and fraud module are simulated.
- Staff reads go through `staff_scope(ctx)` in backend/app/domain/sam/foundations.py so attribute-based scopes (phase 28) apply everywhere.
- The test suite pins MFA_REQUIRED=true; a demo .env that turns MFA off does not leak into tests.
- Plain, short UI copy. Say what happened, why, and what to do next.
