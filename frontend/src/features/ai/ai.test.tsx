import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { FactProvider, Rich } from "./Facts";
import { Mark, compact, fitColumns } from "./Marks";

beforeAll(() => {
  (globalThis as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});

const facts = { F1: { id: "F1", label: "Debits", text: "$95.8M", delta_text: "+$95.8M", pct_text: "+26.3%", unit: "currency", sign: 1 } };
const result = (rows: any[], cols: any[]) => ({ result_id: "r", columns: cols, rows, row_count: rows.length });

describe("fact chips", () => {
  it("draws tokens as chips with server text and never shows the token", () => {
    render(<FactProvider facts={facts as any}><p><Rich text="Debits rose {{F1|delta}} ({{F1|pct}})." /></p></FactProvider>);
    expect(screen.getByRole("button", { name: /\+\$95\.8M/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+26\.3%/ })).toBeTruthy();
    expect(document.body.textContent).not.toContain("{{");
  });
});

describe("marks", () => {
  it("formats compact money", () => { expect(compact(95767158.61)).toBe("$95.8M"); expect(compact(-1200000, "EUR")).toBe("−€1.2M"); });
  it("draws a bullet chart with actual and target", () => {
    const cols = [{ name: "acct", label: "Account", kind: "dimension" }, { name: "a", label: "A", kind: "measure", money: true }, { name: "t", label: "T", kind: "measure", money: true }];
    render(<Mark spec={{ mark: "bullet", x: "acct", y: "a", target: "t" }} result={result([{ acct: "Ops 1", a: "50", t: "100" }], cols) as any} />);
    expect(screen.getByRole("list", { name: /against target/i })).toBeTruthy();
  });
  it("falls back to a table for an unknown mark and says so for no data", () => {
    const cols = [{ name: "x", label: "X", kind: "dimension" }];
    const { unmount } = render(<Mark spec={{ mark: "map" }} result={result([{ x: "a" }], cols) as any} />);
    expect(screen.getByRole("table")).toBeTruthy(); unmount();
    render(<Mark spec={{ mark: "line" }} result={result([], cols) as any} />);
    expect(screen.getByText(/No data/)).toBeTruthy();
  });
  it("draws a waterfall and a treemap as accessible images", () => {
    const wf = [{ name: "label", label: "L", kind: "dimension" }, { name: "amount", label: "A", kind: "measure", money: true }, { name: "kind", label: "K", kind: "dimension" }];
    const { unmount } = render(<Mark spec={{ mark: "waterfall" }} result={result([{ label: "Opening", amount: "100", kind: "total" }, { label: "In", amount: "50", kind: "delta" }, { label: "Closing", amount: "150", kind: "total" }], wf) as any} />);
    expect(screen.getByRole("img", { name: /waterfall/i })).toBeTruthy(); unmount();
    render(<Mark spec={{ mark: "treemap", x: "e", value: "v" }} result={result([{ e: "A", v: "10" }, { e: "B", v: "5" }], [{ name: "e", label: "E", kind: "dimension" }, { name: "v", label: "V", kind: "measure", money: true }]) as any} />);
    expect(screen.getByRole("img", { name: /treemap/i })).toBeTruthy();
  });
  it("swaps a chart that has the amount on the label axis", () => {
    const cols = [{ name: "recipient", label: "R", kind: "dimension" }, { name: "amount", label: "A", kind: "measure", money: true }];
    const res = result([{ recipient: "Acme", amount: "1892679.66" }], cols) as any;
    expect(fitColumns({ mark: "horizontal_bar", x: "amount", y: "recipient" }, res)).toMatchObject({ x: "recipient", y: "amount" });
    render(<Mark spec={{ mark: "horizontal_bar", x: "amount", y: "recipient" }} result={res} />);
    expect(document.body.textContent).toContain("Acme");
    expect(document.body.textContent).not.toContain("NaN");
  });
});
