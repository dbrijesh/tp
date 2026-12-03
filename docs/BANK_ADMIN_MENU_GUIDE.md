# Bank admin portal: what each menu item does

Sign in at `/backoffice/login` with a bank staff login. You only see the menu items your role allows. Each entry below says what the screen is for and how to use it.

## Home

### Overview
*Where:* `/backoffice`

**What it does:** Your starting page. It shows the work waiting for you and whether the platform is healthy.

**How to use it:**
1. Look at the queue counts, open the one that is largest, then use the search box to jump to any client, user or payment.

## Clients

### Clients
*Where:* `/backoffice/clients`

**What it does:** The list of every client company, with a full profile for each one: services, users, accounts and recent activity.

**How to use it:**
1. Search for a company, open it, and review its services and users.
2. Use the actions on the profile to make a change (it may need a second person to approve).

### Maker-checker
*Where:* `/backoffice/changes`

**What it does:** The list of changes one staff member proposed that a second person must approve before they take effect.

**How to use it:**
1. Open a pending change, read what would change, then approve it or reject it with a reason.
2. You cannot approve your own change.

### Onboard a client
*Where:* `/backoffice/clients/onboard`

**What it does:** A guided form to add a new client company to the bank.

**How to use it:**
1. Fill in the company details, add its owners and signers, run the checks, and submit it for approval.

## Payment operations

### Operations queues
*Where:* `/backoffice/ops`

**What it does:** The payments that need a bank person to act, such as repairs, releases and returns.

**How to use it:**
1. Pick a queue, open a payment, read why it is waiting, and release, repair or return it.

### Hub monitor
*Where:* `/backoffice/hub`

**What it does:** Live health of the payment network: how fast each payment type is acknowledged and completed, and how many are in flight or rejected.

**How to use it:**
1. Check the rail table for high reject rates or slow times.
2. Open the Operations queues if a rail looks stuck.

### Positive pay ops
*Where:* `/backoffice/pospay`

**What it does:** Checks and ACH items that clients must decide to pay or return, and the bank's work on them.

**How to use it:**
1. Review items waiting for a decision, chase the client where needed, and record the outcome.

## Fraud and compliance

### Fraud workspace
*Where:* `/backoffice/fraud`

**What it does:** Payments held for fraud review, the open fraud cases and the rules that hold payments.

**How to use it:**
1. Open a held payment, review the risk reasons, then release it, return it or open a case.
2. Rule changes need a second person.

### Sanctions
*Where:* `/backoffice/sanctions`

**What it does:** Possible matches between payments or parties and sanctions lists.

**How to use it:**
1. Open each match, compare the names and details, then mark it a true match or a false alarm and record why.

### Watch lists
*Where:* `/backoffice/watchlists`

**What it does:** The lists the bank screens against, and the entries on them.

**How to use it:**
1. Add or retire entries, check when each list was last updated, and see which payments matched.

## Service

### Specialist workspace
*Where:* `/backoffice/crm`

**What it does:** Cases that come from client messages and service requests.

**How to use it:**
1. Pick up a case, reply to the client, update its status and close it when done.

### Bulletins
*Where:* `/backoffice/bulletins`

**What it does:** Announcements shown to clients, such as planned downtime or a holiday cut-off change.

**How to use it:**
1. Write a short message, choose who sees it and when, and publish it.
2. Retire it when it is no longer true.

### Help and Academy
*Where:* `/backoffice/content`

**What it does:** The help articles and training lessons that clients and staff read.

**How to use it:**
1. Pick an article or lesson, edit the text, and publish it.

## Bank administration

### SAM home
*Where:* `/backoffice/sam`

**What it does:** The bank admin home page: today's payment volumes, files, positive pay and open cases in one place.

**How to use it:**
1. Scan the tiles for anything red or unusual and click through to the screen that owns it.

### Products and classes
*Where:* `/backoffice/sam/catalogue`

**What it does:** Products, classes of service, holding companies, pending changes and the unmask log.

**How to use it:**
1. Pick a tab.
2. Open the list you need.
3. Approve or decline a pending change if you are the checker.

### Transaction types
*Where:* `/backoffice/sam/txn-types`

**What it does:** How host transaction codes map to a type, a BAI2 code and groups.

**How to use it:**
1. Search for a host code or filter by group.
2. Add a code or change one. Each change needs two approvers.
3. Approve it under Products and classes of service, Pending changes.

### Personnel
*Where:* `/backoffice/sam/personnel`

**What it does:** Bank staff, approval limits, leavers and who looks after which customers.

**How to use it:**
1. Search by name or filter by team.
2. Pick a person to see their customers and limits.
3. Send a limit change for approval, or end access for someone who has left.

### System settings
*Where:* `/backoffice/sam/system`

**What it does:** Global settings, the version of the software, and cache control.

**How to use it:**
1. Find a setting, change it, and give a reason.
2. Clear a cache only when asked to.

### Account research
*Where:* `/backoffice/sam/trace`

**What it does:** Follow one payment from the portal to the files it travelled in.

**How to use it:**
1. Enter a reference, trace number or UETR.
2. Type why you are looking; this is recorded.
3. Read the timeline.

### Staff access reviews
*Where:* `/backoffice/sam/reviews`

**What it does:** A periodic check that every bank staff member still needs the access they have.

**How to use it:**
1. Open a review, then keep or remove each person's access and finish the review.

### Break-glass
*Where:* `/backoffice/sam/emergency`

**What it does:** Temporary extra rights that need a second administrator and end after two hours.

**How to use it:**
1. Review the request and its reason.
2. A different administrator approves or declines.
3. End the access early when the work is done.

### Agent oversight
*Where:* `/backoffice/sam/agents`

**What it does:** Controls for the AI assistants: which are on, and how much each is used.

**How to use it:**
1. Switch an assistant on or off, and look at its use before deciding.

### Customer 360
*Where:* `/backoffice/sam/customer-360`

**What it does:** Find a company, user, account, payment or case in one box and see what happened for that company.

**How to use it:**
1. Type a name, reference, UETR, trace number, user ID or the last four digits of an account.
2. Pick a result to open the company timeline.
3. Use the tabs to look at one kind of event at a time.

### Policies
*Where:* `/backoffice/sam/policies`

**What it does:** Rules for approvals, risky sessions and admin changes, with versions and test cases.

**How to use it:**
1. Pick a policy and a version.
2. Run the tests. A version cannot go live until they pass.
3. Replay the last 90 days of payments to see what would change, then make the version live.

### Audit chain
*Where:* `/backoffice/sam/audit-chain`

**What it does:** Check that no audit entry has been changed, and seal the chain up to now.

**How to use it:**
1. Choose Check the chain.
2. If it is broken, the screen names the first entry that does not match.
3. Choose Seal now to fix everything written so far.

### Model governance
*Where:* `/backoffice/sam/model-governance`

**What it does:** Every score and decision helper, with its owner, purpose, inputs and validation date.

**How to use it:**
1. Review the inventory.
2. Open a scorer to see which facts add to the score.
3. Check the validation date before relying on a score.

### Onboarding
*Where:* `/backoffice/sam/onboarding`

**What it does:** Applications from the web and from the bank, moving through KYB checks, documents, agreements and setup.

**How to use it:**
1. Pick a case to see what blocks the next stage.
2. Run the KYB checks, review documents and send agreements.
3. A second person activates the company when every stage is done or waived with a reason.

### Client health
*Where:* `/backoffice/sam/client-health`

**What it does:** How healthy each company is, why it moved, and which products suit it next.

**How to use it:**
1. Look at the companies that moved most.
2. Pick one to see adoption, product use, fraud risk and attrition risk, each with reasons.
3. Accept or dismiss a suggested product. Dismissing needs a short reason.

### Hierarchy
*Where:* `/backoffice/sam/hierarchy`

**What it does:** Holdings, subsidiaries and locations, what each inherits, and moves and closures with a preview.

**How to use it:**
1. Pick a node to see its settings and where each comes from.
2. Preview a move or a closure to see who and what it touches.
3. A second person approves it, then it runs and issues a certificate.

### Live sessions
*Where:* `/backoffice/sam/sessions`

**What it does:** Every live client session with device, place, behaviour and bot scores, and ways to end one or many.

**How to use it:**
1. Sort by risk and pick a session.
2. Read why it scores that way and what the policy did.
3. End the session, or preview a bulk end. More than 50 sessions needs a second person.

### Calendar and cut-offs
*Where:* `/backoffice/sam/calendar`

**What it does:** See every cut-off live, hold one open, propose a closure or cut-off change with its impact report, and load holidays as drafts.

**How to use it:**
1. Read the countdown for each window.
2. Show what a change moves before you save it.
3. A second person approves, then release it. Clients are told if you choose.

### Flow monitor
*Where:* `/backoffice/sam/flow`

**What it does:** Where every payment is, what is stuck, which cut-offs are at risk, runbook steps waiting for you, incidents and partner health.

**How to use it:**
1. Click a hop to see the items waiting there.
2. Accept or dismiss a candidate incident.
3. Run or decline each proposed runbook step.

### Pricing studio
*Where:* `/backoffice/sam/pricing`

**What it does:** Edit plan price lists and product lifecycle, simulate what a fee change does to revenue, and see usage by metric.

**How to use it:**
1. Copy a plan to the editor and change it.
2. Simulate revenue before you save.
3. A second person approves and activates it.

### Campaigns
*Where:* `/backoffice/sam/campaigns`

**What it does:** Write notices, offers and nudges, preview who they reach, send them for compliance review and watch results. Pause one campaign or all marketing.

**How to use it:**
1. Write the campaign and preview the audience.
2. Send it for compliance review.
3. Watch the results and pause it if needed.

### Bank dashboards
*Where:* `/backoffice/sam/dashboards`

**What it does:** Five dashboards on adoption, payment volumes, fee revenue, exceptions and returns, for your own clients. Each shows when it was read and where the numbers come from.

**How to use it:**
1. Pick a dashboard.
2. Read the tiles; the as-of time is above them.

### SQL sandbox
*Where:* `/backoffice/sam/sandbox`

**What it does:** Run read-only SQL on masked views of your own clients. Every query is recorded. Accounts, payments and users need a reason.

**How to use it:**
1. Pick a view from the list.
2. Write the query and, if asked, a reason.
3. Run it. Results are masked and capped.

### Feature flags
*Where:* `/backoffice/sam/flags`

**What it does:** Turn features on for some clients first, then more. Each flag has an owner and an expiry date, and one action turns it off for everyone.

**How to use it:**
1. Pick a flag.
2. Start a rollout, or turn the flag off.
3. Watch the rollout move on or pause itself.

### Change governance
*Where:* `/backoffice/sam/governance`

**What it does:** Compare two versions of any setting, put an earlier one back, and move a signed change set between environments.

**How to use it:**
1. Pick a setting and compare its versions.
2. Roll it back, or export it.
3. A second person approves a high-risk rollback.

### Parameters
*Where:* `/backoffice/sam/parameters`

**What it does:** Sign-in policy, billing, payment limits, contact details and links. Each change is reviewed by a second person and keeps its history.

**How to use it:**
1. Choose the setting and enter the new value.
2. A second person approves it.
3. Open the history to see every version.

### Data map
*Where:* `/backoffice/sam/data-map`

**What it does:** What data the bank holds, how long it is kept, what is on legal hold, and the retention runs with their certificates of destruction.

**How to use it:**
1. Read the data classes and their rules.
2. Place or release a hold.
3. Run a dry run, then ask for a real run.

### Privacy requests
*Where:* `/backoffice/sam/privacy`

**What it does:** Access, correction and deletion requests, from intake to closure, each with a deadline for its jurisdiction.

**How to use it:**
1. Open the request and confirm who is asking.
2. Find the data and check what must be kept.
3. Carry it out, write the reply and close it.

### Change risk
*Where:* `/backoffice/sam/change-risk`

**What it does:** Admin changes that look unusual, the payments held because of them and the calls still to make.

**How to use it:**
1. Open a held change and read why it was scored.
2. Call the client on the number on file.
3. Record what they said to release or reverse the change.

### Evidence
*Where:* `/backoffice/sam/evidence`

**What it does:** Controls, the checks that watch them, audit seals and evidence packs for auditors.

**How to use it:**
1. Run the checks and read any exception.
2. Choose a framework and a period.
3. Build the pack, then download or verify it.

### Copilot plans
*Where:* `/backoffice/sam/copilot-plans`

**What it does:** Plans the copilot drafts for changes. A person approves the plan and each step still goes to its own checker.

**How to use it:**
1. Say what you want changed.
2. Read the steps and the risk.
3. Approve or reject the plan.

### Fraud locks
*Where:* `/backoffice/sam/fraud-locks`

**What it does:** Place and release locks that stop a user, a company or one permission from moving money. A lock names a case and ends by itself.

**How to use it:**
1. Name the case and the reason.
2. Choose how long it lasts.
3. Release it early when the customer is verified.

### Alert definitions
*Where:* `/backoffice/sam/alerts`

**What it does:** Edit which events raise an alert, who hears about it and how, see what a change would have sent in the last 30 days, and watch delivery.

**How to use it:**
1. Copy an alert to the editor and change it.
2. Preview the last 30 days before you save.
3. A second person approves and activates it.

### Support desk
*Where:* `/backoffice/sam/support`

**What it does:** Ask why a client user cannot do something, explore rights on any day, export a signed access review and work one queue.

**How to use it:**
1. Type the question and the company code, then Ask.
2. Read each check as passed or failed.
3. Draft the smallest change for the client's administrators. It never applies by itself.

### Admin copilot
*Where:* `/backoffice/sam/copilot`

**What it does:** Ask in plain words. The copilot searches, explains and summarises with your own rights and shows its evidence.

**How to use it:**
1. Press Ctrl or Cmd and K on any screen, or use Ask in the header.
2. Open the evidence links to check the answer.
3. Tell it whether the answer was useful so the log stays honest.

### Sign-in methods
*Where:* `/backoffice/sam/identity`

**What it does:** Passkey and phone adoption, hardware token sunset, self-service recovery attempts and sign-in decisions.

**How to use it:**
1. Check how many users have a passkey.
2. Set the date new hardware tokens stop.
3. Open a failed recovery to see which check failed.

### Staff access
*Where:* `/backoffice/sam/access`

**What it does:** Certify or remove staff access the nightly scan flagged, and manage temporary elevated roles.

**How to use it:**
1. Run the scan or wait for the nightly run.
2. Keep or remove each line. You cannot decide on your own access.
3. Request an elevated role with a reason and case number. Long ones need a second person.

## File operations

### FileOps console
*Where:* `/backoffice/fileops`

**What it does:** The place to watch files moving in and out of the bank: what is due today, what ran, and what was rejected.

**How to use it:**
1. Check files that are late or missing, open a run to see its rejected records, and restart or reverse a load if you are allowed to.

### File workflows
*Where:* `/backoffice/fileops/workflows`

**What it does:** Set up and schedule file processing: connections to servers and mailboxes, workflows, changes waiting and run history.

**How to use it:**
1. Open Connections to add an SFTP, FTP or TIBCO mailbox and test it.
2. Choose New workflow to build one from a template.
3. Changes to live workflows need a second person to approve.

### File testing
*Where:* `/backoffice/fileops/testing`

**What it does:** Check a partner's file without loading it, or make a test file for a partner to try.

**How to use it:**
1. Choose an interface, then a file to check.
2. The result lists each rejected record and what is wrong.
3. Nothing is loaded or sent.

### Special report delivery
*Where:* `/backoffice/fileops/special-reports`

**What it does:** See which special reports arrived today, fix pages that could not be matched to a client, and enrol clients.

**How to use it:**
1. Late shows a daily report that has not arrived by its cut-off.
2. Pages to fix lists pages with no matching client.
3. Enrol a client to let them see a report.

### Purge and legal holds
*Where:* `/backoffice/fileops/purge`

**What it does:** See what each purge job removes, run it, and place legal holds that keep a client's data.

**How to use it:**
1. Choose Dry run to count what would go without removing it.
2. Running for real needs the approver right.
3. A different person must release a hold.

## Assistants and reports

### Assistants
*Where:* `/backoffice/agents`

**What it does:** Ask an assistant in plain words. It reads your data and suggests; it never acts on its own.

**How to use it:**
1. Pick an assistant.
2. Type your question and choose Ask.
3. Check the sources shown under the answer.
4. Open Assistant proposals to act on a suggestion.

### Proposals
*Where:* `/backoffice/agents/proposals`

**What it does:** Suggestions made by AI assistants. Nothing happens until a person accepts one.

**How to use it:**
1. Open a proposal, read the evidence, then accept or reject it.
2. Accepting starts the normal approval steps.

### Report catalogue
*Where:* `/backoffice/reports`

**What it does:** Find any report, choose Summary or Detail, set the period and run it.

**How to use it:**
1. Search or pick a category.
2. Choose a report.
3. Choose Summary or Detail and a period.
4. Choose Run.

## Platform

### Configuration
*Where:* `/backoffice/config`

**What it does:** Cut-off times, holiday calendars, fees and reference data.

**How to use it:**
1. Open the area, propose a change, and have a second person approve it.
2. Changes can be rolled back.

### Client liquidity risk
*Where:* `/backoffice/cash-risk`

**What it does:** Clients who share their cash projection, ranked by breach risk. Totals only.

**How to use it:**
1. Sort by peak breach chance.
2. Contact clients near their buffer.
3. Publish a stress test for every client.

### System health
*Where:* `/backoffice/health`

**What it does:** Whether background jobs, queues and links to other systems are running well.

**How to use it:**
1. Look for red or amber items and open them for the last error and when it started.

### AI models and usage
*Where:* `/backoffice/ai`

**What it does:** See which AI models answer, what they cost and how runs ended.

**How to use it:**
1. Check the mode and models.
2. Review spend by day.
3. Raise limits in configuration if needed.

### Global audit
*Where:* `/backoffice/audit`

**What it does:** A search across every recorded action by clients and staff.

**How to use it:**
1. Filter by person, company, action or date.
2. Open a row to see what changed and why.

### Simulator
*Where:* `/backoffice/dev`

**What it does:** Demo-only controls to trigger test scenarios and move the clock.

**How to use it:**
1. Pick a scenario, run it, and watch the result in the screens it affects.
2. Not for use with real data.
