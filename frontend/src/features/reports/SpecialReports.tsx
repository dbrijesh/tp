import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { DateRangePicker, type DateSpec } from "@/components/ui/DateRange";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { toast, useCan } from "@/lib/store";

/** Reports the bank's host systems produce for you: ACH returns, account analysis statements, EDI reports and more. Open, search, print or download them. */
export function SpecialReports() {
  useScreen("special-reports", "Special reports");
  const canExport = useCan("reports.special.export");
  const meta = useGet<any>("/special-reports/meta");
  const accts = useGet<any>("/accounts/picker", { limit: 300 });
  const [product, setProduct] = useState("");
  const [account, setAccount] = useState("");
  const [unread, setUnread] = useState("");
  const [date, setDate] = useState<DateSpec>({ preset: "last_30_days" });
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string>("");
  const list = useGet<any>("/special-reports", { product: product || undefined, account_id: account || undefined, unread: unread || undefined, date_from: date.from, date_to: date.to, limit: 100 });
  const found = useGet<any>(q.trim().length >= 2 ? "/special-reports/search" : null, { q: q.trim() });
  const zip = useMut(async () => {
    const r: Response = await api.post("/special-reports/zip", { ids: [...picked] }, { raw: true });
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a"); a.href = url; a.download = "special-reports.zip"; a.click(); URL.revokeObjectURL(url);
  }, { quiet: false });
  const products = meta.data?.products ?? [];

  return (
    <div className="space-y-3">
      <PageHeader screenId="special-reports" title="Special reports" subtitle="Reports from the bank's systems, ready when you are. New ones are in bold." />
      {meta.data && products.length === 0 && <Alert tone="info">You are not set up for any special reports yet. Ask your bank contact to add the reports you need.</Alert>}
      <Card>
        <div className="grid gap-3 md:grid-cols-4">
          <SelectField label="Report" value={product} onChange={(e) => setProduct(e.target.value)} options={[{ value: "", label: "All reports" }, ...products.map((p: any) => ({ value: p.code, label: p.name }))]} />
          <SelectField label="Account" value={account} onChange={(e) => setAccount(e.target.value)} options={[{ value: "", label: "All accounts" }, ...(accts.data?.items ?? []).map((a: any) => ({ value: a.id, label: a.label ?? a.name ?? a.id }))]} />
          <SelectField label="Show" value={unread} onChange={(e) => setUnread(e.target.value)} options={[{ value: "", label: "Read and unread" }, { value: "true", label: "Unread only" }, { value: "false", label: "Read only" }]} />
          <TextField label="Search inside reports" value={q} onChange={(e) => setQ(e.target.value)} help="An account number, amount, trace number or any words." />
        </div>
        <div className="mt-3"><DateRangePicker value={date} onChange={setDate} domain="transactions" showField={false} label="Report date" /></div>
      </Card>

      {q.trim().length >= 2 && (
        <Card title={`Found in reports${found.data ? ` (${found.data.items.length})` : ""}`}>
          {found.data?.items.length === 0 && <p className="text-sm text-ink-muted">Nothing matches "{q}". Check the spelling or try fewer words.</p>}
          <ul className="space-y-2">{(found.data?.items ?? []).map((h: any, i: number) => (
            <li key={i}><button className="text-left underline" onClick={() => setOpen(h.report_id)}>{h.report.title}, page {h.page}</button><p className="font-mono text-xs text-ink-muted">{h.snippet}</p></li>
          ))}</ul>
        </Card>
      )}

      <DataTable
        columns={[
          { key: "title", label: "Report", render: (r: any) => <span className={r.unread ? "font-semibold" : ""}>{r.title}{r.unread && <Badge tone="info">New</Badge>}</span> },
          { key: "report_date", label: "Date" }, { key: "pages", label: "Pages", align: "right" }, { key: "format", label: "Type", render: (r: any) => String(r.format).replace("_", " ") },
        ]}
        rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => setOpen(r.id)} caption="Special reports" emptyTitle="No reports match" columnPicker={false}
        selectable={canExport} selected={picked} onSelect={setPicked}
      />
      {canExport && picked.size > 0 && <div><button className="btn btn-secondary" disabled={zip.isPending} onClick={() => zip.mutate(undefined)}>Download {picked.size} as ZIP</button></div>}
      {open && <Viewer id={open} canExport={canExport} onClose={() => { setOpen(""); list.refetch(); }} />}
    </div>
  );
}

function Viewer({ id, canExport, onClose }: { id: string; canExport: boolean; onClose: () => void }) {
  const info = useGet<any>(`/special-reports/${id}`);
  const [start, setStart] = useState(1);
  const [find, setFind] = useState("");
  const isText = info.data?.format === "print_image";
  const pages = useGet<any>(isText ? `/special-reports/${id}/pages` : null, { start, count: 1, find: find || undefined });
  const table = useGet<any>(info.data && ["x12", "csv"].includes(info.data.format) ? `/special-reports/${id}/table` : null);
  const marked = useRef(false);
  useEffect(() => { if (info.data && !marked.current) { marked.current = true; api.post(`/special-reports/${id}/read`, {}).catch(() => undefined); } }, [info.data, id]);
  const total = pages.data?.total ?? info.data?.pages ?? 1;
  const matches: number[] = pages.data?.matches ?? [];
  const dl = (format: string) => api.download(`/special-reports/${id}/download`, `${info.data?.product_code ?? "report"}.${format === "pdf" ? "pdf" : info.data?.format === "csv" ? "csv" : info.data?.format === "pdf" ? "pdf" : "txt"}`, { format }).catch((e) => toast("err", e.message));
  const text = find && matches.length ? (pages.data?.pages ?? [])[0] : (pages.data?.pages ?? [])[0];
  return (
    <Card title={info.data?.title ?? "Report"} actions={<button className="btn btn-secondary" onClick={onClose}>Close</button>}>
      {info.data?.hidden_pages > 0 && <Alert tone="info">{info.data.hidden_pages} page(s) are for accounts you cannot see, so they are not shown.</Alert>}
      <div className="mb-2 flex flex-wrap items-end gap-2">
        {isText && (
          <>
            <button className="btn btn-secondary" disabled={start <= 1} onClick={() => setStart(start - 1)}>Previous page</button>
            <span className="text-sm" aria-live="polite">Page {Math.min(start, total)} of {total}</span>
            <button className="btn btn-secondary" disabled={start >= total} onClick={() => setStart(start + 1)}>Next page</button>
            <TextField label="Find in this report" value={find} onChange={(e) => { setFind(e.target.value); setStart(1); }} />
            {find && matches.length > 0 && <span className="text-sm">On pages {matches.join(", ")} <button className="underline" onClick={() => setStart(matches.find((m) => m > start) ?? matches[0])}>Next match</button></span>}
            {find && matches.length === 0 && pages.data && <span className="text-sm text-ink-muted">Not found</span>}
          </>
        )}
        {canExport && <span className="ml-auto flex gap-2">
          {isText && <button className="btn btn-secondary" onClick={() => dl("pdf")}>Download PDF</button>}
          <button className="btn btn-secondary" onClick={() => dl("original")}>Download</button>
          {isText && <button className="btn btn-secondary" onClick={() => window.print()}>Print</button>}
        </span>}
      </div>
      {isText && <pre className="max-h-[60vh] overflow-auto rounded border border-line bg-surface-2 p-3 font-mono text-xs leading-tight" tabIndex={0} aria-label="Report text">{text?.text ?? (pages.isLoading ? "Loading..." : "")}</pre>}
      {table.data?.kind === "x12" && <DataTable columns={[{ key: "no", label: "#" }, { key: "segment", label: "Segment" }, { key: "label", label: "Meaning" }, { key: "elements", label: "Values", render: (r: any) => r.elements.join("  |  ") }]} rows={table.data.rows} rowKey={(r: any) => r.no} caption="EDI segments" columnPicker={false} />}
      {table.data?.kind === "csv" && <DataTable columns={(table.data.header ?? []).map((h: string, i: number) => ({ key: String(i), label: h, render: (r: any) => r[i] }))} rows={table.data.rows} rowKey={(r: any) => r.join("|")} caption="CSV preview" columnPicker={false} />}
      {info.data?.format === "pdf" && <p className="text-sm text-ink-muted">This report is a PDF. Use Download to open it.</p>}
    </Card>
  );
}
