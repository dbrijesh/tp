import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, Kpi, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** Global settings, version details and cache control. Each change is approved by a second person before it takes effect. */
export function SystemSettings() {
  useScreen("sam-system", "System settings");
  const canEdit = useCan("bo.config.edit");
  const list = useGet<any>("/sam/system/params");
  const info = useGet<any>("/sam/system/info");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const set = useMut((k: string) => api.post(`/sam/system/params/${k}`, { value: draft[k] }), { okMessage: "Sent for approval. It takes effect once a second person approves it.", onOk: () => { setDraft({}); list.refetch(); } });
  const clear = useMut(() => api.post("/sam/system/cache/clear", {}), { okMessage: "Caches cleared" });
  const mb = info.data?.database_bytes != null ? `${(info.data.database_bytes / 1048576).toFixed(1)} MB` : "n/a";
  return (
    <div>
      <PageHeader screenId="sam-system" title="System settings" subtitle="Global settings with their limits, the running version, and cache control."
        actions={canEdit && <button className="btn btn-secondary" disabled={clear.isPending} onClick={() => clear.mutate(undefined)}>Clear caches</button>} />
      <div className="mb-3 grid gap-3 sm:grid-cols-4">
        <Kpi label="Version" value={info.data?.version ?? "…"} />
        <Kpi label="Database level" value={info.data?.migration ?? "…"} />
        <Kpi label="Database size" value={mb} />
        <Kpi label="Environment" value={info.data?.env ?? "…"} />
      </div>
      <Card title="Settings">
        <DataTable columns={[{ key: "key", label: "Setting" }, { key: "description", label: "What it does" }, { key: "owner", label: "Owner" },
          { key: "value", label: "Now", render: (r: any) => <span>{String(r.value) || "(empty)"} {r.changed && <Badge tone="info">changed</Badge>}</span> },
          { key: "new", label: "Change to", render: (r: any) => canEdit ? (r.pending_change ? <Badge tone="warn">Waiting for approval</Badge> : (
            <span className="flex gap-2"><TextField label="" aria-label={`New value for ${r.key}`} value={draft[r.key] ?? ""} onChange={(e) => setDraft({ ...draft, [r.key]: e.target.value })} />
              <button className="btn btn-primary" disabled={!(draft[r.key] ?? "").length && r.type === "int" || set.isPending} onClick={() => set.mutate(r.key)}>Send</button></span>)) : null },
          { key: "restart", label: "", render: (r: any) => r.restart ? <Badge tone="warn">Needs restart</Badge> : null }]}
          rows={list.data?.items} rowKey={(r: any) => r.key} loading={list.isLoading} error={list.error} caption="System settings" emptyTitle="No settings" columnPicker={false} />
        <p className="mt-2 text-xs text-ink-muted">Approve changes under Products and classes of service, Pending changes.</p>
      </Card>
      {info.data?.row_counts && <div className="mt-3"><Alert tone="info" title="Records">{Object.entries(info.data.row_counts).map(([k, v]) => `${k}: ${v}`).join(" · ")}</Alert></div>}
    </div>
  );
}
