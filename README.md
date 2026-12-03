# eTreasury demo platform

A working prototype of a bank's corporate eTreasury portal: balances and transactions, payments on every rail, approvals, positive pay and fraud, liquidity, receivables, credit, reporting, integration, messaging, help and a bank-side Back Office. It follows `docs/SPEC.md`.

Everything outside the application is simulated (core banking, payment networks, check clearing, CRM, email/SMS, FX), and all data is fictional. Nothing here moves real money.

| Part | Technology |
|---|---|
| Backend | Python 3.12+, FastAPI, async SQLAlchemy 2, SQLite (WAL), Alembic, APScheduler-style job runner, scikit-learn and statsmodels for fraud and forecasting |
| Frontend | React 18, TypeScript, Vite, Tailwind, TanStack Query, zustand, react-router, recharts |
| Tests | pytest (backend), vitest (frontend units), Playwright with axe (end to end) |

## Run it

Requires Python 3.12 or newer and Node 20 or newer.

```powershell
scripts\setup.ps1       # virtualenv, dependencies, frontend packages
scripts\migrate.ps1     # create the database schema
scripts\seed.ps1        # fictional companies, accounts and about a year of history (about a minute)
scripts\dev.ps1         # API on :8000, web app on :5173
```

macOS and Linux: the same scripts exist as `.sh`.

Open <http://localhost:5173>. The API reference is at <http://localhost:8000/docs>.

## Demo sign-ins

Every demo user has the password `Demo!2026pass`. Second-factor codes are not real: open **<http://localhost:5173/dev/tokens>** to read the current 6-digit code for any user (the page stands in for a hardware token or authenticator app). Demo-only mail and SMS pages are at `/dev/mailbox` and `/dev/sms`.

| Company ID | What it is | Useful users |
|---|---|---|
| `northwind` | Large multi-entity corporate (the main demo) | `admin1` (administrator), `treasurer1`, `init1` (initiates payments), `appr1` and `appr2` (approve), `rel1` (releases), `pospay1` (positive pay), `rec1` (receivables), `viewer1` (read only), `audit1`, `card1` |
| `riverton`, `greenfield`, `harbor`, `maple` | Other clients, with different tiers and services | the same user IDs |
| `northwind-log`, `northwind-mfg`, `northwind-retail` | Subsidiaries of Northwind | a few users each |

Bank staff sign in at <http://localhost:5173/backoffice/login> (no company ID): `ops1` (payment operations), `fraud1` (fraud analyst), `comp1` (compliance), `spec1` (client specialist), `content1` (help content), `platform1` (everything, including the simulator control panel).

## What to try

`docs/DEMO_SCRIPT.md` is a 20-minute walkthrough. In short:

- **Dashboard**: edit the layout, add widgets, share a dashboard.
- **Payments**: send a wire. It goes to a second approver, the bank can hold it, and the payment timeline explains every status.
- **Positive pay**: decide an exception before the cut-off, with check images.
- **Fraud**: run the *new payee, large amount* scenario in the simulator control panel (`/backoffice/dev`) and watch it appear in the Back Office fraud workspace.
- **Assistant**: ask "what is my total available balance in EUR across all entities?" Answers cite their sources and the assistant can never submit, approve or release anything.
- **Help**: every screen has a Help button with an article for that screen and, on some, a guided tour.

## Tests

```powershell
scripts\test.ps1        # backend pytest, then frontend unit tests and the screen-registry check
scripts\e2e.ps1         # Playwright against a freshly seeded demo on port 8010
```

`frontend/e2e/routes.spec.ts` signs in as a treasurer, an administrator and bank staff, and visits every routed screen, failing on any crash, console error or "could not load" state.

## Layout

```
backend/app        FastAPI app: core/, auth/, entitlements/, domain/<module>/, simulators/, seed/, workers/
backend/tests      pytest suites by phase
frontend/src       components/ui (design system), features/<module>, app/ (shell, routes, nav)
frontend/e2e       Playwright specs
docs               SPEC, TRACEABILITY, DECISIONS, PHASE_NOTES, SCALING, DEMO_SCRIPT, ERROR_CODES, openapi.json
scripts            setup, dev, seed, test and docs generators
```

`docs/TRACEABILITY.md` maps every requirement ID in the spec to the module and tests that cover it. Regenerate the generated docs with `backend\.venv\Scripts\python scripts\gen_docs.py`.

## Honest limits

This is a prototype. The things a reader should not assume are listed in `docs/PHASE_NOTES.md` under *Known gaps*; the main ones are:

- Only the `small` seed is exercised. The code paths for large volumes (keyset pagination, indexes, background exports) are in place and covered by query-plan tests, but nobody has run a 10-million-row load.
- Stored ACH debit authorisations (REC-06) are not implemented. The Collections screen asks the user to confirm they hold one.
- Remote-deposit and lockbox "images" are drawn on demand; there is no scanner or image store.
- The AI assistant uses an offline rules provider by default. The Claude provider is written but is only used when `ANTHROPIC_API_KEY` is set, and it has not been exercised against the live API in this build.
- The frontend has been checked screen by screen by an automated browser run, with unit tests for the shared components. It has not had a human accessibility audit; axe checks cover the main flows only.


## AI agents (Dashboard Studio and Report Analyst)
Sign in as `treasurer1` and open **Assistants > Report Analyst** or **Dashboard Studio** (Ctrl/Cmd+K asks from anywhere). Spec: `docs/SPEC_AGENTS.md`.
- With no key the agents run offline on the built-in analysis (same numbers, simpler wording). To use models, set `OPENROUTER_API_KEY` in the `.env` file at the project root (never commit it) and restart the backend. Optional: `AI_PRIVACY=strict|standard`, `AI_MODE=live|record|replay|offline`, `AI_DAILY_BUDGET_USD`, `AI_USER_DAILY_BUDGET_USD`.
- `scripts/ai_models.py` lists OpenRouter models and checks the configured ones; `scripts/ai_bakeoff.py --models a,b` compares models on the golden set (spends real money).
- Tests: `pytest tests/ai` (offline, live path against a fake provider, 83 golden cases, redaction and number-linter checks).
