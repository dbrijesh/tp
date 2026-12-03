from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class Dashboard(Mixin, Base):
    __tablename__ = "dashboard"
    company_id: Mapped[str] = company_fk()
    owner_user_id: Mapped[str] = mapped_column(GUID, index=True)
    name: Mapped[str] = mapped_column(String(100))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    layout_json: Mapped[dict] = mapped_column(JSON, default=dict)
    shared_from: Mapped[str | None] = mapped_column(GUID, nullable=True)


class DashboardWidget(Mixin, Base):
    __tablename__ = "dashboard_widget"
    dashboard_id: Mapped[str] = fk("dashboard.id")
    widget_type: Mapped[str] = mapped_column(String(40))
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    position_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {x,y,w,h}


class ReportDefinition(Mixin, Base):
    __tablename__ = "report_definition"
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    owner_user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    report_key: Mapped[str] = mapped_column(String(48))  # library key or "custom"
    variant: Mapped[str] = mapped_column(String(10), default="summary")
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    is_library: Mapped[bool] = mapped_column(Boolean, default=False)


class ReportSchedule(Mixin, Base):
    __tablename__ = "report_schedule"
    company_id: Mapped[str] = company_fk()
    definition_id: Mapped[str] = mapped_column(GUID, index=True)
    owner_user_id: Mapped[str] = mapped_column(GUID)
    frequency: Mapped[str] = mapped_column(String(10))  # daily|weekly|monthly
    time_of_day: Mapped[str] = mapped_column(String(5), default="07:00")
    day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delivery_json: Mapped[dict] = mapped_column(JSON, default=lambda: {"portal": True})
    format: Mapped[str] = mapped_column(String(10), default="pdf")
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ReportRun(Mixin, Base):
    __tablename__ = "report_run"
    company_id: Mapped[str] = company_fk()
    definition_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    report_key: Mapped[str] = mapped_column(String(48))
    variant: Mapped[str] = mapped_column(String(10), default="summary")
    status: Mapped[str] = mapped_column(String(10), default="done")
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    file_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    generated_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    schedule_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class ExportJob(Mixin, Base):
    __tablename__ = "export_job"
    company_id: Mapped[str] = company_fk()
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    source: Mapped[str] = mapped_column(String(24))
    filters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    options_json: Mapped[dict] = mapped_column(JSON, default=dict)
    format: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued|running|done|failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(160), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class ExportTemplate(Mixin, Base):
    __tablename__ = "export_template"
    company_id: Mapped[str] = company_fk()
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    name: Mapped[str] = mapped_column(String(100))
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Document(Mixin, Base):
    __tablename__ = "document"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    kind: Mapped[str] = mapped_column(String(16))  # advice|noc|returned_item|tax_form|notice|agreement
    title: Mapped[str] = mapped_column(String(200))
    document_date: Mapped[str] = mapped_column(String(10), index=True)
    file_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    related_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class FileExchangeItem(Mixin, Base):
    __tablename__ = "file_exchange_item"
    company_id: Mapped[str] = company_fk()
    direction: Mapped[str] = mapped_column(String(3))  # in|out
    kind: Mapped[str] = mapped_column(String(24))  # payments|positive_pay|bai2|mt940|mt942|camt052|camt053|camt054|pain002|ach_return
    format: Mapped[str] = mapped_column(String(12))
    filename: Mapped[str] = mapped_column(String(160))
    file_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="received")
    errors_json: Mapped[list] = mapped_column(JSON, default=list)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    rows_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_ok: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_fex_company_created", "company_id", "created_at"),)


class ApiClient(Mixin, Base):
    __tablename__ = "api_client"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    client_id: Mapped[str] = mapped_column(String(48), unique=True)
    secret_hash: Mapped[str] = mapped_column(String(128))
    scopes_json: Mapped[list] = mapped_column(JSON, default=list)
    ip_allow_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="active")
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=120)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class WebhookSubscription(Mixin, Base):
    __tablename__ = "webhook_subscription"
    company_id: Mapped[str] = company_fk()
    url: Mapped[str] = mapped_column(String(300))
    events_json: Mapped[list] = mapped_column(JSON, default=list)
    secret: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class WebhookDelivery(IdMixin, Base):
    __tablename__ = "webhook_delivery"
    subscription_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str] = company_fk()
    event_type: Mapped[str] = mapped_column(String(48))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|delivered|failed|retrying
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    response_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    signature: Mapped[str | None] = mapped_column(String(80), nullable=True)


class ConnectedApp(Mixin, Base):
    __tablename__ = "connected_app"
    company_id: Mapped[str] = company_fk()
    app: Mapped[str] = mapped_column(String(24))  # sap|oracle|netsuite|quickbooks|xero
    status: Mapped[str] = mapped_column(String(12), default="disconnected")
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    last_sync_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class BusinessCalendar(Base):
    __tablename__ = "business_calendar"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    rail: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_24x7: Mapped[bool] = mapped_column(Boolean, default=False)
    weekend_days: Mapped[list] = mapped_column(JSON, default=lambda: [5, 6])


class Holiday(Base):
    __tablename__ = "holiday"
    calendar_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))


class Cutoff(Mixin, Base):
    __tablename__ = "cutoff"
    rail: Mapped[str] = mapped_column(String(24))
    product: Mapped[str] = mapped_column(String(32), default="*")
    time: Mapped[str] = mapped_column(String(5))  # HH:MM
    tz: Mapped[str] = mapped_column(String(40), default="America/New_York")
    calendar_code: Mapped[str] = mapped_column(String(16), default="USD-FED")
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)


class ReferenceCode(Base):
    __tablename__ = "reference_code"
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)  # country|currency|purpose|bai2|sec|iso_reason|ach_return|noc|tax_type|mcc
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    group: Mapped[str | None] = mapped_column(String(24), nullable=True)
    extra_json: Mapped[dict] = mapped_column(JSON, default=dict)


class AuditEvent(Base):
    __tablename__ = "audit_event"
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)
    seq: Mapped[int] = mapped_column(Integer, index=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    actor_type: Mapped[str] = mapped_column(String(8), default="client")  # client|bank|system
    impersonated_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    device_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    session_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    before_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    outcome: Mapped[str] = mapped_column(String(10), default="success")
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        Index("ix_audit_company_time", "company_id", "occurred_at"),
        Index("ix_audit_object", "object_type", "object_id"),
    )


class AssistantConversation(Mixin, Base):
    __tablename__ = "assistant_conversation"
    company_id: Mapped[str] = company_fk()
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    title: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AssistantMessage(Mixin, Base):
    __tablename__ = "assistant_message"
    conversation_id: Mapped[str] = fk("assistant_conversation.id")
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    citations_json: Mapped[list] = mapped_column(JSON, default=list)
    draft_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AssistantToolCall(Mixin, Base):
    __tablename__ = "assistant_tool_call"
    conversation_id: Mapped[str] = mapped_column(GUID, index=True)
    tool: Mapped[str] = mapped_column(String(48))
    args_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_summary: Mapped[str | None] = mapped_column(String(400), nullable=True)


class Job(Mixin, Base):
    """Long-running asyncio tasks tracked with progress (SPEC 4.2)."""
    __tablename__ = "job"
    kind: Mapped[str] = mapped_column(String(32))
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued|running|done|failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(400), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class Outbox(IdMixin, Base):
    """Transactional outbox: events written in the same transaction, dispatched by the in-process bus."""
    __tablename__ = "outbox"
    event_type: Mapped[str] = mapped_column(String(48))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    dispatched_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_key"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    company_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SimClockState(Base):
    __tablename__ = "sim_state"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)


class PositivePayReport(Base):  # placeholder to keep import list explicit
    __tablename__ = "pp_report_marker"
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)


class EntitlementReview(Mixin, Base):
    """ADM-10 quarterly entitlement review campaign."""
    __tablename__ = "entitlement_review"
    company_id: Mapped[str] = company_fk()
    title: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|completed
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class EntitlementReviewItem(Base):
    __tablename__ = "entitlement_review_item"
    review_id: Mapped[str] = mapped_column(GUID, ForeignKey("entitlement_review.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    decision: Mapped[str] = mapped_column(String(10), default="pending")  # pending|confirm|revoke
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
