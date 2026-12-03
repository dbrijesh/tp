import { useState } from "react";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { TextField } from "@/components/ui/Form";
import { Card, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";

/** FileOps console: today's board, interface catalogue, runs and rejects. Read-only here; actions go through the Diagnoser's proposals or the API. */
export function FileOpsConsole() {
  useScreen("fileops-console", "File operations");
  const [tab, setTab] = useState("today");
  const today = useGet<any>(tab === "today" ? "/fileops/today" : null);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState("");
  const ifs = useGet<any>(tab === "interfaces" ? "/fileops/interfaces" : null, { q: q || undefined });
  const runs = useGet<any>(tab === "runs" ? "/fileops/runs" : null, { file: q || undefined });
  const detail = useGet<any>(sel ? `/fileops/interfaces/${sel}` : null);
  const rej = useGet<any>(tab === "rejects" ? "/fileops/rejects" : null);
  return (
    <div>
      <PageHeader screenId="fileops-console" title="File operations" subtitle="Files due today, every interface, recent runs and rejected records." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "today", label: "Today" }, { key: "interfaces", label: "Interfaces" }, { key: "runs", label: "Runs" }, { key: "rejects", label: "Rejects" }]} />
      {tab === "today" && (today.isLoading ? <Skeleton /> : <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-4">{Object.entries(today.data?.summary ?? {}).map(([k, v]) => <Kpi key={k} label={k} value={v as number} />)}</div>
        {(today.data?.partners ?? []).map((p: any) => <Card key={p.partner} title={p.partner}><DataTable columns={[{ key: "id", label: "Interface" }, { key: "name", label: "Name" }, { key: "expected", label: "Expected" }, { key: "latest", label: "Latest" }, { key: "state", label: "State", render: (r: any) => <StatusBadge status={r.state} /> }]} rows={p.items} rowKey={(r: any) => r.id} columnPicker={false} caption={p.partner} emptyTitle="Nothing due" /></Card>)}</div>)}
      {(tab === "interfaces" || tab === "runs") && <div className="max-w-md py-2"><TextField label={tab === "runs" ? "Find a run by file name" : "Find an interface"} value={q} onChange={(e) => setQ(e.target.value)} help="Type a code, a name, or the host file name such as PPEXC02." /></div>}
      {tab === "interfaces" && <DataTable columns={[{ key: "id", label: "Code" }, { key: "name", label: "Name" }, { key: "host_file_name", label: "Host file name" }, { key: "partner", label: "Partner" }, { key: "direction", label: "Direction" }, { key: "format", label: "Format" }, { key: "state", label: "Today", render: (r: any) => r.state ? <StatusBadge status={r.state} /> : null }]} rows={ifs.data?.items} onRowClick={(r: any) => setSel(r.id)} rowKey={(r: any) => r.id ?? r.code} loading={ifs.isLoading} error={ifs.error} caption="Interfaces" emptyTitle="No interfaces" />}
      {tab === "interfaces" && sel && detail.data && (
        <Card title={`${sel} ${detail.data.config?.name ?? ""}`} actions={<button className="btn btn-secondary" onClick={() => setSel("")}>Close</button>}>
          <p className="text-sm">Host file name: <b>{detail.data.host_file_name ?? "not set"}</b></p>
          {detail.data.account_types && <p className="text-sm">Carries only: {detail.data.account_types.map((t: any) => (t.subtypes ?? [t.category]).join(", ").replace(/_/g, " ")).join("; ")}. Other account types are sent to the repair queue.</p>}
          <DataTable columns={[{ key: "started_at", label: "Run", render: (r: any) => fmtDateTime(r.started_at) }, { key: "status", label: "Status" }, { key: "records", label: "Records", align: "right" }, { key: "rejects", label: "Rejected", align: "right" },
            { key: "by_account_type", label: "By account type", render: (r: any) => Object.entries(r.by_account_type ?? {}).map(([k, n]) => `${String(k).split("/")[1]?.replace(/_/g, " ") ?? k}: ${n}`).join(", ") }]}
            rows={[...(detail.data.runs ?? [])].reverse().slice(0, 15)} rowKey={(r: any) => r.started_at} caption="Recent runs" columnPicker={false} />
        </Card>)}
      {tab === "runs" && <DataTable columns={[{ key: "job_code", label: "Job" }, { key: "host_file_name", label: "Host file name" }, { key: "file_name", label: "File" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }, { key: "started_at", label: "Started", render: (r: any) => fmtDateTime(r.started_at) }, { key: "failed_stage", label: "Failed at" }]} rows={runs.data?.items} rowKey={(r: any) => r.id} loading={runs.isLoading} error={runs.error} caption="Runs" emptyTitle="No runs" />}
      {tab === "rejects" && <DataTable columns={[{ key: "interface_code", label: "Interface" }, { key: "record_no", label: "Record" }, { key: "error", label: "Problem" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }]} rows={rej.data?.items} rowKey={(r: any) => r.id} loading={rej.isLoading} error={rej.error} caption="Rejects" emptyTitle="No rejected records" />}
    </div>
  );
}
