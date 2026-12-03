import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** ENT-41: fraud locks win over every allow. A lock names a reason and a case, and runs out on its own. */
export function FraudLocks() {
  useScreen("sam-fraud-locks", "Fraud locks");
  const can = useCan("bo.fraud.act");
  const list = useGet<any>("/sam/fraud-locks");
  const [f, setF] = useState({ scope: "user", target: "", reason: "", case_ref: "", hours: "24" });
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const place = () => api.post("/sam/fraud-locks", { scope: f.scope, user_id: f.scope === "user" ? f.target : null, company_id: f.scope === "company" ? f.target : null, permission: f.scope === "permission" ? f.target : null, reason: f.reason, case_ref: f.case_ref || null, hours: Number(f.hours) })
    .then(() => { setMsg({ tone: "ok", text: "Lock placed." }); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const release = (id: string) => { const reason = window.prompt("Why are you releasing this lock?"); if (reason) api.post(`/sam/fraud-locks/${id}/release`, { reason }).then(() => { setMsg({ tone: "ok", text: "Lock released." }); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message })); };
  return (
    <div>
      <PageHeader screenId="sam-fraud-locks" title="Fraud locks" subtitle="Stop a user, a company or one permission from moving money. A lock needs a reason and ends by itself." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {can && (
        <Card title="Place a lock">
          <div className="grid gap-2 md:grid-cols-6">
            <SelectField label="On a" value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })} options={[{ value: "user", label: "User" }, { value: "company", label: "Company" }, { value: "permission", label: "Permission" }]} />
            <TextField label={f.scope === "permission" ? "Permission code" : "Id"} value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} />
            <TextField label="Reason" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
            <TextField label="Case number" value={f.case_ref} onChange={(e) => setF({ ...f, case_ref: e.target.value })} />
            <TextField label="Hours" value={f.hours} onChange={(e) => setF({ ...f, hours: e.target.value })} />
            <button className="btn btn-primary self-end" onClick={place}>Place lock</button>
          </div>
        </Card>
      )}
      <Card title="Locks">
        <DataTable caption="Fraud locks" rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} emptyTitle="No locks"
          columns={[{ key: "scope", label: "On" }, { key: "target", label: "Target", render: (r: any) => r.permission || r.user_id || r.company_id }, { key: "case_ref", label: "Case" }, { key: "reason", label: "Reason" },
            { key: "status", label: "Status", render: (r: any) => <Badge tone={r.status === "active" ? "bad" : "neutral"}>{r.status}</Badge> }, { key: "expires_at", label: "Ends" },
            { key: "a", label: "", render: (r: any) => (can && r.status === "active" ? <button className="underline" onClick={() => release(r.id)}>Release</button> : null) }]} />
      </Card>
    </div>
  );
}
