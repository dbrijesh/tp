# eTreasury — Cash Projection, Simulation and Agents
## Specification 3.2

**Version:** 3.2 · **Date:** 17 Nov 2026 · **Owner:** Brijesh (Hexaware DnS)
**Target builder:** Claude Code
**Builds on:** `docs/SPEC.md` (v1.1), `docs/SPEC_ENHANCEMENTS.md` (v2.1), `docs/SPEC_FILEOPS_ADDENDUM.md` (v2.2), `docs/SPEC_AGENTS.md` (v3.1). Save this file as `docs/SPEC_CASH_PROJECTION.md`.
**Stack (unchanged):** React 18 + TypeScript, Python 3.12 + FastAPI, SQLite, local run with no Docker, OpenRouter for model calls.
**Visual reference:** `docs/mockups/CashFlowStudio.html` (standalone, opens in any browser; the sliders and "Find the smallest fix" work).

---

## 0. How to use this document (instructions for Claude Code)

1. This spec adds a full cash projection capability: a forecasting engine, a simulation engine, four agents, and the **Cash Flow Studio** screen.
2. **Overrides:** SPEC LIQ-01 (cash position worksheet) and LIQ-04 (cash forecasting); SPEC_ENHANCEMENTS AGT-11 (Cash Forecast agent) and R-LIQ-04 (forecast vs actual report, now defined in Section 9).
3. **Reuses** from SPEC_AGENTS: the OpenRouter gateway (GW-*), Semantic Query (SQ-*), facts and fact tokens (FG-*), the agent runtime (RT-*), proposals inbox (AGT-P04), evals (EV-*) and visual rules (VIS-*). Do not build a second version of any of these.
4. Requirement prefixes: `CP-` projection data and engine, `SIM-` simulation, `OPT-` optimiser, `ACC-` accuracy, `CFA-` agents, `CV-` visuals, `CUI-` screens.
5. **The engine does the maths. The model never computes a cash figure.** Agents turn plain English into structured scenario levers, call the engine, and explain the results using fact tokens.
6. Build order is in Section 13. Phases P1–P3 deliver a useful projection with no AI at all; the agents sit on top.

---

## 1. What we are building

### 1.1 In one paragraph
A treasurer opens **Cash Flow Studio** and sees cash for the next 13 weeks: an expected line, an 80% range around it, the buffer line, and the chance of breaching it each week. Every movement in the line can be traced to a real item (payroll, a tax instalment, a customer's open invoices) or to a pattern learned from history. She moves a lever ("Pacific Freight pays three weeks late"), and the chart, the risk bars and the low point change in under a second. She types *"What if EUR drops 8% and we defer the plant capex?"* and the Scenario Simulator sets the levers for her. She clicks **Find the smallest fix**, and the optimiser proposes the cheapest combination of actions that keeps risk under her limit. She saves it as a proposal for approval. Every morning the Liquidity Guardian checks the fresh projection and tells her only when something important changed.

### 1.2 Horizons
| Horizon | Grain | Built mostly from | Main use |
|---|---|---|---|
| **Intraday** (today) | Hour | Current-day balances, payments in flight, CDA presentment, wires expected | Funding decisions before cut-offs |
| **Short term** (next 14 business days) | Day | Known and scheduled items, clearing curves | Daily positioning, sweeps, investing overnight |
| **13-week** | Week (and day on drill-down) | Known items + expected receivables/payables + learned patterns | Liquidity planning, borrowing and investing |
| **Long range** (12 months, optional) | Month | Patterns + plans and budgets | Funding strategy, covenants |

### 1.3 Signature moments
1. The fan chart with today's line, actuals on the left, and the buffer zone shaded.
2. Sliders that rerun the projection live, with the base case kept as a dashed ghost line.
3. "Find the smallest fix": the optimiser picks actions and sets the levers.
4. "Why did the forecast change since Friday?": a waterfall of changes between two snapshots.
5. A "Paths" view showing simulated futures as faint lines.
6. A morning note from the Liquidity Guardian only when it matters.

---

## 2. Cash flow model

### 2.1 Flow record
- **CP-01** Every projected movement is a **flow**: `{flow_id, company_id, entity_id, account_id (nullable for entity-level), currency, date (or date distribution), amount (or amount distribution), direction, category, counterparty_ref (pseudonymisable), layer, source_ref, certainty, probability, deferrable: bool, earliest_date, latest_date, notes}`.
- **CP-02 Layers** (each flow belongs to one):
  | Layer | What | Examples | Certainty |
  |---|---|---|---|
  | L0 Actual | Posted and pending today | BAI2 current-day, payments in flight | Known |
  | L1 Committed | Scheduled with a fixed date and amount | Approved future-dated payments, recurring series, payroll, tax templates, loan schedules (FI-012), FX deal maturities, sweep rules, card statement due | Committed |
  | L2 Contracted, timing uncertain | An obligation exists; the date or amount may move | Open customer invoices (AR), open supplier bills (AP), issued checks not yet presented, ACH debits authorised by originators, lockbox expected | Expected |
  | L3 Pattern | Not tied to a specific record; learned from history | Card receipts, small regular payments, branch deposits, fees, interest | Statistical |
  | L4 Plan | Entered by people or loaded from budgets | Capex, dividends, acquisitions, new hires, a planned bond issue | Planned |
  | L5 Scenario | Added or changed by a scenario | Revolver draw, deferral, shock | Scenario |
- **CP-03 Categories:** a cash flow taxonomy seeded in `backend/app/cash/categories.yaml` and mapped from transaction groups (SAM-77) and payment types (PAY-23): Customer receipts, Card and retail receipts, Intercompany in, Interest received, Investment maturities, Borrowing drawdowns, Other in; Supplier payments, Payroll, Payroll taxes, Corporate tax, Indirect tax, Rent and leases, Debt interest, Debt principal, Capex, Dividends, Intercompany out, FX settlements, Fees, Other out. Companies can add sub-categories.

### 2.2 Where flows come from (collectors)
Each collector is a Python module that writes flows for the horizon. They run on refresh (CP-20).

- **CP-04 Balances:** opening position per account from the latest current-day or prior-day balances (SPEC ACCT-04), using available balance by default (configurable to ledger or collected).
- **CP-05 Scheduled payments and transfers:** approved and pending-approval items (pending ones flagged with lower certainty), recurring series expanded across the horizon with holiday rules (SPEC §6.5).
- **CP-06 Payroll, tax and child support templates:** from template groups and recurring series (NOTE-35/36).
- **CP-07 Loans:** principal and interest from loan schedules (FI-011/012); revolver availability as a funding source (Section 5.2).
- **CP-08 FX:** forward and spot deal settlements (FI-064) in both currencies.
- **CP-09 Issued checks and the clearing curve:** outstanding checks from positive pay issues (PP-01) projected with a **clearing curve** learned per account (share of value that clears on day 1, 2, 3 … after issue; stale after N days).
- **CP-10 Controlled disbursement:** expected presentment from history by weekday, replaced by actual first and second presentment (FI-022/023) on the day.
- **CP-11 Receivables (AR):** open invoices from client upload (REC-05) or ERP feed. Each invoice becomes a flow with a **payment-timing distribution** for that customer (Section 3.2).
- **CP-12 Payables (AP):** open bills (upload or ERP), due date plus the company's own payment habit (pays on due date, pays 5 days early, payment runs on Thursdays).
- **CP-13 ACH debit authorisations:** known recurring debits from authorised originators (NOTE-16) projected from their history.
- **CP-14 Sweeps and pooling:** sweep rules (LIQ-02) applied in the projection so sub-account balances behave like the real structure (ZBA sub-accounts swept to zero, target balances topped up). Intercompany movements net to zero at group level and are shown at entity level.
- **CP-15 Manual and plan items:** entered in the Studio or imported from a CSV/Excel budget (category, entity, date or month, amount, certainty, deferrable yes/no).
- **CP-16 Pattern baseline:** Section 3.3.

### 2.3 Avoid double counting
- **CP-17** The pattern baseline is fitted only on the part of history **not explained** by the other layers. Each historical transaction is tagged at load time with the layer it would have belonged to (for example, a payroll ACH debit matched to a recurring series is L1; a card settlement with no record is L3). The baseline learns only from L3-tagged history.
- **CP-18** When an expected flow (L2) settles, it is matched to the actual transaction (by reference, amount and counterparty within a tolerance) and removed from the projection. Unmatched expected flows past their latest date are flagged "overdue" and kept in the projection (with lower probability) until closed.

### 2.4 Refresh
- **CP-19** Full refresh after the prior-day files load (BJ-22 dependency: FI-001, FI-003, FI-005, FI-141). Intraday refresh after each current-day file (FI-002) and on demand.
- **CP-20** Each refresh stores a **snapshot**: all flows, the projected balances by day/week/entity/currency, the ranges, and the model versions used. Snapshots are kept for 2 years and power accuracy tracking and "what changed" (ACC-*, CFA-01).
- **CP-21** Target: full 13-week refresh for 5 entities, 63 accounts, 20 categories under 5 s on the `small` seed; slider reruns under 300 ms (Section 4.1).

---

## 3. Forecasting engine

### 3.1 Principles
- **CP-22** Deterministic, testable Python in `backend/app/cash/engine/`. Pure functions over flows and history.
- **CP-23** The output is a set of **projected balance paths** per account, entity, currency and group, with P10, P50 and P90 values per period, plus the flows that produce them.

### 3.2 Timing models for expected flows
- **CP-24 Customer payment behaviour:** per customer (pseudonymised), learn days-paid-relative-to-due-date from the last 24 months of matched receipts. Fit an empirical distribution (with smoothing); fall back to the segment, then the company average when a customer has fewer than 8 paid invoices. Also learn the probability of paying within 90 days (bad-debt risk).
- **CP-25 Supplier payments:** company's own habit per supplier or category (pays on due date, early-payment discount taken, weekly payment run).
- **CP-26 Clearing curves:** per account, the share of issued check value presented each business day after issue.
- **CP-27 Date rules:** all timing respects the business calendar for the currency and rail.

### 3.3 Pattern baseline
- **CP-28** Per entity, currency and L3 category, forecast daily values with a small model ensemble:
  - seasonal naive (same weekday last week, same business day last month)
  - exponential smoothing with weekly seasonality (statsmodels ETS)
  - a regression on calendar features (weekday, day of month, month-end, first/last business day, holiday-adjacent days, quarter-end) using scikit-learn with gradient boosting
- **CP-29** The ensemble weights are chosen per series by rolling backtest error over the last 26 weeks (ACC-03). Series with too little history use seasonal naive only.
- **CP-30** Forecast residual errors from the backtest feed the uncertainty for that series (3.4).

### 3.4 Uncertainty and ranges
- **CP-31 Monte Carlo:** 2,000 paths by default (configurable). In each path:
  - L1 flows happen as scheduled (with a small configurable probability of a one-day slip for pending-approval items)
  - L2 flows draw a payment date from their timing distribution and a pay/no-pay outcome from their probability
  - L3 values draw from the baseline forecast plus a resampled residual (block bootstrap by week to keep correlation)
  - FX rates draw from a simple random walk with volatility per currency pair (configurable; seeded from recent history)
- **CP-32** For each period: P10, P50, P90 balances, the probability of the balance falling below the buffer, and the expected shortfall when it does.
- **CP-33** Fast path: for slider interaction the engine also returns a **deterministic expected path** (each flow at its expected date and amount) plus a variance approximation, so reruns stay under 300 ms. The full Monte Carlo reruns in the background (debounced 600 ms) and replaces the approximation when done.
- **CP-34** Random seeds are stored with each run so results are reproducible.

### 3.5 Multi-currency and aggregation
- **CP-35** Project in each account's own currency, then convert to the reporting currency with the FX path in each simulated path (or the forward curve for the expected path). The UI can show any entity in local currency or the reporting currency.
- **CP-36** Aggregation levels: account → entity → region → company → holding company (SAM-40). Pooled structures are projected at structure level after sweeps.

### 3.6 Buffers and limits
- **CP-37** Buffers (minimum operating cash) per entity, region and group, set by the company (with optional bank-set floors). Also covenant thresholds (for example minimum liquidity of $X under a loan agreement) and investment ceilings (maximum idle cash target).
- **CP-38** **Headroom** = projected cash + undrawn committed facilities − buffer. **Days of cash** = projected cash ÷ average daily outflows over the next 30 days.

---

## 4. Simulation

### 4.1 Scenario model
- **SIM-01** A **scenario** is a named list of **levers** applied on top of a base snapshot, with an owner, description, status (draft, shared, proposed, approved, archived) and version history.
- **SIM-02 Lever catalogue** (each lever is typed, validated and has a plain-English label generated from its parameters):

| Lever | Parameters | Effect |
|---|---|---|
| `delay_receipts` | counterparty or segment or category, days/weeks | Shifts expected receipts later |
| `accelerate_receipts` | as above | Shifts earlier (e.g. factoring, early-pay discount offered) |
| `receipts_haircut` | scope, % | Scales expected receipts down |
| `customer_default` | counterparty, % of open invoices | Removes those receipts |
| `defer_payment` | flow or category, new date | Moves a deferrable outflow |
| `prepay_payment` | flow, new date | Moves an outflow earlier |
| `one_off_flow` | date, amount, category, entity | Adds an inflow or outflow |
| `facility_draw` | facility, date, amount, repay date | Adds a drawdown and repayment, with interest cost |
| `investment` | date, amount, maturity, rate | Moves idle cash to a deposit or fund and back |
| `fx_shock` | currency pair, % move, from date | Revalues flows in that currency |
| `rate_shock` | basis points | Changes interest on floating debt and deposits |
| `volume_shock` | category, % | Scales a pattern category (e.g. card receipts −15%) |
| `sweep_change` | structure, new target/threshold | Changes sweep behaviour |
| `payroll_change` | date shift or % change | Adjusts payroll flows |
| `stress_template` | template name | Applies a named bundle of levers |

- **SIM-03 Stress templates** in `backend/app/cash/stress/*.yaml`: *Largest customer pays 30 days late*, *Top 5 customers pay 15 days late*, *Receipts −20% for 8 weeks*, *EUR −10% overnight*, *Rates +200 bps*, *Revolver unavailable*, *Severe 30-day liquidity stress* (receipts −30%, facilities frozen, outflows unchanged), *Supplier demands prepayment*. The bank can publish templates for all clients from SAM.
- **SIM-04 Live rerun:** any lever change reruns the fast path (CP-33) and updates every chart within 300 ms; the Monte Carlo result follows.
- **SIM-05 Compare:** up to 4 scenarios side by side: overlay lines, low point per scenario, breach probability per scenario, and a difference strip (scenario minus base per week).
- **SIM-06 Sensitivity (tornado):** for each lever in a chosen set, push it to its configured limit and measure the change in the low point (or in peak breach probability). Sorted by size.
- **SIM-07 Probability metrics** per scenario: peak breach probability and its week, expected shortfall, probability of breaching a covenant, P10 low point, days of cash at the low point.
- **SIM-08 Scenario audit:** every lever change is recorded; a scenario's full history can be replayed.

### 4.2 Optimiser ("Find the smallest fix")
- **OPT-01** Given a scenario and a **goal** (default: peak breach probability ≤ 15% in every week; alternatives: P10 never below buffer, or expected balance above buffer + X), find the lowest-cost set of actions that meets it.
- **OPT-02 Action catalogue with costs:**
  | Action | Cost model | Limits |
  |---|---|---|
  | Revolver draw | interest at the facility rate for days drawn + commitment fee change | Undrawn amount, minimum draw, notice days |
  | Defer deferrable payments | lost early-pay discount, supplier relationship flag (a configurable penalty) | Only flows marked deferrable; latest date |
  | Sweep from another entity or region | intercompany cost (usually zero) and the source entity's own buffer | Source must stay above its buffer in all paths |
  | Break or delay an investment | lost interest, break fee | Investment terms |
  | Accelerate receipts (early-pay discount, factoring) | discount or factoring fee | Eligible invoices |
  | Delay capex | a planned penalty set by the user | Plan items marked deferrable |
  Payroll, taxes and debt service are never deferrable.
- **OPT-03 Method:** a mixed-integer linear programme (PuLP with the bundled CBC solver) on the expected path with a safety margin derived from the P10–P50 gap per week, then verified by Monte Carlo. If verification fails, increase the margin and resolve (max 3 rounds). A greedy fallback runs when the solver is unavailable.
- **OPT-04** The result is a **proposal**: the list of actions with dates, amounts, cost, the before/after charts and metrics. The user can apply it to the scenario (sets the levers), edit it, or send it for approval. Nothing is executed. Approved proposals can create draft transfers, draft drawdown requests (LOAN-02) or draft payment date changes, which then go through normal approvals.
- **OPT-05** The inverse question is also supported: **"How much can I invest?"** finds the largest amount and term to place in a deposit or fund while keeping the goal met.

---

## 5. Accuracy and learning

- **ACC-01 Forecast vs actual:** for each snapshot, compare projected balances and flows with actuals once they arrive. Metrics per horizon (1, 5, 10 business days; 2, 4, 8, 13 weeks), entity, category and layer: WAPE, bias (signed error), and range coverage (share of actuals inside P10–P90; target 80%).
- **ACC-02 Error attribution:** split each period's error into timing (right amount, wrong date), amount (right date, wrong amount), missing (not in the forecast), and unexpected (in the forecast, did not happen), by category and counterparty.
- **ACC-03 Backtesting:** rerun the engine as of past dates (using only data available then) to score model choices; used for ensemble weights (CP-29) and for the Studio's accuracy screen.
- **ACC-04 Self-tuning with guardrails:** weekly job (BJ-27) re-fits timing distributions and ensemble weights; changes that worsen backtest error are not applied; every change is logged with before/after scores.
- **ACC-05 Report R-LIQ-04 (replaced):** forecast vs actual with the metrics above, in summary, detail and trend variants.

---

## 6. Agents

All four agents run on the SPEC_AGENTS runtime (RT-*), call OpenRouter through the gateway (GW-*), and follow the fact-token rule (FG-*). They read through cash tools (6.5) that wrap the engine.

### 6.1 CFA-01 Cash Navigator (forecast analyst)
- **Where:** chat panel in Cash Flow Studio, Ask bar, dashboard widgets.
- **What it does:**
  - Answers questions about the projection: "When is our lowest point?", "What drives week 6?", "How much of next month's receipts are already invoiced?", "Which entity is tightest?"
  - **What changed:** compares two snapshots and explains the change as a waterfall by cause (new items, items that settled, timing changes, model update, FX moves). Example: *"Week 8 is {{F1}} lower than Friday's view: Pacific Freight's {{F2}} invoice is now expected two weeks later, and a {{F3}} capex payment was added."*
  - Produces the **Weekly Cash Outlook**: a Brief (RA-04 format) with the fan chart, low point, risks, big items, accuracy last week, and suggested actions. Saveable as a Recipe (RA-09) so it reruns weekly without the model.
- **Human gate:** read-only.

### 6.2 CFA-02 Scenario Simulator
- **Where:** the agent card above the levers in Cash Flow Studio (as in the mockup), Ask bar.
- **What it does:**
  - Turns plain English into **structured levers** (SIM-02) with a JSON schema response (GW-07): *"What if Pacific Freight pays three weeks late and EUR falls 8%?"* → `delay_receipts(counterparty=CP_014, weeks=3)`, `fx_shock(EURUSD, -8%)`. It resolves names with `lookup_values` and asks one clarifying question when needed ("All Pacific Freight entities, or only Pacific Freight Pty?").
  - Sets the levers in the UI so the user sees exactly what was assumed; each lever shows "set by Simulator" until the user touches it.
  - Explains the result in 2–3 sentences with fact tokens, compares to base, and offers next steps: "Find the smallest fix", "Compare with the severe stress template", "Save scenario".
  - Runs the optimiser on request and explains the proposed actions and their costs.
- **Human gate:** levers change only the scenario; proposals need user acceptance and approval (AGT-P04).

### 6.3 CFA-03 Liquidity Guardian (monitor)
- **Trigger:** after each refresh (CP-19), and intraday after FI-002 loads.
- **What it does (deterministic checks first, model only for the note):**
  - New breach risk: peak breach probability crosses the company threshold (default 15%), or the P10 path crosses a covenant level.
  - Low point moved by more than X% or $Y since the last snapshot.
  - A large expected receipt is overdue (L2 past its latest date).
  - Forecast error spike: last week's error above 2× its usual level.
  - Idle cash: projected cash above the investment ceiling for N days (an opportunity).
  - Intraday: today's projected closing below the buffer before a rail cut-off.
- **Output:** one short alert per day at most (bundling findings) through the alert engine (ALRT-*), with a link to the Studio pre-loaded with the relevant view, and when useful a **proposal** from the optimiser (for example "Draw $42M on 14 Dec" or "Place $60M in a 4-week deposit").
- **Human gate:** alerts and proposals only.

### 6.4 CFA-04 Forecast Coach (accuracy and assumptions)
- **Where:** Accuracy screen; weekly after BJ-27.
- **What it does:**
  - Reads ACC-01/02 results and explains, in plain words, where the forecast was wrong and why: "Customer receipts were {{F4}} below forecast last week, mostly timing: three customers in the logistics segment paid 6–9 days later than their history."
  - Suggests assumption changes as proposals: adjust a customer's timing profile, mark a category as more volatile, add a missing recurring item it found in history ("A $1.2M payment to the same lessor appears on the 3rd of every month but is not in the forecast. Add it as recurring?").
  - Flags data gaps: AR file not uploaded this week, an entity whose balances arrived late.
- **Human gate:** every change to assumptions is a proposal the user accepts.

### 6.5 Cash tools (shared by the four agents)
| Tool | Type | Purpose |
|---|---|---|
| `get_projection(scope, horizon, grain, scenario_id?)` | read | P10/P50/P90 balances, breach probabilities, low point, headroom, as facts |
| `get_flows(scope, period, filters)` | read | Flows behind a period, grouped by category/layer/counterparty |
| `explain_change(snapshot_a, snapshot_b, scope)` | read | Change waterfall by cause |
| `list_levers()` / `create_scenario(levers)` / `update_scenario(id, levers)` | propose (scenario only) | Scenario editing |
| `run_simulation(scenario_id, paths?)` | read | Metrics + facts |
| `compare_scenarios(ids)` | read | Side-by-side metrics |
| `sensitivity(scenario_id, levers, metric)` | read | Tornado data |
| `optimise(scenario_id, goal, allowed_actions)` | propose | Action plan proposal |
| `accuracy(scope, horizon, period)` | read | ACC metrics and attribution |
| `propose_assumption_change(...)` | propose | For CFA-04 |
| `get_stress_templates()` | read | Template list |

### 6.6 Prompts and guardrails
- **CFA-05** Prompts in `backend/app/ai/prompts/cash/<agent>.md`, versioned, with the shared preamble (RT-09) plus: use only lever types from the catalogue; never invent a counterparty; when the user names something ambiguous, ask; describe assumptions explicitly; never present P50 as certain ("expected", "likely range", "chance of"); keep notes to 3 sentences unless asked for more.
- **CFA-06** Privacy: counterparty and entity names pseudonymised (GW-17); only aggregates and facts go to the model.
- **CFA-07** Evals: 40 golden cases for the Simulator (plain English → expected levers), 20 for the Navigator (questions → correct facts), 15 for "what changed" (two seeded snapshots → correct cause ranking), 10 for the Coach (seeded error patterns → correct diagnosis). Run in replay mode in CI (EV-04).

---

## 7. Visualisations

Follow SPEC_AGENTS §10A tokens and rules. The mockup shows CV-01..06 and CV-09.

- **CV-01 Fan chart (hero):** actuals (dark line) left of a dotted "Today" line; expected path (green, 3 px); 80% range band (light green); base case as a dashed grey ghost when a scenario is active; buffer as an orange dashed line with the area below it tinted; low point marked with a dot and a callout (value, week, date). The y-axis rescales to fit. Hover shows a tooltip with P10/P50/P90, breach probability and the top 3 flows that week.
- **CV-02 Paths view:** toggle that replaces the band with 40 faint simulated paths (from the stored Monte Carlo sample), to make uncertainty feel real.
- **CV-03 Breach probability strip:** one bar per period with its percentage; colour steps at 10% and 25%.
- **CV-04 Mirror flow bars:** inflows stacked above the axis, outflows below, by category group, with net as dots. Click a segment to open the flows behind it.
- **CV-05 Tornado:** sensitivity of the low point (or peak breach probability) to each lever, sorted, values right-aligned.
- **CV-06 Lever panel:** sliders with live value badges, toggles for discrete actions, a "set by Simulator" marker, and Reset.
- **CV-07 Change waterfall:** previous snapshot's low point → causes → current low point (for "what changed").
- **CV-08 Scenario compare:** overlaid lines (up to 4, each with its low point dot), a small table of metrics, and a difference strip.
- **CV-09 Known items table:** largest committed and expected items in the window with certainty chips (Committed, Expected, Planned, Scenario).
- **CV-10 Calendar heatmap:** projected daily net flow for the next 90 days; big days outlined; click a day for its flows.
- **CV-11 Headroom stack:** stacked area of cash and undrawn facilities over time against the buffer line.
- **CV-12 Entity small multiples:** one mini fan chart per entity, sorted by lowest headroom, for group treasurers.
- **CV-13 Accuracy views:** forecast vs actual lines with the old band; error by horizon (bars); bias by category (diverging bars); range coverage gauge (target 80%).
- **CV-14 Intraday clock:** today's projected balance by hour with each rail's cut-off marked (links to the 2 PM clock style, VIS-07).

---

## 8. Screens

- **CUI-01 Cash Flow Studio** (main): KPI strip (cash today, lowest point, peak breach chance, headroom), fan chart, breach strip, flow bars, tornado, known items, agent card and lever panel (layout as in the mockup). Scope picker: company, holding company, region, entity, currency; horizon picker: today, 14 days, 13 weeks, 12 months.
- **CUI-02 Flow explorer:** every flow in the horizon with filters (layer, category, entity, counterparty, certainty, deferrable, source), editable plan items, and the ability to mark items deferrable or set their latest date.
- **CUI-03 Scenario Lab:** list of scenarios, compare view (CV-08), stress templates, optimiser runs and their proposals.
- **CUI-04 Accuracy:** CV-13 views, error attribution, Coach notes and proposals.
- **CUI-05 Assumptions:** buffers, covenants, investment ceilings, customer timing profiles (view and override), clearing curves, category settings, FX volatility, Monte Carlo settings, comfort threshold (default 15%).
- **CUI-06 Data inputs:** AR/AP upload or ERP connection status (INT-04), budget upload, last refresh and its data sources with freshness (FileOps SLA).
- **CUI-07 Dashboard widgets:** fan chart, low point KPI, breach strip and headroom available in Dashboard Studio (DS-04) and the widget gallery (DASH-03 #6 replaced).
- **CUI-08 SAM:** bank view of client liquidity risk across companies that opted in (aggregated, entitlement-scoped), stress template publishing, model settings defaults.

---

## 9. Reports

| ID | Report | Variants |
|---|---|---|
| R-CSH-01 | 13-week cash projection (by entity, currency, category) | S/D |
| R-CSH-02 | Short-term daily projection (14 business days) | S/D |
| R-CSH-03 | Scenario comparison | S/D |
| R-CSH-04 | Stress test results (all templates) | S/D |
| R-CSH-05 | Liquidity headroom and covenant check | S/E/T |
| R-CSH-06 | Weekly Cash Outlook (CFA-01 Recipe) | D |
| R-LIQ-04 | Forecast vs actual, error attribution (replaces the old one) | S/D/T |
| R-CSH-07 | Optimiser proposals and decisions | D |

---

## 10. Data model

SQLite rules from SPEC §4.4 apply (money as integer minor units).

- `cash_category` (id, code, name, direction, parent_id, company_id nullable)
- `cash_flow` (id, snapshot_id nullable, company_id, entity_id, account_id, currency, date, amount_minor, direction, category_id, layer, source_type, source_ref, counterparty_ref, certainty, probability, deferrable, earliest_date, latest_date, timing_dist_json, amount_dist_json, notes, created_by)
- `cash_plan_item` (manual and budget items; same fields as flow plus import batch)
- `cash_snapshot` (id, company_id, as_of, horizon, grain, model_versions_json, seed, status, created_at)
- `cash_projection` (snapshot_id, scope_type, scope_id, currency, period_start, p10_minor, p50_minor, p90_minor, breach_prob, expected_shortfall_minor, inflow_minor, outflow_minor)
- `cash_path_sample` (snapshot_id or run_id, path_no, scope, series_blob) — 40 stored paths for display
- `customer_timing_profile` (company_id, counterparty_ref, dist_json, pay_prob_90d, n_invoices, fitted_at, override_json)
- `clearing_curve` (account_id, curve_json, fitted_at)
- `baseline_model` (company_id, entity_id, currency, category_id, ensemble_json, backtest_wape, fitted_at)
- `cash_buffer` (scope_type, scope_id, amount_minor, currency, kind: buffer|covenant|ceiling, source: company|bank)
- `cash_scenario` (id, company_id, name, description, owner_id, base_snapshot_id, levers_json, status, version, created_at, updated_at) + `cash_scenario_version`
- `cash_sim_run` (id, scenario_id, paths, seed, metrics_json, started_at, ms)
- `cash_opt_run` (id, scenario_id, goal_json, actions_json, cost_minor, verified, proposal_id)
- `cash_accuracy` (company_id, snapshot_id, scope, horizon, period, wape, bias_minor, coverage, attribution_json)
- `stress_template` (id, name, levers_json, published_by: bank|company)

---

## 11. API

```
GET  /cash/projection?scope=&horizon=&grain=&scenario_id=      P10/P50/P90, breach, low point, headroom
GET  /cash/flows?scope=&from=&to=&layer=&category=&...         paged flows
POST /cash/plan-items | PATCH /cash/plan-items/{id} | POST /cash/plan-items/import
POST /cash/refresh                                             on-demand refresh → snapshot_id
GET  /cash/snapshots | GET /cash/snapshots/{a}/diff/{b}        "what changed"
GET  /cash/levers                                              lever catalogue with schemas
CRUD /cash/scenarios ; POST /cash/scenarios/{id}/run (fast) ; POST /cash/scenarios/{id}/simulate (Monte Carlo, async)
POST /cash/scenarios/compare {ids}
POST /cash/scenarios/{id}/sensitivity {levers, metric}
POST /cash/scenarios/{id}/optimise {goal, allowed_actions}     → proposal
GET  /cash/stress-templates
GET  /cash/accuracy?scope=&horizon=&from=&to=
GET/PUT /cash/assumptions (buffers, covenants, ceilings, profiles, curves, settings)
WS   events: cash.refreshed, cash.sim_finished, cash.guardian_alert
```

Agents use the same endpoints through the cash tools (6.5).

---

## 12. Batch jobs and FileOps hooks

| ID | Job | Schedule | Depends on |
|---|---|---|---|
| BJ-27 | Re-fit timing profiles, clearing curves and baseline ensembles; backtest | Weekly Sun 02:00 | 6 months of history |
| BJ-28 | Full projection refresh + snapshot | After prior-day loads | FI-001, FI-003, FI-005, FI-141 |
| BJ-29 | Intraday projection refresh | After each FI-002 load | FI-002 |
| BJ-30 | Accuracy scoring for matured periods | Daily 07:30 | BJ-28 |
| BJ-31 | Liquidity Guardian checks | After BJ-28 and BJ-29 | — |
| BJ-32 | Weekly Cash Outlook Recipe | Mondays 08:00 | BJ-28 |

New optional interfaces (add to the FileOps catalogue if the bank or clients supply them): **FI-143** client AR open items (ERP export, CSV/XML), **FI-144** client AP open items, **FI-145** budget/plan import. All profile-driven via import profiles (NOTE-23).

---

## 13. Build phases

| Phase | Scope | Exit check |
|---|---|---|
| **P1. Flow model and collectors** | CP-01..18, categories, seed AR/AP and plan items for Northwind | Every seeded payroll, tax, loan and recurring item appears once in the flow list; no double counting test passes |
| **P2. Engine** | CP-19..38: timing models, baseline ensemble, Monte Carlo, fast path, aggregation, FX, buffers | 13-week refresh < 5 s; slider rerun < 300 ms; P10–P90 coverage on a 26-week backtest between 72% and 88% |
| **P3. Studio screen and visuals** | CUI-01..07, CV-01..14, R-CSH-* | Matches the mockup; all charts update live; accessibility checks pass |
| **P4. Simulation and optimiser** | SIM-01..08, OPT-01..05, stress templates | Each stress template runs; optimiser fix verified by Monte Carlo; "How much can I invest?" returns a valid answer |
| **P5. Accuracy** | ACC-01..05, BJ-27..30 | Accuracy screen shows metrics and attribution for 26 backtested weeks |
| **P6. Agents** | CFA-01..07, cash tools, Guardian alerts, Weekly Outlook Recipe | Golden sets pass at ≥ 85%; Simulator maps all 40 prompts to correct levers; Guardian sends one bundled alert on a seeded breach day |
| **P7. Demo and polish** | Cassettes, demo script (Section 14), SAM view | Demo runs end to end in replay mode with the network off |

Seed data additions: 24 months of history tagged by layer; 600 open AR invoices across 80 customers (including Pacific Freight with a "pays ~31 days late" profile); 300 open AP bills; a revolver of $75M undrawn; two term loans; a capex plan with deferrable items; buffers per entity; a seeded week where receipts slip so the Guardian fires.

---

## 14. Demo script (6 minutes)

1. Open Cash Flow Studio: point out cash today, the low point in week 12, 17% peak breach chance, and the range widening over time.
2. Toggle **Paths**: "these are 40 of the 2,000 futures we simulated."
3. Type: *"What if Pacific Freight pays three weeks late and receipts come in 5% lower?"* The Simulator sets both levers; risk jumps to over 90% in week 13; the dashed base line stays for comparison.
4. Click **Find the smallest fix**: the optimiser proposes a $42M revolver draw in week 5; risk drops to 14%. Show the cost and "Send for approval".
5. Ask: *"Why is week 12 lower than Friday's forecast?"* The Navigator shows the change waterfall.
6. Open Accuracy: last week's error was mostly timing in the logistics segment; the Coach proposes updating two customer profiles.
7. Show the Guardian's morning alert as it would arrive by email/SMS.

---

## 15. Acceptance criteria

1. The projection reconciles: opening balance + all flows in a period = closing balance, at every level, in every path.
2. No flow is counted twice (CP-17/18 tests).
3. Slider reruns finish under 300 ms; full Monte Carlo under 3 s for 2,000 paths on the `small` seed.
4. Range coverage on backtest within 72–88% for the 13-week horizon.
5. Every number in agent text is a fact chip with provenance to the engine run.
6. The optimiser never proposes deferring payroll, taxes or debt service, and its proposals pass Monte Carlo verification.
7. Nothing is executed without a human: scenarios and proposals only; approved proposals create drafts that go through normal approvals.
8. Everything works offline/replay for demos (GW-23/24).

---

## 16. Defaults and open questions

| Item | Default |
|---|---|
| Comfort threshold for breach probability | 15% per week |
| Range shown | 80% (P10–P90); 90% selectable |
| Monte Carlo paths | 2,000 (500 for interactive scenarios, then full) |
| Balance basis | Available balance |
| Week definition | Monday–Sunday, labelled by Monday date |
| Open question: will clients supply AR/AP from ERPs, or do we start with CSV uploads only? | CSV/Excel uploads first; ERP connectors later (INT-04) |
| Open question: should the bank see client projections in SAM? | Only for clients that opt in, aggregated |
| Open question: which facilities can the optimiser propose? | Committed revolvers and intercompany sweeps; overdrafts only if enabled |

---

## 17. Additions to `CLAUDE.md`

```markdown
# Cash projection rules (SPEC_CASH_PROJECTION.md)
- The cash engine (backend/app/cash/engine) does all maths. Agents only set levers and explain results with fact tokens.
- Every projected movement is a flow with a layer. The pattern baseline learns only from history not explained by other layers.
- Reconcile at every level: opening + flows = closing, in every simulated path. Keep that test green.
- Store seeds; runs must be reproducible.
- Slider reruns use the fast deterministic path (< 300 ms); Monte Carlo follows in the background.
- Optimiser output is a proposal. Never execute; never defer payroll, taxes or debt service.
- Visual reference: docs/mockups/CashFlowStudio.html.
```
