import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, Kpi, PageHeader, Skeleton } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const word = (s: string) => s.replace(/_/g, " ");
const TONE: Record<string, "ok" | "warn" | "bad" | "neutral" | "info"> = { active: "ok", dormant: "warn", closed: "bad", preview: "info", approved: "warn", done: "ok", cancelled: "neutral" };

function Row({ n, depth, open, onPick }: { n: any; depth: number; open: string; onPick: (id: string) => void }) {
  return (
    <li>
      <button type="button" onClick={() => onPick(n.id)} aria-current={open === n.id} className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-surface-sunken ${open === n.id ? "bg-surface-sunken font-medium" : ""}`} style={{ paddingLeft: 8 + depth * 16 }}>
        <Badge>{n.type}</Badge><span>{n.name}</span>{n.status !== "active" && <Badge tone={TONE[n.status]}>{n.status}</Badge>}
      </button>
      {n.children.length > 0 && <ul>{n.children.map((c: any) => <Row key={c.id} n={c} depth={depth + 1} open={open} onPick={onPick} />)}</ul>}
    </li>
  );
}

/** SAM-176..187: the tree, what each node inherits and from where, and moves and closures that are previewed, approved by a second person, then run with a certificate. */
export function Hierarchy() {
  useScreen("sam-hierarchy", "Hierarchy");
  const [open, setOpen] = useState("");
  const canEdit = useCan("bo.hierarchy.edit"), canApprove = useCan("bo.hierarchy.approve");
  const tree = useGet<any>("/sam/hierarchy/tree");
  const changes = useGet<any>("/sam/hierarchy/changes");
  const node = useGet<any>(open ? `/sam/hierarchy/nodes/${open}` : null);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [f, setF] = useState({ key: "", value: "", mode: "free", bound: "", stricter: "lower", reason: "" });
  const [csv, setCsv] = useState("");
  const [imp, setImp] = useState<any>(null);
  const [why, setWhy] = useState("");
  const run = useMut(async (v: () => Promise<any>) => v(), { invalidate: ["/sam/hierarchy/tree", "/sam/hierarchy/changes", open ? `/sam/hierarchy/nodes/${open}` : ""], onSuccess: () => setMsg({ tone: "ok", text: "Done." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }) } as any);
  const go = (fn: () => Promise<any>) => { setMsg(null); run.mutate(fn); };
  return (
    <div>
      <PageHeader screenId="sam-hierarchy" title="Hierarchy" subtitle="Holding companies, subsidiaries and locations. Limits and policies set above apply below, within the bounds the upper level allows."
        actions={canEdit ? <button className="btn btn-secondary" onClick={() => go(() => api.post("/sam/hierarchy/sync", {}))}>Build from companies</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <div className="grid gap-3 lg:grid-cols-5">
        <Card title="Structure" className="lg:col-span-2">
          {tree.isLoading ? <Skeleton /> : tree.error ? <ErrorState error={tree.error} retry={() => tree.refetch()} /> : tree.data.roots.length === 0 ? <Alert tone="info">No structure yet. Choose Build from companies.</Alert> :
            <ul aria-label="Hierarchy tree">{tree.data.roots.map((n: any) => <Row key={n.id} n={n} depth={0} open={open} onPick={setOpen} />)}</ul>}
        </Card>
        <div className="space-y-3 lg:col-span-3">
          {!open ? <Alert tone="info">Pick a node to see what it inherits and what closing it would do.</Alert> : node.isLoading ? <Skeleton /> : node.error ? <ErrorState error={node.error} retry={() => node.refetch()} /> : (
            <Card title={`${node.data.name} (${node.data.type})`}>
              <p className="mb-2 text-sm text-ink-muted">{node.data.path.map((p: any) => p.name).join(" > ")}</p>
              <div className="mb-3 grid gap-2 sm:grid-cols-4">
                {Object.entries(node.data.impact.counts).slice(0, 4).map(([k, v]: any) => <Kpi key={k} label={word(k)} value={v} />)}
              </div>
              <DataTable caption="Settings that apply here" rows={node.data.settings} rowKey={(r: any) => r.key} emptyTitle="Nothing is set above or at this node"
                columns={[{ key: "key", label: "Setting" }, { key: "value", label: "Value" }, { key: "source_name", label: "Set at", render: (r: any) => r.own ? <b>This node</b> : r.source_name }, { key: "mode", label: "Lower nodes may", render: (r: any) => r.mode === "locked" ? "not change it" : r.mode === "tighten" ? "tighten only" : r.mode === "loosen" ? `loosen up to ${r.bound}` : "change freely" }]} />
              {canEdit && (
                <div className="mt-3 grid gap-2 sm:grid-cols-3">
                  <TextField label="Setting" value={f.key} onChange={(e) => setF({ ...f, key: e.target.value })} help="Like limit.wire_daily" />
                  <TextField label="Value" value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} inputMode="decimal" />
                  <SelectField label="Lower nodes may" value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value })} options={[{ value: "free", label: "Change freely" }, { value: "tighten", label: "Tighten only" }, { value: "loosen", label: "Loosen up to a bound" }, { value: "locked", label: "Not change it" }]} />
                  {f.mode === "loosen" && <TextField label="Bound" value={f.bound} onChange={(e) => setF({ ...f, bound: e.target.value })} inputMode="decimal" />}
                  <SelectField label="Stricter means" value={f.stricter} onChange={(e) => setF({ ...f, stricter: e.target.value })} options={[{ value: "lower", label: "A lower number" }, { value: "higher", label: "A higher number" }]} />
                  <TextField label="Reason" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
                  <div className="flex items-end"><button className="btn btn-primary" onClick={() => go(() => api.put(`/sam/hierarchy/nodes/${open}/settings`, { ...f, value: Number(f.value), bound: f.bound ? Number(f.bound) : null }))}>Save setting</button></div>
                </div>
              )}
              {canEdit && (
                <div className="mt-4 border-t border-line pt-3">
                  <TextField label="Reason to close this node" value={why} onChange={(e) => setWhy(e.target.value)} />
                  <button className="btn btn-secondary mt-2" onClick={() => go(() => api.post("/sam/hierarchy/changes", { kind: "close", node_id: open, reason: why }))}>Preview closing this node</button>
                  {node.data.status === "dormant" && canApprove && <button className="btn btn-ghost ml-2" onClick={() => go(() => api.post(`/sam/hierarchy/nodes/${open}/reactivate`, { reason: why }))}>Reactivate</button>}
                </div>
              )}
            </Card>
          )}
          <Card title="Changes waiting and done">
            <DataTable caption="Hierarchy changes" rows={changes.data?.items} rowKey={(r: any) => r.id} loading={changes.isLoading} error={changes.error} emptyTitle="No changes yet"
              columns={[{ key: "kind", label: "Change", render: (r: any) => word(r.kind) }, { key: "status", label: "Status", render: (r: any) => <Badge tone={TONE[r.status]}>{r.status}</Badge> },
                { key: "impact", label: "Touches", render: (r: any) => Object.entries(r.plan.impact?.counts || {}).filter(([, v]: any) => v > 0).map(([k, v]: any) => `${v} ${word(k)}`).join(", ") || "nothing" },
                { key: "created_at", label: "When", render: (r: any) => fmtDateTime(r.created_at) },
                { key: "act", label: "", render: (r: any) => canApprove && r.status === "preview" ? <button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/hierarchy/changes/${r.id}/approve`, {}))}>Approve</button> : canApprove && r.status === "approved" ? <button className="btn btn-primary" onClick={() => go(() => api.post(`/sam/hierarchy/changes/${r.id}/run`, {}))}>Run</button> : r.certificate ? <span className="font-mono text-xs">Certificate {r.certificate.hash.slice(0, 12)}</span> : null }]} />
          </Card>
          {canEdit && (
            <Card title="Import a structure">
              <TextArea label="CSV with the columns name, type, parent" rows={5} value={csv} onChange={(e) => setCsv(e.target.value)} />
              <div className="mt-2 flex gap-2">
                <button className="btn btn-secondary" onClick={() => api.post("/sam/hierarchy/import", { csv }).then(setImp).catch((e) => setMsg({ tone: "bad", text: e.message }))}>Check the file</button>
                <button className="btn btn-primary" disabled={!imp || imp.problems?.length > 0} onClick={() => go(() => api.post("/sam/hierarchy/import?commit=true", { csv }).then(setImp))}>Create these nodes</button>
              </div>
              {imp && (imp.problems?.length ? <Alert tone="bad" title="Fix these first"><ul className="list-disc pl-5">{imp.problems.map((p: string) => <li key={p}>{p}</li>)}</ul></Alert> : <Alert tone="ok">{imp.created ? `Created ${imp.created} nodes.` : `${imp.rows} rows are valid.`}</Alert>)}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
