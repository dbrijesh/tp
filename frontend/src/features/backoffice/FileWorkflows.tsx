import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const TRIGGER: Record<string, string> = { schedule: "On a schedule", file_arrival: "When a file arrives", after: "After another workflow", manual: "When someone runs it" };
const FOLDERS = [["inbound", "Waiting"], ["outbound", "Sent"], ["archive", "Done"], ["error", "Failed"], ["test_outbound", "Test copies"]];
const BLANK = { code: "", name: "", kind: "sftp", direction: "both", host: "", port: "", remote_path: "/", username: "", secret_ref: "", timeout_s: "30", retries: "2", retry_delay_s: "60", status: "active", owner_team: "FileOps", reason: "" };

/** The list of file workflows, the servers and mailboxes they use, changes waiting for a second person, and run history. */
export function FileWorkflows() {
  useScreen("fileops-workflows", "File workflows");
  const nav = useNavigate();
  const [tab, setTab] = useState("workflows");
  const canCfg = useCan("bo.fileops.config");
  const canOp = useCan("bo.fileops.operate");
  const canApprove = useCan("bo.fileops.approve");
  const [q, setQ] = useState("");
  const list = useGet<any>("/fileops/workflows", { q: q || undefined });
  const eps = useGet<any>("/fileops/endpoints");
  const changes = useGet<any>(tab === "changes" ? "/config-changes" : null, { status: "pending" });
  const runs = useGet<any>(tab === "runs" ? "/fileops/workflow-runs" : null, { limit: 50 });
  const pendingN = useGet<any>("/config-changes", { status: "pending" });
  const waiting = (pendingN.data?.items ?? []).filter((c: any) => ["workflow", "endpoint", "interface", "layout", "schedule"].includes(c.area)).length;

  const [sel, setSel] = useState<string>("");
  const files = useGet<any>(sel ? `/fileops/endpoints/${sel}/files` : null, { folder: "inbound" });
  const [folder, setFolder] = useState("inbound");
  const folderFiles = useGet<any>(sel ? `/fileops/endpoints/${sel}/files` : null, { folder });
  const [f, setF] = useState<any>(BLANK);
  const [editing, setEditing] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [dropName, setDropName] = useState("SAMPLE.txt");
  const [dropText, setDropText] = useState("Hello from the partner\n");
  const fileRef = useRef<HTMLInputElement>(null);
  const body = () => ({ ...f, port: f.port ? Number(f.port) : null, timeout_s: Number(f.timeout_s), retries: Number(f.retries), retry_delay_s: Number(f.retry_delay_s), host: f.host || null, username: f.username || null, secret_ref: f.secret_ref || null });
  const save = useMut(() => editing ? api.put(`/fileops/endpoints/${f.code}`, body()) : api.post("/fileops/endpoints", body()), { okMessage: "Sent for approval. It takes effect when a second person approves it.", onOk: () => { setShowForm(false); setEditing(false); setF(BLANK); } });
  const test = useMut((c: string) => api.post<any>(`/fileops/endpoints/${c}/test`, {}), { quiet: true, onOk: () => eps.refetch() });
  const sim = useMut((v: any) => api.post(`/fileops/endpoints/${v.code}/simulate`, v), { okMessage: "Saved", onOk: () => eps.refetch() });
  const drop = useMut(async () => { const fd = new FormData(); const file = fileRef.current?.files?.[0]; if (file) fd.append("file", file); else { fd.append("text", dropText); fd.append("name", dropName); } return api.upload(`/fileops/endpoints/${sel}/drop`, fd); }, { okMessage: "File placed in the incoming folder", onOk: () => { if (fileRef.current) fileRef.current.value = ""; } });
  const dec = useMut((v: any) => api.post(`/config-changes/${v.id}/${v.op}`, v.op === "reject" ? { reason: "Declined" } : {}), { okMessage: "Saved" });
  const selected = (eps.data?.items ?? []).find((e: any) => e.code === sel);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });

  return (
    <div>
      <PageHeader screenId="fileops-workflows" title="File workflows" subtitle="Set up and schedule file processing: collect a file from a server or mailbox, check and load it, and send files on to partners."
        actions={canCfg && <button className="btn btn-primary" onClick={() => nav("/backoffice/fileops/workflows/new")}>New workflow</button>} />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "workflows", label: "Workflows" }, { key: "connections", label: "Connections" }, { key: "changes", label: `Changes waiting${waiting ? ` (${waiting})` : ""}` }, { key: "runs", label: "Run history" }]} />

      {tab === "workflows" && (
        <div className="space-y-2">
          <div className="max-w-sm"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Workflow" }, { key: "trigger", label: "Starts", render: (r: any) => TRIGGER[r.trigger] ?? "Not set" },
            { key: "src", label: "From", render: (r: any) => r.source?.type === "extract" ? `Data: ${r.source.extract}` : (r.source?.endpoint ?? "") },
            { key: "steps", label: "Steps", render: (r: any) => <span className="flex flex-wrap gap-1">{(r.steps ?? []).map((s: string, i: number) => <Badge key={i} tone="info">{s}</Badge>)}</span> },
            { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
            { key: "last", label: "Last run", render: (r: any) => r.last_run_at ? <span>{fmtDateTime(r.last_run_at)} <StatusBadge status={r.last_status} /></span> : "Never" },
            { key: "next", label: "Next run", render: (r: any) => r.next_runs?.[0] ?? "" }]}
            rows={list.data?.items} rowKey={(r: any) => r.code} loading={list.isLoading} error={list.error} onRowClick={(r: any) => nav(`/backoffice/fileops/workflows/${r.code}`)} caption="File workflows" emptyTitle="No workflows yet" columnPicker={false} />
        </div>
      )}

      {tab === "connections" && (
        <div className="grid gap-3 lg:grid-cols-3">
          <div className="space-y-2 lg:col-span-2">
            {canCfg && <div><button className="btn btn-secondary" onClick={() => { setF(BLANK); setEditing(false); setShowForm(true); }}>New connection</button></div>}
            <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Connection" }, { key: "kind_label", label: "Type" }, { key: "remote_path", label: "Folder or mailbox" },
              { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
              { key: "last_test_ok", label: "Last test", render: (r: any) => r.last_test_at ? <Badge tone={r.last_test_ok ? "ok" : "bad"}>{r.last_test_ok ? "Worked" : "Failed"}</Badge> : "Not tested" },
              { key: "waiting", label: "Waiting", align: "right" }]}
              rows={eps.data?.items} rowKey={(r: any) => r.code} loading={eps.isLoading} error={eps.error} onRowClick={(r: any) => setSel(r.code)} caption="Connections" emptyTitle="No connections yet" columnPicker={false} />
          </div>
          <div className="space-y-3">
            {selected ? (
              <Card title={selected.name} actions={canCfg && <button className="btn btn-secondary" onClick={() => { setF({ ...BLANK, ...selected, port: selected.port ?? "", host: selected.host ?? "", username: selected.username ?? "", secret_ref: selected.secret_ref ?? "", timeout_s: String(selected.timeout_s), retries: String(selected.retries), retry_delay_s: String(selected.retry_delay_s), reason: "" }); setEditing(true); setShowForm(true); }}>Edit</button>}>
                <dl className="grid grid-cols-2 gap-1 text-sm"><dt className="text-ink-muted">Type</dt><dd>{selected.kind_label}</dd>{selected.host && <><dt className="text-ink-muted">Server</dt><dd>{selected.host}{selected.port ? `:${selected.port}` : ""}</dd></>}
                  <dt className="text-ink-muted">Folder or mailbox</dt><dd>{selected.remote_path}</dd><dt className="text-ink-muted">Secret</dt><dd>{selected.secret_ref ? `${selected.secret_ref} (rotated ${selected.secret_rotated_at ?? "never"})` : "None"}</dd>
                  <dt className="text-ink-muted">If a send fails</dt><dd>Try {selected.retries} more time{selected.retries === 1 ? "" : "s"}, {selected.retry_delay_s}s apart</dd></dl>
                {selected.last_test_detail && <p className="mt-2 text-sm text-ink-muted">{selected.last_test_detail}</p>}
                {canOp && <div className="mt-3 flex flex-wrap gap-2"><button className="btn btn-primary" disabled={test.isPending} onClick={() => test.mutate(selected.code)}>Test connection</button></div>}
                {test.data && <div className="mt-2"><Alert tone={test.data.ok ? "ok" : "bad"} title={test.data.ok ? "Connected" : "Could not connect"}>{test.data.detail}</Alert></div>}
              </Card>
            ) : <Alert tone="info">Pick a connection to see its files and test it.</Alert>}
            {selected && canOp && (
              <>
                <Card title="Put a test file on this server">
                  <p className="mb-2 text-xs text-ink-muted">Plays the part of the partner, so a workflow has something to pick up. No real server is used.</p>
                  <TextField label="File name" value={dropName} onChange={(e) => setDropName(e.target.value)} />
                  <TextField label="Contents" value={dropText} onChange={(e) => setDropText(e.target.value)} />
                  <label className="mt-2 block text-xs text-ink-muted">Or upload a file<input ref={fileRef} type="file" className="mt-1 block w-full text-sm" aria-label="Upload a file" /></label>
                  <button className="btn btn-secondary mt-2" disabled={drop.isPending} onClick={() => drop.mutate(undefined, { onSuccess: () => { files.refetch(); folderFiles.refetch(); eps.refetch(); } })}>Put file here</button>
                </Card>
                <Card title="Try a failure">
                  <p className="mb-2 text-xs text-ink-muted">Makes this simulated server misbehave, to see retries and failure handling.</p>
                  <SelectField label="Server behaviour" value={selected.simulate} onChange={(e) => sim.mutate({ code: selected.code, simulate: e.target.value, fail_next: selected.fail_next })}
                    options={[{ value: "ok", label: "Works normally" }, { value: "unreachable", label: "Cannot be reached" }, { value: "auth_failed", label: "Refuses the sign-in" }]} />
                  <SelectField label="Drop the next sends" value={String(selected.fail_next)} onChange={(e) => sim.mutate({ code: selected.code, simulate: selected.simulate, fail_next: Number(e.target.value) })} options={["0", "1", "2", "3", "9"].map((n) => ({ value: n, label: n === "0" ? "None" : n }))} />
                </Card>
              </>
            )}
          </div>
          {selected && (
            <div className="lg:col-span-3">
              <Card title={`Files on ${selected.name}`}>
                <Tabs value={folder} onChange={setFolder} tabs={FOLDERS.map(([key, label]) => ({ key, label }))} />
                <DataTable columns={[{ key: "name", label: "File" }, { key: "size", label: "Size (bytes)", align: "right" }, { key: "modified", label: "Time", render: (r: any) => fmtDateTime(new Date(r.modified * 1000).toISOString()) }]}
                  rows={folderFiles.data?.items} rowKey={(r: any) => r.name} loading={folderFiles.isLoading} caption="Files" emptyTitle="No files here" columnPicker={false} />
              </Card>
            </div>
          )}
          {showForm && (
            <div className="lg:col-span-3">
              <Card title={editing ? `Change ${f.code}` : "New connection"}>
                <div className="grid gap-3 sm:grid-cols-3">
                  <TextField label="Code (capitals, for example EP-ACME-SFTP)" value={f.code} disabled={editing} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} />
                  <TextField label="Name" value={f.name} onChange={set("name")} />
                  <SelectField label="Type" value={f.kind} onChange={set("kind")} disabled={editing} options={[{ value: "sftp", label: "SFTP server" }, { value: "ftp", label: "FTP server" }, { value: "tibco_mailbox", label: "TIBCO mailbox" }, { value: "local", label: "Local folder" }, { value: "http", label: "HTTP endpoint (send only)" }]} />
                  <SelectField label="Used for" value={f.direction} onChange={set("direction")} options={[{ value: "both", label: "Receiving and sending" }, { value: "in", label: "Receiving only" }, { value: "out", label: "Sending only" }]} />
                  {(f.kind === "sftp" || f.kind === "ftp" || f.kind === "http") && <TextField label="Server host name" value={f.host} onChange={set("host")} />}
                  {(f.kind === "sftp" || f.kind === "ftp" || f.kind === "http") && <TextField label="Port" inputMode="numeric" value={f.port} onChange={set("port")} />}
                  <TextField label={f.kind === "tibco_mailbox" ? "Mailbox or queue name" : "Folder on the server"} value={f.remote_path} onChange={set("remote_path")} />
                  {(f.kind === "sftp" || f.kind === "ftp") && <TextField label="User name" value={f.username} onChange={set("username")} />}
                  {f.kind !== "local" && f.kind !== "tibco_mailbox" && <TextField label="Secret name" value={f.secret_ref} onChange={set("secret_ref")} help="The name of the stored key or password. Never type the secret itself." />}
                  <TextField label="Wait up to (seconds)" inputMode="numeric" value={f.timeout_s} onChange={set("timeout_s")} />
                  <TextField label="Retries after a failed send" inputMode="numeric" value={f.retries} onChange={set("retries")} />
                  <TextField label="Seconds between retries" inputMode="numeric" value={f.retry_delay_s} onChange={set("retry_delay_s")} />
                  <SelectField label="Status" value={f.status} onChange={set("status")} options={[{ value: "active", label: "On" }, { value: "disabled", label: "Switched off" }]} />
                  <TextField label="Why" value={f.reason} onChange={set("reason")} />
                </div>
                {save.error && <p role="alert" className="error-text mt-2">{(save.error as any).message}</p>}
                <div className="mt-3 flex gap-2"><button className="btn btn-primary" disabled={save.isPending || !f.code || !f.name || f.reason.length < 3} onClick={() => save.mutate(undefined)}>Send for approval</button><button className="btn btn-secondary" onClick={() => setShowForm(false)}>Cancel</button></div>
              </Card>
            </div>
          )}
        </div>
      )}

      {tab === "changes" && (
        <div className="space-y-2">
          <Alert tone="info">Changes to connections and live workflows need a second person. Someone other than the person who made the change approves it here.</Alert>
          <DataTable columns={[{ key: "summary", label: "Change" }, { key: "area", label: "Area" }, { key: "risk", label: "Risk", render: (r: any) => <Badge tone={r.risk === "high" ? "bad" : r.risk === "medium" ? "warn" : "info"}>{r.risk}</Badge> },
            { key: "diff", label: "What changes", render: (r: any) => (r.review_json?.diff ?? []).slice(0, 4).map((d: any) => d.path).join(", ") },
            { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
            { key: "act", label: "", render: (r: any) => canApprove && r.status === "pending" ? <span className="flex gap-2"><button className="btn btn-primary" disabled={dec.isPending} onClick={() => dec.mutate({ id: r.id, op: "approve" })}>Approve</button><button className="btn btn-secondary" onClick={() => dec.mutate({ id: r.id, op: "reject" })}>Decline</button></span> : null }]}
            rows={changes.data?.items} rowKey={(r: any) => r.id} loading={changes.isLoading} error={changes.error} caption="Changes waiting" emptyTitle="Nothing is waiting" columnPicker={false} />
          {dec.error && <p role="alert" className="error-text">{(dec.error as any).message}</p>}
        </div>
      )}

      {tab === "runs" && (
        <DataTable columns={[{ key: "workflow_code", label: "Workflow", render: (r: any) => <Link to={`/backoffice/fileops/workflows/${r.workflow_code}`}>{r.workflow_code}</Link> }, { key: "trigger", label: "Started by", render: (r: any) => String(r.trigger).replace("_", " ") },
          { key: "test", label: "", render: (r: any) => r.test ? <Badge tone="info">Test</Badge> : null }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> },
          { key: "files", label: "Files", render: (r: any) => r.counts?.files ?? 0, align: "right" }, { key: "started_at", label: "Started", render: (r: any) => fmtDateTime(r.started_at) }, { key: "error", label: "Problem" }]}
          rows={runs.data?.items} rowKey={(r: any) => r.id} loading={runs.isLoading} error={runs.error} caption="Workflow runs" emptyTitle="No runs yet" columnPicker={false} />
      )}
    </div>
  );
}
