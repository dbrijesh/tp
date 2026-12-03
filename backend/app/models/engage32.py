"""Client engagement engine and sandbox audit, phase 32 (SPEC_BANK_ADMIN 5.1, 5.2)."""
from __future__ import annotations

from sqlalchemy import Index, Text

from app.models.base import *  # noqa: F403


class SavedAudience(Mixin, Base):
    """SAM-219: a named set of rules over company and user facts, reusable across campaigns."""
    __tablename__ = "saved_audience"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    rules_json: Mapped[dict] = mapped_column(JSON, default=dict)
    owner_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class Campaign(Mixin, Base):
    """SAM-218: one campaign. It cannot be scheduled until a second person from compliance has approved the content, the audience and the disclaimers."""
    __tablename__ = "campaign"
    name: Mapped[str] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(String(20))  # service_notice | regulatory_notice | product_offer | adoption_nudge | migration
    audience_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"rules": <condition>, "saved_id": ...}
    channels_json: Mapped[list] = mapped_column(JSON, default=list)  # banner, interstitial, inbox, push, email, sms
    content_json: Mapped[dict] = mapped_column(JSON, default=dict)  # channel -> {title, body}
    placement_json: Mapped[list] = mapped_column(JSON, default=list)  # screenIds for banners and interstitials; empty = everywhere
    start_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    freq_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"per_day": 1, "total": 3}
    priority: Mapped[int] = mapped_column(Integer, default=50)
    owner_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    goal_metric: Mapped[str] = mapped_column(String(24), default="click")  # click | passkey_enrolled | enrollment_requested
    goal_product: Mapped[str | None] = mapped_column(String(8), nullable=True)
    conversion_days: Mapped[int] = mapped_column(Integer, default=14)
    requires_ack: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)  # draft | in_review | approved | active | paused | expired | rejected
    revision: Mapped[int] = mapped_column(Integer, default=1)
    submitted_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class CampaignDelivery(Mixin, Base):
    """SAM-226: one touch on one user over one channel."""
    __tablename__ = "campaign_delivery"
    campaign_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    channel: Mapped[str] = mapped_column(String(12))
    purpose: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="sent")  # sent | failed | skipped
    note: Mapped[str | None] = mapped_column(String(120), nullable=True)
    __table_args__ = (Index("ix_campaign_delivery_user", "user_id", "created_at"),)


class CampaignEvent(Mixin, Base):
    """SAM-227: what the user did. impression, click, dismiss, ack, conversion."""
    __tablename__ = "campaign_event"
    campaign_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    kind: Mapped[str] = mapped_column(String(12))
    channel: Mapped[str | None] = mapped_column(String(12), nullable=True)
    screen_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    segment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (Index("uq_campaign_conversion", "campaign_id", "user_id", "kind", "channel", unique=False),)


class CampaignControl(Base):
    """SAM-228: the switch that pauses every marketing campaign at once (service and regulatory notices stay on)."""
    __tablename__ = "campaign_control"
    name: Mapped[str] = mapped_column(String(24), primary_key=True)
    value: Mapped[str] = mapped_column(String(120), default="")
    set_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    set_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SandboxQuery(Mixin, Base):
    """SAM-234: every sandbox query, including the ones that were refused."""
    __tablename__ = "sandbox_query"
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    sql_text: Mapped[str] = mapped_column(Text)
    sql_hash: Mapped[str] = mapped_column(String(64), index=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    columns_json: Mapped[list] = mapped_column(JSON, default=list)
    views_json: Mapped[list] = mapped_column(JSON, default=list)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    export: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="ok")  # ok | denied | timeout | error
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class SavedQuery(Mixin, Base):
    """SAM-236: a sandbox query kept by name, optionally shared with a team."""
    __tablename__ = "saved_query"
    name: Mapped[str] = mapped_column(String(100))
    sql_text: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    team: Mapped[str | None] = mapped_column(String(32), nullable=True)  # a staff role key; empty = private
    promoted_to: Mapped[str | None] = mapped_column(String(60), nullable=True)
    promotion_status: Mapped[str | None] = mapped_column(String(10), nullable=True)  # requested | done
