"""Messages, service requests, calls and bulletins (MSG-01..07). Core helpers used by other modules (disputes, account requests)."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.deps import Ctx
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.comms import Message, MessageThread, ServiceRequest
from app.simulators.crm import crm

SLA_HOURS = {"stop_payment_renewal": 4, "wire_recall_trace": 4, "ach_return_request": 8, "transaction_inquiry": 24, "open_account": 72, "close_account": 72,
             "change_signers": 72, "order_checks": 96, "card_request": 96, "positive_pay_enrolment": 72, "sweep_setup": 120, "kyc_update": 120}
TYPE_TOPIC = {"wire_recall_trace": "payments", "ach_return_request": "payments", "transaction_inquiry": "payments", "positive_pay_enrolment": "positive_pay",
              "stop_payment_renewal": "account_services", "card_request": "account_services", "covenant_report": "loans", "lc_amendment": "loans"}
TYPE_LABEL = dict(R.SERVICE_REQUEST_TYPES)


async def create_service_request(s: AsyncSession, ctx: Ctx, request_type: str, form: dict, attachments: list | None = None, subject: str | None = None) -> ServiceRequest:
    if request_type not in TYPE_LABEL:
        from app.core.errors import AppError

        raise AppError("VALIDATION_ERROR", f"Unknown request type {request_type}")
    n = (await s.scalar(select(func.count()).select_from(ServiceRequest))) or 0
    topic = TYPE_TOPIC.get(request_type, "account_services")
    subj = subject or f"{TYPE_LABEL[request_type]}"
    sr = ServiceRequest(id=uuid7(), company_id=ctx.company_id, request_type=request_type, form_json=form, status="new", reference=f"SR-{n + 1:06d}",
                        sla_due_at=utcnow() + timedelta(hours=SLA_HOURS.get(request_type, 48)), requester_id=ctx.user_id, attachments_json=attachments or [], created_by=ctx.user_id)
    s.add(sr)
    await s.flush()
    case = await crm.create_case(s, ctx.company_id, topic, f"{subj} ({sr.reference})", "service_request", sr.id)
    sr.crm_case_id = case.case_number
    await audit(s, ctx, "service_request.created", "service_request", sr.id, after={"type": request_type, "reference": sr.reference})
    return sr


async def post_message(s: AsyncSession, thread: MessageThread, author_type: str, author_id: str | None, author_name: str | None, body: str,
                       attachments: list | None = None, internal: bool = False) -> Message:
    m = Message(id=uuid7(), thread_id=thread.id, company_id=thread.company_id, author_id=author_id, author_type=author_type, author_name=author_name, body=body,
                attachments_json=attachments or [], internal=internal, created_by=author_id)
    s.add(m)
    if not internal:
        thread.last_message_at = utcnow()
        if author_type == "client":
            thread.unread_bank, thread.unread_client = True, False
            if thread.status in ("waiting_on_client", "resolved"):
                thread.status = "in_progress"
        else:
            thread.unread_client, thread.unread_bank = True, False
    return m


async def notify_client_message(s: AsyncSession, thread: MessageThread, preview: str) -> None:
    await alerts.emit(s, "msg.new", thread.company_id, title=f"New message: {thread.subject}", body=preview[:200], link=f"/messages/{thread.id}",
                      extra={"thread_id": thread.id})
    bus.publish("message.received", {"company_id": thread.company_id, "thread_id": thread.id, "subject": thread.subject})
