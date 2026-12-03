import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChartSpec } from "@/components/ui/ChartSpec";

describe("ChartSpec", () => {
  it("shows the title and takeaway and a KPI value from the data", () => {
    render(<ChartSpec spec={{ type: "kpi", title: "Wires last quarter", takeaway: "Up on the quarter before.", encodings: { value: "total" }, data: { rows: [{ total: "1250000.00" }] } }} />);
    expect(screen.getByText("Wires last quarter")).toBeTruthy();
    expect(screen.getByText("Up on the quarter before.")).toBeTruthy();
    expect(screen.getByText("1250000.00")).toBeTruthy();
  });
  it("says so when there is no data", () => {
    render(<ChartSpec spec={{ type: "bar", title: "Empty", encodings: { x: "a", y: "b" }, data: { rows: [] } }} />);
    expect(screen.getByText("No data for this period.")).toBeTruthy();
  });
  it("falls back to a table for marks without a drawing", () => {
    render(<ChartSpec spec={{ type: "sankey", title: "Flow", encodings: {}, data: { rows: [{ source: "A", target: "B", value: "5" }] } }} />);
    expect(screen.getByText("A")).toBeTruthy();
  });
  it("warns when rows were cut off", () => {
    render(<ChartSpec spec={{ type: "kpi", title: "T", encodings: { value: "v" }, data: { rows: [{ v: 1 }], truncated: true } }} />);
    expect(screen.getByText(/first rows only/)).toBeTruthy();
  });
});
