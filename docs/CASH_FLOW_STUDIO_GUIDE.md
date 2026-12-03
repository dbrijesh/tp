# Cash Flow Studio: a plain-English guide

For someone new to treasury. No finance background needed.

Where to find it: **Liquidity → Forecast** (`/liquidity/forecast`).

---

## 1. The problem it solves

A company's bank balance goes up when customers pay and down when it pays staff, suppliers, taxes and loans. A **treasurer** is the person who makes sure the company never runs out of cash, and does not leave too much cash sitting idle either.

The treasurer's questions are always the same:

- How much cash will we have next week? In three months?
- Will we dip below the amount we need to keep as a safety cushion?
- If a big customer pays late, what happens?
- If we do run short, what is the cheapest way to fix it?

Cash Flow Studio answers these questions on one screen, and lets you test "what if" ideas safely.

---

## 2. Words you need to know

| Word | Meaning in simple terms |
|---|---|
| **Cash projection / forecast** | A prediction of the company's bank balance, week by week, for the next 13 weeks. |
| **Cash flow** | One movement of money in or out: a payroll run, a customer payment, a tax instalment. |
| **Inflow / outflow** | Money coming in / money going out. |
| **Buffer** | The minimum cash the company wants to keep at all times, a safety cushion. Falling below it is the thing to avoid. |
| **Headroom** | How far you are above the buffer. Cash plus unused borrowing room, minus the buffer. More headroom means more safety. |
| **Low point** | The lowest the balance is expected to get in the period. The most important number on the screen. |
| **Revolver (revolving credit facility)** | Like a company credit line. You can borrow from it when short and repay later. "Undrawn" means borrowing room you have not used yet. |
| **Covenant** | A promise made to a lender, for example "always keep at least $X of liquidity." Breaking it can cause trouble. |
| **Receivables (AR)** | Invoices customers owe us. Money we expect to receive. |
| **Payables (AP)** | Bills we owe suppliers. Money we expect to pay. |
| **FX** | Foreign exchange: the exchange rate between currencies, for example EUR to USD. |
| **Sweep** | An automatic move of cash between a company's own accounts, for example to top up an account that is low. |
| **Scenario** | A saved "what if": a named set of changes applied on top of the base forecast. |
| **Lever** | One adjustable assumption in a scenario, such as "customers pay 3 weeks late." |
| **Stress test** | A ready-made bad-news scenario, such as "our biggest customer pays 30 days late." |
| **Monte Carlo simulation** | Running the future thousands of times with realistic randomness, to see the range of outcomes rather than one guess. |
| **P10 / P50 / P90** | From the thousands of simulated futures: P50 is the middle outcome, P10 is a bad-luck outcome (9 in 10 futures are better), P90 is a good-luck outcome. |

---

## 3. How to read the main screen

### 3.1 The four headline numbers (top of the page)

1. **Cash today.** What the company has now.
2. **Lowest point (expected).** The lowest the expected balance gets, and in which week.
3. **Chance of going below buffer.** In how many of the simulated futures the balance drops under the safety cushion. Shown as a percentage. The comfort level defaults to **15% per week**: below it is fine, above it is red.
4. **Headroom at the low point.** How much safety margin is left when things are tightest.

### 3.2 The big chart: the "fan chart"

- **Dark line on the left:** what actually happened recently (actuals).
- **Dotted "Today" line:** the dividing line between past and future.
- **Green line:** the **expected** balance going forward.
- **Light green band:** the **likely range** (the 80% range, P10 to P90). Eight times out of ten the balance should land inside this band. The band widens further out because the future is less certain. That is normal, not an error.
- **Orange dashed line:** the **buffer**. The area under it is tinted: that is the danger zone.
- **Dashed grey line (only when you change something):** the **base case**, kept as a ghost so you can compare it with your what-if.

Switch **Range** to **Paths** to see about 40 of the thousands of simulated futures as faint lines. It makes the uncertainty feel real.

Switch between **13 weeks** (week by week) and **14 days** (day by day) for short-term planning.

### 3.3 Chance of dropping below the buffer, by week

A row of bars, one per week, each with a percentage. Green is comfortable. Orange or red means that week carries real risk. This is often the quickest way to see *when* trouble might happen.

### 3.4 What comes in and goes out

Bars above the line are inflows and bars below the line are outflows, split by type (customer receipts, payroll, tax, debt and so on). The dots show the net amount for the week. **Click a bar** to open the list of actual items behind it.

### 3.5 Biggest-impact assumptions (the "tornado")

Shows which assumption would move your low point the most if it went wrong: for example "customers pay late" versus "EUR falls." It tells you where to focus your attention.

### 3.6 Known items

The largest committed and expected items in the window, each tagged by how certain it is (see section 4).

### 3.7 The scope picker

Choose what you are looking at: the whole company, one legal entity, or one currency. Useful because one entity can be short while the group as a whole looks fine.

---

## 4. Where the numbers come from (and why you can trust them)

Every movement in the forecast is a **flow**, and every flow belongs to one **layer**, which says how sure we are about it:

| Layer | What it is | How sure |
|---|---|---|
| **Actual** | Already posted or in flight today | Known |
| **Committed** | Scheduled with a fixed date and amount: payroll, tax payments, loan repayments, approved future payments | Very sure |
| **Expected** | An obligation exists, but timing may move: customer invoices, supplier bills, checks not yet cashed | Fairly sure |
| **Pattern** | Not tied to a specific record; learned from history: card sales, small regular payments, fees | Statistical |
| **Plan** | Entered by people or loaded from a budget: capex, dividends, new hires | As planned |
| **Scenario** | Added by a what-if | Hypothetical |

Two safety rules sit behind this:

- **No double counting.** History is only used for patterns when no other record already explains it. When an expected invoice is paid, it is matched to the actual receipt and removed from the forecast.
- **Everything adds up.** Opening balance plus all flows equals closing balance, in every period, for every simulated future. A test checks this.

**Timing is learned, not guessed.** For each customer, the system looks at how many days after the due date they usually pay, from the last 24 months. A customer who always pays about 31 days late is forecast that way. Customers with little history fall back to their segment's or the company's average.

**The maths is done by the engine, not by AI.** The AI helpers only turn your words into settings and explain results. They never calculate a cash figure.

---

## 5. What you can do with it

### 5.1 Move a lever and see the result instantly

The lever panel has sliders and switches for common assumptions, for example:

- Customers pay N weeks late
- Receipts come in X% lower
- EUR moves by X%
- Draw an amount on the revolver
- Defer a capex payment
- Prepay a tax payment

Each change updates the chart, the risk bars and the low point **almost immediately**. A quick estimate appears first, and the full simulation replaces it a moment later ("simulating..."). **Reset to base** clears everything.

### 5.2 Type a what-if in plain English (Scenario Simulator)

Type something like:

> What if Pacific Freight pays three weeks late and receipts come in 5% lower?

The Simulator turns this into the right levers and sets the sliders for you, so you can see exactly what it assumed. Each lever shows a "set by Simulator" mark until you touch it. It then gives a short explanation of the effect. If a name is ambiguous it asks one question.

It works offline too, with no AI key needed.

### 5.3 Ask a question (Cash Navigator)

Switch to **Ask** and try:

- "When is our lowest point?"
- "Which entity is tightest?"
- "Why is week 12 lower than Friday's forecast?" The answer is a **change waterfall**: last forecast's low point, then each cause (new items, items that settled, timing changes, FX moves), then today's low point.
- "Give me the weekly outlook." A short written brief.

Every number in an answer is a clickable **chip** that traces back to the engine's result. The AI does not make up figures.

### 5.4 Find the smallest fix (the optimiser)

If a scenario pushes risk above your comfort level, press **Find the smallest fix**. The optimiser looks for the **cheapest set of actions** that brings the risk back under the limit. Options it can use:

- Draw on the revolver (cost: interest and fees)
- Defer payments you have marked as deferrable (cost: a penalty you set)
- Delay capex
- Move cash from another entity
- Speed up receipts or break an investment

Three firm rules: it **never** defers payroll, taxes or debt repayments, every proposal is **re-checked by simulation**, and the result is only a **proposal**.

You can **Apply** the actions to the levers to see the effect, edit them, or **Send for approval**. Nothing happens in the real world until a person accepts it and the normal approval process runs.

The reverse question also works: **"How much can I invest?"** finds the largest amount you can safely put into a deposit while still meeting your risk goal.

### 5.5 Save, compare and stress test (Scenarios page)

- **Save scenario** keeps your what-if with a name and a version history.
- On the **Scenarios** page, tick up to **four** scenarios or stress tests and compare their low points and breach chances side by side.
- Built-in **stress tests**: largest customer 30 days late, top 5 customers 15 days late, receipts down 20% for 8 weeks, EUR down 10%, rates up 2%, revolver unavailable, a severe 30-day stress, and a supplier demanding prepayment. The bank can also publish its own for all clients.

---

## 6. The other screens (tabs under the chart)

| Tab | What it is for |
|---|---|
| **Studio** | The main screen described above. |
| **Flows** | Every individual movement in the forecast. Filter by layer, category or week. Add or import plan items (capex, budget), set a promised date on an invoice, or mark a bill as deferrable. |
| **Scenarios** | Saved what-ifs, stress tests, side-by-side comparison, and optimiser results. |
| **Accuracy** | How past forecasts compared with what really happened. See below. |
| **Assumptions** | Set the buffer, covenants and comfort level; review how each customer pays and override it when you know better. |
| **Data inputs** | What feeds the forecast and how fresh it is. Upload open invoices and bills as CSV, or import a budget. |

### Accuracy, in simple terms

A forecast is only useful if it is honest about how wrong it can be. This page checks past forecasts against reality:

- **Range coverage:** the share of actual balances that landed inside the likely range. The target is about **80%**. Much lower means the range is too narrow. Much higher means it is too cautious.
- **Error size and bias:** are we typically too high or too low, and by how much?
- **Why we were wrong:** timing (right amount, wrong date), amount (right date, wrong amount), missing (it happened but we did not forecast it), or unexpected (we forecast it but it did not happen).
- **Forecast Coach:** explains the main causes in plain words and suggests fixes, such as updating a customer's payment profile. Each suggestion lands in your **proposals inbox**. Nothing changes until you accept it.

---

## 7. The helpers (agents)

| Helper | Job | Can it change things? |
|---|---|---|
| **Cash Navigator** | Answers questions, explains what changed, writes the weekly outlook | No, read only |
| **Scenario Simulator** | Turns plain English into levers and explains the result | Only your scenario, never real data |
| **Liquidity Guardian** | Checks each new forecast and alerts you only when something important changes, for example new breach risk, a low point that moved a lot, or a large overdue receipt. It sends at most one bundled alert per day | Alerts and proposals only |
| **Forecast Coach** | Explains accuracy and suggests assumption changes | Proposals only; you accept them |

General rule: **the system suggests, a human decides.**

---

## 8. A five-minute walk-through you can try

1. Open **Liquidity → Forecast**. Read the four headline numbers. Where is the low point? How high is the breach chance?
2. Hover over the chart. Toggle **Paths** to see the uncertainty.
3. In the what-if box, type: *"What if Pacific Freight pays three weeks late and receipts come in 5% lower?"* Watch the sliders move and the risk bars rise. The dashed grey line is your original forecast.
4. Press **Find the smallest fix**. Read the actions and their cost. Press **Apply** to see them on the chart.
5. Press **Send for approval** to put the plan in the proposals inbox.
6. Ask: *"Why is week 12 lower than Friday's forecast?"* and read the waterfall.
7. Open **Accuracy** to see how trustworthy past forecasts were.

---

## 9. Good habits and cautions

- Treat the **expected line as the middle of a range, not a promise.** Always read the band and the breach chance with it.
- The forecast is only as good as its inputs. Keep **invoices, bills and plan items** up to date (Data inputs page).
- Set a **buffer that matches your real risk appetite** (Assumptions page). Everything on the screen is measured against it.
- A scenario is a thought experiment. It does not move any money.
- The demo uses **fictional data**.

---

## 10. Quick FAQ

**Why does the shaded band get wider over time?** The further ahead, the less certain. That is honest, not a bug.

**What does "17% chance of breach" mean?** In about 17 out of 100 simulated futures, the balance fell below the buffer that week.

**Is the AI doing the maths?** No. A deterministic engine does the maths. The AI only translates your words and explains results, and every number it quotes comes from the engine.

**What if I do not have an AI key?** The helpers still work in offline mode for the demo, with recorded and rule-based answers.

**Can this move money for me?** No. It only creates proposals. A person accepts them and the normal approval process runs.
