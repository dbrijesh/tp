import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, DateField, MultiSelect, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { CopyBox, FileDrop } from "@/components/ui/Misc";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

export function Files() {
  useScreen("files", "Files");
  const canUp = useCan("files.upload");
  const canDown = useCan("files.download");
  const [dir, setDir] = useState("");
  const [status, setStatus] = useState("");
  const q = useGet<any>("/files", { direction: dir || undefined, status: status || undefined, limit: 200 });
  const [file, setFile] = useState<File | null>(null);
  const [kind, setKind] = useState("payments");
  const [acct, setAcct] = useState("");
  const [open, setOpen] = useState<any>(null);
  const [gen, setGen] = useState(false);
  const [g, setG] = useState({ kind: "camt053", date_from: "", date_to: "" });
  const up = useMut(() => { const f = new FormData(); f.append("file", file!); f.append("kind", kind); if (acct) f.append(kind === "payments" ? "debit_account_id" : "account_id", acct); return api.upload("/files/upload", f); }, { onOk: (r) => { setOpen(r); setFile(null); } });
  const make = useMut(() => api.post("/files/generate", { kind: g.kind, date_from: g.date_from || undefined, date_to: g.date_to || undefined }), { okMessage: "File placed in your outbox", onOk: () => setGen(false) });
  return (
    <div>
      <PageHeader screenId="files" title="Files" subtitle="The file exchange: what you sent to the bank and what the bank placed for you." actions={canDown && <button className="btn" onClick={() => setGen(true)}>Create a statement file</button>} />
      {canUp && <Card title="Upload a file" className="mb-3"><div className="grid gap-3 sm:grid-cols-4"><div className="sm:col-span-2"><FileDrop onFile={setFile} accept=".csv,.txt,.ach,.xml" label={file ? file.name : "Drop a payment or issue file"} /></div><SelectField label="Kind" value={kind} onChange={(e) => setKind(e.target.value)} options={[{ value: "payments", label: "Payments (NACHA, pain.001, CSV)" }, { value: "positive_pay", label: "Positive pay issue file" }]} /><AccountPicker label={kind === "payments" ? "Debit account" : "Account"} value={acct} onChange={setAcct} /></div><button className="btn btn-primary mt-3" disabled={!file || up.isPending} onClick={() => up.mutate(undefined)}>Upload and check</button></Card>}
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><SelectField label="Direction" value={dir} placeholder="Both" onChange={(e) => setDir(e.target.value)} options={[{ value: "in", label: "Received from you" }, { value: "out", label: "Delivered to you" }]} /><SelectField label="Status" value={status} placeholder="Any" onChange={(e) => setStatus(e.target.value)} options={q.data?.statuses ?? []} /></div>
      <DataTable columns={[{ key: "created_at", label: "When", render: (f: any) => fmtDateTime(f.created_at) }, { key: "direction", label: "", render: (f: any) => <Badge tone={f.direction === "in" ? "info" : "neutral"}>{f.direction === "in" ? "In" : "Out"}</Badge> }, { key: "filename", label: "File", render: (f: any) => <span className="font-medium">{f.filename}</span> }, { key: "kind", label: "Kind" }, { key: "format", label: "Format" }, { key: "rows", label: "Rows", align: "right", render: (f: any) => (f.rows_total ? `${f.rows_ok}/${f.rows_total}` : "") }, { key: "status", label: "Status", render: (f: any) => <Badge tone={f.status === "processed" || f.status === "validated" ? "ok" : f.status === "rejected" ? "bad" : "warn"}>{f.status.replace(/_/g, " ")}</Badge> }]}
        rows={q.data?.items} rowKey={(f: any) => f.id} loading={q.isLoading} error={q.error} total={q.data?.total} onRowClick={(f: any) => setOpen(f)} columnPicker={false} caption="Files" emptyTitle="No files yet" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.filename ?? ""} size="md" footer={open?.has_file && canDown ? <button className="btn btn-primary" onClick={() => api.download(`/files/${open.id}/download`, open.filename).catch((e) => toast("err", e.message))}>Download</button> : undefined}>
        {open && <div className="space-y-3 text-sm"><p><StatusBadge status={open.status === "processed" || open.status === "validated" ? "done" : open.status === "rejected" ? "failed" : "queued"} /> <span className="ml-2">{open.rows_ok} of {open.rows_total} rows accepted</span></p>
          {open.errors_json?.length > 0 && <Alert tone="warn" title="Rows with problems"><ul className="max-h-48 overflow-auto">{open.errors_json.map((e: any, i: number) => <li key={i}>Row {e.row}: {e.message}</li>)}</ul></Alert>}
          {open.kind === "payments" && open.direction === "in" && open.rows_ok > 0 && <p>The valid rows are waiting in <a href="/payments/import">Import payments</a> for you to confirm.</p>}</div>}
      </Modal>
      <Modal open={gen} onClose={() => setGen(false)} title="Create a statement file" size="sm" footer={<><button className="btn" onClick={() => setGen(false)}>Cancel</button><button className="btn btn-primary" onClick={() => make.mutate(undefined)} disabled={make.isPending}>Create</button></>}>
        <div className="space-y-3"><SelectField label="Format" value={g.kind} onChange={(e) => setG({ ...g, kind: e.target.value })} options={["bai2", "mt940", "mt942", "camt052", "camt053", "camt054", "pain002"]} /><DateField label="From" value={g.date_from} onChange={(v) => setG({ ...g, date_from: v })} /><DateField label="To" value={g.date_to} onChange={(v) => setG({ ...g, date_to: v })} /></div>
      </Modal>
    </div>
  );
}

export function ConnectedApps() {
  useScreen("connected-apps", "Connected apps");
  const can = useCan("files.upload");
  const q = useGet<any>("/connected-apps");
  const act = useMut((v: { app: string; a: string }) => api.post(`/connected-apps/${v.app}/${v.a}`), { onOk: (r, ) => { if (r.file) toast("ok", `Synced: ${r.file.filename} is in your outbox`); else toast("ok", "Updated"); } });
  return (
    <div>
      <PageHeader screenId="connected-apps" title="Connected apps" subtitle="Ready-made connections to your accounting and ERP system. In this demo a sync produces the file you would load." />
      <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">{q.data?.items.map((a: any) => (
        <Card key={a.app} title={a.label} actions={<Badge tone={a.status === "connected" ? "ok" : "neutral"}>{a.status}</Badge>}>
          <p className="text-sm text-ink-soft">{a.notes}</p><p className="mt-2 text-xs text-ink-muted">Statements as {a.export_format.toUpperCase()} · payments in as {a.inbound_format}{a.last_sync_at ? ` · last sync ${fmtDateTime(a.last_sync_at)}` : ""}</p>
          {can && <div className="mt-3 flex gap-2">{a.status === "connected" ? <><button className="btn btn-sm btn-primary" onClick={() => act.mutate({ app: a.app, a: "sync" })}>Sync now</button><button className="btn btn-sm" onClick={() => act.mutate({ app: a.app, a: "disconnect" })}>Disconnect</button></> : <button className="btn btn-sm btn-primary" onClick={() => act.mutate({ app: a.app, a: "connect" })}>Connect</button>}</div>}</Card>))}</div>
    </div>
  );
}

export function Developer() {
  useScreen("developer", "API and webhooks");
  const [tab, setTab] = useState("clients");
  const clients = useGet<any>("/admin/api-clients");
  const hooks = useGet<any>("/admin/webhooks");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<any>({ name: "", scopes: [], ip_allow: "", rate_limit_per_min: 120 });
  const [secret, setSecret] = useState<any>(null);
  const [hook, setHook] = useState({ url: "", events: ["payment.status_changed"] });
  const [dels, setDels] = useState<any>(null);
  const deliveries = useGet<any>(dels ? `/admin/webhooks/${dels.id}/deliveries` : null);
  const create = useMut(() => api.post("/admin/api-clients", { name: f.name, scopes: f.scopes, ip_allow: f.ip_allow ? f.ip_allow.split(",").map((x: string) => x.trim()) : [], rate_limit_per_min: Number(f.rate_limit_per_min) }), { onOk: (r) => { setSecret(r); setAdding(false); } });
  const rot = useMut((id: string) => api.post(`/admin/api-clients/${id}/rotate`), { onOk: setSecret });
  const rev = useMut((id: string) => api.post(`/admin/api-clients/${id}/revoke`), { okMessage: "Client revoked" });
  const addHook = useMut(() => api.post("/admin/webhooks", hook), { onOk: (r) => { setSecret({ client_id: "Webhook signing secret (verify the X-Signature header)", client_secret: r.secret }); setHook({ url: "", events: ["payment.status_changed"] }); } });
  const test = useMut((id: string) => api.post(`/admin/webhooks/${id}/test`), { okMessage: "Test event sent" });
  const delHook = useMut((id: string) => api.del(`/admin/webhooks/${id}`), { okMessage: "Webhook removed" });
  const SCOPES: string[] = clients.data?.available_scopes ?? [];
  const EVENTS: string[] = hooks.data?.available_events ?? [];
  return (
    <div>
      <PageHeader screenId="developer" title="API and webhooks" subtitle="OAuth2 client credentials for your systems and webhook subscriptions for events." />
      <Tabs tabs={[{ key: "clients", label: "API clients" }, { key: "hooks", label: "Webhooks" }, { key: "docs", label: "How to call the API" }]} value={tab} onChange={setTab} />
      {tab === "clients" && <><div className="mb-3 flex justify-end"><button className="btn btn-primary" onClick={() => setAdding(true)}>New API client</button></div>
        <DataTable columns={[{ key: "name", label: "Name" }, { key: "client_id", label: "Client ID", render: (c: any) => <span className="font-mono text-xs">{c.client_id}</span> }, { key: "scopes_json", label: "Scopes", render: (c: any) => (c.scopes_json ?? []).join(", ") }, { key: "rate_limit_per_min", label: "Per minute", align: "right" }, { key: "status", label: "Status", render: (c: any) => <StatusBadge status={c.status === "active" ? "active" : "CANCELLED"} /> }, { key: "a", label: "", render: (c: any) => c.status === "active" && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => rot.mutate(c.id)}>Rotate secret</button><button className="btn btn-sm" onClick={() => confirm("Revoke this client?") && rev.mutate(c.id)}>Revoke</button></span> }]}
          rows={clients.data?.items} rowKey={(c: any) => c.id} loading={clients.isLoading} error={clients.error} columnPicker={false} caption="API clients" emptyTitle="No API clients" /></>}
      {tab === "hooks" && <><Card title="Add a webhook" className="mb-3"><div className="grid gap-3 sm:grid-cols-3"><TextField label="URL" value={hook.url} onChange={(e) => setHook({ ...hook, url: e.target.value })} placeholder="https://example.com/hook" /><MultiSelect label="Events" value={hook.events} onChange={(v) => setHook({ ...hook, events: v })} options={EVENTS.map((e) => ({ value: e, label: e }))} /><button className="btn btn-primary mt-6" disabled={!hook.url || !hook.events.length} onClick={() => addHook.mutate(undefined)}>Add</button></div><p className="mt-2 text-xs text-ink-muted">Demo tip: the demo echo endpoint at /api/v1/dev/webhook-echo records what it receives.</p></Card>
        <DataTable columns={[{ key: "url", label: "URL" }, { key: "events_json", label: "Events", render: (h: any) => (h.events_json ?? []).join(", ") }, { key: "active", label: "Status", render: (h: any) => <StatusBadge status={h.active === false ? "failed" : "active"} /> }, { key: "a", label: "", render: (h: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => test.mutate(h.id)}>Send test</button><button className="btn btn-sm" onClick={() => setDels(h)}>Deliveries</button><button className="btn btn-sm" onClick={() => delHook.mutate(h.id)}>Remove</button></span> }]} rows={hooks.data?.items} rowKey={(h: any) => h.id} loading={hooks.isLoading} error={hooks.error} columnPicker={false} caption="Webhooks" emptyTitle="No webhooks" /></>}
      {tab === "docs" && <Card title="Call the API"><ol className="list-decimal space-y-2 pl-5 text-sm"><li>Create an API client and copy the secret. It is shown once.</li><li>Get a token: <code>POST /api/v1/open/oauth/token</code> with grant_type=client_credentials, client_id and client_secret.</li><li>Call the endpoints with <code>Authorization: Bearer &lt;token&gt;</code>: <code>/open/balances</code>, <code>/open/transactions/search</code>, <code>/open/payments</code>, <code>/open/positive-pay/exceptions</code>.</li><li>Requests are limited per minute; you get HTTP 429 when you go over.</li></ol><p className="mt-3 text-sm">The full interactive reference is at <a href="/docs" target="_blank" rel="noreferrer">/docs</a>.</p></Card>}
      <Modal open={adding} onClose={() => setAdding(false)} title="New API client" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={f.name.length < 2 || !f.scopes.length} onClick={() => create.mutate(undefined)}>Create</button></>}>
        <div className="grid gap-3"><TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /><MultiSelect label="Scopes" value={f.scopes} onChange={(v) => setF({ ...f, scopes: v })} options={SCOPES.map((s) => ({ value: s, label: s }))} /><TextField label="Allowed IP addresses (comma separated, optional)" value={f.ip_allow} onChange={(e) => setF({ ...f, ip_allow: e.target.value })} /><TextField label="Requests per minute" type="number" value={f.rate_limit_per_min} onChange={(e) => setF({ ...f, rate_limit_per_min: e.target.value })} /></div>
      </Modal>
      <Modal open={!!secret} onClose={() => setSecret(null)} title="Copy the secret now" size="sm" footer={<button className="btn btn-primary" onClick={() => setSecret(null)}>I have copied it</button>}>
        {secret && <div className="space-y-3"><Alert tone="warn" title="Shown only once">Store it in your secrets manager. If you lose it, rotate it.</Alert><CopyBox label="Client ID" value={secret.client_id} /><CopyBox label="Client secret" value={secret.client_secret ?? secret.secret} /></div>}
      </Modal>
      <Modal open={!!dels} onClose={() => setDels(null)} title="Recent deliveries" size="lg"><DataTable columns={[{ key: "at", label: "When", render: (d: any) => fmtDateTime(d.at ?? d.created_at) }, { key: "event", label: "Event" }, { key: "status", label: "Result", render: (d: any) => <StatusBadge status={d.status === "delivered" || d.status === "ok" ? "done" : "failed"} /> }, { key: "attempts", label: "Attempts", align: "right" }, { key: "response_code", label: "HTTP" }]} rows={deliveries.data?.items} rowKey={(d: any) => d.id} loading={deliveries.isLoading} columnPicker={false} caption="Deliveries" emptyTitle="No deliveries yet" /></Modal>
      <div className="sr-only"><CheckField label="x" checked={false} onChange={() => undefined} /><span>{fmtDate("2026-01-01")}</span></div>
    </div>
  );
}
