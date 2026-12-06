import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { TextField } from "@/components/ui/Form";
import { Alert, Card, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

export function SamHome() {
  useScreen("sam-home", "Bank operations home");
  const q = useGet<any>("/sam/home");
  const d = q.data;
  return (
    <div>
      <PageHeader screenId="sam-home" title="Bank operations home" subtitle="Today at a glance: volumes, files, positive pay and open cases." />
      {q.isLoading ? <Skeleton /> : !d ? <Alert tone="bad">Could not load the overview. Try again.</Alert> : (
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-4">
            <Kpi label="Users online (last hour)" value={d.users_online} />
            <Kpi label="Positive pay open" value={d.positive_pay?.open ?? 0} sub={`Cut-off ${d.positive_pay?.cutoff}`} tone={d.positive_pay?.open ? "warn" : "ok"} />
            <Kpi label="Positive pay decided" value={d.positive_pay?.decided_pct == null ? "–" : `${d.positive_pay.decided_pct}%`} />
            <Kpi label="Open client cases" value={Object.values(d.crm_cases ?? {}).reduce((a: number, b: any) => a + Number(b), 0)} />
          </div>
          <Card title="Payments today by type"><DataTable columns={[{ key: "rail", label: "Type" }, { key: "count", label: "Payments" }, { key: "value", label: "Value" }]} rows={Object.entries(d.payments_today ?? {}).map(([rail, v]: any) => ({ rail, ...v }))} rowKey={(r: any) => r.rail} caption="Payments today" emptyTitle="No payments yet today" columnPicker={false} /></Card>
        </div>
      )}
    </div>
  );
}

export function SamTrace() {
  useScreen("sam-trace", "Payment trace");
  const [qs, setQs] = useState("");
  const [reason, setReason] = useState("");
  const [res, setRes] = useState<any>(null);
  const go = useMut(() => api.get<any>("/sam/trace", { q: qs, reason }), { quiet: false, onOk: setRes });
  return (
    <div>
      <PageHeader screenId="sam-trace" title="Payment trace" subtitle="Follow one payment from the portal to the files it travelled in. Every search is recorded." />
      <Card><div className="grid items-end gap-3 sm:grid-cols-3">
        <TextField label="Reference, trace number or UETR" value={qs} onChange={(e) => setQs(e.target.value)} />
        <TextField label="Why are you looking? (required)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <button className="btn btn-primary" disabled={qs.trim().length < 4 || reason.trim().length < 5 || go.isPending} onClick={() => go.mutate(undefined)}>Trace</button>
      </div></Card>
      {res && <Card title={res.payment?.reference ?? "Result"}><ol className="space-y-2 text-sm" aria-label="Timeline">{(res.timeline ?? []).map((e: any, i: number) => <li key={i}><span className="text-ink-muted">{fmtDateTime(e.at)}</span> · <b>{e.source}</b> · {e.title}{e.detail ? `: ${e.detail}` : ""}</li>)}</ol></Card>}
    </div>
  );
}

export function SamReviews() {
  useScreen("sam-access-reviews", "Staff access reviews");
  const q = useGet<any>("/sam/access-reviews");
  const can = useCan("bo.access.review");
  const [open, setOpen] = useState<string | null>(null);
  const items = useGet<any>(open ? `/sam/access-reviews/${open}/items` : null);
  const decide = useMut((v: any) => api.patch(`/sam/access-review-items/${v.id}`, { decision: v.decision, note: v.note }), { okMessage: "Saved" });
  return (
    <div>
      <PageHeader screenId="sam-access-reviews" title="Staff access reviews" subtitle="Certify or revoke each person's access. Lines marked for attention are shown first." />
      <DataTable columns={[{ key: "name", label: "Review" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }, { key: "due_date", label: "Due" }]} rows={q.data?.items} rowKey={(r: any) => r.id} loading={q.isLoading} error={q.error} onRowClick={(r: any) => setOpen(r.id)} columnPicker={false} caption="Reviews" emptyTitle="No reviews yet" />
      {open && <Card title="Lines">{items.isLoading ? <Skeleton /> : <ul className="divide-y divide-line text-sm">{(items.data?.items ?? []).map((it: any) => (
        <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{it.user_name ?? it.user_id} · {it.role_label ?? it.permission_code}{it.risk_flag && <span className="ml-2 text-warn">{it.risk_flag}</span>}</span>
          {can && !it.decision ? <span className="flex gap-2"><button className="btn btn-secondary" onClick={() => decide.mutate({ id: it.id, decision: "certify" })}>Keep</button><button className="btn btn-secondary" onClick={() => decide.mutate({ id: it.id, decision: "revoke", note: "Revoked in review" })}>Remove</button></span> : <StatusBadge status={it.decision ?? "open"} />}</li>
      ))}</ul>}</Card>}
    </div>
  );
}

export function SamEmergency() {
  useScreen("sam-break-glass", "Emergency access");
  const q = useGet<any>("/sam/break-glass");
  const can = useCan("bo.breakglass.approve");
  const act = useMut((v: any) => api.post(`/sam/break-glass/${v.id}/${v.op}`, {}), { okMessage: "Saved" });
  return (
    <div>
      <PageHeader screenId="sam-break-glass" title="Emergency access" subtitle="Temporary extra rights. A second administrator must approve, and access ends after two hours." />
      <DataTable columns={[{ key: "requester_name", label: "Requested by", render: (r: any) => r.requester_name ?? r.requested_by }, { key: "reason", label: "Reason" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
        { key: "act", label: "", render: (r: any) => can && r.status === "pending" ? <span className="flex gap-2"><button className="btn btn-primary" onClick={() => act.mutate({ id: r.id, op: "approve" })}>Approve</button><button className="btn btn-secondary" onClick={() => act.mutate({ id: r.id, op: "reject" })}>Decline</button></span> : r.status === "active" && can ? <button className="btn btn-secondary" onClick={() => act.mutate({ id: r.id, op: "end" })}>End now</button> : null }]}
        rows={q.data?.items} rowKey={(r: any) => r.id} loading={q.isLoading} error={q.error} columnPicker={false} caption="Emergency access" emptyTitle="No requests" />
    </div>
  );
}

export function SamAgents() {
  useScreen("sam-agents", "Assistant controls");
  const q = useGet<any>("/sam/agents");
  const can = useCan("bo.config.edit");
  const sw = useMut((v: any) => api.post(`/sam/agents/${v.code}/switch`, { enabled: v.enabled }), { okMessage: "Saved" });
  return (
    <div>
      <PageHeader screenId="sam-agents" title="Assistant controls" subtitle="Switch an assistant off for everyone, and see how much each is used." />
      {q.isLoading ? <Skeleton /> : <DataTable columns={[{ key: "id", label: "Code" }, { key: "name", label: "Assistant" }, { key: "enabled", label: "On", render: (r: any) => can ? <input type="checkbox" aria-label={`Turn ${r.name} on or off`} checked={!!r.enabled} onChange={(e) => sw.mutate({ code: r.id, enabled: e.target.checked })} /> : r.enabled ? "Yes" : "No" }]}
        rows={q.data?.agents ?? q.data?.items} rowKey={(r: any) => r.id} columnPicker={false} caption="Assistants" emptyTitle="No assistants" />}
    </div>
  );
}


export function SamCatalogue() {
  useScreen("sam-catalogue", "Products and classes of service");
  const [tab, setTab] = useState("products");
  const prod = useGet<any>(tab === "products" ? "/sam/products" : null);
  const cos = useGet<any>(tab === "cos" ? "/sam/cos" : null);
  const hold = useGet<any>(tab === "holding" ? "/sam/holding-companies" : null);
  const log = useGet<any>(tab === "unmask" ? "/sam/unmask-log" : null);
  const chg = useGet<any>(tab === "changes" ? "/sam/changes" : null);
  const dec = useMut((v: any) => api.post(`/sam/changes/${v.id}/${v.op}`, {}), { okMessage: "Saved" });
  const can = useCan("bo.clients.approve");
  return (
    <div>
      <PageHeader screenId="sam-catalogue" title="Products and classes of service" subtitle="What clients can be enrolled in, the limits each class sets, holding companies, pending changes and unmask history." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "products", label: "Products" }, { key: "cos", label: "Classes of service" }, { key: "holding", label: "Holding companies" }, { key: "changes", label: "Pending changes" }, { key: "unmask", label: "Unmask log" }]} />
      {tab === "products" && <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Product" }, { key: "companies_enrolled", label: "Companies enrolled" }]} rows={prod.data?.items} rowKey={(r: any) => r.code} loading={prod.isLoading} error={prod.error} caption="Products" emptyTitle="No products" />}
      {tab === "cos" && <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Class" }, { key: "version", label: "Version" }, { key: "companies", label: "Companies" }]} rows={cos.data?.items} rowKey={(r: any) => r.code} loading={cos.isLoading} error={cos.error} caption="Classes of service" emptyTitle="No classes" />}
      {tab === "holding" && <DataTable columns={[{ key: "name", label: "Holding company" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status ?? "active"} /> }, { key: "member_companies", label: "Members" }]} rows={hold.data?.items} rowKey={(r: any) => r.id} loading={hold.isLoading} error={hold.error} caption="Holding companies" emptyTitle="None yet" />}
      {tab === "changes" && <DataTable columns={[{ key: "summary", label: "Change" }, { key: "area", label: "Area" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }, { key: "act", label: "", render: (r: any) => can && r.status === "pending" ? <span className="flex gap-2"><button className="btn btn-primary" onClick={() => dec.mutate({ id: r.id, op: "approve" })}>Approve</button><button className="btn btn-secondary" onClick={() => dec.mutate({ id: r.id, op: "reject" })}>Decline</button></span> : null }]} rows={chg.data?.items} rowKey={(r: any) => r.id} loading={chg.isLoading} error={chg.error} caption="Changes" emptyTitle="No changes" />}
      {tab === "unmask" && <DataTable columns={[{ key: "user", label: "Who", render: (r: any) => r.user_name ?? r.user_id }, { key: "reason", label: "Reason" }, { key: "created_at", label: "When", render: (r: any) => fmtDateTime(r.created_at) }]} rows={log.data?.items} rowKey={(r: any) => r.id} loading={log.isLoading} error={log.error} caption="Unmask log" emptyTitle="No unmask events" />}
    </div>
  );
}
