"""Agent platform tables (SPEC_ENHANCEMENTS 8.1): run log, tool calls, proposals, feedback and kill switches."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index, Text

from app.models.base import *  # noqa: F403


class AgentRun(Mixin, Base):
    """AGT-P09: one row per run. company_id is empty for bank-side runs."""
    __tablename__ = "agent_run"
    agent_code: Mapped[str] = mapped_column(String(10), index=True)
    prompt_version: Mapped[str] = mapped_column(String(12))
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    trigger: Mapped[str] = mapped_column(String(10), default="chat")  # chat|schedule|event|button|eval
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    context_json: Mapped[dict] = mapped_column(JSON, default=dict)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str] = mapped_column(String(12), default="ok")  # ok|refused|capped|failed
    provider: Mapped[str] = mapped_column(String(12), default="offline")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_micros: Mapped[int] = mapped_column(Integer, default=0)  # millionths of a dollar
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    flags_json: Mapped[list] = mapped_column(JSON, default=list)  # e.g. "input looks like instructions", "ungrounded number"
    sources_json: Mapped[list] = mapped_column(JSON, default=list)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (Index("ix_agent_run_day", "agent_code", "created_at"),)


class AgentToolCall(Mixin, Base):
    __tablename__ = "agent_tool_call"
    run_id: Mapped[str] = fk("agent_run.id")
    seq: Mapped[int] = mapped_column(Integer, default=0)
    tool: Mapped[str] = mapped_column(String(48))
    kind: Mapped[str] = mapped_column(String(8))  # read|propose
    args_json: Mapped[dict] = mapped_column(JSON, default=dict)   # sensitive values masked
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AgentProposal(Mixin, Base):
    """AGT-P02/P04: an agent's suggestion. It changes nothing until the owner accepts it, and then the normal approval flow runs."""
    __tablename__ = "agent_proposal"
    run_id: Mapped[str] = fk("agent_run.id")
    agent_code: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    owner_user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    summary: Mapped[str] = mapped_column(String(300))
    confidence: Mapped[int] = mapped_column(Integer, default=50)  # 0..100
    evidence_json: Mapped[list] = mapped_column(JSON, default=list)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    diff_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|accepted|rejected
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    ref_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(GUID, nullable=True)


class AgentFeedback(Mixin, Base):
    """AGT-P13: thumbs up or down on a run or a proposal."""
    __tablename__ = "agent_feedback"
    run_id: Mapped[str] = fk("agent_run.id")
    proposal_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    user_id: Mapped[str] = mapped_column(GUID)
    rating: Mapped[int] = mapped_column(Integer)  # 1 or -1
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)


class AgentSwitch(Mixin, Base):
    """AGT-P12: kill switch per agent; agent_code '*' is the global switch."""
    __tablename__ = "agent_switch"
    agent_code: Mapped[str] = mapped_column(String(10), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    changed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
