"""Agent platform tables (SPEC_AGENTS 12): sessions, runs and their events, model calls, tool calls, query results, facts, dashboards, Briefs, recipes and feedback.
Costs are whole micro-dollars (1,000,000 = US$1) so sums stay exact."""
from __future__ import annotations

from sqlalchemy import Index, LargeBinary

from app.models.base import *  # noqa: F403


class AiSession(Mixin, Base):
    __tablename__ = "ai_session"
    agent: Mapped[str] = mapped_column(String(24))  # dashboard_studio | report_analyst
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    context_json: Mapped[dict] = mapped_column(JSON, default=dict)  # canvas / Brief, selected items, filters
    next_fact: Mapped[int] = mapped_column(Integer, default=1)
    messages_json: Mapped[list] = mapped_column(JSON, default=list)  # the visible conversation (text with tokens)


class AiRun(Mixin, Base):
    __tablename__ = "ai_run"
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    user_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    agent: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(24), default="message")  # message | story | sketch | pack | recipe
    request_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    mode: Mapped[str] = mapped_column(String(10), default="offline")  # live | record | replay | offline
    status: Mapped[str] = mapped_column(String(12), default="running")  # running | waiting | finished | failed | cancelled
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    cost_micro: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    basic_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    prompt_versions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    outcome_json: Mapped[dict] = mapped_column(JSON, default=dict)


class AiRunEvent(Base):
    __tablename__ = "ai_run_event"
    run_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(32))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AiStep(Base):
    """One model call (GW-22). The request is stored in its redacted, pseudonymised form only."""
    __tablename__ = "ai_step"
    run_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(12))
    model_requested: Mapped[str | None] = mapped_column(String(80), nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(80), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(60), nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(16), nullable=True)
    request_redacted_json: Mapped[dict] = mapped_column(JSON, default=dict)
    response_json: Mapped[dict] = mapped_column(JSON, default=dict)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cached: Mapped[int] = mapped_column(Integer, default=0)
    tokens_reasoning: Mapped[int] = mapped_column(Integer, default=0)
    cost_micro: Mapped[int] = mapped_column(Integer, default=0)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class AiToolCall(Base):
    __tablename__ = "ai_tool_call"
    run_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    step_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool: Mapped[str] = mapped_column(String(32))
    args_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)


class AiResult(Base):
    """A query result kept server-side for rendering and provenance (the model only ever sees a trimmed copy)."""
    __tablename__ = "ai_result"
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    user_id: Mapped[str] = mapped_column(GUID)
    sq_json: Mapped[dict] = mapped_column(JSON, default=dict)
    sq_hash: Mapped[str] = mapped_column(String(16))
    scope_hash: Mapped[str] = mapped_column(String(16))
    columns_json: Mapped[list] = mapped_column(JSON, default=list)
    rows_blob: Mapped[bytes] = mapped_column(LargeBinary)  # compressed JSON
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)  # description, totals, ranges
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AiFact(Base):
    __tablename__ = "ai_fact"
    session_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    key: Mapped[str] = mapped_column(String(12), primary_key=True)  # F1, F2, ...
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    value: Mapped[str] = mapped_column(String(64))
    unit: Mapped[str] = mapped_column(String(10))
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    label: Mapped[str] = mapped_column(String(240), default="")
    extra_json: Mapped[dict] = mapped_column(JSON, default=dict)  # delta, pct, rank, rank_of
    source_json: Mapped[dict] = mapped_column(JSON, default=dict)
    as_of: Mapped[str | None] = mapped_column(String(40), nullable=True)


class AiPseudonym(Base):
    """Token to real name. Never sent to a model."""
    __tablename__ = "ai_pseudonym"
    session_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    token: Mapped[str] = mapped_column(String(16), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    real_ref: Mapped[str] = mapped_column(String(240))


class AiDashboard(Mixin, Base):
    __tablename__ = "ai_dashboard"
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(160))
    dashspec_json: Mapped[dict] = mapped_column(JSON, default=dict)
    ai_version: Mapped[int] = mapped_column(Integer, default=1)
    created_by_run_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    shared_with_json: Mapped[list] = mapped_column(JSON, default=list)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False)


class AiDashboardVersion(Base):
    __tablename__ = "ai_dashboard_version"
    dashboard_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    dashspec_json: Mapped[dict] = mapped_column(JSON, default=dict)
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AiBrief(Mixin, Base):
    __tablename__ = "ai_brief"
    session_id: Mapped[str] = mapped_column(GUID, index=True)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    brief_json: Mapped[dict] = mapped_column(JSON, default=dict)
    facts_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    saved: Mapped[bool] = mapped_column(Boolean, default=False)


class AiRecipe(Mixin, Base):
    __tablename__ = "ai_recipe"
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    params_schema_json: Mapped[dict] = mapped_column(JSON, default=dict)
    steps_json: Mapped[list] = mapped_column(JSON, default=list)
    layout_json: Mapped[dict] = mapped_column(JSON, default=dict)
    templates_json: Mapped[dict] = mapped_column(JSON, default=dict)
    schedule_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | needs_repair
    status_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_from_brief_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AiFeedback(Base):
    __tablename__ = "ai_feedback"
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    user_id: Mapped[str] = mapped_column(GUID)
    target_type: Mapped[str] = mapped_column(String(16))  # answer | widget | brief
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rating: Mapped[int] = mapped_column(Integer)  # 1 up, -1 down
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LlmUsage(Base):
    """Daily rollup per user, agent and model (GW-11, R-SAM-26)."""
    __tablename__ = "llm_usage"
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    agent: Mapped[str] = mapped_column(String(24), primary_key=True)
    model: Mapped[str] = mapped_column(String(80), primary_key=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_micro: Mapped[int] = mapped_column(Integer, default=0)


Index("ix_ai_run_session", AiRun.session_id, AiRun.started_at)
