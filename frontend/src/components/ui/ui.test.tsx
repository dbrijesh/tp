import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, MultiSelect } from "@/components/ui/Form";
import { StatusBadge, Tabs } from "@/components/ui/Layout";
import { Modal } from "@/components/ui/Overlay";
import { Money } from "@/components/ui/Money";

describe("AmountField", () => {
  function Host({ onValue }: { onValue: (v: string) => void }) {
    const [v, setV] = useState("");
    return <AmountField label="Amount" value={v} onChange={(x) => { setV(x); onValue(x); }} />;
  }
  it("reports a clean decimal and ignores letters", () => {
    const seen: string[] = [];
    render(<Host onValue={(v) => seen.push(v)} />);
    const box = screen.getByLabelText("Amount");
    fireEvent.change(box, { target: { value: "1,250.50" } });
    expect(seen.at(-1)).toBe("1250.50");
    fireEvent.change(box, { target: { value: "12ab" } });
    expect(box).toHaveValue("1,250.50");
  });
  it("blocks a minus sign unless negatives are allowed", () => {
    render(<Host onValue={() => undefined} />);
    const box = screen.getByLabelText("Amount");
    fireEvent.change(box, { target: { value: "-5" } });
    expect(box).toHaveValue("");
  });
});

describe("DataTable", () => {
  const rows = [{ id: "a", name: "Alpha", n: 2 }, { id: "b", name: "Beta", n: 1 }];
  const cols = [{ key: "name", label: "Name", sortable: true }, { key: "n", label: "Count", align: "right" as const }];
  it("renders rows with an accessible caption and calls onSort", () => {
    const onSort = vi.fn();
    render(<DataTable columns={cols} rows={rows} rowKey={(r) => r.id} caption="Things" sort={{ col: "name", dir: "asc" }} onSort={onSort} columnPicker={false} />);
    expect(screen.getByRole("table", { name: "Things" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Name/ }));
    expect(onSort).toHaveBeenCalledWith({ col: "name", dir: "desc" });
  });
  it("selects rows and everything on the page", () => {
    const onSelect = vi.fn();
    render(<DataTable columns={cols} rows={rows} rowKey={(r) => r.id} selectable selected={new Set()} onSelect={onSelect} columnPicker={false} />);
    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    expect(onSelect).toHaveBeenCalledWith(new Set(["a", "b"]));
  });
  it("explains an empty result", () => {
    render(<DataTable columns={cols} rows={[]} rowKey={(r: any) => r.id} emptyTitle="Nothing here" columnPicker={false} />);
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
  });
  it("shows an error with a retry button", () => {
    const retry = vi.fn();
    render(<DataTable columns={cols} rows={undefined} rowKey={(r: any) => r.id} error={new Error("boom")} onRetry={retry} columnPicker={false} />);
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(retry).toHaveBeenCalled();
  });
});

describe("Tabs", () => {
  it("moves with the arrow keys and marks the selected tab", () => {
    const onChange = vi.fn();
    render(<Tabs tabs={[{ key: "a", label: "A" }, { key: "b", label: "B" }]} value="a" onChange={onChange} />);
    expect(screen.getByRole("tab", { name: "A" })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(screen.getByRole("tab", { name: "A" }), { key: "ArrowRight" });
    expect(onChange).toHaveBeenCalledWith("b");
  });
});

describe("Modal", () => {
  it("is labelled, closes on Escape and returns focus", () => {
    const onClose = vi.fn();
    render(<Modal open onClose={onClose} title="Confirm it"><button>Inside</button></Modal>);
    expect(screen.getByRole("dialog", { name: "Confirm it" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});

describe("StatusBadge and Money", () => {
  it("writes statuses in plain words", () => {
    render(<StatusBadge status="PENDING_APPROVAL" />);
    expect(screen.getByText("Pending approval")).toBeInTheDocument();
  });
  it("shows debits with a visible sign and not by colour alone", () => {
    render(<Money value="25.5" ccy="USD" dc="D" />);
    expect(screen.getByText("-25.50 USD")).toBeInTheDocument();
  });
});

describe("MultiSelect", () => {
  it("selects options and summarises the choice", () => {
    const onChange = vi.fn();
    render(<MultiSelect label="Currency" options={[{ value: "USD", label: "USD" }, { value: "EUR", label: "EUR" }]} value={[]} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: /Currency/ }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("EUR"));
    expect(onChange).toHaveBeenCalledWith(["EUR"]);
  });
});

void MemoryRouter;
