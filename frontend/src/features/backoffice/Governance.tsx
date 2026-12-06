import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { SelectField, TextField } from "@/components/ui/Form";
import { Modal } from "@/components/ui/Overlay";
import { useCan } from "@/lib/store";

type Msg = { tone: "ok" | "bad"; text: string } | null;
const row = (r: any, i: number) => ({ ...r, _k: i });

/** SAM-279..282: feature flags, staged rollouts and the kill switch. */
export function FeatureFlags() {
  useScreen("sam-flags", "Feature flags");
  const canEdit = useCan("bo.flags.edit"), canKill = useCan("bo.flags.kill");
  const list = useGet<any>("/sam/flags");
  const ev = useGet<any>("/sam/flags/events");
  const pend = useGet<any>("/sam/flags/pending");
  const canApprove = useCan("bo.flags.approve");
  const [msg, setMsg] = useState<Msg>(null);
  const [nf, setNf] = useState<any>(null);
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); list.refetch(); ev.refetch(); pend.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const nfOk = !!nf && /^[a-z][a-z0-9_]{2,58}$/.test(nf.key) && nf.owner.trim().length > 1 && /^\d{4}-\d{2}-\d{2}$/.test(nf.expires_on);
  const create = () => act(api.post("/sam/flags", { definition: { key: nf.key, description: nf.description, owner: nf.owner, type: "boolean", default: nf.default === "on", expires_on: nf.expires_on }, comment: nf.description || null })
    .then((r: any) => api.post(`/sam/flags/${r.key}/versions/${r.version}/submit`, {})).then(() => setNf(null)), "Flag sent for approval. A second person must approve it, then switch it on.");
  const step = (k: string, n: number, s: "approve" | "activate") => act(api.post(`/sam/flags/${k}/versions/${n}/${s}`, {}), s === "approve" ? "Approved. Now switch it on." : `${k} is now live.`);
  const kill = (k: string) => { const reason = window.prompt("Why are you turning this flag off?"); if (reason) act(api.post(`/sam/flags/${k}/kill`, { reason }), `${k} is off for everyone.`); };
  return (
    <div>
      <PageHeader screenId="sam-flags" title="Feature flags" subtitle="Turn features on for some clients first, then for more. Every flag has an owner and an expiry date. The kill switch turns one off for everyone at once." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Flags">
        <DataTable caption="Feature flags" rows={list.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={list.isLoading} emptyTitle="No flags"
          columns={[{ key: "key", label: "Flag", render: (r: any) => <span><b>{r.key}</b><br /><span className="text-xs text-ink-muted">{r.description}</span></span> },
            { key: "owner", label: "Owner" }, { key: "expires_on", label: "Expires" },
            { key: "state", label: "State", render: (r: any) => r.killed ? <Badge tone="bad">Off for everyone</Badge> : r.stage >= 0 ? <Badge tone={r.paused ? "warn" : "ok"}>{r.paused ? "Rollout paused" : `Stage ${r.stage + 1} of ${(r.stages ?? []).length}`}</Badge> : <Badge tone="neutral">{r.default ? "On by default" : "Off by default"}</Badge> },
            { key: "stale", label: "Cleanup", render: (r: any) => r.stale.length ? <span className="text-xs">{r.stale.join(". ")}</span> : "" },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex flex-wrap gap-2">
                {canKill && !r.killed && <button className="underline" onClick={() => kill(r.key)}>Turn off</button>}
                {canKill && r.killed && <button className="underline" onClick={() => act(api.post(`/sam/flags/${r.key}/restore`, { reason: "Restored" }), "Back to normal.")}>Restore</button>}
                {canEdit && (r.stages ?? []).length > 0 && r.stage < 0 && <button className="underline" onClick={() => act(api.post(`/sam/flags/${r.key}/rollout/start`, {}), "Rollout started.")}>Start rollout</button>}
                {canEdit && r.stage >= 0 && !r.paused && <button className="underline" onClick={() => act(api.post(`/sam/flags/${r.key}/rollout/pause`, { reason: "Paused by hand" }), "Paused.")}>Pause</button>}
                {canEdit && r.paused && <button className="underline" onClick={() => act(api.post(`/sam/flags/${r.key}/rollout/resume`, {}), "Resumed.")}>Resume</button>}
              </span>) }]} />
        {canEdit && <p className="mt-2"><button className="btn btn-secondary btn-sm" onClick={() => act(api.post("/sam/flags/rollouts/advance", {}), "Rollouts checked.")}>Check rollouts now</button></p>}
      </Card>
      {canEdit && <p className="mb-3"><button className="btn btn-primary btn-sm" onClick={() => setNf({ key: "", description: "", owner: "", expires_on: "", default: "off" })}>New flag</button></p>}
      {(pend.data?.items?.length ?? 0) > 0 && <Card title="Waiting for approval">
        <DataTable caption="Flags waiting for approval" rows={pend.data.items.map(row)} rowKey={(r: any) => r._k} emptyTitle="Nothing waiting"
          columns={[{ key: "key", label: "Flag", render: (r: any) => <span><b>{r.key}</b><br /><span className="text-xs text-ink-muted">{r.description}</span></span> }, { key: "owner", label: "Owner" }, { key: "expires_on", label: "Expires" },
            { key: "state", label: "Step", render: (r: any) => <Badge tone="warn">{r.state === "in_review" ? "Needs approval" : r.state === "approved" ? "Approved, not live" : "Draft"}</Badge> },
            { key: "a", label: "", render: (r: any) => <span className="flex gap-2">
              {r.state === "draft" && canEdit && <button className="underline" onClick={() => act(api.post(`/sam/flags/${r.key}/versions/${r.version}/submit`, {}), "Sent for approval.")}>Send for approval</button>}
              {r.state === "in_review" && canApprove && (r.maker_id === pend.data.me ? <span className="text-xs text-ink-muted">Someone else must approve this</span> : <button className="underline" onClick={() => step(r.key, r.version, "approve")}>Approve</button>)}
              {r.state === "approved" && canApprove && <button className="underline" onClick={() => step(r.key, r.version, "activate")}>Switch on</button>}
            </span> }]} />
      </Card>}
      <Modal open={!!nf} onClose={() => setNf(null)} title="New flag" size="md" footer={<><button className="btn" onClick={() => setNf(null)}>Cancel</button><button className="btn btn-primary" disabled={!nfOk} onClick={create}>Send for approval</button></>}>
        {nf && <div className="space-y-3">
          <TextField label="Key" value={nf.key} onChange={(e) => setNf({ ...nf, key: e.target.value })} help="Lower case with underscores, such as new_cash_layout." />
          <TextField label="What it does" value={nf.description} onChange={(e) => setNf({ ...nf, description: e.target.value })} />
          <TextField label="Owner" value={nf.owner} onChange={(e) => setNf({ ...nf, owner: e.target.value })} help="The team that answers for it." />
          <TextField label="Expires on" value={nf.expires_on} onChange={(e) => setNf({ ...nf, expires_on: e.target.value })} help="Write it like 2027-06-30. Every flag needs an end date." />
          <SelectField label="Starts as" value={nf.default} onChange={(e) => setNf({ ...nf, default: e.target.value })} options={[{ value: "off", label: "Off" }, { value: "on", label: "On" }]} />
        </div>}
      </Modal>
      <Card title="Recent changes">
        <DataTable caption="Flag changes" rows={ev.data?.items?.map(row)} rowKey={(r: any) => r._k} emptyTitle="Nothing yet" columns={[{ key: "at", label: "When" }, { key: "key", label: "Flag" }, { key: "action", label: "What" }, { key: "reason", label: "Why" }]} />
      </Card>
    </div>
  );
}

/** SAM-276..278, 283: compare versions, roll back, promote a change set, and see what is scheduled. */
export function ChangeGovernance() {
  useScreen("sam-governance", "Change governance");
  const canEdit = useCan("bo.govern.edit"), canApprove = useCan("bo.govern.approve");
  const objs = useGet<any>("/sam/governance/objects");
  const reqs = useGet<any>("/sam/governance/rollback-requests");
  const cal = useGet<any>("/sam/governance/calendar");
  const hist = useGet<any>("/sam/governance/history");
  const [msg, setMsg] = useState<Msg>(null);
  const [sel, setSel] = useState<any>(null);
  const [cmp, setCmp] = useState<any>(null);
  const [pv, setPv] = useState<any>(null);
  const [bundle, setBundle] = useState("");
  const refresh = () => { objs.refetch(); reqs.refetch(); hist.refetch(); cal.refetch(); };
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); refresh(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const look = (o: any) => { setSel(o); setCmp(null); setPv(null); if (o.versions > 1) { api.get(`/sam/governance/${o.kind}/${o.key}/compare?a=${Math.max(1, o.active - 1)}&b=${o.active}`).then(setCmp).catch(() => undefined); api.get(`/sam/governance/${o.kind}/${o.key}/rollback-preview`).then(setPv).catch(() => undefined); } };
  const rollback = (o: any) => { const reason = window.prompt("Why are you rolling this back?"); if (reason) act(api.post(`/sam/governance/${o.kind}/${o.key}/rollback`, { reason }), o.high_risk ? "Sent for a second person to approve." : "Rolled back."); };
  const exportOne = (o: any) => api.post("/sam/governance/promotion/export", { items: [{ kind: o.kind, key: o.key }] }).then((b) => { setBundle(JSON.stringify(b, null, 2)); setMsg({ tone: "ok", text: "Bundle ready. Copy it into the other environment." }); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const parse = () => { try { return JSON.parse(bundle); } catch { setMsg({ tone: "bad", text: "That is not a valid bundle." }); return null; } };
  return (
    <div>
      <PageHeader screenId="sam-governance" title="Change governance" subtitle="Compare versions of any setting, put one back, and move a change set between environments. A high-risk rollback needs a second person." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {reqs.data?.items?.length > 0 && (
        <Card title="Rollbacks waiting for a second person">
          <DataTable caption="Rollback requests" rows={reqs.data.items.map(row)} rowKey={(r: any) => r._k} emptyTitle="None" columns={[{ key: "kind", label: "Kind" }, { key: "key", label: "Setting" }, { key: "summary", label: "What changes" }, { key: "reason", label: "Why" },
            { key: "a", label: "", render: (r: any) => canApprove && !r.mine ? <button className="underline" onClick={() => act(api.post(`/sam/governance/rollback-requests/${r.id}/approve`, {}), "Rolled back.")}>Approve</button> : <span className="text-xs">{r.mine ? "You asked for this" : ""}</span> }]} />
        </Card>
      )}
      <Card title="Settings">
        <DataTable caption="Configuration objects" rows={objs.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={objs.isLoading} emptyTitle="Nothing is versioned yet"
          columns={[{ key: "kind", label: "Kind" }, { key: "key", label: "Setting" }, { key: "versions", label: "Versions" }, { key: "active", label: "Active" },
            { key: "a", label: "", render: (r: any) => <span className="flex gap-2"><button className="underline" onClick={() => look(r)}>Compare</button>{canEdit && r.versions > 1 && <button className="underline" onClick={() => rollback(r)}>Roll back</button>}{canEdit && r.active && <button className="underline" onClick={() => exportOne(r)}>Export</button>}</span> }]} />
        {sel && <Alert tone="info" title={`${sel.kind} ${sel.key}`}>{cmp ? `Version ${cmp.a} to ${cmp.b}: ${cmp.summary}` : "Only one version."} {pv ? `Rolling back would restore version ${pv.to}.` : ""}</Alert>}
      </Card>
      {canEdit && (
        <Card title="Promote a change set">
          <textarea className="input w-full font-mono text-xs" rows={8} aria-label="Bundle" value={bundle} onChange={(e) => setBundle(e.target.value)} placeholder="Paste a bundle exported from another environment" />
          <div className="mt-2 flex gap-2">
            <button className="btn btn-secondary" onClick={() => { const b = parse(); if (b) api.post("/sam/governance/promotion/preview", { bundle: b }).then(setPv).catch((e) => setMsg({ tone: "bad", text: e.message })); }}>Check signature and drift</button>
            <button className="btn btn-primary" onClick={() => { const b = parse(); if (b) act(api.post("/sam/governance/promotion/import", { bundle: b, target_env: "this" }), "Imported as drafts. Each still needs review and approval here."); }}>Import as drafts</button>
          </div>
          {pv?.items && <Alert tone={pv.signature_ok ? "info" : "bad"} title={pv.signature_ok ? `Signed bundle from ${pv.from_env}` : "The signature does not match"}>{pv.items.map((i: any) => `${i.key}: ${i.status}`).join(". ")}</Alert>}
        </Card>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Coming up"><DataTable caption="Change calendar" rows={cal.data?.items?.map(row)} rowKey={(r: any) => r._k} emptyTitle="Nothing is scheduled" columns={[{ key: "at", label: "When" }, { key: "what", label: "What" }]} /></Card>
        <Card title="History"><DataTable caption="Rollbacks and promotions" rows={hist.data?.items?.map(row)} rowKey={(r: any) => r._k} emptyTitle="Nothing yet" columns={[{ key: "at", label: "When" }, { key: "action", label: "What" }, { key: "key", label: "Setting" }, { key: "summary", label: "Summary" }]} /></Card>
      </div>
    </div>
  );
}

/** SAM-295, 296, 305: sign-in policy and business parameters, each with an owner, a range and a full history. */
export function Parameters() {
  useScreen("sam-params", "Parameters");
  const canEdit = useCan("bo.params.edit"), canApprove = useCan("bo.params.approve");
  const list = useGet<any>("/sam/params33");
  const [msg, setMsg] = useState<Msg>(null);
  const [hist, setHist] = useState<any>(null);
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const change = (p: any) => {
    const raw = window.prompt(`New value for ${p.label}${p.unit ? ` (${p.unit})` : ""}`, String(p.value));
    if (raw === null) return;
    const value = p.type === "int" ? Number(raw) : p.type === "bool" ? raw.toLowerCase().startsWith("y") || raw === "true" : p.type === "list" ? raw.split(",").map((x) => x.trim()).filter(Boolean) : raw;
    api.post(`/sam/params33/${p.key}`, { value }).then((r: any) => api.post(`/sam/params33/${p.key}/${r.version}/submit`, {})).then(() => { setMsg({ tone: "ok", text: "Sent for review. A second person approves it." }); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  };
  const groups: Record<string, any[]> = {};
  (list.data?.items || []).forEach((p: any) => { (groups[p.group] ||= []).push(p); });
  return (
    <div>
      <PageHeader screenId="sam-params" title="Parameters" subtitle="Sign-in policy, billing, payment limits, contact details and links. A change is reviewed by a second person and keeps its history." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {Object.entries(groups).map(([g, items]) => (
        <Card key={g} title={g}>
          <DataTable caption={g} rows={items.map(row)} rowKey={(r: any) => r._k} emptyTitle="None"
            columns={[{ key: "label", label: "Setting" }, { key: "value", label: "Value", render: (r: any) => Array.isArray(r.value) ? r.value.join(", ") || "None" : String(r.value) }, { key: "owner", label: "Owner" },
              { key: "pending", label: "Waiting", render: (r: any) => r.pending.map((x: any) => `${x.value} (${x.state.replace("_", " ")})`).join(", ") },
              { key: "a", label: "", render: (r: any) => (
                <span className="flex gap-2">
                  {canEdit && <button className="underline" onClick={() => change(r)}>Change</button>}
                  {canApprove && r.pending.filter((x: any) => x.state === "in_review").map((x: any) => <button key={x.n} className="underline" onClick={() => act(api.post(`/sam/params33/${r.key}/${x.n}/approve`, {}).then(() => api.post(`/sam/params33/${r.key}/${x.n}/activate`, {})), "Approved and live.")}>Approve {x.value}</button>)}
                  <button className="underline" onClick={() => api.get(`/sam/params33/${r.key}/history`).then((h: any) => setHist({ key: r.label, items: h.items }))}>History</button>
                </span>) }]} />
        </Card>
      ))}
      {hist && <Card title={`History: ${hist.key}`}><DataTable caption="Parameter history" rows={hist.items.map(row)} rowKey={(r: any) => r._k} emptyTitle="No versions" columns={[{ key: "n", label: "Version" }, { key: "state", label: "State" }, { key: "value", label: "Value", render: (r: any) => String(r.value) }, { key: "effective_at", label: "Live from" }, { key: "ended_at", label: "Until" }]} /></Card>}
    </div>
  );
}
