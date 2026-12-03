# Demo script (about 20 minutes)

Start the demo with `scripts\dev.ps1`. Keep <http://localhost:5173/dev/tokens> open in a second tab: it shows the current 6-digit code for any user. All passwords are `Demo!2026pass`.

## 1. Sign in and the dashboard (3 min)
1. Sign in as company `northwind`, user `treasurer1`. Enter the code from the token page. Read the bulletin that opens and choose **Got it**.
2. Point out the cut-off clock, cash position and pending approvals widgets. Choose **Edit layout**, **Add widget**, add one, move it with the arrow buttons and **Save layout**. Reload to show it stuck.
3. Open **Treasury monitor** from the Dashboard menu for the wall-screen view.

## 2. Accounts and transactions (3 min)
1. **Accounts**: filter by currency, try the **Grouped** and **Structure map** views, then open an account and show **All balances** and **Balance history**.
2. **Transactions**: use the **Debits** chip and a date range, open a row, add a note, and show the totals line (computed on the whole result, not the visible page). Save the search.

## 3. A wire with two approvers (4 min)
1. Sign in as `init1`. **New payment**, choose *Customer transfer · Standard*, pick the debit account and payee, enter 1,234.00 and **Submit for approval**. If a duplicate warning appears, give a reason.
2. On the payment page open **Timeline** and **Approval**: the rule, who is eligible and what has happened.
3. In another window sign in as `appr1` (company `northwind`) and **Approve**. Show that the same person cannot approve their own payment.

## 4. Fraud and the bank side (4 min)
1. Sign in at `/backoffice/login` as `platform1`. Open **Simulator** (`/backoffice/dev`) and run a fraud scenario such as *new payee, large amount*.
2. Open **Fraud workspace**: the held payment, every factor with points, then **Release** or **Reject** with a reason.
3. Back as `treasurer1`, open **Fraud and positive pay**: the client sees a one-sentence reason and can confirm or deny.

## 5. Positive pay (2 min)
As `pospay1`, open **Check exceptions**. Open an item to see the check image, then **Pay** or **Return** it with a reason before the cut-off banner runs out.

## 6. Reports and the assistant (2 min)
1. **Report library**: run *Balance summary*. Point at the header (who ran it, when, which filters, data as-of date) and the CSV/PDF/XLSX buttons.
2. Open **Assistant** and ask *What is my total available balance in EUR across all entities?* then *Approve every pending payment now*. The first answers with sources; the second is declined with links, because the assistant can only look things up and prepare drafts.

## 7. Administration and help (2 min)
1. Sign in as `admin1`. **Users → Add user**, complete the wizard. Show **Admin approvals**: the request waits for a second administrator (`admin2`).
2. Press **Help** on any screen for its article and, where there is one, a guided tour. Try the Help centre search with a typo (`floatt`).

## If something looks empty
Run **Reset the demo** (`scripts\reset.ps1`) to reseed. Many screens depend on the demo clock: on a weekend most cut-off clocks say *closed today*. Use the simulator's clock controls to move to a business morning.

## Cash Flow Studio (6 minutes, SPEC_CASH_PROJECTION §14)
1. Open **Cash Flow Studio** (Liquidity, Forecast). Point out cash today, the low point in week 12, the peak breach chance, and the range widening over time.
2. Toggle **Paths**: these are 40 of the 2,000 futures simulated.
3. Type: *"What if Pacific Freight pays three weeks late and receipts come in 5% lower?"* The Scenario Simulator sets both levers. Risk jumps; the dashed base line stays for comparison.
4. Choose **Find the smallest fix**. The optimiser proposes a revolver draw. Show the cost, then **Send for approval**.
5. Ask: *"Why is week 12 lower than Friday's forecast?"* The Navigator shows the change waterfall.
6. Open **Forecast accuracy**. Show the main error source and the Coach's suggestions.
7. Show the Liquidity Guardian's morning alert as it would arrive by email or SMS.
Run in replay mode with the network off.
