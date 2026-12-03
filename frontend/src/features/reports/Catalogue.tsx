import { useMemo, useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Skeleton, StatusBadge } from "@/components/ui/Layout";

const PRESETS = ["today", "yesterday", "last_7", "last_30", "mtd", "ytd", "custom"];

/** One screen for the 191-report catalogue: search, pick a report, choose Summary or Detail, set dates, run. Clients and bank staff use the same page on different paths. */
export function ReportCatalogue({ staff = false }: { staff?: boolean }) {
  useScreen("report-catalogue", "Report catalogue");
  const base = staff ? "/sam/reports" : "/reports";
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const list = useGet<any>(`${base}/catalog`, { q: q || undefined, category: cat || undefined });
  const [sel, setSel] = useState<any>(null);
  const [variant, setVariant] = useState("summary");
  const [preset, setPreset] = useState("last_30");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [res, setRes] = useState<any>(null);
  const run = useMut(() => api.post<any>(`${base}/${sel.id}/run`, { variant, params: { date_range: preset === "custom" ? { preset, from, to } : { preset } }, format: "json" }), { onOk: setRes });
  const fav = useMut((id: string) => api.post(`/report-favourites/${id}`, {}), { okMessage: "Added to favourites" });
  const rows = useMemo(() => (list.data?.items ?? []) as any[], [list.data]);
  const usesDates = sel?.parameters?.includes("date_range");
  const [freq, setFreq] = useState("business_days");
  const [at, setAt] = useState("07:00");
  const [fmt, setFmt] = useState("pdf");
  const subs = useGet<any>(staff ? null : "/report-subscriptions");
  const add = useMut(() => api.post("/report-subscriptions", { report_id: sel.id, variant, params: { date_range: { preset } }, frequency: freq, day: freq === "weekly" || freq === "monthly_nth" ? 1 : undefined, time_of_day: at, format: fmt, delivery: ["inbox"] }), { okMessage: "Scheduled. Results arrive in your inbox.", onOk: () => subs.refetch() });
  const toggle = useMut((v: any) => api.post(`/report-subscriptions/${v.id}/active?active=${v.on}`, {}), { onOk: () => subs.refetch() });
  const del = useMut((id: string) => api.del(`/report-subscriptions/${id}`), { okMessage: "Removed", onOk: () => subs.refetch() });
  return (
    <div>
      <PageHeader screenId="report-catalogue" title="Report catalogue" subtitle="Find a report, choose Summary or Detail, and run it. Reports without data in this demo say so." />
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="space-y-2 lg:col-span-2">
          <div className="grid gap-2 sm:grid-cols-2"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} /><SelectField label="Category" value={cat} placeholder="All" onChange={(e) => setCat(e.target.value)} options={list.data?.categories ?? []} /></div>
          <DataTable columns={[{ key: "id", label: "ID" }, { key: "name", label: "Report" }, { key: "status", label: "", render: (r: any) => r.status === "no_source" ? <Badge tone="warn">No data here</Badge> : null }]} rows={rows} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error}
            onRowClick={(r: any) => { setSel(r); setRes(null); setVariant(r.variants?.[0] ?? "summary"); }} columnPicker={false} caption="Reports" emptyTitle="No reports match" maxHeight="60vh" />
        </div>
        <div className="space-y-3 lg:col-span-3">
          {!sel ? <Alert tone="info">Pick a report on the left.</Alert> : (
            <Card title={`${sel.id} · ${sel.name}`} actions={!staff && <button className="btn btn-secondary" onClick={() => fav.mutate(sel.id)}>Favourite</button>}>
              {sel.note && <p className="mb-2 text-sm text-ink-muted">{sel.note}</p>}
              <div className="grid items-end gap-3 sm:grid-cols-4">
                <SelectField label="Version" value={variant} onChange={(e) => setVariant(e.target.value)} options={(sel.variants ?? []).map((v: string) => ({ value: v, label: v === "summary" ? "Summary" : v === "detail" ? "Detail" : v }))} />
                {usesDates && <SelectField label="Period" value={preset} onChange={(e) => setPreset(e.target.value)} options={PRESETS} />}
                {usesDates && preset === "custom" && <><TextField label="From (YYYY-MM-DD)" value={from} onChange={(e) => setFrom(e.target.value)} /><TextField label="To (YYYY-MM-DD)" value={to} onChange={(e) => setTo(e.target.value)} /></>}
                <button className="btn btn-primary" disabled={run.isPending} onClick={() => run.mutate(undefined)}>Run</button>
              </div>
            </Card>
          )}
          {sel && !staff && sel.status !== "no_source" && (
            <Card title="Run this on a schedule">
              <div className="grid items-end gap-3 sm:grid-cols-4">
                <SelectField label="How often" value={freq} onChange={(e) => setFreq(e.target.value)} options={[{ value: "daily", label: "Every day" }, { value: "business_days", label: "Business days" }, { value: "weekly", label: "Weekly (Monday)" }, { value: "monthly_nth", label: "Monthly (first business day)" }, { value: "monthly_last_bd", label: "Last business day" }]} />
                <TextField label="Time (24-hour)" value={at} onChange={(e) => setAt(e.target.value)} />
                <SelectField label="File type" value={fmt} onChange={(e) => setFmt(e.target.value)} options={["pdf", "xlsx", "csv"]} />
                <button className="btn btn-secondary" disabled={add.isPending} onClick={() => add.mutate(undefined)}>Schedule</button>
              </div>
              <p className="mt-2 text-xs text-ink-muted">Delivery is to your portal inbox. Email and file exchange are not connected in this demo.</p>
            </Card>
          )}
          {run.isPending && <Skeleton />}
          {res && (res.status === "no_source" ? <Alert tone="warn" title="No data for this report here">{res.note}</Alert> : (
            <Card title={`${res.rows?.length ?? 0} rows`}>
              <DataTable columns={(res.columns ?? []).map((c: any) => ({ key: c.key, label: c.label }))} rows={res.rows} rowKey={(_r: any, i?: number) => String(i)} caption="Report result" emptyTitle="Nothing to show for this period" maxHeight="50vh" />
            </Card>
          ))}
        </div>
      </div>
      {!staff && (
        <div className="mt-4"><Card title="My schedules">
          <DataTable columns={[{ key: "report_id", label: "Report" }, { key: "variant", label: "Version" }, { key: "frequency", label: "How often", render: (r: any) => String(r.frequency).replace(/_/g, " ") }, { key: "next_run_at", label: "Next run" }, { key: "active", label: "Status", render: (r: any) => <StatusBadge status={r.active ? "active" : "paused"} /> },
            { key: "act", label: "", render: (r: any) => <span className="flex gap-2"><button className="btn btn-secondary" onClick={() => toggle.mutate({ id: r.id, on: !r.active })}>{r.active ? "Pause" : "Resume"}</button><button className="btn btn-secondary" onClick={() => del.mutate(r.id)}>Remove</button></span> }]}
            rows={subs.data?.items} rowKey={(r: any) => r.id} loading={subs.isLoading} error={subs.error} caption="Schedules" emptyTitle="No schedules yet" columnPicker={false} />
        </Card></div>
      )}
    </div>
  );
}
