import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** SAM-285..294: the alert catalogue, edited through maker and checker with a 30-day preview, and delivery results. */
export function AlertAdmin() {
  useScreen("sam-alerts", "Alert definitions");
  const canEdit = useCan("bo.alerts.edit"), canApprove = useCan("bo.alerts.approve");
  const defs = useGet<any>("/sam/alerts/definitions");
  const stats = useGet<any>("/sam/alerts/stats");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [pv, setPv] = useState<any>(null);
  const [text, setText] = useState("");
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); defs.refetch(); stats.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const parse = () => { try { return JSON.parse(text); } catch { setMsg({ tone: "bad", text: "That is not valid JSON. Start from Copy of an existing alert." }); return null; } };
  return (
    <div>
      <PageHeader screenId="sam-alerts" title="Alert definitions" subtitle="Which events raise an alert, who hears about it and how. A change needs a second person, and you can see what it would have sent in the last 30 days first."
        actions={canEdit ? <button className="btn btn-secondary" onClick={() => act(api.post("/sam/alerts/process", {}), "The alert engine ran.")}>Run alerts now</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Definitions">
        <DataTable caption="Alert definitions" rows={defs.data?.items} rowKey={(r: any) => r.key} loading={defs.isLoading} emptyTitle="No definitions"
          columns={[{ key: "name", label: "Alert" }, { key: "category", label: "Category" }, { key: "severity", label: "Severity", render: (r: any) => <Badge tone={r.severity === "critical" ? "bad" : r.severity === "warning" ? "warn" : "neutral"}>{r.severity}</Badge> },
            { key: "kind", label: "Kind", render: (r: any) => (r.mandatory ? "Required" : r.subscribable ? "Optional" : "Standard") }, { key: "triggers", label: "Triggers", render: (r: any) => r.triggers.join(", ") },
            { key: "versions", label: "Versions", render: (r: any) => r.versions.map((v: any) => `v${v.n} ${v.state.replace("_", " ")}`).join("; ") || "seed" },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex gap-2">
                <button className="underline" onClick={() => setText(JSON.stringify({ ...r, versions: undefined, seed: undefined }, null, 2))}>Copy to editor</button>
                {canEdit && r.versions[0]?.state === "draft" && <button className="underline" onClick={() => act(api.post(`/sam/alerts/definitions/${r.key}/${r.versions[0].n}/submit`, {}), "Sent for review.")}>Send for review</button>}
                {canApprove && r.versions[0]?.state === "in_review" && <button className="underline" onClick={() => act(api.post(`/sam/alerts/definitions/${r.key}/${r.versions[0].n}/approve`, {}), "Approved.")}>Approve</button>}
                {canApprove && r.versions[0]?.state === "approved" && <button className="underline" onClick={() => act(api.post(`/sam/alerts/definitions/${r.key}/${r.versions[0].n}/activate`, {}), "Active.")}>Activate</button>}
              </span>) }]} />
      </Card>
      <Card title="Edit a definition">
        <textarea className="input w-full font-mono text-xs" rows={12} aria-label="Alert definition as JSON" value={text} onChange={(e) => setText(e.target.value)} />
        <div className="mt-2 flex gap-2">
          <button className="btn btn-secondary" onClick={() => { const d = parse(); if (d) api.post("/sam/alerts/definitions/preview", { definition: d }).then(setPv).catch((e) => setMsg({ tone: "bad", text: e.message })); }}>Preview the last 30 days</button>
          {canEdit && <button className="btn btn-primary" onClick={() => { const d = parse(); if (d) act(api.post("/sam/alerts/definitions", { definition: d, comment: "Edited in SAM" }), "Draft saved."); }}>Save as draft</button>}
        </div>
        {pv && <Alert tone="info" title="Preview">It would have sent {pv.alerts} alerts to {pv.recipients} people from {pv.events_matched} events in the last {pv.days} days.</Alert>}
      </Card>
      <Card title="Delivery">
        <DataTable caption="Delivery by channel" rows={stats.data?.by_channel} rowKey={(r: any) => r.channel} emptyTitle="Nothing sent yet"
          columns={[{ key: "channel", label: "Channel" }, { key: "delivered", label: "Delivered" }, { key: "failed", label: "Failed" }, { key: "retry", label: "Retried" }, { key: "success_rate", label: "Success", render: (r: any) => `${(r.success_rate * 100).toFixed(0)}%` }]} />
        <DataTable caption="Volume by alert" rows={stats.data?.by_alert} rowKey={(r: any) => r.key} emptyTitle="No alerts yet"
          columns={[{ key: "key", label: "Alert" }, { key: "alerts", label: "Alerts" }, { key: "events_merged", label: "Repeats merged" }, { key: "opt_outs", label: "Opted out" }]} />
      </Card>
    </div>
  );
}
