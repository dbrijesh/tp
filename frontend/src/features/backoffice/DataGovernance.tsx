import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

type Msg = { tone: "ok" | "bad"; text: string } | null;
const row = (r: any, i: number) => ({ ...r, _k: i });

/** SAM-298..301, 303: what data the bank holds, how long each kind is kept, who has put a hold on it, and the runs that remove it. */
export function DataMap() {
  useScreen("sam-data-map", "Data map");
  const canRun = useCan("bo.retention.run"), canHold = useCan("bo.retention.hold"), canApprove = useCan("bo.retention.approve");
  const map = useGet<any>("/sam/data-map");
  const holds = useGet<any>("/sam/retention/holds");
  const runs = useGet<any>("/sam/retention/runs");
  const [msg, setMsg] = useState<Msg>(null);
  const refresh = () => { map.refetch(); holds.refetch(); runs.refetch(); };
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); refresh(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const hold = () => {
    const scope_type = window.prompt("Hold on a company, account, user, case or data_class?", "company"); if (!scope_type) return;
    const scope_id = window.prompt("Its id (for a data class, its name)"); if (!scope_id) return;
    const reason = window.prompt("Why?"); if (!reason) return;
    const requester = window.prompt("Who asked for it?"); if (!requester) return;
    const review_date = window.prompt("Review date, like 2027-01-31"); if (!review_date) return;
    act(api.post("/sam/retention/holds", { scope_type, scope_id, reason, requester, review_date }), "Hold placed. Nothing on hold is removed.");
  };
  return (
    <div>
      <PageHeader screenId="sam-data-map" title="Data map" subtitle="Every kind of data we hold, where it lives, how long we keep it and what is on hold. A real retention run needs a second person and ends with a signed certificate."
        actions={canRun ? <span className="flex gap-2"><button className="btn btn-secondary" onClick={() => act(api.post("/sam/retention/runs", { mode: "dry" }), "Dry run finished. Nothing was removed.")}>Dry run</button><button className="btn btn-primary" onClick={() => act(api.post("/sam/retention/runs", { mode: "real" }), "Real run requested. A second person must approve it.")}>Request a real run</button></span> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {map.data?.unclassified && (map.data.unclassified.tables.length > 0 || map.data.unclassified.events.length > 0) && <Alert tone="bad">Some tables have no data class: {map.data.unclassified.tables.join(", ")}.</Alert>}
      <Card title="Data classes">
        <DataTable caption="Data classes" rows={map.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={map.isLoading} emptyTitle="No data classes"
          columns={[{ key: "label", label: "Class", render: (r: any) => <span><b>{r.label}</b><br /><span className="text-xs text-ink-muted">{r.id}</span></span> }, { key: "sensitivity", label: "Sensitivity" },
            { key: "tables", label: "Tables", render: (r: any) => `${r.tables.length} tables, ${r.records} records` },
            { key: "retention_days", label: "Kept for", render: (r: any) => r.retention_days ? `${r.retention_days} days` : "No rule" },
            { key: "state", label: "", render: (r: any) => r.on_hold ? <Badge tone="warn">On hold</Badge> : r.conflicts.length ? <Badge tone="warn">Rules conflict</Badge> : "" }]} />
      </Card>
      <Card title="Legal holds" actions={canHold ? <button className="btn btn-secondary btn-sm" onClick={hold}>Place a hold</button> : undefined}>
        <DataTable caption="Legal holds" rows={holds.data?.items?.map(row)} rowKey={(r: any) => r._k} emptyTitle="No holds" columns={[{ key: "scope_type", label: "On" }, { key: "scope_id", label: "Id" }, { key: "reason", label: "Why" }, { key: "requester", label: "Asked by" }, { key: "review_date", label: "Review" }, { key: "status", label: "Status" },
          { key: "a", label: "", render: (r: any) => canHold && r.status === "active" ? <button className="underline" onClick={() => { const reason = window.prompt("Why release it?"); if (reason) act(api.post(`/sam/retention/holds/${r.id}/release`, { reason }), "Released."); }}>Release</button> : "" }]} />
      </Card>
      <Card title="Runs">
        <DataTable caption="Retention runs" rows={runs.data?.items?.map(row)} rowKey={(r: any) => r._k} emptyTitle="No runs yet"
          columns={[{ key: "created_at", label: "Started" }, { key: "mode", label: "Mode" }, { key: "status", label: "Status", render: (r: any) => r.status.replace("_", " ") }, { key: "total", label: "Records" },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex gap-2">
                {canApprove && r.status === "pending_approval" && <button className="underline" onClick={() => act(api.post(`/sam/retention/runs/${r.id}/approve`, {}), "Run finished. The certificate is ready.")}>Approve and run</button>}
                {r.mode === "real" && r.status === "done" && <button className="underline" onClick={() => api.download(`/sam/retention/runs/${r.id}/certificate`, "destruction-certificate.pdf")}>Certificate</button>}
              </span>) }]} />
      </Card>
    </div>
  );
}

/** SAM-302: a privacy request from intake to closure, with a timer for its jurisdiction. */
export function PrivacyRequests() {
  useScreen("sam-privacy", "Privacy requests");
  const canAct = useCan("bo.privacy.act");
  const list = useGet<any>("/sam/privacy");
  const [msg, setMsg] = useState<Msg>(null);
  const [open, setOpen] = useState<any>(null);
  const act = (p: Promise<any>, ok: string) => p.then((r) => { setMsg({ tone: "ok", text: ok }); setOpen(r?.id ? r : null); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const create = () => {
    const kind = window.prompt("access, correction or deletion?", "access"); if (!kind) return;
    const subject_ref = window.prompt("Login ID of the portal user"); if (!subject_ref) return;
    const jurisdiction = window.prompt("US, US-STATE, CA, EU or UK?", "US") || "US";
    act(api.post("/sam/privacy", { kind, subject_type: "user", subject_ref, jurisdiction }), "Request opened. The clock is running.");
  };
  const NEXT: Record<string, [string, string]> = { intake: ["verify", "Confirm who is asking"], verified: ["discover", "Find the data"], discovered: ["review", "Check retention and holds"], reviewed: ["fulfil", "Carry it out"], fulfilled: ["respond", "Write the response"] };
  const step = (r: any) => {
    const [s] = NEXT[r.status] || [];
    if (!s) return r.status === "fulfilled" ? undefined : undefined;
    const body: any = {};
    if (s === "verify") { const m = window.prompt("How did you confirm who is asking?"); if (!m) return; body.method = m; }
    act(api.post(`/sam/privacy/${r.id}/${s}`, body), "Done.");
  };
  return (
    <div>
      <PageHeader screenId="sam-privacy" title="Privacy requests" subtitle="Access, correction and deletion requests. Each has a deadline set by its jurisdiction. Records the law requires us to keep are kept, and the reply says so."
        actions={canAct ? <button className="btn btn-primary" onClick={create}>New request</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Requests">
        <DataTable caption="Privacy requests" rows={list.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={list.isLoading} emptyTitle="No requests"
          columns={[{ key: "kind", label: "Request" }, { key: "subject_ref", label: "About" }, { key: "jurisdiction", label: "Where" }, { key: "status", label: "Step" },
            { key: "days_left", label: "Deadline", render: (r: any) => r.status === "closed" ? "Closed" : r.overdue ? <Badge tone="bad">{`${-r.days_left} days late`}</Badge> : `${r.days_left} days left` },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex gap-2">
                <button className="underline" onClick={() => setOpen(r)}>Open</button>
                {canAct && NEXT[r.status] && <button className="underline" onClick={() => step(r)}>{NEXT[r.status][1]}</button>}
                {canAct && r.status === "fulfilled" && r.response && <button className="underline" onClick={() => act(api.post(`/sam/privacy/${r.id}/close`, {}), "Closed.")}>Close</button>}
              </span>) }]} />
      </Card>
      {open && (
        <Card title={`${open.kind} request for ${open.subject_ref}`}>
          {open.inventory?.length > 0 && <p className="text-sm">Data found: {open.inventory.map((i: any) => `${i.class.replace(/_/g, " ")} (${i.records})`).join(", ")}.</p>}
          {open.conflicts?.map((c: string) => <Alert key={c} tone="warn">{c}</Alert>)}
          {open.plan?.keep?.length > 0 && <p className="text-sm">Must stay: {open.plan.keep.map((k: any) => `${k.class.replace(/_/g, " ")} (${k.reason})`).join(" ")}</p>}
          {open.response && <pre className="mt-2 whitespace-pre-wrap rounded border border-line p-3 text-sm">{open.response}</pre>}
        </Card>
      )}
    </div>
  );
}
