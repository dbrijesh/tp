from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class AlertType(Base):
    __tablename__ = "alert_type"
    code: Mapped[str] = mapped_column(String(48), primary_key=True)
    category: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(300), default="")
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info|warning|critical
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)  # configurable params schema
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    recommended: Mapped[str | None] = mapped_column(String(300), nullable=True)
    academy_lesson: Mapped[str | None] = mapped_column(String(80), nullable=True)


class AlertSubscription(Mixin, Base):
    __tablename__ = "alert_subscription"
    user_id: Mapped[str] = fk("user.id")
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    alert_type_code: Mapped[str] = mapped_column(String(48), index=True)
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    channels_json: Mapped[list] = mapped_column(JSON, default=lambda: ["in_app"])
    quiet_hours_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)


class ContactPoint(Mixin, Base):
    __tablename__ = "contact_point"
    user_id: Mapped[str] = fk("user.id")
    type: Mapped[str] = mapped_column(String(8))  # email|sms|push|voice|webhook
    value: Mapped[str] = mapped_column(String(300))
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    verify_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    opted_in: Mapped[bool] = mapped_column(Boolean, default=True)


class Alert(IdMixin, Base):
    __tablename__ = "alert"
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    type_code: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="info")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    link: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    __table_args__ = (Index("ix_alert_user_created", "user_id", "created_at"),)


class NotificationDelivery(IdMixin, Base):
    __tablename__ = "notification_delivery"
    alert_id: Mapped[str] = mapped_column(GUID, index=True)
    channel: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))  # sent|delivered|failed|suppressed
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    destination: Mapped[str | None] = mapped_column(String(160), nullable=True)


class DevOutbox(IdMixin, Base):
    """Simulated email / SMS / push / voice gateway (SPEC 4.2)."""
    __tablename__ = "dev_outbox"
    channel: Mapped[str] = mapped_column(String(8), index=True)
    to_addr: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(String(200), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    alert_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    eml_file: Mapped[str | None] = mapped_column(String(200), nullable=True)


class MessageThread(Mixin, Base):
    __tablename__ = "message_thread"
    company_id: Mapped[str] = company_fk()
    topic: Mapped[str] = mapped_column(String(24))
    subject: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="new")  # new|assigned|in_progress|waiting_on_client|resolved|closed
    crm_case_id: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    related_object_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="message")  # message|call|fraud
    folder: Mapped[str] = mapped_column(String(10), default="inbox")
    last_message_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    unread_client: Mapped[bool] = mapped_column(Boolean, default=False)
    unread_bank: Mapped[bool] = mapped_column(Boolean, default=True)
    assignee_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    queue: Mapped[str | None] = mapped_column(String(24), nullable=True)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rating_comment: Mapped[str | None] = mapped_column(String(300), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Message(Mixin, Base):
    __tablename__ = "message"
    thread_id: Mapped[str] = fk("message_thread.id")
    company_id: Mapped[str] = company_fk()
    author_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    author_type: Mapped[str] = mapped_column(String(8), default="client")  # client|bank|system
    author_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    attachments_json: Mapped[list] = mapped_column(JSON, default=list)
    internal: Mapped[bool] = mapped_column(Boolean, default=False)
    is_draft: Mapped[bool] = mapped_column(Boolean, default=False)


class ServiceRequest(Mixin, Base):
    __tablename__ = "service_request"
    company_id: Mapped[str] = company_fk()
    request_type: Mapped[str] = mapped_column(String(40))
    form_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="new")
    sla_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    crm_case_id: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reference: Mapped[str] = mapped_column(String(20))
    requester_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    attachments_json: Mapped[list] = mapped_column(JSON, default=list)


class CallRequest(Mixin, Base):
    __tablename__ = "call_request"
    company_id: Mapped[str] = company_fk()
    thread_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    phone: Mapped[str] = mapped_column(String(32))
    preferred_window: Mapped[str] = mapped_column(String(60))
    time_zone: Mapped[str] = mapped_column(String(40))
    topic: Mapped[str] = mapped_column(String(24), default="other")
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="requested")
    scheduled_for: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class CrmCase(Mixin, Base):
    """Simulated CRM (Salesforce-like) case store."""
    __tablename__ = "crm_case"
    case_number: Mapped[str] = mapped_column(String(30), unique=True)
    company_id: Mapped[str] = company_fk()
    queue: Mapped[str] = mapped_column(String(24))
    subject: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="new")
    owner_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    priority: Mapped[str] = mapped_column(String(8), default="normal")
    source_type: Mapped[str] = mapped_column(String(16), default="message")
    source_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    internal_notes_json: Mapped[list] = mapped_column(JSON, default=list)


class Bulletin(Mixin, Base):
    __tablename__ = "bulletin"
    title: Mapped[str] = mapped_column(String(160))
    body_md: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(8), default="normal")  # normal|important
    audience_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"segments":[], "company_ids":[]}
    start_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    banner: Mapped[bool] = mapped_column(Boolean, default=False)


class BulletinRead(Base):
    __tablename__ = "bulletin_read"
    bulletin_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class HelpArticle(Mixin, Base):
    __tablename__ = "help_article"
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    body_md: Mapped[str] = mapped_column(Text)
    screen_ids: Mapped[list] = mapped_column(JSON, default=list)
    version_from: Mapped[str] = mapped_column(String(10), default="6.15")
    version_to: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="published")
    kind: Mapped[str] = mapped_column(String(10), default="article")  # article|faq|glossary
    feedback_up: Mapped[int] = mapped_column(Integer, default=0)
    feedback_down: Mapped[int] = mapped_column(Integer, default=0)


class HelpFeedback(Mixin, Base):
    __tablename__ = "help_feedback"
    article_id: Mapped[str] = fk("help_article.id")
    user_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    helpful: Mapped[bool] = mapped_column(Boolean)
    comment: Mapped[str | None] = mapped_column(String(400), nullable=True)


class Course(Mixin, Base):
    __tablename__ = "course"
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(String(400))
    audience_role: Mapped[str] = mapped_column(String(40), default="all")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    pass_mark: Mapped[int] = mapped_column(Integer, default=70)


class Lesson(Mixin, Base):
    __tablename__ = "lesson"
    course_id: Mapped[str] = fk("course.id")
    title: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(12), default="article")  # video|walkthrough|article
    body_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    tour_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    duration_min: Mapped[int] = mapped_column(Integer, default=5)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class LessonProgress(Base):
    __tablename__ = "lesson_progress"
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    lesson_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    position_sec: Mapped[int] = mapped_column(Integer, default=0)


class Quiz(Mixin, Base):
    __tablename__ = "quiz"
    course_id: Mapped[str] = fk("course.id")
    questions_json: Mapped[list] = mapped_column(JSON, default=list)


class QuizAttempt(Mixin, Base):
    __tablename__ = "quiz_attempt"
    quiz_id: Mapped[str] = fk("quiz.id")
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    score: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    answers_json: Mapped[list] = mapped_column(JSON, default=list)


class Certificate(Mixin, Base):
    __tablename__ = "certificate"
    course_id: Mapped[str] = fk("course.id")
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    serial: Mapped[str] = mapped_column(String(24))
    score: Mapped[int] = mapped_column(Integer, default=0)


class ReleaseNote(Mixin, Base):
    __tablename__ = "release_note"
    version: Mapped[str] = mapped_column(String(10), unique=True)
    date: Mapped[str] = mapped_column(String(10))
    body_md: Mapped[str] = mapped_column(Text)
    new_features_json: Mapped[list] = mapped_column(JSON, default=list)  # [{"screen_id":..., "title":...}]
