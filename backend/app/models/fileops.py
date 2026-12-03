"""FileOps tables (SPEC_ENHANCEMENTS 5, 10): partners, channels, interfaces, layouts, jobs, runs, file instances, staging, rejects, SLA, TIBCO, config governance."""
from __future__ import annotations

from sqlalchemy import Index

from app.models.base import *  # noqa: F403


class Partner(Mixin, Base):
    __tablename__ = "partner"
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16), default="internal")  # mainframe|hub|directory|vendor|client|enterprise
    channel_code: Mapped[str] = mapped_column(String(16), default="local")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    max_parallel: Mapped[int] = mapped_column(Integer, default=2)
    maintenance_json: Mapped[list] = mapped_column(JSON, default=list)
    escalation_json: Mapped[list] = mapped_column(JSON, default=list)
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    ok_count: Mapped[int] = mapped_column(Integer, default=0)


class PartnerContact(Mixin, Base):
    __tablename__ = "partner_contact"
    partner_id: Mapped[str] = fk("partner.id")
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(60), default="primary")
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Channel(Mixin, Base):
    __tablename__ = "channel"
    code: Mapped[str] = mapped_column(String(16), unique=True)  # local|sftp|tibco|mq|http
    name: Mapped[str] = mapped_column(String(80))
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Interface(Mixin, Base):
    """One configured file flow (FI-nnn). `config_json` is the versioned definition; `version` bumps on every approved change."""
    __tablename__ = "interface"
    code: Mapped[str] = mapped_column(String(12), unique=True)  # FI-001
    name: Mapped[str] = mapped_column(String(160))
    partner_code: Mapped[str] = mapped_column(String(32), index=True)
    direction: Mapped[str] = mapped_column(String(3))  # in|out|both
    format: Mapped[str] = mapped_column(String(40))
    layout_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    handler: Mapped[str] = mapped_column(String(32), default="generic")
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|paused|retired
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_team: Mapped[str] = mapped_column(String(40), default="FileOps")
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    effective_from: Mapped[str | None] = mapped_column(String(10), nullable=True)
    config_history_json: Mapped[list] = mapped_column(JSON, default=list)  # previous versions for diff / rollback


class Layout(Mixin, Base):
    __tablename__ = "layout"
    code: Mapped[str] = mapped_column(String(48), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16))  # fixed|delimited|ebcdic|bai2|nacha|xml|json
    current_version: Mapped[int] = mapped_column(Integer, default=1)


class LayoutVersion(Mixin, Base):
    __tablename__ = "layout_version"
    layout_id: Mapped[str] = fk("layout.id")
    layout_version: Mapped[int] = mapped_column(Integer, default=1)
    definition_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="active")  # draft|active|retired


class JobDef(Mixin, Base):
    __tablename__ = "job_def"
    code: Mapped[str] = mapped_column(String(12), unique=True)  # BJ-01 or FI-001 (interfaces appear as jobs in the DAG)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(10), default="batch")  # batch|interface
    schedule_json: Mapped[dict] = mapped_column(JSON, default=dict)
    handler: Mapped[str] = mapped_column(String(48), default="noop")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class JobDependency(Base):
    __tablename__ = "job_dependency"
    job_code: Mapped[str] = mapped_column(String(12), primary_key=True)
    depends_on_code: Mapped[str] = mapped_column(String(12), primary_key=True)


class JobRun(Mixin, Base):
    """One execution of an interface or batch job."""
    __tablename__ = "job_run"
    job_code: Mapped[str] = mapped_column(String(12), index=True)
    interface_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    file_instance_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    load_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="Processing")  # Expected|Arrived|Late|Missing|Processing|Completed|Completed with rejects|Failed|Cancelled|Reversed
    trigger: Mapped[str] = mapped_column(String(12), default="schedule")  # schedule|event|manual|backfill|sandbox|restart
    as_of_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    failed_stage: Mapped[str | None] = mapped_column(String(24), nullable=True)
    error: Mapped[str | None] = mapped_column(String(600), nullable=True)
    counts_json: Mapped[dict] = mapped_column(JSON, default=dict)  # read|valid|rejected|loaded
    totals_json: Mapped[dict] = mapped_column(JSON, default=dict)  # control totals expected vs actual
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    sandbox: Mapped[bool] = mapped_column(Boolean, default=False)
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_job_run_iface_asof", "interface_id", "as_of_date"), Index("ix_job_run_status_started", "status", "started_at"))


class JobStepRun(Mixin, Base):
    __tablename__ = "job_step_run"
    run_id: Mapped[str] = fk("job_run.id")
    stage: Mapped[str] = mapped_column(String(24))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="running")  # running|ok|skipped|failed
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)


class FileInstance(Mixin, Base):
    __tablename__ = "file_instance"
    interface_code: Mapped[str] = mapped_column(String(12), index=True)
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # set for client host-to-host files
    name: Mapped[str] = mapped_column(String(200))
    direction: Mapped[str] = mapped_column(String(3), default="in")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    header_id: Mapped[str | None] = mapped_column(String(80), nullable=True)  # BAI2 file id, NACHA id modifier + date/time
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    channel: Mapped[str] = mapped_column(String(16), default="local")
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="received")  # received|processing|loaded|rejected|duplicate|quarantined|sent|acked
    archive_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    path: Mapped[str | None] = mapped_column(String(300), nullable=True)


class StagedRecord(Base):
    __tablename__ = "staged_record"
    id: Mapped[str] = mapped_column(GUID, primary_key=True, default=uuid7)
    load_id: Mapped[str] = mapped_column(GUID, index=True)
    record_no: Mapped[int] = mapped_column(Integer)
    record_type: Mapped[str | None] = mapped_column(String(8), nullable=True)
    raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="staged")  # staged|valid|rejected|loaded|skipped


class RejectRecord(Mixin, Base):
    __tablename__ = "reject_record"
    run_id: Mapped[str] = fk("job_run.id")
    interface_code: Mapped[str] = mapped_column(String(12), index=True)
    record_no: Mapped[int] = mapped_column(Integer, default=0)
    raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(String(400))
    field: Mapped[str | None] = mapped_column(String(60), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|repaired|skipped
    assigned_to: Mapped[str | None] = mapped_column(GUID, nullable=True)
    history_json: Mapped[list] = mapped_column(JSON, default=list)
    __table_args__ = (Index("ix_reject_status_iface", "status", "interface_code"),)


class ControlTotal(Mixin, Base):
    __tablename__ = "control_total"
    run_id: Mapped[str] = fk("job_run.id")
    interface_code: Mapped[str] = mapped_column(String(12), index=True)
    as_of_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    name: Mapped[str] = mapped_column(String(40))  # record_count|entry_count|hash|debit_total|credit_total|...
    expected: Mapped[str] = mapped_column(String(40))
    actual: Mapped[str] = mapped_column(String(40))
    matched: Mapped[bool] = mapped_column(Boolean, default=True)


class LoadRegistry(Mixin, Base):
    __tablename__ = "load_registry"
    load_id: Mapped[str] = mapped_column(GUID, unique=True)
    run_id: Mapped[str] = fk("job_run.id")
    interface_code: Mapped[str] = mapped_column(String(12), index=True)
    tables_json: Mapped[dict] = mapped_column(JSON, default=dict)  # table -> row count
    reversible: Mapped[bool] = mapped_column(Boolean, default=True)
    reversed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    undo_json: Mapped[dict] = mapped_column(JSON, default=dict)  # data needed to restore prior state on reversal


class SlaEvent(Mixin, Base):
    __tablename__ = "sla_event"
    interface_code: Mapped[str] = mapped_column(String(12), index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    state: Mapped[str] = mapped_column(String(24))  # Expected|Arrived|Late|Missing|Processing|Completed|Completed with rejects|Failed
    expected_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    latest_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    run_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_sla_iface_date", "interface_code", "business_date"),)


class TibcoMessage(Mixin, Base):
    __tablename__ = "tibco_message"
    destination: Mapped[str] = mapped_column(String(120), index=True)
    direction: Mapped[str] = mapped_column(String(3), default="out")
    correlation_id: Mapped[str] = mapped_column(String(60), index=True)
    headers_json: Mapped[dict] = mapped_column(JSON, default=dict)
    payload_preview: Mapped[str] = mapped_column(String(600), default="")
    payload_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    delivery_status: Mapped[str] = mapped_column(String(12), default="sent")  # sent|delivered|acked|failed
    interface_code: Mapped[str | None] = mapped_column(String(12), nullable=True)


class ConfigChange(Mixin, Base):
    """Maker-checker for every configuration change in FileOps and SAM (FOPS-29, SAM-34, SAM-104/105)."""
    __tablename__ = "config_change"
    area: Mapped[str] = mapped_column(String(32), index=True)  # interface|layout|schedule|cos|product|parameter|txn_type|...
    object_type: Mapped[str] = mapped_column(String(32))
    object_key: Mapped[str] = mapped_column(String(80))
    summary: Mapped[str] = mapped_column(String(300))
    before_json: Mapped[dict] = mapped_column(JSON, default=dict)
    after_json: Mapped[dict] = mapped_column(JSON, default=dict)
    risk: Mapped[str] = mapped_column(String(6), default="low")  # low|medium|high
    required_approvals: Mapped[int] = mapped_column(Integer, default=1)
    approvals_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # draft|pending|approved|applied|rejected|rolled_back|scheduled
    maker_id: Mapped[str] = mapped_column(GUID)
    maker_team: Mapped[str | None] = mapped_column(String(40), nullable=True)
    effective_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
    change_set_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    review_json: Mapped[dict] = mapped_column(JSON, default=dict)  # AGT-22 pre-review
    emergency: Mapped[bool] = mapped_column(Boolean, default=False)


class ConfigBundle(Mixin, Base):
    __tablename__ = "config_bundle"
    name: Mapped[str] = mapped_column(String(120))
    direction: Mapped[str] = mapped_column(String(6), default="export")  # export|import
    environment: Mapped[str] = mapped_column(String(12), default="dev")
    signature: Mapped[str] = mapped_column(String(64))
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="created")  # created|previewed|imported|rejected


class StaffNotice(Mixin, Base):
    """Bank-side notification (SAM home, ops queues): file late/missing/failed, incidents, expiring keys, proposals waiting. Not tied to a client company."""
    __tablename__ = "staff_notice"
    kind: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="info")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(String(400), nullable=True)
    link: Mapped[str | None] = mapped_column(String(200), nullable=True)
    team: Mapped[str] = mapped_column(String(40), default="FileOps")
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    ack_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    ack_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FileEndpoint(Mixin, Base):
    """SAM-112: a place files come from or go to: an SFTP/FTP server folder, a TIBCO mailbox, a local folder. Holds a reference to a secret, never the secret."""
    __tablename__ = "file_endpoint"
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))  # sftp|ftp|tibco_mailbox|local|http
    direction: Mapped[str] = mapped_column(String(4), default="both")  # in|out|both
    host: Mapped[str | None] = mapped_column(String(160), nullable=True)
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remote_path: Mapped[str] = mapped_column(String(200), default="/")  # folder on the server, or the mailbox / queue name
    username: Mapped[str | None] = mapped_column(String(80), nullable=True)
    secret_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    secret_rotated_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
    timeout_s: Mapped[int] = mapped_column(Integer, default=30)
    retries: Mapped[int] = mapped_column(Integer, default=2)
    retry_delay_s: Mapped[int] = mapped_column(Integer, default=60)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|disabled
    owner_team: Mapped[str] = mapped_column(String(40), default="FileOps")
    options_json: Mapped[dict] = mapped_column(JSON, default=dict)  # simulation switches: {"simulate": "ok|unreachable|auth_failed", "fail_next": n}
    last_test_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_detail: Mapped[str | None] = mapped_column(String(200), nullable=True)


class FileWorkflow(Mixin, Base):
    """A file workflow: where a file comes from, what is done to it, where it goes and when. `version` counts applied changes."""
    __tablename__ = "file_workflow"
    code: Mapped[str] = mapped_column(String(12), unique=True)  # WF-001
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(String(400), nullable=True)
    owner_team: Mapped[str] = mapped_column(String(40), default="FileOps")
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft|active|paused|retired
    definition_json: Mapped[dict] = mapped_column(JSON, default=dict)
    history_json: Mapped[list] = mapped_column(JSON, default=list)  # earlier definitions for diff and rollback
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(24), nullable=True)


class WorkflowRun(Mixin, Base):
    __tablename__ = "workflow_run"
    workflow_code: Mapped[str] = mapped_column(String(12), index=True)
    workflow_version: Mapped[int] = mapped_column(Integer, default=1)
    trigger: Mapped[str] = mapped_column(String(12), default="manual")  # schedule|manual|file_arrival|after|retry
    test: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="Running")  # Running|Completed|Completed with warnings|Failed|Cancelled
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    files_json: Mapped[list] = mapped_column(JSON, default=list)  # one entry per file: name, size, outcome
    steps_json: Mapped[list] = mapped_column(JSON, default=list)  # one entry per file and step, in order
    counts_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(String(600), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)


class SpecialReport(Mixin, Base):
    """SRP-03: one report instance for one company (and one account where the report has that key), split out of an inbound report file."""
    __tablename__ = "special_report"
    company_id: Mapped[str] = company_fk()
    product_code: Mapped[str] = mapped_column(String(32), index=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    report_date: Mapped[str] = mapped_column(String(10), index=True)
    format: Mapped[str] = mapped_column(String(12), default="print_image")  # print_image|csv|pdf|x12
    title: Mapped[str] = mapped_column(String(160))
    pages: Mapped[int] = mapped_column(Integer, default=1)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    source_run_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    source_file: Mapped[str | None] = mapped_column(String(200), nullable=True)
    interface_code: Mapped[str | None] = mapped_column(String(12), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(400), nullable=True)
    retain_until: Mapped[str | None] = mapped_column(String(10), nullable=True)
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False)


class SpecialReportPage(Base):
    """One page of a report, kept as text so it can be shown, searched (FTS5, SRP-05) and filtered by account (SRP-06)."""
    __tablename__ = "special_report_page"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[str] = mapped_column(GUID, ForeignKey("special_report.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[str] = mapped_column(GUID, index=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class SpecialReportRead(Base):
    __tablename__ = "special_report_read"
    report_id: Mapped[str] = mapped_column(GUID, ForeignKey("special_report.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(GUID, primary_key=True)
    read_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LegalHold(Mixin, Base):
    """SAM-37: a hold on a company (or one account) that stops every purge job from removing its data."""
    __tablename__ = "legal_hold"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    reason: Mapped[str] = mapped_column(String(300))
    placed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|released
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    released_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    release_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class PurgeLog(Mixin, Base):
    """PJ-01..18: what each purge run removed (or would remove, in a dry run): counts per table, oldest and newest dates, rows skipped for legal hold."""
    __tablename__ = "purge_log"
    job_code: Mapped[str] = mapped_column(String(8), index=True)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(12), default="Completed")
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cutoff: Mapped[str | None] = mapped_column(String(32), nullable=True)
    counts_json: Mapped[dict] = mapped_column(JSON, default=dict)
    oldest: Mapped[str | None] = mapped_column(String(32), nullable=True)
    newest: Mapped[str | None] = mapped_column(String(32), nullable=True)
    skipped_hold: Mapped[int] = mapped_column(Integer, default=0)
    more_remaining: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    run_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    trigger: Mapped[str] = mapped_column(String(10), default="manual")
