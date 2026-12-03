"""Chart rules engine (DS-08, deterministic). Picks a mark from the shape of the data, checks a chart the model proposed, and repairs what can be repaired without asking anyone."""
from __future__ import annotations

from dataclasses import dataclass

from app.ai.schemas import ChartSpec

TIME_DIMS = ("day", "week", "month", "quarter", "year", "date", "as_of")
MAX_COLOURS = 6
MAX_BARS = 12


@dataclass
class Shape:
    time: str | None
    cats: list[str]
    measures: list[str]
    rows: int
    cat_counts: dict[str, int]
    money: set[str]


def shape_of(result: dict) -> Shape:
    dims = [c["name"] for c in result["columns"] if c["kind"] == "dimension"]
    meas = [c["name"] for c in result["columns"] if c["kind"] == "measure"]
    time = next((d for d in dims if d in TIME_DIMS), None)
    cats = [d for d in dims if d != time]
    counts = {d: len({r.get(d) for r in result["rows"]}) for d in dims}      # every dimension, the date one too
    return Shape(time, cats, meas, len(result["rows"]), counts, {c["name"] for c in result["columns"] if c.get("money")})


def infer(result: dict) -> ChartSpec:
    """The mark a person would pick for this data (DS-08)."""
    s = shape_of(result)
    m = s.measures[0] if s.measures else None
    if m is None:
        return ChartSpec(mark="table")
    fmt = "currency" if m in s.money else "number"
    if s.time is None and not s.cats and s.rows <= 1:
        return ChartSpec(mark="kpi", value=m, format=fmt)
    if s.time and not s.cats:
        if s.rows > 120 and result["sq"].get("time", {}).get("grain") == "day":
            return ChartSpec(mark="heatmap_calendar", x=s.time, y=m, format=fmt)
        return ChartSpec(mark="line", x=s.time, y=m, format=fmt)
    if s.time and s.cats:
        n = s.cat_counts.get(s.cats[0], 0)
        if n <= MAX_COLOURS:
            return ChartSpec(mark="stacked_area" if m in s.money else "line", x=s.time, y=m, color=s.cats[0], format=fmt)
        return ChartSpec(mark="small_multiples", x=s.time, y=m, facet=s.cats[0], top_n=MAX_COLOURS, format=fmt)
    if s.cats:
        c = s.cats[0]
        if len(s.cats) >= 2 and s.cat_counts.get(s.cats[0], 0) <= 8 and s.cat_counts.get(s.cats[1], 0) <= 8 and len(s.measures) == 1:
            return ChartSpec(mark="sankey", source=s.cats[0], to=s.cats[1], value=m, format=fmt)
        if s.cat_counts.get(c, 0) > MAX_BARS:
            return ChartSpec(mark="treemap", x=c, value=m, top_n=MAX_BARS, format=fmt)
        return ChartSpec(mark="horizontal_bar", x=c, y=m, sort="desc", format=fmt)
    return ChartSpec(mark="table")


def check(spec: ChartSpec, result: dict) -> list[dict]:
    """Problems with a proposed chart: [{rule, note, fix}]. `fix` names what fit() will do."""
    s = shape_of(result)
    cols = {c["name"] for c in result["columns"]}
    out: list[dict] = []
    for k in ("x", "y", "color", "size", "facet", "target", "source", "to", "value"):
        v = getattr(spec, k)
        if v and v not in cols:
            out.append({"rule": "bound_column", "note": f"'{k}' points at '{v}', which is not in the query result.", "fix": "infer"})
    if spec.mark in ("line", "area", "stacked_area", "small_multiples", "heatmap_calendar") and not s.time and spec.x not in TIME_DIMS:
        out.append({"rule": "time_axis", "note": f"A {spec.mark.replace('_', ' ')} chart needs a date on the x axis.", "fix": "infer"})
    if spec.mark in ("bar", "horizontal_bar", "stacked_bar", "grouped_bar", "treemap"):
        n = s.cat_counts.get(spec.x or "", s.rows)
        if n > MAX_BARS and not spec.top_n:
            out.append({"rule": "too_many_bars", "note": f"{n} bars is too many to read; showing the top {MAX_BARS} with an 'Others' bar.", "fix": "top_n"})
        if spec.mark in ("bar", "horizontal_bar") and not spec.sort and not (s.time and spec.x == s.time):
            out.append({"rule": "sorted_bars", "note": "Bars are easier to compare when sorted.", "fix": "sort"})
    if spec.color and s.cat_counts.get(spec.color, 0) > MAX_COLOURS and not spec.top_n:
        out.append({"rule": "max_colours", "note": f"More than {MAX_COLOURS} colours; the rest are grouped as 'Others'.", "fix": "top_n"})
    if spec.mark == "kpi" and s.rows > 1 and not s.time:
        out.append({"rule": "kpi_single", "note": "A KPI shows one number; this result has several rows.", "fix": "infer"})
    if spec.mark == "bullet" and not spec.target:
        out.append({"rule": "bullet_target", "note": "A bullet chart needs a target column.", "fix": "infer"})
    if spec.mark == "waterfall" and not any(c.get("kind") for c in result["columns"]) and "kind" not in cols:
        out.append({"rule": "waterfall_steps", "note": "A waterfall needs opening, movement and closing steps; use the cash waterfall analysis.", "fix": "none"})
    metric = spec.y or spec.value
    if metric in s.money and spec.format not in ("currency", "compact"):
        out.append({"rule": "currency_axis", "note": "Money should be shown as currency.", "fix": "format"})
    ccy = {r.get("currency") for r in result["rows"] if r.get("currency")}
    if len(ccy) > 1 and metric in s.money:
        out.append({"rule": "single_currency", "note": "This chart mixes currencies. Split by currency or convert to one.", "fix": "none"})
    return out


CATEGORY_MARKS = {"bar", "horizontal_bar", "stacked_bar", "grouped_bar", "treemap", "bullet", "waterfall", "small_multiples"}
TIME_MARKS = {"line", "area", "stacked_area", "calendar_heatmap"}


def fit_columns(spec: ChartSpec, s: Shape, changes: list[str]) -> ChartSpec:
    """x names a category or date column, y/value/target name number columns. Models often put the amount on x for a horizontal bar (the axis it is drawn on);
    that draws amounts as labels and names as NaN, so swap or pick the right column from the data."""
    dims = ([s.time] if s.time else []) + s.cats
    if (not dims and not s.measures) or spec.mark in ("kpi", "table", "gauge", "scatter", "sankey"):
        return spec
    upd: dict = {}
    x, y = spec.x, spec.y
    if x in s.measures and (y in dims or y is None):
        x, y = y, x
        changes.append("Put the names on the labels and the amounts on the bars")
    if spec.mark in TIME_MARKS and s.time and x != s.time:
        x = s.time
    one_date = s.time is not None and s.cat_counts.get(s.time, 0) <= 1
    if spec.mark in CATEGORY_MARKS and x == s.time and one_date and any(s.cat_counts.get(d, 0) > 1 for d in s.cats):
        x = None        # every row has the same date: label the bars by name instead
    if x not in dims and dims:
        want = s.time if spec.mark in TIME_MARKS and s.time else None
        if not want:   # bars: a name column with more than one value beats a date that is the same on every row
            want = next((d for d in s.cats if s.cat_counts.get(d, 0) > 1), s.cats[0] if s.cats else s.time)
        x = want
    if y is not None and (y not in s.measures or (spec.mark == "bullet" and y == spec.target)) and s.measures:
        y = next((m for m in s.measures if m != spec.target), s.measures[0])
    if spec.mark == "treemap" and spec.value not in s.measures and s.measures:
        upd["value"] = y if y in s.measures else s.measures[0]
    if spec.target is not None and spec.target not in s.measures:
        upd["target"] = None
    if y is None and spec.value is None and s.measures and spec.mark not in ("treemap",):
        y = s.measures[0]
    if x != spec.x:
        upd["x"] = x
    if y != spec.y:
        upd["y"] = y
    return spec.model_copy(update=upd) if upd else spec


def fit(spec: ChartSpec, result: dict) -> tuple[ChartSpec, list[str]]:
    """Apply the repairs. Returns the spec and the plain-English list of what changed (shown in the studio panel)."""
    changes: list[str] = []
    s = shape_of(result)
    spec = fit_columns(spec, s, changes)
    for p in check(spec, result):
        if p["fix"] == "infer":
            new = infer(result)
            if new.mark != spec.mark:
                changes.append(f"Changed {spec.mark.replace('_', ' ')} to {new.mark.replace('_', ' ')}")
            spec = new
            break
    for p in check(spec, result):
        if p["fix"] == "top_n":
            spec = spec.model_copy(update={"top_n": MAX_BARS if spec.mark != "stacked_area" else MAX_COLOURS})
            changes.append(f"Limited to the top {spec.top_n} with an Others group")
        elif p["fix"] == "sort":
            spec = spec.model_copy(update={"sort": "desc"})
            changes.append("Sorted the bars")
        elif p["fix"] == "format":
            spec = spec.model_copy(update={"format": "currency"})
    if (spec.y or spec.value) in s.money and spec.format is None:
        spec = spec.model_copy(update={"format": "currency"})
    return spec, changes
