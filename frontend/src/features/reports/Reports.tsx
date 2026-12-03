import { Printer } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable, type Col } from "@/components/ui/DataTable";
import { CheckField, DateField, MultiSelect, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, ErrorState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { toast, useCan } from "@/lib/store";

/** RPT-08: every report shows who ran it, when, with which filters and the data-as-of date; export keeps the same header. */
export function ReportView({ res, runId, onSave }: { res: any; runId?: string; onSave?: () => void }) {
  const h = res.header ?? {};
  const cols: Col<any>[] = (res.columns ?? []).map((c: any) => ({ key: c.key, label: c.label, align: c.kind === "money" || c.kind === "int" ? "right" : "left", render: (r: any) => (c.kind === "money" ? <Money value={r[c.key]} ccy="USD" hideCcy /> : r[c.key] == null || r[c.key] === "" ? "" : String(r[c.key])) }));
  return (
    <div className="space-y-2">
      <div className="rounded-lg border border-line bg-surface-alt p-3 text-xs text-ink-soft">
        <p className="text-sm font-semibold text-ink">{h.report}{h.variant ? ` · ${h.variant}` : ""}</p>
        <p>{h.company} · run by {h.user} · {fmtDateTime(h.generated_at)} · data as of {fmtDate(h.data_as_of)} · filters: {h.filters && Object.keys(h.filters).length ? JSON.stringify(h.filters) : "none"}</p>
      </div>
      <div className="flex flex-wrap gap-2 print:hidden">
        {runId && ["pdf", "csv", "xlsx"].map((f) => <button key={f} className="btn btn-sm" onClick={() => api.download(`/reports/runs/${runId}/download`, `report.${f}`, { format: f }).catch((e) => toast("err", e.message))}>{f.toUpperCase()}</button>)}
        <button className="btn btn-sm" onClick={() => window.print()}><Printer size={14} aria-hidden /> Print</button>{onSave && <button className="btn btn-sm" onClick={onSave}>Save this report</button>}
      </div>
      <DataTable columns={cols} rows={res.rows} rowKey={(r: any) => JSON.stringify(r)} columnPicker={false} caption={h.report ?? "Report"} emptyTitle="No rows for these filters" maxHeight="60vh" />
      {res.totals && <p className="text-sm text-ink-soft">Totals: {Object.entries(res.totals).map(([k, v]) => `${k.replace(/_/g, " ")} ${typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v) && k !== "count" ? fmtMoney(v, "USD", { hideCcy: true }) : String(v)}`).join(" · ")}</p>}
    </div>
  );
}

export function ReportLibrary() {
  useScreen("report-library", "Report library");
  const lib = useGet<any>("/reports/library");
  const defs = useGet<any>("/reports/definitions");
  const [key, setKey] = useState("");
  const [variant, setVariant] = useState("summary");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [asOf, setAsOf] = useState("current");
  const [accounts, setAccounts] = useState("");
  const [result, setResult] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const params = { date_from: from || undefined, date_to: to || undefined, as_of: key === "balance_summary" ? asOf : undefined, account_ids: accounts ? [accounts] : undefined };
  const run = useMut(() => api.post("/reports/run", { key, variant, params, save: true }), { onOk: setResult, invalidate: [["/reports/runs"]] });
  const runDef = useMut((id: string) => api.post(`/reports/definitions/${id}/run`), { onOk: (r) => setResult({ ...r, result: r.result }) });
  const save = useMut(() => api.post("/reports/definitions", { name, report_key: key, variant, config: params, shared: false }), { okMessage: "Report saved", onOk: () => setSaving(false) });
  const share = useMut((v: { id: string; shared: boolean }) => api.post(`/reports/definitions/${v.id}/share?shared=${v.shared}`), { okMessage: "Updated" });
  const del = useMut((id: string) => api.del(`/reports/definitions/${id}`), { okMessage: "Deleted" });
  const canBuild = useCan("reports.build");
  return (
    <div>
      <PageHeader screenId="report-library" title="Report library" subtitle="Standard reports in summary and detailed form." actions={<Link className="btn no-underline" to="/reports/scheduled">Scheduled reports</Link>} />
      <div className="grid gap-3 lg:grid-cols-3">
        <Card title="Run a report" className="lg:col-span-1">
          <div className="space-y-3">
            <SelectField label="Report" value={key} placeholder="Choose a report" onChange={(e) => { setKey(e.target.value); setResult(null); }} options={(lib.data?.items ?? []).filter((r: any) => r.allowed).map((r: any) => ({ value: r.key, label: r.label }))} help={lib.data?.items.find((r: any) => r.key === key)?.description} />
            <SelectField label="Level of detail" value={variant} onChange={(e) => setVariant(e.target.value)} options={[{ value: "summary", label: "Summary" }, { value: "detailed", label: "Detailed" }]} />
            <div className="grid grid-cols-2 gap-2"><DateField label="From" value={from} onChange={setFrom} /><DateField label="To" value={to} onChange={setTo} /></div>
            {key === "balance_summary" && <SelectField label="Balances" value={asOf} onChange={(e) => setAsOf(e.target.value)} options={[{ value: "current", label: "Current day" }, { value: "prior", label: "Prior day close" }]} />}
            <AccountPicker label="Account (optional)" value={accounts} onChange={setAccounts} />
            <button className="btn btn-primary w-full" disabled={!key || run.isPending} onClick={() => run.mutate(undefined)}>Run report</button>
          </div>
          {(defs.data?.items.length ?? 0) > 0 && <><h3 className="mb-1 mt-5 text-sm font-semibold">Saved reports</h3><ul className="divide-y divide-line text-sm">{defs.data.items.map((d: any) => <li key={d.id} className="flex items-center justify-between py-1.5"><button className="text-left underline-offset-2 hover:underline" onClick={() => runDef.mutate(d.id)}>{d.name}{d.shared && <Badge tone="info">shared</Badge>}</button>{d.mine && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => share.mutate({ id: d.id, shared: !d.shared })}>{d.shared ? "Unshare" : "Share"}</button><button className="btn btn-sm" aria-label={`Delete ${d.name}`} onClick={() => del.mutate(d.id)}>×</button></span>}</li>)}</ul></>}
        </Card>
        <div className="lg:col-span-2">
          {run.isPending ? <Skeleton rows={6} /> : result ? <ReportView res={result.result} runId={result.run_id} onSave={canBuild ? () => setSaving(true) : undefined} /> : <EmptyState title="Choose a report and press Run">Reports keep their filters and the run time in the header so you can reproduce them.</EmptyState>}
        </div>
      </div>
      <Modal open={saving} onClose={() => setSaving(false)} title="Save this report" size="sm" footer={<><button className="btn" onClick={() => setSaving(false)}>Cancel</button><button className="btn btn-primary" disabled={name.length < 2} onClick={() => save.mutate(undefined)}>Save</button></>}><TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} /></Modal>
    </div>
  );
}

export function ReportBuilder() {
  useScreen("report-builder", "Report builder");
  const src = useGet<any>("/reports/builder/sources");
  const [source, setSource] = useState("");
  const [cols, setCols] = useState<string[]>([]);
  const [groupBy, setGroupBy] = useState("");
  const [sort, setSort] = useState("");
  const [desc, setDesc] = useState(false);
  const [filters, setFilters] = useState<Record<string, any>>({});
  const [fcol, setFcol] = useState("");
  const [fval, setFval] = useState("");
  const [result, setResult] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [shared, setShared] = useState(false);
  const s = src.data?.sources?.[source];
  const cfg = { source, columns: cols, filters, group_by: groupBy || undefined, sort: sort || undefined, sort_dir: desc ? "desc" : "asc", totals: true };
  const run = useMut(() => api.post("/reports/builder/run", cfg), { onOk: setResult, invalidate: [] });
  const save = useMut(() => api.post("/reports/definitions", { name, report_key: "custom", variant: "custom", config: cfg, shared }), { okMessage: "Saved. You can schedule it now.", onOk: () => setSaving(false) });
  useEffect(() => { setCols([]); setFilters({}); setResult(null); setGroupBy(""); setSort(""); }, [source]);
  return (
    <div>
      <PageHeader screenId="report-builder" title="Report builder" subtitle="Choose what to report on, the columns, filters and grouping. Save it to reuse or schedule." />
      <div className="grid gap-3 lg:grid-cols-3">
        <Card title="Design">
          <div className="space-y-3">
            <SelectField label="Report on" value={source} placeholder="Choose a data source" onChange={(e) => setSource(e.target.value)} options={Object.entries(src.data?.sources ?? {}).map(([k, v]: any) => ({ value: k, label: v.label }))} />
            {s && <>
              <MultiSelect label="Columns" value={cols} onChange={setCols} options={s.columns.map((c: any) => ({ value: c.key, label: c.label }))} placeholder="Choose columns" />
              <SelectField label="Group by" value={groupBy} placeholder="No grouping" onChange={(e) => setGroupBy(e.target.value)} options={s.group_by.map((g: string) => ({ value: g, label: s.columns.find((c: any) => c.key === g)?.label ?? g }))} />
              <div className="grid grid-cols-[1fr_auto] items-end gap-2"><SelectField label="Sort by" value={sort} placeholder="Default" onChange={(e) => setSort(e.target.value)} options={s.columns.map((c: any) => ({ value: c.key, label: c.label }))} /><CheckField label="Descending" checked={desc} onChange={setDesc} /></div>
              <fieldset><legend className="label">Filter</legend>
                <div className="flex gap-2"><SelectField label="" aria-label="Filter column" value={fcol} placeholder="Column" onChange={(e) => setFcol(e.target.value)} options={s.columns.map((c: any) => ({ value: c.key, label: c.label }))} /><TextField label="" aria-label="Filter value" value={fval} placeholder="contains / equals" onChange={(e) => setFval(e.target.value)} /><button className="btn" disabled={!fcol || !fval} onClick={() => { const kind = s.columns.find((c: any) => c.key === fcol)?.kind; setFilters({ ...filters, [fcol]: kind === "text" ? { contains: fval } : kind === "date" ? { from: fval } : kind === "money" ? { min: fval } : fval }); setFval(""); }}>Add</button></div>
                <ul className="mt-2 flex flex-wrap gap-1">{Object.entries(filters).map(([k, v]) => <li key={k} className="chip bg-brand-50 text-brand-800">{k}: {JSON.stringify(v)}<button className="ml-1" aria-label={`Remove filter ${k}`} onClick={() => { const n = { ...filters }; delete n[k]; setFilters(n); }}>×</button></li>)}</ul></fieldset>
              <div className="flex gap-2"><button className="btn btn-primary flex-1" disabled={!cols.length || run.isPending} onClick={() => run.mutate(undefined)}>Run</button><button className="btn" disabled={!cols.length} onClick={() => setSaving(true)}>Save</button></div></>}
          </div>
        </Card>
        <div className="lg:col-span-2">{run.isPending ? <Skeleton rows={6} /> : result ? <ReportView res={result} /> : <EmptyState title="Design a report and press Run" />}</div>
      </div>
      <Modal open={saving} onClose={() => setSaving(false)} title="Save report" size="sm" footer={<><button className="btn" onClick={() => setSaving(false)}>Cancel</button><button className="btn btn-primary" disabled={name.length < 2} onClick={() => save.mutate(undefined)}>Save</button></>}><div className="space-y-3"><TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} /><CheckField label="Share with my company" checked={shared} onChange={setShared} /></div></Modal>
    </div>
  );
}

export function ScheduledReports() {
  useScreen("scheduled-reports", "Scheduled reports");
  const nav = useNavigate();
  const defs = useGet<any>("/reports/definitions");
  const sch = useGet<any>("/reports/schedules");
  const runs = useGet<any>("/reports/runs", { limit: 30 });
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<any>({ definition_id: "", frequency: "daily", time_of_day: "07:00", day: "", portal: true, email: false, file_exchange: false, format: "pdf" });
  const add = useMut(() => api.post("/reports/schedules", { definition_id: f.definition_id, frequency: f.frequency, time_of_day: f.time_of_day, day: f.day ? Number(f.day) : undefined, delivery: { portal: f.portal, email: f.email, file_exchange: f.file_exchange }, format: f.format }), { okMessage: "Schedule saved", onOk: () => setAdding(false) });
  const del = useMut((id: string) => api.del(`/reports/schedules/${id}`), { okMessage: "Schedule removed" });
  const run = useGet<any>(open ? `/reports/runs/${open}` : null);
  void nav;
  return (
    <div>
      <PageHeader screenId="scheduled-reports" title="Scheduled reports" subtitle="Reports are delivered as secure links, never as attachments." actions={<button className="btn btn-primary" onClick={() => setAdding(true)} disabled={!defs.data?.items.length}>New schedule</button>} />
      {!defs.isLoading && !defs.data?.items.length && <div className="mb-3"><Alert tone="info" title="Save a report first">Run a report from the <Link to="/reports/library">library</Link> or <Link to="/reports/builder">builder</Link> and choose Save. Then you can schedule it.</Alert></div>}
      <DataTable columns={[{ key: "report", label: "Report", render: (s: any) => <span className="font-medium">{s.report}</span> }, { key: "frequency", label: "Repeats", render: (s: any) => `${s.frequency}${s.day ? ` (day ${s.day})` : ""} at ${s.time_of_day}` }, { key: "delivery", label: "Delivery", render: (s: any) => Object.entries(s.delivery_json ?? {}).filter(([, v]) => v).map(([k]) => k.replace(/_/g, " ")).join(", ") }, { key: "format", label: "Format" }, { key: "next_run_at", label: "Next run", render: (s: any) => fmtDateTime(s.next_run_at) }, { key: "d", label: "", render: (s: any) => <button className="btn btn-sm" onClick={() => del.mutate(s.id)}>Remove</button> }]}
        rows={sch.data?.items} rowKey={(s: any) => s.id} loading={sch.isLoading} error={sch.error} columnPicker={false} caption="Schedules" emptyTitle="No schedules" />
      <h2 className="mb-2 mt-6">Your report inbox</h2>
      <DataTable columns={[{ key: "report_key", label: "Report", render: (r: any) => <span className={r.read ? "" : "font-semibold"}>{r.report_key}</span> }, { key: "created_at", label: "Run", render: (r: any) => fmtDateTime(r.created_at) }, { key: "rows", label: "Rows", align: "right" }, { key: "read", label: "", render: (r: any) => (r.read ? "" : <Badge tone="info">New</Badge>) }]}
        rows={runs.data?.items} rowKey={(r: any) => r.id} loading={runs.isLoading} onRowClick={(r: any) => setOpen(r.id)} columnPicker={false} caption="Report runs" emptyTitle="Nothing in your inbox" />
      <Modal open={!!open} onClose={() => setOpen(null)} title="Report" size="xl">{run.data ? <ReportView res={run.data.result_json} runId={run.data.id} /> : <Skeleton />}</Modal>
      <Modal open={adding} onClose={() => setAdding(false)} title="New schedule" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={!f.definition_id || (!f.portal && !f.email && !f.file_exchange) || (f.frequency !== "daily" && !f.day)} onClick={() => add.mutate(undefined)}>Save</button></>}>
        <div className="grid gap-3 sm:grid-cols-2"><div className="sm:col-span-2"><SelectField label="Saved report" value={f.definition_id} placeholder="Choose" onChange={(e) => setF({ ...f, definition_id: e.target.value })} options={(defs.data?.items ?? []).map((d: any) => ({ value: d.id, label: d.name }))} /></div><SelectField label="Repeats" value={f.frequency} onChange={(e) => setF({ ...f, frequency: e.target.value })} options={["daily", "weekly", "monthly"]} /><TextField label="Time (bank time)" type="time" value={f.time_of_day} onChange={(e) => setF({ ...f, time_of_day: e.target.value })} />{f.frequency !== "daily" && <TextField label={f.frequency === "weekly" ? "Weekday (1 = Monday to 7)" : "Day of month (1 to 28)"} type="number" value={f.day} onChange={(e) => setF({ ...f, day: e.target.value })} />}<SelectField label="Format" value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })} options={["pdf", "csv", "xlsx"]} />
          <fieldset className="sm:col-span-2"><legend className="label">Deliver to</legend><div className="flex flex-wrap gap-4"><CheckField label="My report inbox" checked={f.portal} onChange={(v) => setF({ ...f, portal: v })} /><CheckField label="Email me a secure link" checked={f.email} onChange={(v) => setF({ ...f, email: v })} /><CheckField label="File exchange" checked={f.file_exchange} onChange={(v) => setF({ ...f, file_exchange: v })} /></div></fieldset></div>
      </Modal>
    </div>
  );
}

export function RunPage() {
  const { id = "" } = useParams();
  useScreen("scheduled-reports", "Report");
  const run = useGet<any>(`/reports/runs/${id}`);
  if (run.isLoading) return <Skeleton />;
  if (run.error) return <ErrorState error={run.error} />;
  return <div><PageHeader screenId="scheduled-reports" title={run.data.report_key} back={{ to: "/reports/scheduled", label: "Scheduled reports" }} /><ReportView res={run.data.result_json} runId={run.data.id} /></div>;
}

/** Current-day and prior-day reports (ACCT-05): balances and activity side by side for chosen accounts. */
export function DayReport({ mode }: { mode: "current" | "prior" }) {
  useScreen(mode === "current" ? "current-day-report" : "prior-day-report", mode === "current" ? "Current-day report" : "Prior-day report");
  const [acct, setAcct] = useState("");
  const [tab, setTab] = useState("balances");
  const balances = useGet<any>(null);
  void balances;
  const bal = useRun("balance_summary", "detailed", { as_of: mode, account_ids: acct ? [acct] : undefined });
  const act = useRun("transaction_detail", "detailed", { date_from: undefined, date_to: undefined, account_ids: acct ? [acct] : undefined }, tab === "activity");
  const refresh = useMut(() => api.post("/accounts/refresh", {}), { okMessage: "Refreshed from the core system", onOk: () => { bal.refetch(); act.refetch(); } });
  const canRefresh = useCan("accounts.refresh");
  return (
    <div>
      <PageHeader screenId={mode === "current" ? "current-day-report" : "prior-day-report"} title={mode === "current" ? "Current-day report" : "Prior-day report"} subtitle={mode === "current" ? "Today's balances and activity as they happen." : "The prior business day's closing balances and activity."} actions={mode === "current" && canRefresh && <button className="btn" onClick={() => refresh.mutate(undefined)} disabled={refresh.isPending}>Refresh now</button>} />
      <div className="mb-3 w-80"><AccountPicker label="Account" value={acct} onChange={setAcct} /></div>
      <Tabs tabs={[{ key: "balances", label: "Balances" }, { key: "activity", label: "Activity" }]} value={tab} onChange={setTab} />
      {tab === "balances" ? (bal.isLoading ? <Skeleton /> : bal.data && <ReportView res={bal.data.result} />) : (act.isLoading ? <Skeleton /> : act.data && <ReportView res={act.data.result} />)}
    </div>
  );
}
import { useQuery } from "@tanstack/react-query";
function useRun(key: string, variant: string, params: any, enabled = true) {
  return useQuery<any>({ queryKey: ["run", key, variant, params], enabled, queryFn: () => api.post("/reports/run", { key, variant, params, save: false }) });
}

export function Statements() {
  useScreen("statements", "Statements");
  const [acct, setAcct] = useState("");
  const [kind, setKind] = useState("");
  const [year, setYear] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [month, setMonth] = useState("");
  const q = useGet<any>("/statements", { account_id: acct || undefined, kind: kind || undefined, year: year || undefined, limit: 200 });
  const analysis = useMut(() => api.post("/statements/analysis", { account_id: acct, month }), { okMessage: "Analysis statement ready" });
  const years = useMemo(() => { const y = new Date().getFullYear(); return Array.from({ length: 8 }, (_, i) => String(y - i)); }, []);
  const zip = () => api.downloadPost("/statements/zip", { ids: [...sel] }, "statements.zip").catch((e: any) => toast("err", e.message));
  return (
    <div>
      <PageHeader screenId="statements" title="Statements" subtitle={q.data ? `Kept for ${q.data.archive_years} years · ${q.data.total} statements` : undefined} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-4"><AccountPicker label="Account" value={acct} onChange={setAcct} perm="statements.view" /><SelectField label="Type" value={kind} placeholder="All" onChange={(e) => setKind(e.target.value)} options={[{ value: "monthly", label: "Monthly" }, { value: "analysis", label: "Analysis" }]} /><SelectField label="Year" value={year} placeholder="All years" onChange={(e) => setYear(e.target.value)} options={years} />
        <div className="flex items-end gap-2"><TextField label="Analysis month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} className="flex-1" /><button className="btn" disabled={!acct || !month} onClick={() => analysis.mutate(undefined)}>Create</button></div></div>
      {sel.size > 0 && <div className="mb-2 flex items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm"><strong>{sel.size} selected</strong><button className="btn btn-sm btn-primary" onClick={zip}>Download ZIP</button></div>}
      <DataTable columns={[{ key: "account", label: "Account" }, { key: "period", label: "Period", render: (s: any) => `${fmtDate(s.period_start)} to ${fmtDate(s.period_end)}` }, { key: "kind", label: "Type", render: (s: any) => <Badge tone={s.kind === "analysis" ? "info" : "neutral"}>{s.kind}</Badge> }, { key: "closing_balance", label: "Closing balance", align: "right", render: (s: any) => <Money value={s.closing_balance} ccy="USD" hideCcy /> }, { key: "a", label: "", render: (s: any) => <button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); api.blobUrl(`/statements/${s.id}/pdf`).then((u) => window.open(u, "_blank")).catch((er) => toast("err", er.message)); }}>Open PDF</button> }]}
        rows={q.data?.items} rowKey={(s: any) => s.id} loading={q.isLoading} error={q.error} selectable selected={sel} onSelect={setSel} columnPicker={false} caption="Statements" emptyTitle="No statements match" />
    </div>
  );
}

export function Documents() {
  useScreen("documents", "Documents");
  const [kind, setKind] = useState("");
  const [qs, setQs] = useState("");
  const [unread, setUnread] = useState(false);
  const q = useGet<any>("/documents", { kind: kind || undefined, q: qs || undefined, unread: unread || undefined });
  const [open, setOpen] = useState<any>(null);
  const read = useMut((v: { id: string; read: boolean }) => api.post(`/documents/${v.id}/read?read=${v.read}`), { invalidate: [["/documents"]], quiet: true });
  const kinds = useMemo(() => [...new Set<string>((q.data?.items ?? []).map((d: any) => d.kind))], [q.data]);
  return (
    <div>
      <PageHeader screenId="documents" title="Documents" subtitle="Notices, advices and tax forms from the bank. Unread items are in bold." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-4"><TextField label="Search" value={qs} onChange={(e) => setQs(e.target.value)} /><SelectField label="Type" value={kind} placeholder="All" onChange={(e) => setKind(e.target.value)} options={kinds} /><div className="pt-6"><CheckField label="Unread only" checked={unread} onChange={setUnread} /></div></div>
      <DataTable columns={[{ key: "title", label: "Title", render: (d: any) => <span className={d.read ? "" : "font-bold"}>{d.title}</span> }, { key: "kind", label: "Type" }, { key: "document_date", label: "Date", render: (d: any) => fmtDate(d.document_date) }, { key: "read", label: "", render: (d: any) => (d.read ? "" : <Badge tone="info">Unread</Badge>) }]}
        rows={q.data?.items} rowKey={(d: any) => d.id} loading={q.isLoading} error={q.error} total={q.data?.total} onRowClick={(d: any) => { setOpen(d); read.mutate({ id: d.id, read: true }); }} columnPicker={false} caption="Documents" emptyTitle="No documents" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.title ?? ""} size="sm" footer={<><button className="btn" onClick={() => read.mutate({ id: open.id, read: false }, { onSuccess: () => setOpen(null) })}>Mark unread</button><button className="btn btn-primary" onClick={() => api.blobUrl(`/documents/${open.id}/pdf`).then((u) => window.open(u, "_blank")).catch((e) => toast("err", e.message))}>Open PDF</button></>}><KV items={[["Type", open?.kind], ["Date", fmtDate(open?.document_date)]] as any} cols={1} /></Modal>
    </div>
  );
}

export function ExportCentre() {
  useScreen("export-centre", "Export centre");
  const meta = useGet<any>("/export-meta");
  const jobs = useGet<any>("/export-jobs", undefined, { refetchInterval: 3000 });
  const [source, setSource] = useState("transactions");
  const [format, setFormat] = useState("csv");
  const [acct, setAcct] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const start = useMut(() => api.post("/export-jobs", { source, format, filters: { ...(acct ? { account_ids: [acct] } : {}), date: from || to ? { from: from || undefined, to: to || undefined } : { preset: "last_30_days" } }, options: {} }), { okMessage: "Export started. It appears below when it is ready.", invalidate: [["/export-jobs"]] });
  const del = useMut((id: string) => api.del(`/export-jobs/${id}`), { invalidate: [["/export-jobs"]] });
  return (
    <div>
      <PageHeader screenId="export-centre" title="Export centre" subtitle="Large exports run in the background. Files stay for 7 days." />
      <Card title="New export" className="mb-3"><div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6"><SelectField label="What" value={source} onChange={(e) => setSource(e.target.value)} options={(meta.data?.sources ?? []).filter((s: any) => s.available).map((s: any) => ({ value: s.key, label: s.key.replace(/_/g, " ") }))} /><SelectField label="Format" value={format} onChange={(e) => setFormat(e.target.value)} options={(meta.data?.formats ?? []).map((f: any) => ({ value: f.key, label: f.key.toUpperCase() }))} /><AccountPicker label="Account" value={acct} onChange={setAcct} /><DateField label="From" value={from} onChange={setFrom} /><DateField label="To" value={to} onChange={setTo} /><button className="btn btn-primary mt-6" disabled={start.isPending} onClick={() => start.mutate(undefined)}>Start export</button></div></Card>
      <DataTable columns={[{ key: "created_at", label: "Requested", render: (j: any) => fmtDateTime(j.created_at) }, { key: "source", label: "Source" }, { key: "format", label: "Format", render: (j: any) => j.format.toUpperCase() }, { key: "status", label: "Status", render: (j: any) => <span className="flex items-center gap-2"><StatusBadge status={j.status === "done" ? "done" : j.status === "failed" ? "failed" : j.status === "running" ? "running" : "queued"} />{j.status === "running" && <span className="text-xs text-ink-muted">{j.progress}%</span>}</span> }, { key: "row_count", label: "Rows", align: "right" },
        { key: "a", label: "", render: (j: any) => <span className="flex gap-1">{j.status === "done" && <button className="btn btn-sm btn-primary" onClick={() => api.download(`/export-jobs/${j.id}/download`, j.filename ?? `export.${j.format}`).catch((e) => toast("err", e.message))}>Download</button>}<button className="btn btn-sm" aria-label="Delete export" onClick={() => del.mutate(j.id)}>×</button></span> }]}
        rows={jobs.data?.items} rowKey={(j: any) => j.id} loading={jobs.isLoading} columnPicker={false} caption="Exports" emptyTitle="No exports yet" />
    </div>
  );
}

export function BalanceHistory() {
  const { id = "" } = useParams();
  useScreen("balance-history", "Balance history");
  const a = useGet<any>(`/accounts/${id}`);
  const [preset, setPreset] = useState("last_90_days");
  const [type, setType] = useState("015");
  const [gran, setGran] = useState("daily");
  const h = useGet<any>(`/accounts/${id}/balance-history`, { preset, type_code: type, granularity: gran });
  const bt = useGet<any>(`/accounts/${id}/balances`);
  return (
    <div>
      <PageHeader screenId="balance-history" title="Balance history" subtitle={a.data?.nickname} back={{ to: `/accounts/${id}`, label: "Account" }} actions={<button className="btn" onClick={() => api.download("/export-jobs", "x").catch(() => undefined)} hidden>x</button>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><SelectField label="Period" value={preset} onChange={(e) => setPreset(e.target.value)} options={[["last_30_days", "30 days"], ["last_90_days", "90 days"], ["last_12_months", "12 months"], ["last_3_years", "3 years"], ["last_7_years", "7 years"]].map(([value, label]) => ({ value, label }))} /><SelectField label="Balance type" value={type} onChange={(e) => setType(e.target.value)} options={(bt.data?.items ?? []).filter((x: any) => x.bai_code).map((x: any) => ({ value: x.bai_code, label: `${x.label} (${x.bai_code})` }))} /><SelectField label="Detail" value={gran} onChange={(e) => setGran(e.target.value)} options={[{ value: "daily", label: "Daily" }, { value: "monthly", label: "Month end" }]} /></div>
      {h.isLoading ? <Skeleton /> : h.data && <DataTable columns={[{ key: "date", label: "Date", render: (p: any) => fmtDate(p.date) }, { key: "amount", label: "Balance", align: "right", render: (p: any) => <Money value={p.amount} ccy={h.data.currency} hideCcy /> }]} rows={h.data.points} rowKey={(p: any) => p.date} columnPicker={false} caption="Balance history" maxHeight="60vh" />}
    </div>
  );
}
