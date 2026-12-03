"""Seed communications (SPEC 11): alert history, message threads with CRM cases, service requests, bulletins."""
from __future__ import annotations

import random
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.types import utcnow, uuid7
from app.models.comms import Alert, AlertType, Bulletin, CallRequest, CrmCase, Message, MessageThread, NotificationDelivery, ServiceRequest
from app.models.identity import Company, User
from app.simulators.crm import TOPIC_QUEUE

SUBJECTS = {"payments": ["Wire to supplier not received", "Question about ACH cut-off", "Same-day ACH limit"], "positive_pay": ["Issue file format question", "Exception decision after cut-off"],
            "account_services": ["Add a sub-account", "Change statement delivery"], "technical_support": ["Token not working", "Export fails for large date range"],
            "fraud": ["Suspicious payee change request", "Unrecognised ACH debit"], "billing": ["Analysis statement fees", "Invoice for treasury services"],
            "loans": ["Revolver draw confirmation", "Covenant certificate"], "other": ["Annual relationship review", "Branch access for new officer"]}
SR_TYPES = ["order_checks", "stop_payment_renewal", "statement_copy", "positive_pay_enrolment", "change_signers", "card_request", "wire_recall_trace", "address_change"]
STATUSES = ["new", "assigned", "in_progress", "waiting_on_client", "resolved", "closed"]


def seed_comms(s: Session, rng: random.Random, ctx: dict) -> None:
    W = ctx["W"]
    now = utcnow()
    staff = list(W["staff"].values()) or [None]
    types = {t.code: t for t in s.scalars(select(AlertType)).all()}
    codes = list(types)
    n_case = 0
    for ckey, cid in W["companies"].items():
        users = s.scalars(select(User).where(User.company_id == cid, User.status == "active")).all()
        if not users:
            continue
        n_threads = {"northwind": 30, "greenfield": 8}.get(ckey, 4)
        for i in range(n_threads):
            topic = rng.choice(list(SUBJECTS))
            subj = rng.choice(SUBJECTS[topic])
            u = rng.choice(users)
            created = now - timedelta(days=rng.randint(0, 60), hours=rng.randint(0, 20))
            st = rng.choices(STATUSES, [10, 10, 25, 12, 25, 18])[0]
            t = MessageThread(id=uuid7(), company_id=cid, topic=topic, subject=subj, status=st, kind="message", folder="inbox", last_message_at=created + timedelta(hours=rng.randint(1, 30)),
                              unread_client=st in ("waiting_on_client", "in_progress") and rng.random() < 0.6, unread_bank=st == "new", queue=TOPIC_QUEUE[topic], created_by=u.id, created_at=created,
                              rating=rng.randint(3, 5) if st in ("resolved", "closed") and rng.random() < 0.5 else None)
            s.add(t)
            s.flush()
            n_case += 1
            num = f"CS-2026-{n_case:06d}"
            t.crm_case_id = num
            s.add(CrmCase(id=uuid7(), case_number=num, company_id=cid, queue=TOPIC_QUEUE[topic], subject=subj, status=st, owner_id=rng.choice(staff) if st != "new" else None,
                          priority="high" if topic == "fraud" else "normal", source_type="message", source_id=t.id, created_at=created, internal_notes_json=[]))
            s.add(Message(id=uuid7(), thread_id=t.id, company_id=cid, author_id=u.id, author_type="client", author_name=u.display_name, body=f"Hello, {subj.lower()}. Could you please help? Thank you.", created_at=created, created_by=u.id))
            if st != "new":
                s.add(Message(id=uuid7(), thread_id=t.id, company_id=cid, author_type="bank", author_name="Olivia Marsh", body="Thanks for getting in touch. We are looking into this and will update you shortly.",
                              created_at=created + timedelta(hours=1)))
            if st in ("resolved", "closed"):
                s.add(Message(id=uuid7(), thread_id=t.id, company_id=cid, author_type="bank", author_name="Olivia Marsh", body="This is now resolved. Please let us know if you need anything else.", created_at=created + timedelta(hours=5)))
        if ckey == "northwind":
            for i in range(2):
                u = rng.choice(users)
                t = MessageThread(id=uuid7(), company_id=cid, topic="payments", subject=f"Call request: afternoon ({'ET'})", status="new", kind="call", unread_bank=True, queue=TOPIC_QUEUE["payments"], created_by=u.id)
                s.add(t)
                s.flush()
                s.add(CallRequest(id=uuid7(), company_id=cid, thread_id=t.id, phone="+15550100123", preferred_window="14:00-16:00", time_zone="America/New_York", topic="payments"))
            # drafts
            u = users[0]
            t = MessageThread(id=uuid7(), company_id=cid, topic="other", subject="Draft: new officer access", status="new", folder="draft", unread_bank=False, created_by=u.id)
            s.add(t)
            s.flush()
            s.add(Message(id=uuid7(), thread_id=t.id, company_id=cid, author_id=u.id, author_type="client", author_name=u.display_name, body="Draft text...", created_by=u.id))
        # service requests
        n_sr = {"northwind": 14, "greenfield": 4}.get(ckey, 2)
        for i in range(n_sr):
            u = rng.choice(users)
            rt = rng.choice(SR_TYPES)
            created = now - timedelta(days=rng.randint(0, 40))
            st = rng.choices(STATUSES, [12, 10, 25, 8, 30, 15])[0]
            n_case += 1
            num = f"CS-2026-{n_case:06d}"
            sr = ServiceRequest(id=uuid7(), company_id=cid, request_type=rt, form_json={"details": "Seeded request"}, status=st, reference=f"SR-{s.query(ServiceRequest).count() + 1:06d}",
                                sla_due_at=created + timedelta(hours=rng.choice([4, 8, 24, 72])), crm_case_id=num, requester_id=u.id, created_at=created, created_by=u.id)
            s.add(sr)
            s.flush()
            s.add(CrmCase(id=uuid7(), case_number=num, company_id=cid, queue="Account Services", subject=f"{rt.replace('_', ' ').title()} ({sr.reference})", status=st, source_type="service_request", source_id=sr.id,
                          owner_id=rng.choice(staff) if st != "new" else None, created_at=created, internal_notes_json=[]))
        # alert history (a mix over 30 days; some unread, some archived)
        for u in users:
            for _ in range(rng.randint(6, 18)):
                code = rng.choice(codes)
                t = types[code]
                at = now - timedelta(days=rng.randint(0, 30), minutes=rng.randint(0, 1400))
                read = rng.random() < 0.6
                a = Alert(id=uuid7(), user_id=u.id, company_id=cid, type_code=code, severity=t.severity, title=f"{t.name}: {t.description[:80]}", body=t.description, link=None, created_at=at,
                          read_at=at + timedelta(minutes=rng.randint(1, 600)) if read else None, archived_at=at + timedelta(days=1) if read and rng.random() < 0.15 else None)
                s.add(a)
                s.flush()
                s.add(NotificationDelivery(id=uuid7(), alert_id=a.id, channel="in_app", status="delivered", destination=u.login_id, at=at))
                if t.severity == "critical" or rng.random() < 0.3:
                    ch = rng.choice(["email", "sms", "push"])
                    failed = rng.random() < 0.05
                    s.add(NotificationDelivery(id=uuid7(), alert_id=a.id, channel=ch, status="failed" if failed else "delivered", error="Mailbox full" if failed else None, destination=u.email if ch == "email" else u.mobile, at=at))
    # bulletins
    s.add(Bulletin(id=uuid7(), title="Scheduled maintenance this weekend", body_md="The portal will be unavailable **Sunday 02:00-04:00 ET** for maintenance. Payments already approved will still be processed.",
                   priority="important", audience_json={}, start_at=now - timedelta(days=1), end_at=now + timedelta(days=10), banner=True))
    s.add(Bulletin(id=uuid7(), title="New: ACH filter service", body_md="You can now block or allow inbound ACH debits by originator under *Fraud & Positive Pay*.", priority="normal", audience_json={}, start_at=now - timedelta(days=12), end_at=None))
    s.add(Bulletin(id=uuid7(), title="Fed holiday schedule", body_md="Fedwire and ACH are closed on federal holidays. See the calendar for cut-off times.", priority="normal", audience_json={"segments": ["corporate", "mid_market"]}, start_at=now - timedelta(days=3), end_at=now + timedelta(days=30)))
    s.add(Bulletin(id=uuid7(), title="Public-sector reporting update", body_md="New GASB reporting templates are available.", priority="normal", audience_json={"segments": ["public"]}, start_at=now - timedelta(days=2), end_at=None))
    s.flush()
    ctx["ops_stats"]["comms"] = {"cases": n_case}
    _ = Company
