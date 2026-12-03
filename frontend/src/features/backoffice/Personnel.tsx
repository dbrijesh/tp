import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Card, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** Bank staff: directory, approval limits and leavers. The list comes from the HR feed; ending someone's access takes effect at once. */
export function Personnel() {
  useScreen("sam-personnel", "Personnel");
  const canEdit = useCan("bo.clients.edit");
  const canEnd = useCan("bo.clients.approve");
  const [q, setQ] = useState("");
  const [team, setTeam] = useState("");
  const list = useGet<any>("/sam/personnel", { q: q || undefined, team: team || undefined });
  const [sel, setSel] = useState<string>("");
  const one = useGet<any>(sel ? `/sam/personnel/${sel}` : null);
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [heir, setHeir] = useState("");
  const keys: Record<string, string> = list.data?.limit_keys ?? {};
  const limits = useMut(() => api.post(`/sam/personnel/${sel}/limits`, { limits: edit }), { okMessage: "Sent for approval. The limits change once a checker approves.", onOk: () => setEdit({}) });
  const leave = useMut(() => api.post(`/sam/personnel/${sel}/leave`, { reassign_to: heir || undefined }), { okMessage: "Access ended and work reassigned", onOk: () => { list.refetch(); one.refetch(); } });
  const p = one.data;
  return (
    <div>
      <PageHeader screenId="sam-personnel" title="Personnel" subtitle="Bank staff, their approval limits and who looks after which customers." />
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="space-y-2 lg:col-span-3">
          <div className="grid gap-2 sm:grid-cols-2"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} /><SelectField label="Team" value={team} placeholder="All" onChange={(e) => setTeam(e.target.value)} options={list.data?.teams ?? []} /></div>
          <DataTable columns={[{ key: "employee_id", label: "ID" }, { key: "name", label: "Name" }, { key: "title", label: "Title" }, { key: "team", label: "Team" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }]}
            rows={list.data?.items} rowKey={(r: any) => r.employee_id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => { setSel(r.employee_id); setEdit({}); setHeir(""); }} caption="Staff" emptyTitle="Nobody matches" columnPicker={false} maxHeight="60vh" />
        </div>
        <div className="space-y-3 lg:col-span-2">
          {!p ? <Alert tone="info">Pick a person on the left.</Alert> : (
            <>
              <Card title={`${p.name} · ${p.employee_id}`}>
                <dl className="grid grid-cols-2 gap-1 text-sm"><dt className="text-ink-muted">Team</dt><dd>{p.team}</dd><dt className="text-ink-muted">Manager</dt><dd>{p.manager_employee_id ?? "None"}</dd><dt className="text-ink-muted">Email</dt><dd>{p.email}</dd><dt className="text-ink-muted">Started</dt><dd>{p.start_date}</dd>
                  {p.end_date && <><dt className="text-ink-muted">Left</dt><dd>{p.end_date}{p.reassigned_to ? `, work to ${p.reassigned_to}` : ""}</dd></>}</dl>
                {p.portfolio?.length > 0 && <p className="mt-2 text-sm">Looks after: {p.portfolio.map((h: any) => `${h.name} (${h.role})`).join(", ")}</p>}
                {p.reports?.length > 0 && <p className="mt-1 text-sm text-ink-muted">Manages {p.reports.map((r: any) => r.name).join(", ")}</p>}
              </Card>
              <Card title="Approval limits">
                <div className="space-y-2">
                  {Object.entries(keys).map(([k, label]) => (
                    <TextField key={k} label={label} disabled={!canEdit || p.status === "terminated"} value={edit[k] ?? p.limits?.[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} />
                  ))}
                  {canEdit && <button className="btn btn-primary" disabled={!Object.keys(edit).length || limits.isPending} onClick={() => limits.mutate(undefined)}>Send for approval</button>}
                </div>
              </Card>
              {canEnd && p.status !== "terminated" && (
                <Card title="Ends their access">
                  <p className="mb-2 text-sm text-ink-muted">They are signed out now and cannot sign in again. Their customers move to the person you choose (their manager if you leave it empty).</p>
                  <TextField label="Employee ID of the person taking over" value={heir} onChange={(e) => setHeir(e.target.value)} />
                  <button className="btn btn-secondary mt-2" disabled={leave.isPending} onClick={() => leave.mutate(undefined)}>End access</button>
                </Card>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
