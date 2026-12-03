import { useState } from "react";
import { useGet, useMut } from "@/api/hooks";
import { api } from "@/api/client";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

/** Purge jobs remove old data on a schedule. See what each one would remove, run it, and place legal holds that protect data from every job. */
export function PurgeJobs() {
  useScreen("purge-jobs", "Purge jobs and legal holds");
  const [tab, setTab] = useState("jobs");
  const canOp = useCan("bo.fileops.operate");
  const canApprove = useCan("bo.fileops.approve");
  const canCfg = useCan("bo.fileops.config");
  const jobs = useGet<any>("/fileops/purge/jobs");
  const logs = useGet<any>(tab === "logs" ? "/fileops/purge/logs" : null, { limit: 100 });
  const holds = useGet<any>("/sam/legal-holds");
  const companies = useGet<any>(tab === "holds" ? "/sam/legal-holds/clients" : null);
  const [result, setResult] = useState<any>(null);
  const [hold, setHold] = useState({ company_id: "", reason: "" });

  const run = useMut(async (v: { code: string; dry: boolean }) => {
    const r = await api.post(`/fileops/purge/${v.code}/run`, { dry_run: v.dry });
    setResult(r);
    jobs.refetch();
    toast("ok", v.dry ? "Dry run finished. Nothing was removed." : "Purge finished.");
  }, { quiet: false });
  const place = useMut(async () => { await api.post("/sam/legal-holds", hold); setHold({ company_id: "", reason: "" }); holds.refetch(); toast("ok", "Hold placed. Purge jobs now skip this client."); }, { quiet: false });
  const release = useMut(async (id: string) => { await api.post(`/sam/legal-holds/${id}/release`, { reason: "Matter closed" }); holds.refetch(); toast("ok", "Hold released."); }, { quiet: false });

  return (
    <div className="space-y-3">
      <PageHeader screenId="purge-jobs" title="Purge jobs and legal holds" subtitle="Old data is removed on a schedule. Anything under a legal hold is kept." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "jobs", label: "Jobs" }, { key: "holds", label: `Legal holds${holds.data ? ` (${holds.data.items.filter((h: any) => h.status === "active").length})` : ""}` }, { key: "logs", label: "Purge log" }]} />

      {tab === "jobs" && (
        <>
          {result && (
            <Alert tone={result.dry_run ? "info" : "ok"}>
              {result.job_code}: {result.dry_run ? "would remove" : "removed"} {Object.entries(result.counts ?? {}).filter(([k]) => k !== "note").map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(", ") || "nothing"}.
              {result.skipped_hold > 0 && ` ${result.skipped_hold} kept because of a legal hold.`}
              {result.more_remaining && " More remain. Run it again."}
            </Alert>
          )}
          <DataTable
            columns={[
              { key: "code", label: "Job" }, { key: "name", label: "What it removes" },
              { key: "retention_days", label: "Keeps for", align: "right", render: (r: any) => (r.never ? "Never removed" : `${r.retention_days} days`) },
              { key: "last", label: "Last run", render: (r: any) => (r.last ? `${fmtDateTime(r.last.at)}${r.last.dry_run ? " (dry run)" : ""}` : "Not yet") },
              { key: "act", label: "", render: (r: any) => (
                <span className="flex gap-2">
                  {canOp && <button className="btn btn-secondary" disabled={run.isPending} onClick={() => run.mutate({ code: r.code, dry: true })}>Dry run</button>}
                  {canApprove && !r.never && <button className="btn btn-secondary" disabled={run.isPending} onClick={() => run.mutate({ code: r.code, dry: false })}>Run now</button>}
                </span>) },
            ]}
            rows={jobs.data?.items} rowKey={(r: any) => r.code} loading={jobs.isLoading} error={jobs.error} caption="Purge jobs" columnPicker={false} emptyTitle="No purge jobs"
          />
          <p className="text-sm text-ink-muted">A dry run only counts what would go. Running for real needs the approver right. Change how long data is kept in System settings.</p>
        </>
      )}

      {tab === "holds" && (
        <>
          {canCfg && (
            <Card title="Place a hold">
              <div className="grid gap-3 md:grid-cols-3">
                <SelectField label="Client" value={hold.company_id} onChange={(e) => setHold({ ...hold, company_id: e.target.value })} options={[{ value: "", label: "Choose a client" }, ...(companies.data?.items ?? []).map((c: any) => ({ value: c.id, label: c.name }))]} />
                <TextField label="Reason" value={hold.reason} onChange={(e) => setHold({ ...hold, reason: e.target.value })} help="For example, a court notice. At least 3 characters." />
                <div className="flex items-end"><button className="btn btn-primary" disabled={!hold.company_id || hold.reason.trim().length < 3 || place.isPending} onClick={() => place.mutate(undefined)}>Place hold</button></div>
              </div>
            </Card>
          )}
          <DataTable
            columns={[
              { key: "company_name", label: "Client" }, { key: "reason", label: "Reason" },
              { key: "status", label: "Status", render: (r: any) => <Badge tone={r.status === "active" ? "warn" : "neutral"}>{r.status === "active" ? "On hold" : "Released"}</Badge> },
              { key: "created_at", label: "Placed", render: (r: any) => fmtDateTime(r.created_at) },
              { key: "act", label: "", render: (r: any) => (canApprove && r.status === "active" ? <button className="btn btn-secondary" onClick={() => release.mutate(r.id)}>Release</button> : null) },
            ]}
            rows={holds.data?.items} rowKey={(r: any) => r.id} loading={holds.isLoading} error={holds.error} caption="Legal holds" columnPicker={false} emptyTitle="No legal holds"
          />
          <p className="text-sm text-ink-muted">A different person must release a hold than the one who placed it.</p>
        </>
      )}

      {tab === "logs" && (
        <DataTable
          columns={[
            { key: "at", label: "When", render: (r: any) => fmtDateTime(r.at) }, { key: "job_code", label: "Job" },
            { key: "dry_run", label: "Type", render: (r: any) => (r.dry_run ? "Dry run" : "Real") }, { key: "status", label: "Result" },
            { key: "counts", label: "Rows", render: (r: any) => Object.entries(r.counts ?? {}).filter(([k]) => k !== "note").map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(", ") || "None" },
            { key: "skipped_hold", label: "Kept (hold)", align: "right" },
          ]}
          rows={logs.data?.items} rowKey={(r: any) => r.id} loading={logs.isLoading} error={logs.error} caption="Purge log" columnPicker={false} emptyTitle="Nothing purged yet"
        />
      )}
    </div>
  );
}
