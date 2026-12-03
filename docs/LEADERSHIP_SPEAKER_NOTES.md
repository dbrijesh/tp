# eTreasury — Speaker Notes for Senior Leadership

**Length:** 12–14 minutes, plus questions
**Live demo:** https://etreasury-demo.eastus.cloudapp.azure.com
**Sign-ins:** client `northwind` / `treasurer1` · bank staff `platform1` at `/backoffice/login` · password `Demo!2026pass` for both

> **How to use these notes.** Each section has a time box, the click path, what to say, and one line to land. Say the **bold line** word for word, and ad-lib the rest. If time runs short, skip the sections marked *(optional)*.

---

## 0. Before you start (do this 10 minutes ahead)

- Open two browser tabs: the client portal signed in as `treasurer1`, and the Back Office signed in as `platform1`.
- In Dashboard Studio, build "Show cash by entity, top payees and exceptions due today" once and save it. If the network misbehaves on stage you can open the saved copy; it refreshes with no AI call.
- Run one Report Analyst question once ("Why did outflows change in the last 30 days?"), so the models are warm.
- Zoom the browser to 110% so the back of the room can read it.

---

## 1. Opening — why this matters (1 minute)

**Say:**
Corporate treasurers live in three places today: a bank portal for balances and payments, spreadsheets for analysis, and email for everything in between. Each hand-off costs time and creates risk.

What you're about to see is one platform that covers the whole treasury day: see the cash, move the money, stop the fraud, explain the numbers. It's built the way a bank actually has to run it: entitlements, approvals, audit and file operations come as standard, not as extras.

**Land it:** **"This isn't a mock-up. Every screen you'll see runs on real logic. Only the outside world (payment networks, core banking) is simulated."**

---

## 2. Scale of what's here (30 seconds — say it, don't show it)

| | |
|---|---|
| Screens | **150**, each with its own help article |
| Reports | **191**, each with summary and detail versions |
| File interfaces | **142** (BAI2, NACHA, ISO 20022, EBCDIC and more) |
| Batch jobs | **43** with schedules, dependencies and SLAs |
| Permissions | **953** fine-grained entitlements, plus **25** separation-of-duties rules |
| AI agents | **27** specialist agents, plus the two new analytics agents shown today |

**Land it:** **"This is the breadth of a production treasury platform, in one codebase."**

---

## 3. The treasurer's morning: dashboard, accounts and cash (2 minutes)

**Show:** Dashboard → Accounts → Cash position / Forecast

**Say:**
- The dashboard is the treasurer's command view: balances across every entity and currency, what's pending approval, and what needs attention before the cut-offs.
- Accounts and transactions come with saved views and filters, the way treasury teams actually work: by entity, by currency, by account type.
- Liquidity goes beyond reporting. It covers sweeps (zero balance, target, threshold, loan and investment), notional pooling, FX exposure, and a **13-week cash forecast** built from history with a seasonal model.

**Land it:** **"One screen answers the first question every treasurer asks: where is my cash, and will I have enough?"**

---

## 4. Moving money safely: payments and approvals (2 minutes)

**Show:** Payments → new domestic wire → submit → show it waiting for a second approver → open the payment timeline

**Say:**
- Every rail a corporate needs: book transfers, ACH (all the business and consumer types, plus tax and child support), domestic and international wires, **RTP and FedNow** instant payments, and checks.
- Every outbound message is built and validated against **ISO 20022** before it leaves. Rejections come back with the real reason codes.
- Approvals are rule-driven: by amount, rail and entity, with dual control. The person who creates a payment can never also approve it; that's enforced by the separation-of-duties rules, not by people remembering.
- The timeline explains every status in plain words, including an international payment tracker that shows each bank hop and fee.

**Land it:** **"Fast for the user, impossible to shortcut: speed and control are built into the same flow."**

---

## 5. Stopping fraud: client and bank working together (2 minutes)

**Show:** Positive pay exceptions (client) → Back Office fraud workspace (bank tab)

**Say:**
- **Positive pay:** the client decides on suspect checks and ACH debits before the cut-off, with the check image side by side.
- **Real-time fraud scoring** looks at every payment: new payee plus a large amount, unusual timing, account takeover signals. High-risk payments are held for review.
- The bank sees the same event in the Back Office fraud workspace, with a full trail: why it scored high, who looked at it, and what they decided.
- Sanctions screening and compliance review are in the same flow.

**Land it:** **"The client and the bank see the same truth, at the same time, with a full audit trail."**

---

## 6. The new part: AI that analyses, with numbers you can trust (4 minutes — the centrepiece)

### 6a. Report Analyst — ask a question, get a Brief (2 minutes)

**Show:** Assistants → Report Analyst → type *"Why did outflows change in the last 30 days?"*

**Say while it works:**
- Watch the plan appear: it picks the right data, runs the analysis and checks its own work, step by step.
- The answer is a **Brief**: a headline, the key findings, a chart of what drove the change, and suggested next questions.

**Then click any highlighted number:**
- Every number is a chip. Click it and you see exactly where it came from: which data, which filters, which period.

**This is the point to slow down:**
- **The AI never types a number.** It writes the story; the numbers come from our own calculations. If a reply contains a number the AI made up, the system rejects it and asks again.
- It can only see data the user is entitled to see. The same permission rules as the rest of the portal apply.
- Names are replaced with codes before anything leaves the bank. Account numbers, tax IDs and emails are never sent.

**Land it:** **"Most AI tools ask you to trust the answer. This one shows you the receipt for every number."**

### 6b. Dashboard Studio — describe it, watch it build (1.5 minutes)

**Show:** Assistants → Dashboard Studio → *"Show cash by entity, top payees and exceptions due today"*

**Say:**
- One sentence becomes a working dashboard. Watch the widgets appear one by one as each one's data arrives.
- It follows good chart rules: no pie charts, bars sorted, the right chart for the data. A reviewer model checks the layout before you see it.
- Save it, share it with a colleague, or open **Story mode**, which walks a board through the dashboard one point at a time.
- **Refreshing a saved dashboard costs nothing.** It re-runs the queries with no AI call, so tomorrow's numbers appear instantly and for free.

**Land it:** **"From question to board-ready dashboard in under a minute, without an analyst in the loop."**

### 6c. Cost and control (30 seconds)

**Show:** Back Office tab → AI models and usage

**Say:**
- We chose cost-effective models through one gateway, so we can switch providers with a configuration change, not a rebuild.
- Measured on this deployment, a typical answer costs **half a cent to about two and a half cents**. Every run has hard limits on calls, time and spend, plus daily budgets per user and for the whole platform.
- If the AI service is down, the agents still answer from the built-in analysis: same numbers, simpler wording.

**Land it:** **"Enterprise AI at a fraction of a cent per question, with a kill switch and a budget."**

---

## 7. Running the bank side: SAM and FileOps (1.5 minutes) *(optional if short on time)*

**Show:** Back Office → FileOps console → a file load with its stages

**Say:**
- **SAM** is the bank's admin portal: companies, users, products, class of service, and approvals for admin changes too.
- **FileOps** runs the file traffic a treasury bank depends on: 142 interfaces and 43 batch jobs. Every load has an ID, can be restarted from the stage that failed, can't be loaded twice by accident, and can be reversed where the rules allow.
- Operations staff see SLAs, missing files and a repair queue on one screen, instead of finding out from a client phone call.

**Land it:** **"The unglamorous plumbing is where banks lose money. Here it's visible, restartable and audited."**

---

## 8. Why this stands apart (1 minute)

Say these five points slowly and count them on your fingers:

1. **Complete, not a slice.** Cash, payments, fraud, liquidity, receivables, credit, reporting, files and admin, in one platform with one permission model.
2. **Control built in.** Fine-grained entitlements, separation of duties, dual approval and audit everywhere, including in the AI.
3. **AI you can audit.** Every number traces back to its source; the model never invents figures; client data is protected before anything leaves.
4. **Cheap to run, easy to change.** Cents per question, free dashboard refreshes, and the AI model can be swapped by configuration.
5. **Built to explain itself.** Plain-language errors, a help article on every screen, guided tours, and status timelines users can follow.

**Land it:** **"Other portals show you data. This one helps you act on it, and proves every step."**

---

## 9. Close and the ask (30 seconds)

**Say:**
This is a working prototype, running in the cloud today. The next step is to decide where it goes next: a pilot with a small group of clients, connecting one real system such as core banking or a payment hub, and a security review.

**Land it:** **"We can put this in front of real treasurers within a quarter. What we need from this room is a decision on the pilot."**

> Adjust the ask to whatever decision you actually want from the room.

---

## Questions you may get, with straight answers

**"Is this live with real money?"**
No. Everything outside the app (payment networks, core banking, check clearing, FX, email) is simulated, and all the data is made up. The logic inside the app is real and tested.

**"Can the AI move money or approve a payment?"**
No. The agents can read data and suggest actions. Nothing changes until a person accepts the suggestion and the normal approval flow runs. They can't submit, approve or release payments.

**"How do we know the AI's numbers are right?"**
The AI doesn't produce the numbers. They come from our own queries and calculations, and the AI only refers to them. Every number can be clicked to see its source. Automated checks reject any reply that types a number, and catch wording that contradicts the data (for example "rose" when the number fell).

**"What client data goes to the AI provider?"**
Only summaries, capped in size. In strict mode, company and payee names are replaced with codes. Account numbers, tax IDs and emails are never sent. We route only to providers that don't keep or train on the data.

**"What does it cost to run the AI?"**
Measured here: about half a cent to two and a half cents per answer. Refreshing a saved dashboard is free. There are per-run, per-user and platform-wide daily limits.

**"Are we locked into one AI vendor?"**
No. All calls go through one gateway (OpenRouter), and which model handles which job is set in a configuration file. A built-in comparison tool tests new models against a fixed set of 83 test questions before we switch.

**"How well is it tested?"**
Several hundred automated backend tests, plus front-end and browser tests, including checks that every endpoint has an access rule, that one company can never see another's data, and that every screen has help. Be candid if asked for detail: a handful of older tests that depend on the date currently fail and are being fixed. None of them are in the AI or payment approval paths.

**"What isn't done yet?"**
Large-volume load testing (the design supports it, but nobody has run ten million rows yet), stored ACH debit authorisations, real check imaging, and real connections to external systems. Bank staff can't use the new analytics agents yet, because those are scoped to one client company at a time.

---

## Backup plan if something fails on stage

- **AI is slow or down:** open the dashboard you saved beforehand. It refreshes with no AI call. Say: "This is the free refresh path. The AI is only needed to design it once."
- **The site doesn't load:** use screenshots or a local copy (`scripts\dev.ps1`, then http://localhost:5173), and keep talking through sections 8 and 9. The message matters more than the clicks.
- **A chart looks odd:** say "every chart is checked against its data before it's shown; let me ask it a different way", and rephrase the question.
