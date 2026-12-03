import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { Confirm, Modal } from "@/components/ui/Overlay";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { PaymentLauncher } from "@/features/payments/PaymentForm";
import { fmtDate } from "@/lib/dates";
import { useCan } from "@/lib/store";

const TYPE_FOR = (rail: string, sec?: string | null, ptype?: string): string =>
  ptype === "tax" ? "tax" : ptype === "child_support" ? "child_support" : rail === "wire_domestic" ? "wire_domestic" : rail === "wire_intl" ? "wire_intl" : rail === "instant" ? "rtp"
    : sec === "CCD" || sec === "CCD+" ? "ach_ccd" : sec === "CTX" ? "ach_ctx" : sec === "IAT" ? "ach_iat" : "ach_ppd";

export default function Templates() {
  useScreen("payment-templates", "Payment templates");
  const nav = useNavigate();
  const canManage = useCan("templates.manage");
  const list = useGet<{ items: any[] }>("/payment-templates");
  const [create, setCreate] = useState(false);
  const [use, setUse] = useState<any>(null);
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState("");
  const [del, setDel] = useState<any>(null);
  const useM = useMut(() => api.post(`/payment-templates/${use.id}/use`, { amount: amount || undefined, value_date: date || undefined, submit: false }), { okMessage: "Draft created from the template", onOk: (p) => { setUse(null); nav(`/payments/${p.id}`); } });
  const status = useMut((v: { id: string; action: string }) => api.post(`/payment-templates/${v.id}/status`, { action: v.action }), { okMessage: "Updated" });
  return (
    <div>
      <PageHeader screenId="payment-templates" title="Payment templates" subtitle="Save a payment once and reuse it. Changes to a template go through approval." actions={canManage && <button className="btn btn-primary" onClick={() => setCreate(true)}>New template</button>} />
      <DataTable columns={[{ key: "name", label: "Name", render: (t: any) => <span className="font-medium">{t.name}</span> }, { key: "template_type", label: "Type", render: (t: any) => t.template_type.replace(/_/g, " ") }, { key: "mode", label: "Mode", render: (t: any) => (t.mode === "repetitive" ? "Repetitive" : "Semi-repetitive") },
        { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status === "active" ? "active" : t.status === "pending_approval" ? "PENDING_APPROVAL" : t.status} /> },
        { key: "actions", label: "", render: (t: any) => <span className="flex gap-1"><button className="btn btn-sm btn-primary" disabled={t.status !== "active"} onClick={(e) => { e.stopPropagation(); setUse(t); setAmount(t.payload?.amount ?? ""); setDate(""); }}>Use</button>{canManage && <button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); status.mutate({ id: t.id, action: t.status === "active" ? "suspend" : "activate" }); }}>{t.status === "active" ? "Suspend" : "Activate"}</button>}</span> }]}
        rows={list.data?.items} rowKey={(t: any) => t.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="Templates" emptyTitle="No templates yet" emptyHint="Create one from a payment you make often." />
      <Modal open={!!use} onClose={() => setUse(null)} title={`Use "${use?.name}"`} size="sm" footer={<><button className="btn" onClick={() => setUse(null)}>Cancel</button><button className="btn btn-primary" onClick={() => useM.mutate(undefined)}>Create draft</button></>}>
        <div className="space-y-3">{(use?.editable_fields ?? []).includes("amount") && <AmountField label="Amount" value={amount} onChange={setAmount} />}{(use?.editable_fields ?? []).includes("value_date") && <DateField label="Value date" value={date} onChange={setDate} />}<p className="text-sm text-ink-muted">Everything else comes from the template.</p></div>
      </Modal>
      <NewTemplate open={create} onClose={() => setCreate(false)} />
      <Confirm open={!!del} onClose={() => setDel(null)} onConfirm={() => setDel(null)} title="Remove template">Not available.</Confirm>
    </div>
  );
}

function NewTemplate({ open, onClose }: { open: boolean; onClose: () => void }) {
  const cat = useCatalogues().data;
  const [sel, setSel] = useState<any>(null);
  const [name, setName] = useState("");
  const [mode, setMode] = useState("repetitive");
  const [debit, setDebit] = useState("");
  const [payee, setPayee] = useState("");
  const [amount, setAmount] = useState("");
  const [remit, setRemit] = useState("");
  const node = sel && cat?.payments.tree.find((n: any) => n.rail === sel.rail && n.payment_type === sel.payment_type && n.payment_subtype === sel.payment_subtype);
  const m = useMut(() => api.post("/payment-templates", { name, template_type: TYPE_FOR(sel.rail, node?.sec, sel.payment_type), rail: sel.rail, payment_type: sel.payment_type, payment_subtype: sel.payment_subtype, mode, debit_account_id: debit, payee_id: payee || undefined, payload: { amount: amount || undefined, remittance_text: remit || undefined, ...(sel.rail === "ach_credit" || sel.rail === "ach_debit" ? { payee_account_id: undefined } : {}) } }),
    { okMessage: "Template saved. It may need approval before it can be used.", onOk: () => { onClose(); setSel(null); setName(""); } });
  return (
    <Modal open={open} onClose={onClose} title="New payment template" size="lg" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!sel || !name || !debit} onClick={() => m.mutate(undefined)}>Save template</button></>}>
      {!sel ? <PaymentLauncher onPick={setSel} /> : (
        <div className="grid gap-3 sm:grid-cols-2">
          <p className="text-sm sm:col-span-2"><Badge tone="info">{node?.type_label} · {node?.subtype_label}</Badge> <button className="ml-2 text-sm underline" onClick={() => setSel(null)}>Change</button></p>
          <TextField label="Template name" value={name} onChange={(e) => setName(e.target.value)} required />
          <SelectField label="Mode" value={mode} onChange={(e) => setMode(e.target.value)} options={[{ value: "repetitive", label: "Repetitive: only amount and date change" }, { value: "semi_repetitive", label: "Semi-repetitive: reference and purpose also change" }]} />
          <AccountPicker label="Debit account" value={debit} onChange={setDebit} perm={`${node?.permission}.initiate`} required />
          <PayeePicker label="Payee" value={payee} onChange={setPayee} rail={sel.rail} />
          <AmountField label="Default amount (optional)" value={amount} onChange={setAmount} />
          <TextField label="Remittance" value={remit} onChange={(e) => setRemit(e.target.value)} />
        </div>)}
    </Modal>
  );
}

export function TemplateGroups() {
  useScreen("template-groups", "Template groups");
  const canManage = useCan("templates.manage");
  const groups = useGet<{ items: any[] }>("/template-groups");
  const templates = useGet<{ items: any[] }>("/payment-templates");
  const [edit, setEdit] = useState<any>(null);
  const [run, setRun] = useState<any>(null);
  const [date, setDate] = useState("");
  const save = useMut(() => (edit.id ? api.put(`/template-groups/${edit.id}`, edit) : api.post("/template-groups", edit)), { okMessage: "Saved", onOk: () => setEdit(null) });
  const del = useMut((id: string) => api.del(`/template-groups/${id}`), { okMessage: "Deleted" });
  const exec = useMut(() => api.post(`/template-groups/${run.id}/run`, { value_date: date || undefined, submit: true }), { okMessage: "Batch created and sent for approval", onOk: () => setRun(null) });
  return (
    <div>
      <PageHeader screenId="template-groups" title="Template groups" subtitle="Run several templates together, for example a payroll." actions={canManage && <button className="btn btn-primary" onClick={() => setEdit({ name: "", description: "", template_ids: [] })}>New group</button>} />
      <div className="grid gap-3 md:grid-cols-2">
        {groups.data?.items.map((g) => (
          <Card key={g.id} title={g.name} actions={<><button className="btn btn-sm btn-primary" onClick={() => { setRun(g); setDate(""); }}>Run</button>{canManage && <><button className="btn btn-sm" onClick={() => setEdit({ id: g.id, name: g.name, description: g.description, template_ids: g.templates.map((t: any) => t.id) })}>Edit</button><button className="btn btn-sm" onClick={() => confirm(`Delete ${g.name}?`) && del.mutate(g.id)}>Delete</button></>}</>}>
            <p className="mb-2 text-sm text-ink-muted">{g.description}</p><ul className="text-sm">{g.templates.map((t: any) => <li key={t.id} className="py-0.5">{t.name} <span className="text-ink-muted">· {t.payment_type.replace(/_/g, " ")}</span></li>)}</ul></Card>))}
        {groups.data?.items.length === 0 && <EmptyState title="No groups yet">Group templates that you pay together.</EmptyState>}
      </div>
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit group" : "New group"} footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={!edit?.name || edit?.name.length < 2} onClick={() => save.mutate(undefined)}>Save</button></>}>
        {edit && <div className="space-y-3"><TextField label="Name" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /><TextField label="Description" value={edit.description ?? ""} onChange={(e) => setEdit({ ...edit, description: e.target.value })} />
          <fieldset><legend className="label">Templates</legend><ul className="max-h-56 space-y-1 overflow-auto">{templates.data?.items.filter((t) => t.status === "active").map((t) => <li key={t.id}><CheckField label={t.name} checked={edit.template_ids.includes(t.id)} onChange={(v) => setEdit({ ...edit, template_ids: v ? [...edit.template_ids, t.id] : edit.template_ids.filter((x: string) => x !== t.id) })} /></li>)}</ul></fieldset></div>}
      </Modal>
      <Modal open={!!run} onClose={() => setRun(null)} title={`Run "${run?.name}"`} size="sm" footer={<><button className="btn" onClick={() => setRun(null)}>Cancel</button><button className="btn btn-primary" onClick={() => exec.mutate(undefined)}>Create and submit</button></>}>
        <DateField label="Value date" value={date} onChange={setDate} help="Leave blank for the earliest date." /><p className="mt-2 text-sm text-ink-muted">One batch is created and goes for approval as a single item.</p>
      </Modal>
    </div>
  );
}

export const _t = { Alert, fmtDate };
