"""Messages, call requests, service requests, bulletins (MSG-01..07) and the Back Office specialist workspace (BO-09, MSG-03)."""
from __future__ import annotations

import re
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, get_scoped, require, require_bo
from app.core.errors import AppError
from app.core.filestore import store
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.domain.messaging import service as svc
from app.models.comms import Bulletin, BulletinRead, CallRequest, CrmCase, Message, MessageThread, ServiceRequest
from app.models.identity import Company, User
from app.simulators.crm import STATUSES, TOPIC_QUEUE, crm

router = APIRouter(tags=["messaging"])
MAX_BYTES = 10 * 1024 * 1024
ALLOWED = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".csv": "text/csv"}
ATTACH_DAYS = 30
EICAR = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"


# ------------------------------------------------------------ attachments (MSG-02 / MSG-07)
@router.post("/attachments")
async def upload(file: UploadFile = File(...), ctx: Ctx = Depends(require(any_of=["messages.create", "service_requests.create"])), db: AsyncSession = Depends(get_db, scope="function")):
    """PDF, images or CSV up to 10 MB. A virus-scan stub rejects the EICAR test string. Files expire after 30 days (MSG-07)."""
    name = re.sub(r"[^A-Za-z0-9._\- ]", "_", file.filename or "file")[:80]
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in ALLOWED:
        raise AppError("VALIDATION_ERROR", "Attach a PDF, image (PNG or JPG) or CSV file.")
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise AppError("VALIDATION_ERROR", "Files can be up to 10 MB.")
    if not data:
        raise AppError("VALIDATION_ERROR", "That file is empty.")
    if EICAR in data:
        raise AppError("VALIDATION_ERROR", "The virus scan rejected this file.")
    key = f"attachments/{ctx.company_id}/{uuid7()}{ext}"
    store.put(key, data)
    return {"key": key, "name": name, "size": len(data), "content_type": ALLOWED[ext], "expires_at": (utcnow() + timedelta(days=ATTACH_DAYS)).isoformat()}


@router.get("/attachments/download")
async def download(key: str, name: str = "file", expires_at: str | None = None, ctx: Ctx = Depends(require(any_of=["messages.view", "service_requests.view"])), db: AsyncSession = Depends(get_db, scope="function")):
    if not key.startswith(f"attachments/") or not any(key.startswith(f"attachments/{c}/") for c in ctx.company_ids):
        raise AppError("NOT_FOUND", "File not found.")
    if expires_at and utcnow().isoformat() > expires_at:
        raise AppError("NOT_FOUND", "This file has expired and was removed.")
    if not store.exists(key):
        raise AppError("NOT_FOUND", "File not found.")
    ext = "." + key.rsplit(".", 1)[-1]
    return Response(store.get(key), media_type=ALLOWED.get(ext, "application/octet-stream"), headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _check_attachments(ctx: Ctx, atts: list[dict]) -> list[dict]:
    out = []
    for a in atts:
        if not str(a.get("key", "")).startswith(f"attachments/{ctx.company_id}/") or not store.exists(a["key"]):
            raise AppError("VALIDATION_ERROR", "An attachment is missing. Upload it again.")
        out.append({k: a.get(k) for k in ("key", "name", "size", "content_type", "expires_at")})
    return out


# ------------------------------------------------------------ messages (MSG-01/02)
class MessageIn(BaseModel):
    topic: str
    subject: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=1, max_length=8000)
    attachments: list[dict] = []
    related: dict | None = None  # {"type": "payment|account|transaction", "id": "..."}
    draft: bool = False


class CallIn(BaseModel):
    phone: str = Field(min_length=8, max_length=32)
    preferred_window: str = Field(min_length=3, max_length=60)
    time_zone: str = Field(min_length=3, max_length=40)
    topic: str = "other"
    note: str | None = Field(default=None, max_length=300)


def _thread(t: MessageThread, last: Message | None = None) -> dict:
    d = to_dict(t, exclude={"unread_bank", "assignee_id", "queue", "created_by"})
    d["unread"] = t.unread_client
    if last is not None:
        d["preview"] = last.body[:140]
    return d


@router.get("/messages")
async def list_threads(folder: str = Query("inbox", pattern="^(inbox|sent|drafts|archived)$"), topic: str | None = None, status: str | None = None, unread: bool = False, q: str | None = None,
                       limit: int = Query(50, le=200), offset: int = 0, ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(MessageThread).where(MessageThread.company_id.in_(ctx.company_ids))
    if folder == "archived":
        stmt = stmt.where(MessageThread.archived.is_(True))
    elif folder == "drafts":
        stmt = stmt.where(MessageThread.archived.is_(False), MessageThread.folder == "draft")
    elif folder == "sent":
        stmt = stmt.where(MessageThread.archived.is_(False), MessageThread.folder != "draft", MessageThread.created_by == ctx.user_id)
    else:
        stmt = stmt.where(MessageThread.archived.is_(False), MessageThread.folder != "draft")
    if topic:
        stmt = stmt.where(MessageThread.topic == topic)
    if status:
        stmt = stmt.where(MessageThread.status == status)
    if unread:
        stmt = stmt.where(MessageThread.unread_client.is_(True))
    if q:
        stmt = stmt.where(or_(MessageThread.subject.ilike(f"%{q}%")))
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(MessageThread.last_message_at.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "items": [_thread(t) for t in rows]}


@router.get("/messages/counts")
async def counts(ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db, scope="function")):
    base = select(func.count()).select_from(MessageThread).where(MessageThread.company_id.in_(ctx.company_ids))
    return {"inbox": await db.scalar(base.where(MessageThread.archived.is_(False), MessageThread.folder != "draft")) or 0, "unread": await db.scalar(base.where(MessageThread.unread_client.is_(True), MessageThread.archived.is_(False))) or 0,
            "drafts": await db.scalar(base.where(MessageThread.folder == "draft", MessageThread.archived.is_(False))) or 0, "archived": await db.scalar(base.where(MessageThread.archived.is_(True))) or 0,
            "open_requests": await db.scalar(select(func.count()).select_from(ServiceRequest).where(ServiceRequest.company_id.in_(ctx.company_ids), ServiceRequest.status.notin_(("resolved", "closed")))) or 0}


@router.post("/messages")
async def create_thread(body: MessageIn, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.topic not in R.MESSAGE_TOPICS:
        raise AppError("VALIDATION_ERROR", "Choose a topic.")
    atts = _check_attachments(ctx, body.attachments)
    t = MessageThread(id=uuid7(), company_id=ctx.company_id, topic=body.topic, subject=body.subject, status="new", related_object_json=body.related, kind="fraud" if body.topic == "fraud" else "message",
                      folder="draft" if body.draft else "inbox", unread_client=False, unread_bank=not body.draft, queue=TOPIC_QUEUE.get(body.topic), created_by=ctx.user_id)
    db.add(t)
    await db.flush()
    await svc.post_message(db, t, "client", ctx.user_id, ctx.user.display_name, body.body, atts)
    if not body.draft:
        case = await crm.create_case(db, ctx.company_id, body.topic, body.subject, "message", t.id, "high" if body.topic == "fraud" else "normal")
        t.crm_case_id = case.case_number
        await audit(db, ctx, "message.created", "message_thread", t.id, after={"topic": body.topic, "case": case.case_number})
    return _thread(t)


@router.put("/messages/{tid}/draft")
async def update_draft(tid: str, body: MessageIn, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, MessageThread, tid)
    if t.folder != "draft" or t.created_by != ctx.user_id:
        raise AppError("INVALID_TRANSITION", "Only your own drafts can be edited.")
    m = await db.scalar(select(Message).where(Message.thread_id == t.id).order_by(Message.created_at))
    t.topic, t.subject, t.related_object_json = body.topic, body.subject, body.related
    m.body, m.attachments_json = body.body, _check_attachments(ctx, body.attachments)
    if not body.draft:
        t.folder, t.unread_bank, t.queue, t.last_message_at = "inbox", True, TOPIC_QUEUE.get(body.topic), utcnow()
        case = await crm.create_case(db, ctx.company_id, body.topic, body.subject, "message", t.id)
        t.crm_case_id = case.case_number
    return _thread(t)


@router.delete("/messages/{tid}")
async def delete_draft(tid: str, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, MessageThread, tid)
    if t.folder != "draft" or t.created_by != ctx.user_id:
        raise AppError("INVALID_TRANSITION", "Only your own drafts can be deleted. Archive the message instead.")
    for m in (await db.scalars(select(Message).where(Message.thread_id == t.id))).all():
        await db.delete(m)
    await db.delete(t)
    return {"ok": True}


@router.get("/messages/{tid}")
async def get_thread(tid: str, ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    t = await get_scoped(db, ctx, MessageThread, tid)
    t.unread_client = False
    msgs = (await db.scalars(select(Message).where(Message.thread_id == t.id, Message.internal.is_(False)).order_by(Message.created_at))).all()
    calls = (await db.scalars(select(CallRequest).where(CallRequest.thread_id == t.id))).all()
    return {**_thread(t), "messages": [{"id": m.id, "author_type": m.author_type, "author": m.author_name, "body": m.body, "at": m.created_at.isoformat(), "attachments": m.attachments_json} for m in msgs],
            "calls": [to_dict(c) for c in calls]}


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=8000)
    attachments: list[dict] = []


@router.post("/messages/{tid}/reply")
async def reply(tid: str, body: ReplyIn, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, MessageThread, tid)
    if t.status == "closed":
        raise AppError("INVALID_TRANSITION", "This conversation is closed. Start a new message.")
    await svc.post_message(db, t, "client", ctx.user_id, ctx.user.display_name, body.body, _check_attachments(ctx, body.attachments))
    if t.crm_case_id and t.status == "in_progress":
        await crm.update_status(db, t.crm_case_id, "in_progress")
    return {"ok": True}


@router.post("/messages/{tid}/archive")
async def archive(tid: str, undo: bool = False, ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await get_scoped(db, ctx, MessageThread, tid)
    t.archived = not undo
    return {"archived": t.archived}


class RatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=300)


@router.post("/messages/{tid}/rating")
async def rate(tid: str, body: RatingIn, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    """MSG-05: satisfaction rating on resolved cases."""
    t = await get_scoped(db, ctx, MessageThread, tid)
    if t.status not in ("resolved", "closed"):
        raise AppError("INVALID_TRANSITION", "You can rate a conversation once it is resolved.")
    if t.rating is not None:
        raise AppError("ALREADY_ACTIONED", "You already rated this conversation.")
    t.rating, t.rating_comment = body.rating, body.comment
    return {"rating": t.rating}


@router.post("/call-requests")
async def request_call(body: CallIn, ctx: Ctx = Depends(require("messages.create")), db: AsyncSession = Depends(get_db, scope="function")):
    """MSG-02: 'Request a call' captures phone, preferred window and time zone, and opens a case."""
    if body.topic not in R.MESSAGE_TOPICS:
        raise AppError("VALIDATION_ERROR", "Choose a topic.")
    digits = re.sub(r"[^0-9]", "", body.phone)
    if not 8 <= len(digits) <= 15:
        raise AppError("VALIDATION_ERROR", "Enter a valid phone number with country code.")
    t = MessageThread(id=uuid7(), company_id=ctx.company_id, topic=body.topic, subject=f"Call request: {body.preferred_window} ({body.time_zone})", status="new", kind="call", unread_bank=True,
                      queue=TOPIC_QUEUE.get(body.topic), created_by=ctx.user_id)
    db.add(t)
    await db.flush()
    await svc.post_message(db, t, "client", ctx.user_id, ctx.user.display_name, f"Please call {body.phone} between {body.preferred_window} ({body.time_zone}). {body.note or ''}".strip())
    case = await crm.create_case(db, ctx.company_id, body.topic, t.subject, "call", t.id, "high" if body.topic == "fraud" else "normal")
    t.crm_case_id = case.case_number
    c = CallRequest(id=uuid7(), company_id=ctx.company_id, thread_id=t.id, phone=body.phone, preferred_window=body.preferred_window, time_zone=body.time_zone, topic=body.topic, note=body.note, created_by=ctx.user_id)
    db.add(c)
    return {"id": c.id, "thread_id": t.id, "case": case.case_number}


# ------------------------------------------------------------ service requests (MSG-04)
FORMS: dict[str, list[dict]] = {
    "stop_payment_renewal": [{"key": "stop_id", "label": "Stop payment reference", "type": "text", "required": True}, {"key": "months", "label": "Renew for", "type": "select", "options": ["6", "12"], "required": True}],
    "wire_recall_trace": [{"key": "payment_reference", "label": "Payment reference", "type": "text", "required": True}, {"key": "action", "label": "Request", "type": "select", "options": ["recall", "trace"], "required": True},
                          {"key": "reason", "label": "Reason", "type": "textarea", "required": True}],
    "ach_return_request": [{"key": "payment_reference", "label": "Payment reference", "type": "text", "required": True}, {"key": "reason", "label": "Reason", "type": "textarea", "required": True}],
    "order_checks": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "quantity", "label": "Boxes of 100", "type": "number", "required": True, "min": 1, "max": 50},
                     {"key": "start_number", "label": "Starting check number", "type": "text", "required": False}],
    "open_account": [{"key": "account_type", "label": "Account type", "type": "select", "options": ["Operating", "Payroll", "Savings", "Controlled disbursement", "Other"], "required": True},
                     {"key": "currency", "label": "Currency", "type": "select", "options": R.CURRENCIES, "required": True}, {"key": "purpose", "label": "Purpose", "type": "textarea", "required": True}],
    "close_account": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "transfer_to", "label": "Move remaining funds to", "type": "account", "required": True},
                      {"key": "reason", "label": "Reason", "type": "textarea", "required": False}],
    "change_signers": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "action", "label": "Change", "type": "select", "options": ["add", "remove"], "required": True},
                       {"key": "name", "label": "Signer name", "type": "text", "required": True}],
    "statement_copy": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "month", "label": "Statement month (YYYY-MM)", "type": "text", "required": True}],
    "address_change": [{"key": "new_address", "label": "New address", "type": "textarea", "required": True}],
    "card_request": [{"key": "card_type", "label": "Request", "type": "select", "options": ["New card", "Replacement", "Limit change", "Close card"], "required": True}, {"key": "cardholder", "label": "Cardholder", "type": "text", "required": True}],
    "user_token_request": [{"key": "user_login", "label": "User", "type": "text", "required": True}, {"key": "reason", "label": "Reason", "type": "select", "options": ["New token", "Lost token", "Faulty token"], "required": True}],
    "positive_pay_enrolment": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "mode", "label": "Service", "type": "select", "options": ["Positive pay", "Reverse positive pay", "ACH filter"], "required": True}],
    "sweep_setup": [{"key": "from_account", "label": "From account", "type": "account", "required": True}, {"key": "to_account", "label": "To account", "type": "account", "required": True}, {"key": "target", "label": "Target balance", "type": "number", "required": True}],
    "kyc_update": [{"key": "document", "label": "Document type", "type": "select", "options": ["Certificate of incorporation", "Beneficial ownership", "Proof of address", "Other"], "required": True}],
    "add_remove_service": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "service", "label": "Service", "type": "text", "required": True}, {"key": "action", "label": "Action", "type": "select", "options": ["add", "remove"], "required": True}],
    "transaction_inquiry": [{"key": "transaction_ref", "label": "Transaction reference", "type": "text", "required": True}, {"key": "detail", "label": "What is wrong?", "type": "textarea", "required": True}],
    "covenant_report": [{"key": "period", "label": "Reporting period", "type": "text", "required": True}],
    "lc_amendment": [{"key": "lc_reference", "label": "L/C reference", "type": "text", "required": True}, {"key": "amendment", "label": "Amendment", "type": "textarea", "required": True}],
    "check_reorder": [{"key": "account_id", "label": "Account", "type": "account", "required": True}, {"key": "quantity", "label": "Boxes of 100", "type": "number", "required": True, "min": 1, "max": 50}],
}


@router.get("/service-requests/catalog")
async def catalog(ctx: Ctx = Depends(require("service_requests.view"))):
    return {"types": [{"type": k, "label": v, "sla_hours": svc.SLA_HOURS.get(k, 48), "fields": FORMS.get(k, [{"key": "details", "label": "Details", "type": "textarea", "required": True}])} for k, v in R.SERVICE_REQUEST_TYPES]}


class SrIn(BaseModel):
    request_type: str
    form: dict
    attachments: list[dict] = []


def _validate_form(rtype: str, form: dict) -> None:
    for f in FORMS.get(rtype, [{"key": "details", "label": "Details", "type": "textarea", "required": True}]):
        v = form.get(f["key"])
        if f.get("required") and (v is None or str(v).strip() == ""):
            raise AppError("VALIDATION_ERROR", f"{f['label']} is required.", {"fields": [{"field": f["key"], "message": "Required"}]})
        if v not in (None, "") and f["type"] == "number":
            try:
                n = float(v)
            except (TypeError, ValueError):
                raise AppError("VALIDATION_ERROR", f"{f['label']} must be a number.") from None
            if "min" in f and n < f["min"] or "max" in f and n > f["max"]:
                raise AppError("VALIDATION_ERROR", f"{f['label']} must be between {f.get('min')} and {f.get('max')}.")
        if v not in (None, "") and f["type"] == "select" and str(v) not in f["options"]:
            raise AppError("VALIDATION_ERROR", f"Choose a valid option for {f['label']}.")


@router.post("/service-requests")
async def create_sr(body: SrIn, ctx: Ctx = Depends(require("service_requests.create")), db: AsyncSession = Depends(get_db, scope="function")):
    _validate_form(body.request_type, body.form)
    sr = await svc.create_service_request(db, ctx, body.request_type, body.form, _check_attachments(ctx, body.attachments))
    return _sr(sr)


def _sr(sr: ServiceRequest) -> dict:
    d = to_dict(sr, exclude={"requester_id", "created_by"})
    d["type_label"] = svc.TYPE_LABEL.get(sr.request_type, sr.request_type)
    d["overdue"] = bool(sr.sla_due_at and sr.sla_due_at < utcnow() and sr.status not in ("resolved", "closed"))
    d["tracker"] = [{"step": s, "done": STATUSES.index(s) <= STATUSES.index(sr.status) if sr.status in STATUSES else False} for s in STATUSES]
    return d


@router.get("/service-requests")
async def list_sr(status: str | None = None, ctx: Ctx = Depends(require("service_requests.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ServiceRequest).where(ServiceRequest.company_id.in_(ctx.company_ids))
    if status == "open":
        stmt = stmt.where(ServiceRequest.status.notin_(("resolved", "closed")))
    elif status:
        stmt = stmt.where(ServiceRequest.status == status)
    return {"items": [_sr(r) for r in (await db.scalars(stmt.order_by(ServiceRequest.created_at.desc()).limit(200))).all()]}


@router.get("/service-requests/{rid}")
async def get_sr(rid: str, ctx: Ctx = Depends(require("service_requests.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return _sr(await get_scoped(db, ctx, ServiceRequest, rid))


# ------------------------------------------------------------ bulletins (MSG-06)
async def _visible(db: AsyncSession, ctx: Ctx) -> list[Bulletin]:
    co = await db.get(Company, ctx.company_id)
    now = utcnow()
    rows = (await db.scalars(select(Bulletin).where(Bulletin.start_at <= now, or_(Bulletin.end_at.is_(None), Bulletin.end_at > now)).order_by(Bulletin.priority.desc(), Bulletin.start_at.desc()))).all()
    out = []
    for b in rows:
        a = b.audience_json or {}
        if a.get("company_ids") and ctx.company_id not in a["company_ids"] and not set(ctx.company_ids) & set(a["company_ids"]):
            continue
        if a.get("segments") and (co is None or co.segment not in a["segments"]):
            continue
        out.append(b)
    return out


@router.get("/bulletins")
async def bulletins(ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db, scope="function")):
    read = set((await db.scalars(select(BulletinRead.bulletin_id).where(BulletinRead.user_id == ctx.user_id))).all())
    items = await _visible(db, ctx)
    return {"items": [{"id": b.id, "title": b.title, "body_md": b.body_md, "priority": b.priority, "banner": b.banner, "start_at": b.start_at.isoformat(), "end_at": b.end_at.isoformat() if b.end_at else None, "read": b.id in read} for b in items],
            "banners": [{"id": b.id, "title": b.title} for b in items if b.banner and b.priority == "important" and b.id not in read]}


@router.post("/bulletins/{bid}/read")
async def read_bulletin(bid: str, ctx: Ctx = Depends(require("messages.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if bid not in [b.id for b in await _visible(db, ctx)]:
        raise AppError("NOT_FOUND", "Bulletin not found.")
    if await db.get(BulletinRead, (bid, ctx.user_id)) is None:
        db.add(BulletinRead(bulletin_id=bid, user_id=ctx.user_id))
    return {"ok": True}


# ============================================================ Back Office (BO-09, BO-14)
class BoCasePatch(BaseModel):
    status: str | None = None
    owner_id: str | None = None
    priority: str | None = Field(default=None, pattern="^(low|normal|high)$")


def _case(c: CrmCase, co: str | None = None) -> dict:
    return {**to_dict(c, exclude={"internal_notes_json"}), "company": co, "notes": c.internal_notes_json or []}


@router.get("/bo/crm/cases")
async def bo_cases(queue: str | None = None, status: str | None = None, mine: bool = False, limit: int = Query(200, le=500), ctx: Ctx = Depends(require_bo("bo.crm.act")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(CrmCase, Company.name).join(Company, Company.id == CrmCase.company_id)
    if queue:
        stmt = stmt.where(CrmCase.queue == queue)
    if status == "open":
        stmt = stmt.where(CrmCase.status.notin_(("resolved", "closed")))
    elif status:
        stmt = stmt.where(CrmCase.status == status)
    if mine:
        stmt = stmt.where(CrmCase.owner_id == ctx.user_id)
    rows = (await db.execute(stmt.order_by(CrmCase.created_at.desc()).limit(limit))).all()
    return {"items": [_case(c, n) for c, n in rows], "queues": sorted(set(TOPIC_QUEUE.values()))}


@router.get("/bo/crm/cases/{num}")
async def bo_case(num: str, ctx: Ctx = Depends(require_bo("bo.crm.act")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.scalar(select(CrmCase).where(CrmCase.case_number == num))
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    co = await db.get(Company, c.company_id)
    out: dict = {**_case(c, co.name if co else None), "thread": None, "service_request": None}
    if c.source_type in ("message", "call") and c.source_id:
        t = await db.get(MessageThread, c.source_id)
        if t:
            msgs = (await db.scalars(select(Message).where(Message.thread_id == t.id).order_by(Message.created_at))).all()
            out["thread"] = {"id": t.id, "subject": t.subject, "topic": t.topic, "status": t.status, "rating": t.rating,
                             "messages": [{"id": m.id, "author_type": m.author_type, "author": m.author_name, "body": m.body, "internal": m.internal, "at": m.created_at.isoformat(), "attachments": m.attachments_json} for m in msgs]}
    elif c.source_type == "service_request" and c.source_id:
        sr = await db.get(ServiceRequest, c.source_id)
        out["service_request"] = _sr(sr) if sr else None
    return out


async def _sync(db: AsyncSession, c: CrmCase, status: str) -> None:
    """Status sync back to the thread/service request (MSG-03) with a client alert."""
    c.status = status
    if c.source_type in ("message", "call") and c.source_id:
        t = await db.get(MessageThread, c.source_id)
        if t:
            t.status = status
            t.unread_client = True
    elif c.source_type == "service_request" and c.source_id:
        sr = await db.get(ServiceRequest, c.source_id)
        if sr:
            sr.status = status
            await alerts.emit(db, "msg.request_status", sr.company_id, user_id=sr.requester_id, title=f"{sr.reference}: {status.replace('_', ' ')}", link=f"/service-requests/{sr.id}")


@router.patch("/bo/crm/cases/{num}")
async def bo_patch_case(num: str, body: BoCasePatch, ctx: Ctx = Depends(require_bo("bo.crm.act")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.scalar(select(CrmCase).where(CrmCase.case_number == num))
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    if body.owner_id:
        u = await db.get(User, body.owner_id)
        if u is None or u.user_type != "bank":
            raise AppError("VALIDATION_ERROR", "Assign to a bank user.")
        c.owner_id = u.id
        if c.status == "new":
            await _sync(db, c, "assigned")
    if body.priority:
        c.priority = body.priority
    if body.status:
        if body.status not in STATUSES:
            raise AppError("VALIDATION_ERROR", "Unknown status.")
        if c.status in ("closed",) and body.status != "closed":
            raise AppError("INVALID_TRANSITION", "A closed case cannot be reopened. Open a new case.")
        await _sync(db, c, body.status)
    await audit(db, ctx, "crm.case_updated", "crm_case", c.id, after=body.model_dump(exclude_none=True), company_id=c.company_id)
    return _case(c)


class BoReply(BaseModel):
    body: str = Field(min_length=1, max_length=8000)
    internal: bool = False
    status: str | None = None


@router.post("/bo/crm/cases/{num}/reply")
async def bo_reply(num: str, body: BoReply, ctx: Ctx = Depends(require_bo("bo.crm.act")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.scalar(select(CrmCase).where(CrmCase.case_number == num))
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    if body.internal:
        c.internal_notes_json = [*(c.internal_notes_json or []), {"by": ctx.user.display_name, "at": utcnow().isoformat(), "text": body.body}]
        return {"ok": True}
    t = await db.get(MessageThread, c.source_id) if c.source_type in ("message", "call") and c.source_id else None
    if t is None:
        raise AppError("VALIDATION_ERROR", "This case has no message thread. Add an internal note instead.")
    await svc.post_message(db, t, "bank", ctx.user_id, ctx.user.display_name, body.body)
    await _sync(db, c, body.status or ("waiting_on_client" if c.status in ("new", "assigned", "in_progress") else c.status))
    c.owner_id = c.owner_id or ctx.user_id
    await svc.notify_client_message(db, t, body.body)
    return {"ok": True, "status": c.status}


class BulletinIn(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    body_md: str = Field(min_length=3)
    priority: str = Field(default="normal", pattern="^(normal|important)$")
    segments: list[str] = []
    company_ids: list[str] = []
    start_at: str | None = None
    end_at: str | None = None
    banner: bool = False


@router.get("/bo/bulletins")
async def bo_bulletins(ctx: Ctx = Depends(require_bo("bo.bulletins.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Bulletin).order_by(Bulletin.start_at.desc()))).all()
    reads = dict((await db.execute(select(BulletinRead.bulletin_id, func.count()).group_by(BulletinRead.bulletin_id))).all())
    return {"items": [{**to_dict(b), "read_count": reads.get(b.id, 0)} for b in rows]}


@router.post("/bo/bulletins")
async def bo_create_bulletin(body: BulletinIn, ctx: Ctx = Depends(require_bo("bo.bulletins.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    from datetime import datetime

    start = datetime.fromisoformat(body.start_at) if body.start_at else utcnow()
    end = datetime.fromisoformat(body.end_at) if body.end_at else None
    if end and end <= start:
        raise AppError("VALIDATION_ERROR", "The end must be after the start.")
    b = Bulletin(id=uuid7(), title=body.title, body_md=body.body_md, priority=body.priority, audience_json={"segments": body.segments, "company_ids": body.company_ids}, start_at=start, end_at=end,
                 banner=body.banner or body.priority == "important", created_by=ctx.user_id)
    db.add(b)
    await audit(db, ctx, "bulletin.created", "bulletin", b.id, after=body.model_dump())
    return to_dict(b)


@router.delete("/bo/bulletins/{bid}")
async def bo_end_bulletin(bid: str, ctx: Ctx = Depends(require_bo("bo.bulletins.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await db.get(Bulletin, bid)
    if b is None:
        raise AppError("NOT_FOUND", "Bulletin not found.")
    b.end_at = utcnow()
    await audit(db, ctx, "bulletin.ended", "bulletin", bid)
    return {"ok": True}
