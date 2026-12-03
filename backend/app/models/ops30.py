"""Cut-off extensions, flow tracking, AIOps alerts, runbook runs, incidents and simulated faults, phase 30 (SPEC_BANK_ADMIN 5.3, 5.4)."""
from __future__ import annotations

from sqlalchemy import Index, Numeric

from app.models.base import *  # noqa: F403


class CutoffExtension(Mixin, Base):
    """SAM-245: a cut-off held open for one client or for everyone. Long extensions need a second person."""
    __tablename__ = "cutoff_extension"
    rail: Mapped[str] = mapped_column(String(24), index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # null = all clients
    day: Mapped[str] = mapped_column(String(10))
    until: Mapped[str] = mapped_column(String(5))  # HH:MM in the cut-off's own time zone
    minutes: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | pending | rejected | ended
    requested_by: Mapped[str] = mapped_column(GUID)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    decision_json: Mapped[dict] = mapped_column(JSON, default=dict)


class FlowEvent(IdMixin, Base):
    """SAM-250: one hop of one payment or file. `flow_id` is the payment id or the file instance id, so every item has exactly one flow."""
    __tablename__ = "flow_event"
    flow_id: Mapped[str] = mapped_column(GUID, index=True)
    kind: Mapped[str] = mapped_column(String(8), default="payment")  # payment | file
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    rail: Mapped[str] = mapped_column(String(24), index=True)
    hop: Mapped[str] = mapped_column(String(24), index=True)
    partner: Mapped[str | None] = mapped_column(String(24), nullable=True)
    entered_at: Mapped[datetime] = mapped_column(UTCDateTime)
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    outcome: Mapped[str] = mapped_column(String(10), default="in_flight")  # in_flight | passed | rejected | returned
    latency_s: Mapped[int | None] = mapped_column(Integer, nullable=True)  # seconds spent at the hop, set when the item leaves it
    amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    sim_fault_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # set on events a dev-panel fault made; clearing the fault removes them
    __table_args__ = (Index("ix_flow_hop_time", "rail", "hop", "entered_at"), Index("uq_flow_hop", "flow_id", "hop", "entered_at", unique=True))


class AiopsAlert(Mixin, Base):
    """SAM-252..254: an anomaly, a stuck item, a predicted SLA breach or a partner problem. One open alert per key."""
    __tablename__ = "aiops_alert"
    kind: Mapped[str] = mapped_column(String(12), index=True)  # anomaly | stuck | sla | partner
    key: Mapped[str] = mapped_column(String(120), index=True)
    rail: Mapped[str | None] = mapped_column(String(24), nullable=True)
    hop: Mapped[str | None] = mapped_column(String(24), nullable=True)
    partner: Mapped[str | None] = mapped_column(String(24), nullable=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    measure: Mapped[str] = mapped_column(String(24))
    expected_low: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    expected_high: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    observed: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    severity: Mapped[str] = mapped_column(String(8), default="medium")
    message: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open | acknowledged | resolved
    incident_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)


class OpsIncident(Mixin, Base):
    """SAM-257, SAM-260, SAM-261: alerts grouped into a candidate incident. The operator accepts or dismisses it."""
    __tablename__ = "ops_incident"
    title: Mapped[str] = mapped_column(String(160))
    component: Mapped[str] = mapped_column(String(60))
    rails_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="candidate", index=True)  # candidate | open | resolved | dismissed
    probable_cause: Mapped[str] = mapped_column(String(300))
    alert_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    banner_status: Mapped[str] = mapped_column(String(10), default="suggested")  # none | suggested | confirmed | cleared
    banner_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    banner_announcement_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    timeline_json: Mapped[list] = mapped_column(JSON, default=list)
    report_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class RunbookRun(Mixin, Base):
    """SAM-256: one step of a runbook, proposed or run. Low-risk steps may run on their own when the policy allows; the rest wait for an operator."""
    __tablename__ = "runbook_run"
    runbook_id: Mapped[str] = mapped_column(String(40), index=True)
    step_no: Mapped[int] = mapped_column(Integer)
    step_type: Mapped[str] = mapped_column(String(16))
    risk: Mapped[str] = mapped_column(String(8))
    alert_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    incident_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    mode: Mapped[str] = mapped_column(String(8), default="manual")  # auto | manual
    status: Mapped[str] = mapped_column(String(10), default="proposed", index=True)  # proposed | approved | done | failed | rejected | reversed
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    decided_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class SimFault(Mixin, Base):
    """SAM-259: a fault the dev panel injects so each alert, prediction and runbook can be demonstrated."""
    __tablename__ = "sim_fault"
    kind: Mapped[str] = mapped_column(String(16))  # slow_hop | drop_acks | raise_rejects | partner_down
    rail: Mapped[str | None] = mapped_column(String(24), nullable=True)
    hop: Mapped[str | None] = mapped_column(String(24), nullable=True)
    partner: Mapped[str | None] = mapped_column(String(24), nullable=True)
    factor: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("1"))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class CalendarChangeLog(Mixin, Base):
    """SAM-248: one row per calendar or cut-off change version with who made it, who approved it and what it moved. Examiners export this."""
    __tablename__ = "calendar_change_log"
    key: Mapped[str] = mapped_column(String(24), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    change_type: Mapped[str] = mapped_column(String(14))
    title: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(12), default="draft")
    maker_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    payments_moved: Mapped[int] = mapped_column(Integer, default=0)
    recurring_moved: Mapped[int] = mapped_column(Integer, default=0)
    jobs_moved: Mapped[int] = mapped_column(Integer, default=0)
    clients_affected: Mapped[int] = mapped_column(Integer, default=0)
    notice_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
