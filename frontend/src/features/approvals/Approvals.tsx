import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { DateField, SelectField, TextArea } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Drawer, Modal } from "@/components/ui/Overlay";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const LINK: Record<string, (id: string) => string> = { payment: (id) => `/payments/${id}`, payee: (id) => `/payees/${id}` };

export function ApprovalsInbox({ only, screen = "approvals", title = "Approvals", subtitle }: { only?: string; screen?: string; title?: string; subtitle?: string }) {
  useScreen(screen, title);
  const [scope, setScope] = useState("mine");
  const [type, setType] = useState(only ?? "");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [ask, setAsk] = useState<null | { action: "approve" | "reject"; ids: string[] }>(null);
  const [reason, setReason] = useState("");
  const list = useGet<any>("/approvals", { scope, object_type: only ?? type, limit: 200 });
  const bulk = useMut((v: { ids: string[]; action: string }) => api.post("/approvals/bulk", { request_ids: v.ids, action: v.action, reason: reason || undefined }), {
    onOk: (r) => { setAsk(null); setReason(""); setSel(new Set()); if (r.failed?.length) alert(`${r.done.length} done. ${r.failed.length} could not be processed:\n` + r.failed.map((f: any) => f.message).join("\n")); } });
  const items: any[] = list.data?.items ?? [];
  const types = [...new Set<string>(items.map((i) => i.object_type))];
  return (
    <div>
      <PageHeader screenId={screen} title={title} subtitle={subtitle ?? "Everything waiting for a decision."} actions={!only && <Link className="btn no-underline" to="/approvals/delegation">Delegation</Link>} />
      <Tabs tabs={[{ key: "mine", label: "Waiting for me" }, { key: "others", label: "Waiting for others" }, { key: "all", label: "All pending" }]} value={scope} onChange={(k) => { setScope(k); setSel(new Set()); }} />
      {!only && types.length > 1 && <div className="mb-3 w-56"><SelectField label="Type" value={type} placeholder="All types" onChange={(e) => setType(e.target.value)} options={types} /></div>}
      {sel.size > 0 && <div className="mb-2 flex items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm" role="status"><strong>{sel.size} selected</strong><button className="btn btn-sm btn-primary" onClick={() => setAsk({ action: "approve", ids: [...sel] })}>Approve</button><button className="btn btn-sm" onClick={() => setAsk({ action: "reject", ids: [...sel] })}>Reject</button></div>}
      <DataTable columns={[{ key: "summary", label: "Item", render: (a: any) => <span className="font-medium">{a.summary}</span> }, { key: "object_type", label: "Type", render: (a: any) => a.object_type.replace(/_/g, " ") }, { key: "amount", label: "Amount", align: "right", render: (a: any) => (a.amount ? <Money value={a.amount} ccy={a.currency ?? "USD"} /> : "—") }, { key: "initiator", label: "From" }, { key: "created_at", label: "Waiting since", render: (a: any) => fmtDateTime(a.created_at) },
        { key: "level", label: "Level", render: (a: any) => `${(a.levels?.[a.current_level]?.name) ?? ""}` }, { key: "act", label: "", render: (a: any) => <span className="flex gap-1">{a.can_act && <><button className="btn btn-sm btn-primary" onClick={(e) => { e.stopPropagation(); setAsk({ action: "approve", ids: [a.id] }); }}>Approve</button><button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); setAsk({ action: "reject", ids: [a.id] }); }}>Reject</button></>}{a.delegated_from && <Badge tone="info">for {a.delegated_from}</Badge>}</span> }]}
        rows={items} rowKey={(a: any) => a.id} loading={list.isLoading} error={list.error} selectable={scope === "mine"} selected={sel} onSelect={setSel} onRowClick={(a: any) => setOpen(a.id)} total={list.data?.total} columnPicker={false} caption="Approvals" emptyTitle={scope === "mine" ? "Nothing is waiting for you" : "Nothing here"} />
      {open && <ApprovalDrawer id={open} onClose={() => setOpen(null)} onAct={(action) => { setAsk({ action, ids: [open] }); }} />}
      <Modal open={!!ask} onClose={() => setAsk(null)} title={`${ask?.action === "approve" ? "Approve" : "Reject"} ${ask?.ids.length} item${ask && ask.ids.length > 1 ? "s" : ""}`} size="sm" footer={<><button className="btn" onClick={() => setAsk(null)}>Back</button><button className={`btn ${ask?.action === "reject" ? "btn-danger" : "btn-primary"}`} disabled={bulk.isPending || (ask?.action === "reject" && reason.trim().length < 3)} onClick={() => ask && bulk.mutate({ ids: ask.ids, action: ask.action })}>Confirm</button></>}>
        <TextArea label={ask?.action === "reject" ? "Reason (required)" : "Comment (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />
        {ask?.action === "approve" && <p className="mt-2 text-sm text-ink-muted">Large amounts need a fresh verification code.</p>}
      </Modal>
    </div>
  );
}

function ApprovalDrawer({ id, onClose, onAct }: { id: string; onClose: () => void; onAct: (a: "approve" | "reject") => void }) {
  const q = useGet<any>(`/approvals/${id}`);
  const a = q.data;
  return (
    <Drawer open onClose={onClose} title={a?.summary ?? "Approval"} width="max-w-xl" footer={a?.can_act && <><button className="btn btn-danger" onClick={() => onAct("reject")}>Reject</button><button className="btn btn-primary" onClick={() => onAct("approve")}>Approve</button></>}>
      {a && (
        <div className="space-y-4">
          <p className="text-sm">{a.object_type.replace(/_/g, " ")} from {a.initiator}{a.amount ? <> for <strong><Money value={a.amount} ccy={a.currency ?? "USD"} /></strong></> : null}</p>
          {LINK[a.object_type] && <Link to={LINK[a.object_type](a.object_id)}>Open the full detail</Link>}
          <Card title="Levels"><ol className="space-y-2 text-sm">{a.levels.map((l: any, i: number) => <li key={i}><strong>{l.name}</strong> · {l.k} needed {l.done ? <Badge tone="ok">done</Badge> : i === a.current_level ? <Badge tone="warn">current</Badge> : null}<span className="block text-xs text-ink-muted">{l.done ? `Approved by ${l.approved_by.join(", ")}` : `Eligible: ${l.eligible.slice(0, 6).join(", ")}`}</span></li>)}</ol></Card>
          {a.actions.length > 0 && <Card title="History"><ul className="divide-y divide-line text-sm">{a.actions.map((x: any, i: number) => <li key={i} className="py-2"><strong>{x.user}</strong> {x.action}d{x.delegated_from ? ` (for ${x.delegated_from})` : ""} · {fmtDateTime(x.at)}{x.reason && <span className="block text-ink-soft">“{x.reason}”</span>}</li>)}</ul></Card>}
        </div>)}
    </Drawer>
  );
}

export function Delegations() {
  useScreen("delegations", "Delegation");
  const canDel = useCan("approvals.delegate");
  const list = useGet<{ items: any[] }>("/delegations");
  const users = useGet<{ items: any[] }>("/company-users");
  const [to, setTo] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const add = useMut(() => api.post("/delegations", { to_user_id: to, start, end }), { okMessage: "Delegation saved", onOk: () => { setTo(""); } });
  const del = useMut((id: string) => api.del(`/delegations/${id}`), { okMessage: "Delegation ended" });
  return (
    <div>
      <PageHeader screenId="delegations" title="Delegation" subtitle="Hand your approvals to a colleague while you are away. They must already be allowed to approve." back={{ to: "/approvals", label: "Approvals" }} />
      {canDel && <Card title="New delegation" className="mb-3"><div className="grid gap-3 sm:grid-cols-4"><SelectField label="Delegate to" value={to} placeholder="Choose" onChange={(e) => setTo(e.target.value)} options={(users.data?.items ?? []).map((u) => ({ value: u.id, label: u.display_name }))} /><DateField label="From" value={start} onChange={setStart} /><DateField label="To" value={end} onChange={setEnd} /><button className="btn btn-primary mt-6" disabled={!to || !start || !end || add.isPending} onClick={() => add.mutate(undefined)}>Save</button></div></Card>}
      <DataTable columns={[{ key: "from_name", label: "From" }, { key: "to_name", label: "To" }, { key: "start", label: "Start" }, { key: "end", label: "End" }, { key: "a", label: "", render: (d: any) => <button className="btn btn-sm" onClick={() => del.mutate(d.id)}>End</button> }]} rows={list.data?.items} rowKey={(d: any) => d.id} loading={list.isLoading} columnPicker={false} caption="Delegations" emptyTitle="No delegations" />
      <div className="sr-only"><Alert tone="info" /><StatusBadge status="active" /></div>
    </div>
  );
}
