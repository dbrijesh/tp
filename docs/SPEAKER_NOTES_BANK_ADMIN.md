# Speaker notes: Bank admin portal, SAM (about 10 minutes)

Plain words. Say it, then show it. About 130 words a minute. The full menu list is in `BANK_ADMIN_MENU_GUIDE.md`. Sign in at `/backoffice/login` as `platform1`. Keep `platform2` ready for the second-person steps.

---

## 1. Opening (1 minute)

"This is the bank's side of the portal. We call it SAM. It is where bank staff look after clients, keep the system safe, and prove to auditors that the controls work.

Three ideas run through everything: no single person can change something important alone, every action is recorded, and the system warns you before a problem grows.

Everything outside the app, like the payment network and fraud tools, is simulated."

**Show:** the bank staff login, then the menu.

---

## 2. Signing in and seeing only what you should (1 minute)

"Staff sign in with a password and a one-time code. What a person sees depends on their role. A support agent, a fraud analyst, a platform admin and an auditor each get a different menu.

If someone needs more access for a case, they ask for a time-limited elevation with a reason and a case number. It ends by itself."

**Show:** access and elevation screen.

---

## 3. Onboarding and client health (1.5 minutes)

"Onboarding is the pipeline for new clients. Each application goes through business checks and sanctions screening. Staff see where each case is and what is missing.

Client health gives each company a simple score, based on things like how much they use the product and how many issues they raise. Next to it are suggestions for what to offer next. It helps a relationship manager decide who to call."

**Show:** a case in the pipeline, then the health list.

---

## 4. Configuration with two people (1.5 minutes)

"Limits, timeouts, links and policies are not hard-coded. They are settings.

A change goes through steps. One person proposes it. They submit it. A different person approves it. Then it is activated, and it can be rolled back.

The person who proposed cannot approve. Watch."

**Show:** propose a timeout change as `platform1`. Try to approve it as the same user and show it refused. Approve as `platform2`.

**Key point:** Maker and checker are different people. The system enforces it.

---

## 5. Payment operations (1.5 minutes)

"The payment hub monitor shows each payment rail: how fast the network acknowledges, how fast it completes, and whether anything is stuck.

Calendar and cut-offs: business days and cut-off times come from one place. If a client needs more time, staff can extend a cut-off by a few minutes with a reason. It is recorded and expires."

**Show:** the monitor, then a cut-off extension.

---

## 6. Change risk and fraud (2 minutes)

"This is a new safeguard. When a client's admin makes a change, the system scores how risky it looks. A new payee alone is low. A password reset, then a phone change, then a big payment in a short time is a known fraud pattern and scores high.

The score decides the friction. Low: nothing. Medium: an extra check. High: a second admin. Critical: the change is held and the bank phones the client to confirm.

When it is held, the client's payments are locked for that company until a person makes the call. Staff record the outcome. Verified: the lock is released. Denied: the change is reversed and the person is locked out. Escalated: it goes up a level.

The fraud module can also send signals in, like 'raise approvals for this company for five days'."

**Show:** the change risk queue, one held item, record a call-back outcome.

**Key point:** Rules carry their own test cases. If a rule fails its tests, the system refuses to load it.

---

## 7. Evidence for auditors (1.5 minutes)

"Auditors need proof. The evidence screen has a library of controls from FFIEC and SOC 2. Each control has checks that run every day, such as 'no staff account without an owner' or 'the audit log chain is intact'.

If a check fails, an exception opens. It closes when the check passes again.

The audit log is a chain, and each day it is sealed. Staff can build an evidence pack: a ZIP of reports with a manifest and a signature. Anyone can verify it afterwards to see nothing was changed.

Auditors only get access while an engagement is open for them, and only for its dates."

**Show:** run the checks, build a pack, press Verify.

---

## 8. Copilot plans (1 minute)

"The copilot helps with changes. Type 'extend the ACH cut-off by 30 minutes'. It drafts a plan with steps and a risk score.

It never acts on its own. A person approves the plan, and then each step still goes to its own second person."

**Show:** draft a plan, approve it, point out that the steps still wait.

---

## 9. Close (0.5 minute)

"To sum up: every change needs two people, every action is recorded, risky changes are caught and paused, and the evidence for auditors builds itself.

Questions?"

---

## Likely questions

- **Is the AI making decisions?** No. Agents read and propose. People approve.
- **Can someone edit the audit log?** No. The database refuses updates and deletes, and the chain is sealed daily.
- **What if a rule is wrong?** Rules have test cases. A rule that fails them does not load.
- **Does it use real systems?** No. Payment networks, fraud, KYB and sanctions are simulated.

## Timing check

| Part | Minutes |
|---|---|
| Opening | 1 |
| Access | 1 |
| Onboarding and health | 1.5 |
| Configuration | 1.5 |
| Payment operations | 1.5 |
| Change risk and fraud | 2 |
| Evidence | 1.5 |
| Copilot plans | 1 |
| Close | 0.5 |
| **Total** | **11.5** |

If you run long, trim onboarding and payment operations.
