"""Typed shapes the agents produce (DS-03..05, RA-04). The model returns these as tool arguments; Pydantic checks them before anything is drawn."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.ai.sq import SQ

MARKS = ("line", "area", "stacked_area", "bar", "stacked_bar", "grouped_bar", "horizontal_bar", "waterfall", "treemap", "sankey", "heatmap_calendar", "bullet", "gauge", "scatter",
         "small_multiples", "map", "kpi", "table")
Mark = Literal["line", "area", "stacked_area", "bar", "stacked_bar", "grouped_bar", "horizontal_bar", "waterfall", "treemap", "sankey", "heatmap_calendar", "bullet", "gauge", "scatter",
               "small_multiples", "map", "kpi", "table"]
WIDGET_TYPES = ("kpi", "chart", "table", "text", "insight", "existing")


class RefLine(BaseModel):
    label: str
    column: str | None = None       # a column whose value is drawn as a line (for example the target)
    kind: Literal["target", "average", "zero"] = "target"


class Annotation(BaseModel):
    x: str                           # category or date the note is pinned to
    text: str
    fact: str | None = None


class ChartSpec(BaseModel):
    mark: Mark
    x: str | None = None
    y: str | None = None
    ys: list[str] = Field(default_factory=list)   # extra measures for grouped or multi-line charts
    color: str | None = None
    size: str | None = None
    facet: str | None = None
    target: str | None = None        # bullet: the column holding the target
    source: str | None = None        # sankey
    to: str | None = None            # sankey target node
    value: str | None = None         # sankey / treemap / gauge / kpi value column
    sort: Literal["asc", "desc"] | None = None
    top_n: int | None = None
    format: Literal["currency", "percent", "compact", "number"] | None = None
    reference_lines: list[RefLine] = Field(default_factory=list)
    annotations: list[Annotation] = Field(default_factory=list)
    highlight: str | None = None
    sparkline: bool = False
    note: str | None = None          # for example "Axis does not start at zero"


class Layout(BaseModel):
    x: int = 0
    y: int = 0
    w: int = 6
    h: int = 3


class WidgetSpec(BaseModel):
    id: str
    type: Literal["kpi", "chart", "table", "text", "insight", "existing"] = "chart"
    title: str
    purpose: str | None = None                       # what the user asked for that this answers (coverage check)
    query: SQ | None = None
    queries: list[SQ] = Field(default_factory=list)  # extra queries (for example the target for a bullet chart)
    chart: ChartSpec | None = None
    analysis: str | None = None                      # waterfall | anomalies | target_check | trend: runs an analysis tool on the query result
    text: str | None = None                          # for text widgets: markdown with {{F#}} tokens
    existing: dict[str, Any] | None = None           # {"widget_type": "cutoff_clock", "settings": {}}
    caption: str | None = None                       # filled by the writer; contains {{F#}} tokens
    caption_template: str | None = None              # deterministic, refreshes without a model
    layout: Layout = Field(default_factory=Layout)


class GlobalFilter(BaseModel):
    dimension: str | None = None
    op: str = "in"
    values: list[Any] = Field(default_factory=list)
    time_preset: str | None = None
    user_editable: bool = True


class StoryStep(BaseModel):
    widget: str
    note: str                                        # tokens allowed
    highlight: str | None = None


class DashSpec(BaseModel):
    title: str
    subtitle: str | None = None
    theme: Literal["light", "dark"] = "light"
    global_filters: list[GlobalFilter] = Field(default_factory=list)
    widgets: list[WidgetSpec]
    story: list[StoryStep] = Field(default_factory=list)


# ---- Brief ---------------------------------------------------------------------------------------------------------------------------------
class Finding(BaseModel):
    text: str                                        # with {{F#}} tokens
    confidence: Literal["high", "medium", "low"] = "high"
    confidence_reason: str | None = None
    evidence: list[str] = Field(default_factory=list)   # block ids


class Block(BaseModel):
    id: str
    type: Literal["text", "chart", "table", "callout", "driver_bars", "waterfall"]
    title: str | None = None
    text: str | None = None
    tone: Literal["note", "warning"] | None = None
    result_id: str | None = None
    chart: ChartSpec | None = None
    columns: list[str] = Field(default_factory=list)
    data: dict[str, Any] | None = None               # inline rows for driver_bars and waterfall
    drill: dict[str, Any] | None = None              # {"screen": "/transactions", "filters": {...}}


class Section(BaseModel):
    heading: str
    blocks: list[Block] = Field(default_factory=list)


class Brief(BaseModel):
    title: str
    question: str
    mode: Literal["quick", "investigation", "report", "pack", "catalogue"] = "investigation"
    scope: str = ""
    as_of: str | None = None
    headline: str = ""
    headline_fact: str | None = None                 # the big number shown beside the headline
    key_findings: list[Finding] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    next_questions: list[str] = Field(default_factory=list)
    method: list[str] = Field(default_factory=list)
    freshness_notes: list[str] = Field(default_factory=list)
    reconciliation: dict[str, Any] | None = None


# ---- what the planner hands in (tool arguments) --------------------------------------------------------------------------------------------
class BriefOutline(BaseModel):
    """The planner's final output for the Analyst: which facts and results matter. The writer turns it into words."""
    mode: Literal["quick", "investigation", "report", "pack"] = "investigation"
    title: str
    restated_question: str
    headline_fact: str | None = None
    finding_facts: list[list[str]] = Field(default_factory=list)   # each finding: the fact ids it rests on
    charts: list[dict[str, Any]] = Field(default_factory=list)      # {"result_id", "chart": ChartSpec dict, "title"}
    tables: list[dict[str, Any]] = Field(default_factory=list)      # {"result_id", "columns": [...], "title"}
    drivers_result: str | None = None                                # analysis result id from explain_change
    waterfall_result: str | None = None
    follow_ups: list[str] = Field(default_factory=list)


class LayoutRegion(BaseModel):
    label: str
    kind: Literal["number", "line", "bar", "table", "list", "pie", "map", "text"] = "bar"
    x: int = 0
    y: int = 0
    w: int = 4
    h: int = 3


class LayoutReading(BaseModel):
    """DS-14: what the vision model read from a sketch or screenshot."""
    regions: list[LayoutRegion]
    filters_text: list[str] = Field(default_factory=list)
    title: str | None = None


class CriticIssue(BaseModel):
    kind: Literal["duplicate", "missing", "too_many", "misleading_mark", "unclear_title", "unsupported", "other"] = "other"
    widget: str | None = None
    note: str
    fix: str | None = None


class CriticVerdict(BaseModel):
    ok: bool
    issues: list[CriticIssue] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)


class Classification(BaseModel):
    mode: Literal["quick", "investigation", "report", "pack", "catalogue", "dashboard", "modify"]
    measures: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    period: str | None = None
    catalogue_candidates: list[str] = Field(default_factory=list)
