"""Cash projection, simulation and agents (SPEC_CASH_PROJECTION section 10). Money columns use the Money type (integer ten-thousandths); probabilities are basis points (0..10000)
so nothing here is a float. Every business row carries company_id; scoped reads go through get_scoped or company-filtered queries."""
from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from app.models.base import *  # noqa: F403


class CashOpenItem(Mixin, Base):
    """CP-11/12: a customer invoice (ar) or supplier bill (ap). Paid items are the history the timing profiles learn from; open items become L2 flows."""
    __tablename__ = "cash_open_item"
    company_id: Mapped[str] = company_fk()
    kind: Mapped[str] = mapped_column(String(2))                       # ar|ap
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)  # account it settles into or out of
    ref: Mapped[str] = mapped_column(String(40))                       # invoice or bill number
    counterparty_ref: Mapped[str] = mapped_column(String(16), index=True)   # stable code, e.g. CP_014 (what the model sees)
    counterparty_name: Mapped[str] = mapped_column(String(120))
    segment: Mapped[str | None] = mapped_column(String(40), nullable=True)
    category: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    amount: Mapped[Decimal] = mapped_column(Money)                     # positive
    issue_date: Mapped[str] = mapped_column(String(10))
    due_date: Mapped[str] = mapped_column(String(10))
    paid_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="open")    # open|paid|written_off
    expected_date: Mapped[str | None] = mapped_column(String(10), nullable=True)   # a person's override ("customer promised the 12th")
    expected_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    expected_set_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    deferrable: Mapped[bool] = mapped_column(Boolean, default=False)   # ap: may be paid later than due
    latest_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    discount_bps: Mapped[int] = mapped_column(Integer, default=0)      # early-pay discount lost if deferred (ap) or offered to accelerate (ar)
    source: Mapped[str] = mapped_column(String(10), default="upload")  # seed|upload|erp
    __table_args__ = (Index("ix_cash_open_company_kind", "company_id", "kind", "status", "due_date"),)


class CashPlanItem(Mixin, Base):
    """CP-15: L4 plan items entered in the Studio or imported from a budget."""
    __tablename__ = "cash_plan_item"
    company_id: Mapped[str] = company_fk()
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    date: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Money)                     # positive; direction says which way
    direction: Mapped[str] = mapped_column(String(3))                  # in|out
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(160))
    probability_bps: Mapped[int] = mapped_column(Integer, default=10000)
    deferrable: Mapped[bool] = mapped_column(Boolean, default=False)
    latest_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    defer_penalty_bps: Mapped[int] = mapped_column(Integer, default=0)  # cost the optimiser charges for moving it (OPT-02 "delay capex")
    import_batch: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|deleted


class CashActual(IdMixin, Base):
    """Daily cash history tagged by layer (CP-17): what the pattern baseline learns from and what accuracy is scored against."""
    __tablename__ = "cash_actual"
    company_id: Mapped[str] = company_fk()
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    date: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Money)                     # signed: + in, - out, in account currency
    category: Mapped[str] = mapped_column(String(40))
    layer: Mapped[str] = mapped_column(String(2))                      # L1|L2|L3|L4
    counterparty_ref: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source_type: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    __table_args__ = (Index("ix_cash_actual_company_date", "company_id", "date"), Index("ix_cash_actual_company_layer", "company_id", "layer", "category", "date"))


class CashSnapshot(Mixin, Base):
    """CP-20: one refresh (or backtest as of a past date). Holds metrics; balances are in cash_projection, flows in cash_flow."""
    __tablename__ = "cash_snapshot"
    company_id: Mapped[str] = company_fk()
    as_of: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="refresh")   # refresh|intraday|backtest
    horizon_days: Mapped[int] = mapped_column(Integer, default=91)
    paths: Mapped[int] = mapped_column(Integer, default=2000)
    seed: Mapped[int] = mapped_column(Integer, default=0)
    model_versions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    opening_json: Mapped[dict] = mapped_column(JSON, default=dict)     # opening balance per account (decimal strings)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)     # low point, breach, headroom (decimal strings and bps)
    sample_json: Mapped[dict] = mapped_column(JSON, default=dict)      # 40 stored paths (CV-02) and weekly spread for the fast path
    status: Mapped[str] = mapped_column(String(10), default="ready")
    ms: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (Index("ix_cash_snapshot_company", "company_id", "kind", "as_of"),)


class CashProjection(IdMixin, Base):
    """P10/P50/P90 per period and scope for a snapshot."""
    __tablename__ = "cash_projection"
    snapshot_id: Mapped[str] = fk("cash_snapshot.id")
    company_id: Mapped[str] = company_fk()
    scope_type: Mapped[str] = mapped_column(String(10))               # company|entity|currency|account
    scope_id: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3))
    grain: Mapped[str] = mapped_column(String(5))                     # day|week
    period_start: Mapped[str] = mapped_column(String(10))
    p10: Mapped[Decimal] = mapped_column(Money)
    p50: Mapped[Decimal] = mapped_column(Money)
    p90: Mapped[Decimal] = mapped_column(Money)
    expected: Mapped[Decimal] = mapped_column(Money)
    breach_bps: Mapped[int] = mapped_column(Integer, default=0)
    expected_shortfall: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    inflow: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    outflow: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)   # rows of the latest refresh (reports read these)
    __table_args__ = (Index("ix_cash_proj_snap", "snapshot_id", "scope_type", "scope_id", "grain", "period_start"),)


class CashFlow(IdMixin, Base):
    """CP-01: a projected movement as stored with a snapshot (for 'what changed' and the flow explorer)."""
    __tablename__ = "cash_flow"
    snapshot_id: Mapped[str] = fk("cash_snapshot.id")
    company_id: Mapped[str] = company_fk()
    flow_key: Mapped[str] = mapped_column(String(60))                 # stable across snapshots: source_type:source_ref[:n]
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    account_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    date: Mapped[str] = mapped_column(String(10))                     # expected date
    amount: Mapped[Decimal] = mapped_column(Money)                    # signed, flow currency
    category: Mapped[str] = mapped_column(String(40))
    layer: Mapped[str] = mapped_column(String(2))
    source_type: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    counterparty_ref: Mapped[str | None] = mapped_column(String(16), nullable=True)
    label: Mapped[str] = mapped_column(String(160), default="")
    certainty: Mapped[str] = mapped_column(String(10))                # known|committed|expected|statistical|planned|scenario
    probability_bps: Mapped[int] = mapped_column(Integer, default=10000)
    deferrable: Mapped[bool] = mapped_column(Boolean, default=False)
    earliest_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    latest_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    overdue: Mapped[bool] = mapped_column(Boolean, default=False)
    dist_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {"d": [day offsets from as_of], "w": [weights]} for expected (L2) flows
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    __table_args__ = (Index("ix_cash_flow_snap", "snapshot_id", "date"), Index("ix_cash_flow_snap_key", "snapshot_id", "flow_key"))


class CashTimingProfile(Mixin, Base):
    """CP-24/25: how many days after the due date a counterparty pays (ar) or the company pays (ap)."""
    __tablename__ = "customer_timing_profile"
    company_id: Mapped[str] = company_fk()
    kind: Mapped[str] = mapped_column(String(2), default="ar")
    counterparty_ref: Mapped[str] = mapped_column(String(16))
    segment: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dist_json: Mapped[dict] = mapped_column(JSON, default=dict)       # {"offsets": [...], "weights_bps": [...]}
    mean_days_x100: Mapped[int] = mapped_column(Integer, default=0)
    pay_prob_90d_bps: Mapped[int] = mapped_column(Integer, default=10000)
    n_items: Mapped[int] = mapped_column(Integer, default=0)
    basis: Mapped[str] = mapped_column(String(10), default="own")     # own|segment|company
    override_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("company_id", "kind", "counterparty_ref", name="uq_cash_profile"),)


class CashClearingCurve(Mixin, Base):
    """CP-26: share of issued check value presented on each business day after issue."""
    __tablename__ = "clearing_curve"
    company_id: Mapped[str] = company_fk()
    account_id: Mapped[str] = mapped_column(GUID, index=True)
    curve_json: Mapped[dict] = mapped_column(JSON, default=dict)      # {"days": [1..n], "share_bps": [...], "stale_days": 180}
    n_checks: Mapped[int] = mapped_column(Integer, default=0)
    fitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CashBaselineModel(Mixin, Base):
    """CP-28/29: the pattern ensemble for one entity, currency and L3 category."""
    __tablename__ = "baseline_model"
    company_id: Mapped[str] = company_fk()
    entity_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    category: Mapped[str] = mapped_column(String(40))
    ensemble_json: Mapped[dict] = mapped_column(JSON, default=dict)   # weights per member, backtest error per member
    backtest_wape_bps: Mapped[int] = mapped_column(Integer, default=0)
    fitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CashBuffer(Mixin, Base):
    """CP-37: minimum operating cash, covenant floors and investment ceilings."""
    __tablename__ = "cash_buffer"
    company_id: Mapped[str] = company_fk()
    scope_type: Mapped[str] = mapped_column(String(10), default="company")   # company|entity|currency
    scope_id: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10), default="buffer")          # buffer|covenant|ceiling
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    label: Mapped[str] = mapped_column(String(80), default="")
    source: Mapped[str] = mapped_column(String(8), default="company")         # company|bank


class CashSettings(Mixin, Base):
    """CUI-05: per-company engine settings (comfort threshold, paths, FX volatility, reporting currency)."""
    __tablename__ = "cash_settings"
    company_id: Mapped[str] = company_fk()
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (UniqueConstraint("company_id", name="uq_cash_settings_company"),)


class CashScenario(Mixin, Base):
    """SIM-01: named levers on top of a base snapshot."""
    __tablename__ = "cash_scenario"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(400), nullable=True)
    owner_id: Mapped[str] = mapped_column(GUID, index=True)
    base_snapshot_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    levers_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="draft")   # draft|shared|proposed|approved|archived
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)


class CashScenarioVersion(IdMixin, Base):
    """SIM-08: every lever change, so a scenario's history can be replayed."""
    __tablename__ = "cash_scenario_version"
    scenario_id: Mapped[str] = fk("cash_scenario.id")
    company_id: Mapped[str] = company_fk()
    version_no: Mapped[int] = mapped_column(Integer)
    levers_json: Mapped[list] = mapped_column(JSON, default=list)
    changed_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    change_note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CashSimRun(IdMixin, Base):
    __tablename__ = "cash_sim_run"
    company_id: Mapped[str] = company_fk()
    scenario_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    snapshot_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    levers_json: Mapped[list] = mapped_column(JSON, default=list)
    paths: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(Integer)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class CashOptRun(IdMixin, Base):
    """OPT-04: an optimiser result. It is a proposal; nothing is executed."""
    __tablename__ = "cash_opt_run"
    company_id: Mapped[str] = company_fk()
    scenario_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    snapshot_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    goal_json: Mapped[dict] = mapped_column(JSON, default=dict)
    actions_json: Mapped[list] = mapped_column(JSON, default=list)
    cost: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    method: Mapped[str] = mapped_column(String(12), default="milp")
    rounds: Mapped[int] = mapped_column(Integer, default=1)
    before_json: Mapped[dict] = mapped_column(JSON, default=dict)
    after_json: Mapped[dict] = mapped_column(JSON, default=dict)
    proposal_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="draft")   # draft|proposed|accepted|rejected
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    created_by: Mapped[str | None] = mapped_column(GUID, nullable=True)


class CashAccuracy(IdMixin, Base):
    """ACC-01/02: forecast vs actual for one snapshot, horizon and scope."""
    __tablename__ = "cash_accuracy"
    company_id: Mapped[str] = company_fk()
    snapshot_id: Mapped[str] = fk("cash_snapshot.id")
    as_of: Mapped[str] = mapped_column(String(10))
    scope: Mapped[str] = mapped_column(String(40), default="company")
    horizon: Mapped[str] = mapped_column(String(6))                   # 1d|5d|10d|2w|4w|8w|13w
    wape_bps: Mapped[int] = mapped_column(Integer)
    bias: Mapped[Decimal] = mapped_column(Money)
    coverage_bps: Mapped[int] = mapped_column(Integer)
    attribution_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (Index("ix_cash_acc_company", "company_id", "horizon", "as_of"),)


class CashStressTemplate(Mixin, Base):
    """SIM-03: templates published by the bank (for all clients) or a company. Built-in ones live in backend/app/cash/stress/*.yaml."""
    __tablename__ = "stress_template"
    company_id: Mapped[str | None] = mapped_column(GUID, ForeignKey("company.id"), nullable=True, index=True)   # null = bank-published for everyone
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(300), default="")
    levers_json: Mapped[list] = mapped_column(JSON, default=list)
    published_by: Mapped[str] = mapped_column(String(8), default="company")   # bank|company
    status: Mapped[str] = mapped_column(String(10), default="active")
