import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, Kpi, PageHeader } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const word = (s: string) => s.replace(/_/g, " ");

/** SAM-191, 198, 199: who has passkeys, who still has a hardware token, and how self-service recovery is going. */
export function Identity() {
  useScreen("sam-identity", "Sign-in methods");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [date, setDate] = useState("");
  const canAct = useCan("bo.identity.act");
  const ad = useGet<any>("/sam/identity/adoption");
  const rec = useGet<any>("/sam/identity/recoveries");
  const dec = useGet<any>("/sam/identity/decisions");
  const run = useMut(async (fn: () => Promise<any>) => fn(), { invalidate: ["/sam/identity/adoption"], onSuccess: () => setMsg({ tone: "ok", text: "Saved." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }) } as any);
  const a = ad.data;
  return (
    <div>
      <PageHeader screenId="sam-identity" title="Sign-in methods" subtitle="Passkey and phone adoption, hardware tokens that are being retired, and self-service recovery attempts." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {a && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Kpi label="Active users" value={a.active_users} />
          <Kpi label="With a passkey" value={`${a.passkey_users} (${a.passkey_share_pct}%)`} />
          <Kpi label="With a paired phone" value={a.push_users} />
          <Kpi label="Still on a hardware token" value={a.token_users} />
        </div>
      )}
      <Card title="Hardware token sunset">
        <p className="text-sm">New hardware tokens stop being issued from: <b>{a?.sunset?.issue_blocked_from || "not set"}</b>. Existing tokens keep working until each company's date.</p>
        {canAct && <div className="mt-2 flex items-end gap-2"><TextField label="Block new tokens from (YYYY-MM-DD)" value={date} onChange={(e) => setDate(e.target.value)} />
          <button className="btn btn-secondary" onClick={() => { setMsg(null); run.mutate(() => api.put("/sam/identity/token-sunset", { issue_blocked_from: date })); }}>Save date</button></div>}
        <DataTable caption="Companies with token holders" rows={a?.tokens} rowKey={(r: any) => r.company_id} emptyTitle="No hardware tokens"
          columns={[{ key: "company", label: "Company" }, { key: "token_holders", label: "Token holders" }, { key: "with_passkey", label: "Already have a passkey" }, { key: "sunset", label: "Sunset" }]} />
      </Card>
      <Card title="Self-service recovery">
        <DataTable caption="Recovery attempts" rows={rec.data?.items} rowKey={(r: any) => r.id} loading={rec.isLoading} emptyTitle="No recovery attempts"
          columns={[{ key: "created_at", label: "When", render: (r: any) => fmtDateTime(r.created_at) }, { key: "status", label: "Outcome", render: (r: any) => <Badge tone={r.status === "done" ? "ok" : r.status === "escalated" ? "warn" : "neutral"}>{r.status}</Badge> },
            { key: "steps", label: "Checks", render: (r: any) => Object.entries(r.steps || {}).map(([k, v]) => `${word(k)} ${v ? "passed" : "failed"}`).join(", ") }, { key: "failure", label: "Why it failed" }]} />
      </Card>
      <Card title="Recent sign-in decisions">
        <DataTable caption="Adaptive authentication decisions" rows={dec.data?.items} rowKey={(r: any) => r.id} emptyTitle="No decisions yet"
          columns={[{ key: "at", label: "When", render: (r: any) => fmtDateTime(r.at) }, { key: "action", label: "Action", render: (r: any) => word(r.action) }, { key: "decision", label: "Decision", render: (r: any) => <Badge>{word(r.decision)}</Badge> }, { key: "reasons", label: "Why", render: (r: any) => r.reasons.join(" ") }]} />
      </Card>
    </div>
  );
}

const ROLES = ["fraud", "specialist", "ops", "compliance", "account_researcher", "auditor"];

/** SAM-204..206: the nightly access scan, certification lines for managers, and time-boxed elevated roles. */
export function StaffAccess() {
  useScreen("sam-access", "Staff access");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [f, setF] = useState({ role: "fraud", minutes: "60", reason: "", case_no: "", company_id: "" });
  const canScan = useCan("bo.access.scan"), canElev = useCan("bo.access.elevate"), canApprove = useCan("bo.access.elevate.approve");
  const flags = useGet<any>("/sam/access/flags");
  const elev = useGet<any>(canElev ? "/sam/access/elevations" : null);
  const run = useMut(async (fn: () => Promise<any>) => fn(), { invalidate: ["/sam/access/flags", "/sam/access/elevations"], onSuccess: (r: any) => setMsg({ tone: "ok", text: r?.opened ? `Scan done. New lines: ${Object.entries(r.opened).map(([k, v]) => `${k} ${v}`).join(", ")}.` : "Done." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }) } as any);
  const go = (fn: () => Promise<any>) => { setMsg(null); run.mutate(fn); };
  return (
    <div>
      <PageHeader screenId="sam-access" title="Staff access" subtitle="Lines the nightly scan found for a manager to certify, and temporary elevated roles." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Certification lines">
        {canScan && <button className="btn btn-secondary mb-2" onClick={() => go(() => api.post("/sam/access/scan", {}))}>Run the scan now</button>}
        <DataTable caption="Certification lines" rows={flags.data?.items} rowKey={(r: any) => r.id} loading={flags.isLoading} emptyTitle="Nothing to certify"
          columns={[{ key: "user", label: "Staff member", render: (r: any) => `${r.user} (${r.role || "no role"})` }, { key: "kind", label: "Finding", render: (r: any) => <Badge tone={r.kind === "toxic" || r.kind === "orphaned" ? "bad" : "warn"}>{r.kind}</Badge> },
            { key: "detail", label: "Evidence", render: (r: any) => Object.entries(r.detail).map(([k, v]) => `${word(k)}: ${Array.isArray(v) ? v.join(", ") : v}`).join("; ") }, { key: "status", label: "Status", render: (r: any) => r.status + (r.escalated ? " (escalated)" : "") },
            { key: "act", label: "", render: (r: any) => ["open", "claimed"].includes(r.status) ? <span className="flex gap-1"><button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/access/flags/${r.id}`, { decision: "certify" }))}>Keep</button><button className="btn btn-ghost" onClick={() => go(() => api.post(`/sam/access/flags/${r.id}`, { decision: "revoke" }))}>Remove access</button></span> : null }]} />
      </Card>
      {canElev && (
        <Card title="Temporary elevated role">
          <div className="grid gap-2 md:grid-cols-5">
            <SelectField label="Role" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })} options={ROLES.map((r) => ({ value: r, label: word(r) }))} />
            <TextField label="Minutes" value={f.minutes} onChange={(e) => setF({ ...f, minutes: e.target.value })} inputMode="numeric" />
            <TextField label="Case number" value={f.case_no} onChange={(e) => setF({ ...f, case_no: e.target.value })} />
            <TextField label="Company ID" value={f.company_id} onChange={(e) => setF({ ...f, company_id: e.target.value })} />
            <TextField label="Reason" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
          </div>
          <button className="btn btn-primary mt-2" onClick={() => go(() => api.post("/sam/access/elevations", { ...f, minutes: Number(f.minutes), company_id: f.company_id || null }))}>Request</button>
          <DataTable caption="Elevations" rows={elev.data?.items} rowKey={(r: any) => r.id} emptyTitle="No elevations"
            columns={[{ key: "role", label: "Role" }, { key: "case_no", label: "Case" }, { key: "minutes", label: "Minutes" }, { key: "status", label: "Status", render: (r: any) => <Badge>{r.status}</Badge> }, { key: "reasons", label: "Policy said", render: (r: any) => r.reasons.join(" ") },
              { key: "act", label: "", render: (r: any) => r.status === "pending" && canApprove ? <button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/access/elevations/${r.id}/approve`, {}))}>Approve</button> : r.status === "active" ? <button className="btn btn-ghost" onClick={() => go(() => api.post(`/sam/access/elevations/${r.id}/end`, {}))}>End now</button> : null }]} />
        </Card>
      )}
    </div>
  );
}
