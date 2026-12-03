import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

const BLANK = { host_code: "", master_type: "", bai2_code: "", iso_code: "", groups: "" };

/** How each code from the host system maps to a transaction type, a BAI2 code and groups. Changes need two approvers, so nothing here takes effect until they sign off. */
export function TxnTypes() {
  useScreen("sam-txn-types", "Transaction types and groups");
  const canEdit = useCan("bo.clients.edit");
  const [q, setQ] = useState("");
  const [group, setGroup] = useState("");
  const list = useGet<any>("/sam/txn-types", { q: q || undefined, group: group || undefined });
  const [f, setF] = useState<any>(BLANK);
  const [editing, setEditing] = useState(false);
  const save = useMut(() => api.post("/sam/txn-types", { host_code: f.host_code.trim(), master_type: f.master_type.trim(), bai2_code: f.bai2_code.trim(), iso_code: f.iso_code.trim() || null, groups: f.groups.split(",").map((g: string) => g.trim()).filter(Boolean) }),
    { okMessage: "Sent for approval. It takes effect once two people outside your team approve it.", onOk: () => { setF(BLANK); setEditing(false); list.refetch(); } });
  const retire = useMut((code: string) => api.post(`/sam/txn-types/${encodeURIComponent(code)}/retire`, {}), { okMessage: "Retirement sent for approval", onOk: () => list.refetch() });
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  return (
    <div>
      <PageHeader screenId="sam-txn-types" title="Transaction types and groups" subtitle="How host transaction codes map to a type, a BAI2 code and groups. Changes need two approvers." />
      {list.data?.pending?.length > 0 && <Alert tone="info" title={`${list.data.pending.length} change${list.data.pending.length === 1 ? " is" : "s are"} waiting for approval`}>{list.data.pending.map((p: any) => p.summary).join("; ")}. Approve them under Products and classes of service, Pending changes.</Alert>}
      <div className="mt-3 grid gap-3 lg:grid-cols-3">
        <div className="space-y-2 lg:col-span-2">
          <div className="grid gap-2 sm:grid-cols-2"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} /><SelectField label="Group" value={group} placeholder="All" onChange={(e) => setGroup(e.target.value)} options={list.data?.groups ?? []} /></div>
          <DataTable columns={[{ key: "host_code", label: "Host code" }, { key: "master_type", label: "Type" }, { key: "bai2_code", label: "BAI2" }, { key: "iso_code", label: "ISO code" },
            { key: "groups", label: "Groups", render: (r: any) => <span className="flex flex-wrap gap-1">{(r.groups ?? []).map((g: string) => <Badge key={g} tone="info">{g}</Badge>)}</span> },
            { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
            { key: "act", label: "", render: (r: any) => canEdit && r.status === "active" ? <span className="flex gap-2"><button className="btn btn-secondary" onClick={() => { setF({ host_code: r.host_code, master_type: r.master_type, bai2_code: r.bai2_code, iso_code: r.iso_code ?? "", groups: (r.groups ?? []).join(", ") }); setEditing(true); }}>Edit</button><button className="btn btn-secondary" disabled={retire.isPending} onClick={() => retire.mutate(r.host_code)}>Retire</button></span> : null }]}
            rows={list.data?.items} rowKey={(r: any) => r.host_code} loading={list.isLoading} error={list.error} caption="Transaction types" emptyTitle="No host codes match" maxHeight="60vh" />
        </div>
        {canEdit && (
          <Card title={editing ? `Change ${f.host_code}` : "Add a host code"}>
            <div className="space-y-2">
              <TextField label="Host code" value={f.host_code} disabled={editing} onChange={set("host_code")} />
              <TextField label="Type (for example Payroll credit)" value={f.master_type} onChange={set("master_type")} />
              <TextField label="BAI2 code (3 or 4 digits)" value={f.bai2_code} onChange={set("bai2_code")} />
              <TextField label="ISO code (optional)" value={f.iso_code} onChange={set("iso_code")} />
              <TextField label="Groups, separated by commas" value={f.groups} onChange={set("groups")} />
              <div className="flex gap-2">
                <button className="btn btn-primary" disabled={!f.host_code.trim() || !f.master_type.trim() || !/^\d{3,4}$/.test(f.bai2_code.trim()) || save.isPending} onClick={() => save.mutate(undefined)}>Send for approval</button>
                {editing && <button className="btn btn-secondary" onClick={() => { setF(BLANK); setEditing(false); }}>Cancel</button>}
              </div>
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
