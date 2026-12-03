"""Support desk, access explorer and copilot records, phase 29 (SPEC_BANK_ADMIN 4.3, 7.1)."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class AccessReviewExport(Mixin, Base):
    """SAM-213: a signed access review. The content is kept so a copy can be checked against it later."""
    __tablename__ = "access_review_export"
    scope_json: Mapped[dict] = mapped_column(JSON, default=dict)
    as_of: Mapped[str] = mapped_column(String(10))
    generated_by: Mapped[str] = mapped_column(GUID)
    generated_by_name: Mapped[str] = mapped_column(String(120))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    content_csv: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    signature: Mapped[str] = mapped_column(String(64))


class SupportQuestion(Mixin, Base):
    """SAM-216: what staff asked the desk assistant and whether it could answer. Unanswered questions are grouped weekly into suggested help articles."""
    __tablename__ = "support_question"
    asked_by: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    question: Mapped[str] = mapped_column(String(400))
    topic: Mapped[str] = mapped_column(String(40), default="other")
    answered: Mapped[bool] = mapped_column(Boolean, default=True)
    agent_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    assisted: Mapped[bool] = mapped_column(Boolean, default=False)  # the assistant drafted the answer
    resolved_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CopilotRecommendation(Mixin, Base):
    """SAM-313: every recommendation with its evidence and what the person did with it, for model risk review."""
    __tablename__ = "copilot_recommendation"
    staff_id: Mapped[str] = mapped_column(GUID, index=True)
    agent_code: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # search|explain|summarise|plan|fix
    request: Mapped[str] = mapped_column(String(400))
    summary: Mapped[str] = mapped_column(String(400))
    evidence_json: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[int] = mapped_column(Integer, default=60)
    not_checked_json: Mapped[list] = mapped_column(JSON, default=list)
    decision: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|accepted|edited|rejected
    outcome: Mapped[str | None] = mapped_column(String(200), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_copilot_rec_agent_decision", "agent_code", "decision"),)
