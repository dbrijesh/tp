import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** Entitlement tools for company administrators: why a person can or cannot do something, who can do it, pending changes, conflicts and reviews. */
export function AccessTools() {
  useScreen("admin-access", "Access tools");
  const [tab, setTab] = useState("explain");
  const can = useCan("admin.entitlements.edit") || useCan("admin.entitlements.approve");
  const users = useGet<any>("/admin/users", { limit: 200 });
  const [uid, setUid] = useState("");
  const [perm, setPerm] = useState("");
  const [res, setRes] = useState<any>(null);
  const explain = useMut(() => api.post<any>("/entitlements/explain", { user_id: uid || undefined, permission: perm }), { onOk: setRes, quiet: false });
  const [wp, setWp] = useState("");
  const who = useGet<any>(tab === "who" && wp ? "/entitlements/who-can" : null, { perm: wp });
  const changes = useGet<any>(tab === "changes" ? "/entitlement-changes" : null);
  const dec = useMut((v: any) => api.post(`/entitlement-changes/${v.id}/${v.op}`, v.op === "reject" ? { reason: "Declined" } : {}), { okMessage: "Saved" });
  const sod = useGet<any>(tab === "conflicts" ? "/sod/violations" : null);
  const rules = useGet<any>(tab === "conflicts" ? "/sod/rules" : null);
  const camps = useGet<any>(tab === "reviews" ? "/recert-campaigns" : null);
  return (
    <div>
      <PageHeader screenId="admin-access" title="Access tools" subtitle="See why someone can or cannot do something, who holds a right, and what is waiting for approval." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "explain", label: "Why can they?" }, { key: "who", label: "Who can?" }, { key: "changes", label: "Pending changes" }, { key: "conflicts", label: "Conflicts" }, { key: "reviews", label: "Reviews" }]} />
      {tab === "explain" && (
        <Card><div className="grid items-end gap-3 sm:grid-cols-3">
          <SelectField label="Person" value={uid} placeholder="Me" onChange={(e) => setUid(e.target.value)} options={(users.data?.items ?? []).map((u: any) => ({ value: u.id, label: u.display_name }))} />
          <TextField label="Right (for example payments.wire.release)" value={perm} onChange={(e) => setPerm(e.target.value)} />
          <button className="btn btn-primary" disabled={!perm.trim() || explain.isPending} onClick={() => explain.mutate(undefined)}>Explain</button>
        </div>
        {res && <div className="mt-3 space-y-2"><Alert tone={res.allowed ? "ok" : "warn"} title={res.allowed ? "Allowed" : "Not allowed"}>{res.explanation}</Alert>
          <ol className="space-y-1 text-sm" aria-label="Checks">{(res.steps ?? []).map((s: any, i: number) => <li key={i}><Badge tone={s.result === "ok" ? "ok" : "warn"}>{s.result}</Badge> <b>{s.layer}</b> {s.detail}</li>)}</ol></div>}
        </Card>
      )}
      {tab === "who" && <Card><TextField label="Right" value={wp} onChange={(e) => setWp(e.target.value)} />
        <DataTable columns={[{ key: "display_name", label: "Person", render: (r: any) => r.display_name ?? r.name ?? r.user_id }, { key: "via", label: "Through", render: (r: any) => r.via ?? r.source ?? "" }]} rows={who.data?.items} rowKey={(r: any, i?: number) => r.user_id ?? String(i)} loading={who.isLoading} caption="Who can" columnPicker={false} emptyTitle={wp ? "Nobody holds this right" : "Type a right to search"} /></Card>}
      {tab === "changes" && <DataTable columns={[{ key: "summary", label: "Change", render: (r: any) => r.summary ?? r.title ?? r.id }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
        { key: "act", label: "", render: (r: any) => can && r.status === "submitted" ? <span className="flex gap-2"><button className="btn btn-primary" onClick={() => dec.mutate({ id: r.id, op: "approve" })}>Approve</button><button className="btn btn-secondary" onClick={() => dec.mutate({ id: r.id, op: "reject" })}>Decline</button></span> : null }]}
        rows={changes.data?.items} rowKey={(r: any) => r.id} loading={changes.isLoading} error={changes.error} caption="Changes" emptyTitle="Nothing waiting" />}
      {tab === "conflicts" && <div className="space-y-3"><DataTable columns={[{ key: "user_name", label: "Person" }, { key: "rule_code", label: "Rule" }, { key: "severity", label: "Severity" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }]} rows={sod.data?.items} rowKey={(r: any) => r.id} loading={sod.isLoading} error={sod.error} caption="Conflicts" emptyTitle="No conflicts" />
        <Card title="Rules in force"><ul className="text-sm">{(rules.data?.items ?? []).map((r: any) => <li key={r.id ?? r.code} className="py-1"><b>{r.id ?? r.code}</b> {r.description ?? r.name}</li>)}</ul></Card></div>}
      {tab === "reviews" && <DataTable columns={[{ key: "name", label: "Review" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }, { key: "due_date", label: "Due" }, { key: "results", label: "Results", render: (r: any) => r.results ? Object.entries(r.results).map(([k, v]) => `${k}: ${v}`).join(", ") : "" }]} rows={camps.data?.items} rowKey={(r: any) => r.id} loading={camps.isLoading} error={camps.error} caption="Reviews" emptyTitle="No reviews yet" />}
    </div>
  );
}
