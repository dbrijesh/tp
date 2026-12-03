"""Help articles (one per screen, plus FAQs and glossary), Academy courses, lessons, quizzes and release notes (SPEC 11)."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.core import registries as R
from app.core.screens import SCREENS
from app.core.types import uuid7
from app.models.comms import Course, HelpArticle, Lesson, Quiz, ReleaseNote

VIDEO = "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4"  # placeholder; configurable per lesson in Back Office

TERMS = [
    ("Float", "Float is money you have been credited for a deposit that the bank has not yet collected from the paying bank. **1-day float** becomes available the next business day; **2+ day float** takes longer. Float is part of your ledger balance but not your available balance until it clears."),
    ("Collected balance", "The part of your ledger balance made of funds the bank has actually received. Ledger minus float equals collected balance."),
    ("Value date", "The date a payment takes effect: when the money moves on the books of the banks involved. It can differ from the date you created or approved the payment."),
    ("Cut-off time", "The latest time on a business day by which an instruction must be approved to go out that day. After it, the payment is sent on the next business day."),
    ("Positive pay", "A fraud control for checks. You tell the bank which checks you issued; any check that does not match arrives as an exception for you to pay or return before the decision cut-off."),
    ("Same-day ACH", "An ACH entry that settles the same business day when it is sent before the same-day cut-off. A higher fee applies and there is a per-item limit."),
    ("Stale-dated check", "A check presented long after its issue date, usually more than 180 days. Banks may refuse to pay it."),
]

FAQS = [
    ("How do I reset my password?", "Choose **Forgot password** on the sign-in page, enter your company ID and user ID, and follow the link we send. If you have lost your authenticator, ask your administrator to reset your second factor.", ["login", "forgot-password"]),
    ("Why is my payment waiting for approval?", "Your company's approval rules decide how many approvers are needed. Open the payment to see who has approved and who is still needed.", ["payment-detail", "approvals"]),
    ("What does ON HOLD mean?", "The payment is paused. The reason is shown on the payment: for funds (it sends when funds arrive), for a payee change cool-off, or for a security or compliance review.", ["payment-detail", "positive-pay"]),
    ("What is the cut-off time?", "Each payment type has a daily cut-off in Eastern Time. A payment approved after it is sent on the next business day. The cut-off clock on the dashboard shows the time left.", ["dashboard", "payment-new"]),
    ("Why can I not see an account?", "Access is granted per account. Ask your administrator to add the account to your entitlements.", ["accounts", "admin-matrix"]),
    ("How long are statements kept?", "Seven years. Select several and download them as a ZIP.", ["statements"]),
    ("What happens if I do not decide a positive pay exception?", "After the decision cut-off your company's default applies (usually return). The decision is recorded as made by the system.", ["pp-exceptions"]),
    ("How do I stop a check?", "Open **Stop payments**, enter the check number or range, choose how long, and confirm the fee.", ["stop-payments"]),
    ("Can I export to QuickBooks?", "Yes. In the Export centre choose QuickBooks (QBO or IIF) for a date range and accounts.", ["export-centre"]),
    ("What is a cool-off?", "After a payee's bank details change, payments to that payee are held for a period (default 24 hours) to protect you from fraud.", ["payee-detail"]),
    ("How do I change my alert delivery?", "Open **Alert subscriptions**, pick the alert and tick the channels you want. Critical security alerts cannot be switched off.", ["alert-subscriptions"]),
    ("What is the difference between ledger and available balance?", "Ledger is everything posted. Available is what you can spend now: ledger minus float and holds.", ["accounts", "account-detail"]),
    ("How do I add a user?", "Administrators use **Add user**. A second administrator approves the new user before they can sign in.", ["admin-users", "admin-user-wizard"]),
    ("Why did my file upload fail?", "Open the file in **Files** to see row-level errors with the exact field and how to fix it.", ["files", "payment-import"]),
    ("Who can see my data at the bank?", "Bank staff see only what they need. Support can view as your user only with a recorded, read-only session and you are alerted.", ["admin-audit"]),
]

COURSES = [
    ("getting-started", "Getting started", "A tour of the portal for every user.", "all", ["Signing in and your second factor", "Finding your way around", "Dashboards and widgets", "Your alerts", "Getting help"]),
    ("administrators", "Administrators", "Users, roles, limits and approvals.", "Company Administrator", ["Adding users safely", "Roles and entitlements", "Limits that protect you", "Approval rules", "Reviewing access"]),
    ("payments", "Payments", "Create, approve and track payments on every rail.", "Payment Initiator", ["Choosing the right payment type", "Wires step by step", "ACH and same-day ACH", "Templates and imports", "When a payment is returned"]),
    ("positive-pay", "Positive pay", "Stop check and ACH fraud.", "Positive Pay Decisioner", ["Why positive pay", "Sending issue files", "Deciding exceptions before the cut-off", "ACH filters", "Reports and history"]),
    ("liquidity", "Liquidity", "Know your cash and move it well.", "Treasury Manager", ["Reading the cash position", "How sweeps work", "Building a forecast", "FX basics", "Pooling and investments"]),
    ("fraud-awareness", "Fraud awareness", "Spot and stop the common scams.", "all", ["Business email compromise", "Changed bank details", "Account takeover", "Check fraud", "What to do if you suspect fraud"]),
    ("reporting", "Reporting", "Statements, reports and exports.", "all", ["Statements and documents", "The report library", "Building a report", "Scheduling reports", "Exporting to your ERP"]),
]
KINDS = ["video", "walkthrough", "article", "video", "article"]
TOUR_FOR = {"getting-started": "tour-dashboard", "payments": "tour-payment-new", "positive-pay": "tour-pp-exceptions"}

QUIZ = {
    "getting-started": [("What do you need to sign in?", ["Company ID, user ID, password and a second factor", "Only a password", "Your email address", "A phone call"], 0, "Sign-in needs company ID, user ID, password and a second factor."),
                        ("Can critical security alerts be switched off?", ["Yes by any user", "No", "Only on weekends", "Only by the bank"], 1, "They are always on."), ("Where do you find the cut-off clock?", ["Dashboard widget", "Statements", "Report builder", "Bulletins"], 0, "The cut-off clock widget."),
                        ("What should you do on a device you do not trust?", ["Tick Remember this device", "Do not remember it", "Share your code", "Email your password"], 1, "Only remember trusted devices."), ("How do you get contextual help?", ["Open the help panel on the screen", "Call the bank", "Restart", "It is not available"], 0, "Each screen has a help panel.")],
    "administrators": [("How are new users approved?", ["A second administrator approves", "Automatically", "By the bank only", "By the user"], 0, "Dual control."), ("Where are payment limits set?", ["Limits", "Statements", "Alerts", "Bulletins"], 0, "Under Limits."),
                       ("What does an approval rule define?", ["How many approvers and who", "The payee name", "The bank fee", "The cut-off"], 0, "Approvers and conditions."), ("How often should access be reviewed?", ["Periodically with an entitlement review", "Never", "Only when someone leaves", "Daily"], 0, "Regular reviews."),
                       ("Who can see the audit log?", ["Users with the audit permission", "Everyone", "Nobody", "Only the bank"], 0, "Permission controlled.")],
    "payments": [("What decides the fields on the New payment form?", ["The payment type", "The browser", "The time", "The currency symbol"], 0, "Type."), ("What happens when you submit after the cut-off?", ["It is sent next business day", "It is lost", "It is sent immediately", "It is rejected"], 0, "Next business day."),
                 ("What does ON HOLD for funds mean?", ["It sends when funds arrive", "It is cancelled", "It needs a new approver", "It is a fraud case"], 0, "Held for funds."), ("How do you fix a file row error?", ["Use the row editor with the field and hint", "Delete the file", "Call the bank", "Ignore it"], 0, "Fix inline."),
                 ("Which code means insufficient funds on an ACH return?", ["R01", "R02", "R03", "R10"], 0, "R01.")],
    "positive-pay": [("When must you decide an exception?", ["Before the decision cut-off", "Any time", "Next month", "Never"], 0, "Before cut-off."), ("What happens if you do not decide?", ["The default decision applies", "The item is paid twice", "The account closes", "Nothing"], 0, "Default applies."),
                     ("What does an ACH filter do?", ["Blocks or allows debits by originator", "Encrypts files", "Sends alerts", "Posts fees"], 0, "Originator control."), ("Which file tells the bank what you issued?", ["The issue file", "The statement", "The bulletin", "The NACHA return"], 0, "Issue file."),
                     ("A check with a different amount shows which reason?", ["Amount mismatch", "No issue", "Stale", "Void"], 0, "Amount mismatch.")],
    "liquidity": [("What is projected closing?", ["Opening plus expected receipts minus disbursements plus adjustments", "Yesterday's ledger", "Statement balance", "The limit"], 0, "The worksheet formula."), ("What does a ZBA sweep do?", ["Moves the balance to the master to leave zero", "Opens an account", "Pays a loan", "Books FX"], 0, "Zero balance."),
                  ("When do sweeps run?", ["End of day batch", "Every second", "Monthly", "Never"], 0, "End of day."), ("What model is used in the forecast baseline?", ["Exponential smoothing", "A guess", "Last week only", "Random"], 0, "Holt-Winters."),
                  ("Is notional pooling a movement of money?", ["No, it is a reporting view", "Yes always", "Only for loans", "Only for FX"], 0, "Reporting only.")],
    "fraud-awareness": [("A vendor emails new bank details. What do you do?", ["Verify by calling a known number", "Update at once", "Reply with your password", "Ignore all vendors"], 0, "Call back on a known number."), ("What is a cool-off?", ["A hold after bank details change", "A discount", "A report", "A cut-off"], 0, "Protective hold."),
                        ("Which is a sign of account takeover?", ["Sign-in from a new device then a rushed large wire", "A normal payroll", "A statement download", "A password change by you"], 0, "New device plus urgency."), ("What do you do if an unrecognised ACH debit appears?", ["Return it as unauthorised and report it", "Pay it", "Wait a month", "Delete it"], 0, "Return and report."),
                        ("How quickly should you report suspected fraud?", ["Immediately", "Next quarter", "When convenient", "Never"], 0, "Immediately.")],
    "reporting": [("How long are statements kept?", ["Seven years", "One year", "30 days", "One week"], 0, "Seven years."), ("Are scheduled reports sent as attachments?", ["No, as secure links", "Yes always", "Only PDF", "Only CSV"], 1 - 1, "Secure links, never attachments."),
                  ("How long can you download an export?", ["7 days", "1 hour", "Forever", "1 day"], 0, "Seven days."), ("Which format imports into QuickBooks?", ["QBO or IIF", "MT940", "NACHA", "pain.001"], 0, "QBO or IIF."), ("What does every report show?", ["Generated time, filters, as-of date and user", "Only a title", "Nothing", "The bank's profit"], 0, "Header details.")],
}

RELEASES = [
    ("6.15", "2026-06-12", "Faster payment centre, new ACH filters.", [{"screen_id": "ach-filters", "title": "ACH filters"}]),
    ("6.16", "2026-08-14", "Cash forecast, receivables matching and virtual cards.", [{"screen_id": "forecast", "title": "13-week forecast"}, {"screen_id": "receivables-matching", "title": "Receivables matching"}, {"screen_id": "virtual-card", "title": "Virtual cards"}]),
    ("6.17", "2026-09-22", "Report builder, export formats, Academy certificates and an AI assistant preview.", [{"screen_id": "report-builder", "title": "Report builder"}, {"screen_id": "export-centre", "title": "More export formats"}, {"screen_id": "academy", "title": "Certificates"}, {"screen_id": "assistant", "title": "AI assistant"}]),
]


def _article_body(title: str, summary: str, steps: list[str], area: str) -> str:
    st = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    return f"# {title}\n\n{summary}\n\n## How to use it\n\n{st}\n\n## Good to know\n\n- Anything that moves money may need approval under your company's rules.\n- Your access depends on your entitlements; ask your administrator if something is missing.\n- Area: {area}.\n"


def seed_help(s: Session) -> dict:
    n = 0
    for sid, title, _path, area, summary, steps in SCREENS:
        s.add(HelpArticle(id=uuid7(), slug=f"screen-{sid}", title=title, body_md=_article_body(title, summary, steps, area), screen_ids=[sid], version_from="6.15", status="published", kind="article"))
        n += 1
    for i, (q, a, scr) in enumerate(FAQS, 1):
        s.add(HelpArticle(id=uuid7(), slug=f"faq-{i:02d}", title=q, body_md=a, screen_ids=scr, version_from="6.15", status="published", kind="faq"))
        n += 1
    for code, (grp, desc, dc) in R.BAI2_CODES.items():
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-bai-{code}", title=f"BAI2 {code}: {desc}", body_md=f"BAI2 type code **{code}** ({'credit' if dc == 'C' else 'debit'}), group *{grp}*. {desc}.", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    for key, label, code, desc in R.BALANCE_TYPES:
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-balance-{key.replace('_', '-')}", title=f"{label}", body_md=f"**{label}** (BAI2 balance code {code}). {desc}", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    for term, text in TERMS:
        s.add(HelpArticle(id=uuid7(), slug="glossary-" + re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-"), title=term, body_md=text, screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    for code, desc in R.SEC_CODES:
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-sec-{code.lower().replace('+', 'plus')}", title=f"SEC code {code}", body_md=f"**{code}**: {desc}. The Standard Entry Class code tells the receiving bank what type of ACH entry this is.", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    from app.seed import ref_data as D

    for code, desc in D.ISO_REASONS.items():
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-iso-{code.lower()}", title=f"ISO reason {code}: {desc}", body_md=f"ISO 20022 external status reason **{code}**: {desc}.", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    for code, desc in D.ACH_RETURNS.items():
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-return-{code.lower()}", title=f"ACH return {code}: {desc}", body_md=f"NACHA return reason code **{code}**: {desc}.", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    for code, desc in D.NOC_CODES.items():
        s.add(HelpArticle(id=uuid7(), slug=f"glossary-noc-{code.lower()}", title=f"Notice of change {code}: {desc}", body_md=f"NACHA change code **{code}**: {desc}. Update your records before the next entry.", screen_ids=[], version_from="6.15", status="published", kind="glossary"))
        n += 1
    s.flush()
    lessons = 0
    for i, (slug, title, desc, aud, ls) in enumerate(COURSES):
        c = Course(id=uuid7(), slug=slug, title=title, description=desc, audience_role=aud, sort=i, pass_mark=70)
        s.add(c)
        s.flush()
        for j, lt in enumerate(ls):
            k = KINDS[j]
            s.add(Lesson(id=uuid7(), course_id=c.id, title=lt, kind=k, body_md=f"# {lt}\n\n{desc}\n\nThis lesson covers: **{lt.lower()}**." if k != "video" else None, video_url=VIDEO if k == "video" else None,
                         tour_id=TOUR_FOR.get(slug) if k == "walkthrough" else None, duration_min=4 + j, sort=j))
            lessons += 1
        s.add(Quiz(id=uuid7(), course_id=c.id, questions_json=[{"q": q, "options": o, "answer": a, "explanation": e} for q, o, a, e in QUIZ[slug]]))
    for v, d, body, feats in RELEASES:
        s.add(ReleaseNote(id=uuid7(), version=v, date=d, body_md=f"## Release {v}\n\n{body}", new_features_json=feats))
    s.flush()
    return {"articles": n, "courses": len(COURSES), "lessons": lessons}
