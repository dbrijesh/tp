"""Event-driven alerts, preferences, delivery attempts and the event cursor, phase 31 (SPEC_BANK_ADMIN 6.4)."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class AlertPreference(Mixin, Base):
    """SAM-288, 289, 290: a user's choices. `alert_key` '*' holds the user's defaults (channels, quiet hours, digest); another key overrides them for one alert."""
    __tablename__ = "alert_preference"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    alert_key: Mapped[str] = mapped_column(String(60), default="*")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    channels_json: Mapped[list | None] = mapped_column(JSON, nullable=True)  # ordered: the first is tried first, the next is the fallback
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)  # thresholds, such as {"hours": 4}
    digest: Mapped[str | None] = mapped_column(String(8), nullable=True)  # none | hourly | daily
    quiet_start: Mapped[str | None] = mapped_column(String(5), nullable=True)
    quiet_end: Mapped[str | None] = mapped_column(String(5), nullable=True)
    tz: Mapped[str | None] = mapped_column(String(40), nullable=True)
    __table_args__ = (Index("uq_alert_pref", "user_id", "alert_key", unique=True),)


class AlertEvent(Mixin, Base):
    """SAM-291: one alert for one user. The same alert for the same subject inside the window is merged into this row with a count."""
    __tablename__ = "alert_event"
    definition_key: Mapped[str] = mapped_column(String(60), index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    subject_key: Mapped[str] = mapped_column(String(80), default="")
    severity: Mapped[str] = mapped_column(String(10), default="info")
    category: Mapped[str] = mapped_column(String(24), default="general")
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    link: Mapped[str | None] = mapped_column(String(200), nullable=True)
    count: Mapped[int] = mapped_column(Integer, default=1)
    first_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(10), default="sent", index=True)  # sent | held | digest | digested | opted_out
    held_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    digest_due: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    source_event_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    in_app_alert_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_alert_event_dedupe", "definition_key", "user_id", "subject_key", "last_at"),)


class AlertAttempt(IdMixin, Base):
    """SAM-292: every try on every channel with its result. A failure that may pass is retried with backoff; then the next channel is tried."""
    __tablename__ = "alert_attempt"
    alert_event_id: Mapped[str] = mapped_column(GUID, index=True)
    channel: Mapped[str] = mapped_column(String(10))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(10))  # delivered | failed | retry | skipped
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    fallback_of: Mapped[str | None] = mapped_column(String(10), nullable=True)  # the channel this one replaced
    definition_key: Mapped[str] = mapped_column(String(60), default="")


class AlertCursor(Base):
    """Where the alert engine stopped reading the event store, so a rerun never repeats an event."""
    __tablename__ = "alert_cursor"
    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    event_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
