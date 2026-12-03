import { Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, PageHeader, Skeleton, StatusBadge } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { FileDrop } from "@/components/ui/Misc";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

export function Batches() {
  useScreen("payment-batches", "Batch payments");
  const nav = useNavigate();
  const canBatch = useCan("payments.batch");
  const list = useGet<{ items: any[] }>("/payment-batches");
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  return (
    <div>
      <PageHeader screenId="payment-batches" title="Batch payments" subtitle="Many payments, one approval." actions={canBatch && <button className="btn btn-primary" onClick={() => setCreating(true)}>New batch</button>} />
      <DataTable columns={[{ key: "name", label: "Batch", render: (b: any) => <span className="font-medium">{b.name}</span> }, { key: "count", label: "Payments", align: "right" }, { key: "total", label: "Total", align: "right", render: (b: any) => <Money value={b.total} ccy={b.currency ?? "USD"} hideCcy /> }, { key: "status", label: "Status", render: (b: any) => <StatusBadge status={b.status} /> }, { key: "created_at", label: "Created", render: (b: any) => fmtDateTime(b.created_at) }]}
        rows={list.data?.items} rowKey={(b: any) => b.id} loading={list.isLoading} error={list.error} onRowClick={(b: any) => setOpen(b.id)} columnPicker={false} caption="Batches" emptyTitle="No batches" />
      {open && <BatchDrawer id={open} onClose={() => setOpen(null)} nav={nav} />}
      <NewBatch open={creating} onClose={() => setCreating(false)} onDone={(id) => { setCreating(false); setOpen(id); }} />
    </div>
  );
}

function BatchDrawer({ id, onClose, nav }: { id: string; onClose: () => void; nav: (p: string) => void }) {
  const b = useGet<any>(`/payment-batches/${id}`);
  const submit = useMut(() => api.post(`/payment-batches/${id}/submit`), { okMessage: "Batch submitted for approval" });
  const release = useMut(() => api.post(`/payment-batches/${id}/release`), { okMessage: "Batch released" });
  const del = useMut(() => api.del(`/payment-batches/${id}`), { okMessage: "Batch deleted", onOk: onClose });
  const d = b.data;
  return (
    <Modal open onClose={onClose} title={d?.name ?? "Batch"} size="xl" footer={d && <>{d.status === "draft" && <button className="btn btn-primary" onClick={() => submit.mutate(undefined)}>Submit for approval</button>}{d.status === "pending_release" && <button className="btn btn-primary" onClick={() => release.mutate(undefined)}>Release</button>}{d.status === "draft" && <button className="btn btn-danger" onClick={() => del.mutate(undefined)}>Delete draft</button>}<button className="btn" onClick={onClose}>Close</button></>}>
      {b.isLoading ? <Skeleton /> : b.error ? <ErrorState error={b.error} /> : (
        <>
          <div className="mb-3 flex flex-wrap gap-2"><StatusBadge status={d.status} />{Object.entries(d.status_counts).map(([s, n]) => <Badge key={s}>{s.replace(/_/g, " ").toLowerCase()}: {String(n)}</Badge>)}</div>
          <DataTable columns={[{ key: "reference", label: "Reference" }, { key: "payee", label: "Payee" }, { key: "amount", label: "Amount", align: "right", render: (p: any) => <Money value={p.amount} ccy={p.currency} /> }, { key: "value_date", label: "Date", render: (p: any) => fmtDate(p.value_date) }, { key: "status", label: "Status", render: (p: any) => <StatusBadge status={p.status} /> }]}
            rows={d.entries} rowKey={(p: any) => p.id} onRowClick={(p: any) => nav(`/payments/${p.id}`)} columnPicker={false} caption="Batch entries" maxHeight="50vh" />
        </>)}
    </Modal>
  );
}

function NewBatch({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (id: string) => void }) {
  const cat = useCatalogues().data;
  const [key, setKey] = useState("");
  const [debit, setDebit] = useState("");
  const [name, setName] = useState("");
  const [date, setDate] = useState("");
  const [rows, setRows] = useState<{ payee_id: string; amount: string; remittance_text: string }[]>([{ payee_id: "", amount: "", remittance_text: "" }]);
  const [result, setResult] = useState<any>(null);
  const nodes = (cat?.payments.tree ?? []).filter((n: any) => !n.view_only && ["ach_credit", "wire_domestic"].includes(n.rail));
  const node = nodes.find((n: any) => `${n.rail}|${n.payment_type}|${n.payment_subtype}` === key);
  const paste = (text: string) => { const parsed = text.trim().split(/\r?\n/).map((l) => l.split(/\t|,/)).filter((c) => c.length >= 2); if (parsed.length) setRows(parsed.map((c) => ({ payee_id: "", amount: c[1]?.trim() ?? "", remittance_text: c[2]?.trim() ?? "" }))); };
  const m = useMut(() => api.post("/payment-batches", { name: name || "Batch", common: { rail: node.rail, payment_type: node.payment_type, payment_subtype: node.payment_subtype, debit_account_id: debit, value_date: date || undefined }, entries: rows.filter((r) => r.payee_id && r.amount).map((r) => ({ payee_id: r.payee_id, amount: r.amount, remittance_text: r.remittance_text || undefined })), skip_errors: true, submit: false }), { onOk: (r) => { setResult(r); if (!r.errors?.length) onDone(r.id); } });
  return (
    <Modal open={open} onClose={onClose} title="New batch" size="xl" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!node || !debit || !rows.some((r) => r.payee_id && r.amount) || m.isPending} onClick={() => m.mutate(undefined)}>Create batch</button></>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectField label="Payment type" value={key} placeholder="Choose" onChange={(e) => setKey(e.target.value)} options={nodes.map((n: any) => ({ value: `${n.rail}|${n.payment_type}|${n.payment_subtype}`, label: `${n.type_label} · ${n.subtype_label}` }))} />
        <TextField label="Batch name" value={name} onChange={(e) => setName(e.target.value)} />
        <AccountPicker label="Debit account" value={debit} onChange={setDebit} perm={`${node?.permission ?? "payments.ach"}.initiate`} />
        <DateField label="Value date" value={date} onChange={setDate} />
      </div>
      <p className="mb-1 mt-4 text-sm font-semibold">Entries</p>
      <p className="mb-2 text-xs text-ink-muted">Paste two or three columns from a spreadsheet (payee name is chosen per row; amount; remittance), or add rows by hand.</p>
      <textarea className="input mb-2 min-h-[48px]" aria-label="Paste rows" placeholder="Paste amount and remittance columns here" onPaste={(e) => { e.preventDefault(); paste(e.clipboardData.getData("text")); }} />
      <div className="space-y-2">{rows.map((r, i) => (
        <div key={i} className="grid grid-cols-[1fr_9rem_1fr_auto] items-end gap-2"><PayeePicker label={i === 0 ? "Payee" : "Payee "} value={r.payee_id} onChange={(id) => setRows(rows.map((x, j) => (j === i ? { ...x, payee_id: id } : x)))} rail={node?.rail} />
          <AmountField label={i === 0 ? "Amount" : "Amount "} value={r.amount} onChange={(v) => setRows(rows.map((x, j) => (j === i ? { ...x, amount: v } : x)))} /><TextField label={i === 0 ? "Remittance" : "Remittance "} value={r.remittance_text} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, remittance_text: e.target.value } : x)))} />
          <button className="btn btn-sm mb-1" aria-label={`Remove row ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button></div>))}</div>
      <button className="btn btn-sm mt-2" onClick={() => setRows([...rows, { payee_id: "", amount: "", remittance_text: "" }])}>Add row</button>
      {result?.errors?.length > 0 && <div className="mt-3"><Alert tone="warn" title={`${result.errors.length} rows were skipped`}><ul>{result.errors.slice(0, 8).map((e: any, i: number) => <li key={i}>Row {e.row ?? i + 1}: {e.message ?? e.error}</li>)}</ul><button className="btn btn-sm mt-2" onClick={() => onDone(result.id)}>Open the batch anyway</button></Alert></div>}
    </Modal>
  );
}

export function ImportPayments() {
  useScreen("payment-import", "Import payments");
  const nav = useNavigate();
  const { id: routeId } = useParams();
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState("");
  const [debit, setDebit] = useState("");
  const [current, setCurrent] = useState<string | null>(routeId ?? null);
  const [onlyErr, setOnlyErr] = useState(false);
  const [skip, setSkip] = useState(false);
  const [date, setDate] = useState("");
  const hist = useGet<{ items: any[] }>("/payment-imports");
  const imp = useGet<any>(current ? `/payment-imports/${current}` : null, { only_errors: onlyErr, limit: 300 }, { refetchInterval: (q: any) => (q.state.data?.status === "validating" ? 1500 : false) as any });
  const prof = useGet<any>("/import-profiles");
  const up = useMut(() => { const f = new FormData(); f.append("file", file!); if (format) f.append("format", format); if (debit) f.append("debit_account_id", debit); return api.upload("/payment-imports", f); }, { quiet: false, onOk: (r) => { setCurrent(r.id); setFile(null); } });
  const fix = useMut((v: { row: number; fields: any }) => api.patch(`/payment-imports/${current}/rows/${v.row}`, { fields: v.fields }), { invalidate: [[`/payment-imports/${current}`]] });
  const excl = useMut((row: number) => api.post(`/payment-imports/${current}/rows/${row}/exclude`), { invalidate: [[`/payment-imports/${current}`]] });
  const submit = useMut(() => api.post(`/payment-imports/${current}/submit`, { debit_account_id: debit || undefined, value_date: date || undefined, skip_errors: skip }), { okMessage: "Submitted. Each batch now waits for approval.", onOk: () => nav("/payments/batches") });
  const [editRow, setEditRow] = useState<any>(null);
  const d = imp.data;
  useEffect(() => { if (d?.status === "validating") return; }, [d]);
  return (
    <div>
      <PageHeader screenId="payment-import" title="Import payments" subtitle="Upload a NACHA file, a pain.001 file or a CSV. Check the rows before anything is created." />
      {!current && (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Upload a file" className="lg:col-span-2">
            <FileDrop onFile={setFile} accept=".csv,.txt,.ach,.xml" label={file ? file.name : "Drop a file here or choose one"} />
            <div className="mt-3 grid gap-3 sm:grid-cols-2"><SelectField label="Format" value={format} placeholder="Detect automatically" onChange={(e) => setFormat(e.target.value)} options={[{ value: "csv", label: "CSV" }, { value: "nacha", label: "NACHA" }, { value: "pain001", label: "pain.001" }, { value: "fixed", label: "Fixed width" }]} /><AccountPicker label="Debit account" value={debit} onChange={setDebit} perm="payments.import" /></div>
            <button className="btn btn-primary mt-3" disabled={!file || up.isPending} onClick={() => up.mutate(undefined)}><Upload size={14} aria-hidden /> Upload and check</button>
            {prof.data?.items.length > 0 && <p className="mt-2 text-xs text-ink-muted">{prof.data.items.length} saved column mapping(s) are applied to matching CSV files.</p>}
          </Card>
          <Card title="Recent imports"><ul className="divide-y divide-line text-sm">{(hist.data?.items ?? []).slice(0, 8).map((h) => <li key={h.id}><button className="flex w-full items-center justify-between py-2 text-left" onClick={() => setCurrent(h.id)}><span className="truncate">{h.filename}</span><StatusBadge status={h.status} /></button></li>)}{hist.data?.items.length === 0 && <li className="py-2 text-ink-muted">No imports yet.</li>}</ul></Card>
        </div>
      )}
      {current && imp.isLoading && <Skeleton />}
      {d && (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-3"><strong>{d.filename}</strong><Badge tone="info">{d.format}</Badge><StatusBadge status={d.status === "validated" ? "active" : d.status} />
            {d.status === "validating" && <span className="text-sm text-ink-muted" role="status">Checking rows… {d.progress ? `${d.progress}%` : ""}</span>}
            <span className="text-sm text-ink-soft">{d.rows_total} rows · <span className="text-ok">{d.rows_ok} ready</span> · <span className={d.rows_error ? "text-bad" : ""}>{d.rows_error} with errors</span></span>
            <button className="btn btn-sm ml-auto" onClick={() => { setCurrent(null); setEditRow(null); }}>Start again</button></div>
          {d.file_errors?.length > 0 && <Alert tone="bad" title="Problems in the file">{d.file_errors.slice(0, 5).map((e: any, i: number) => <p key={i}>{e.message ?? JSON.stringify(e)}</p>)}</Alert>}
          <div className="mb-2 flex flex-wrap items-center gap-4"><CheckField label="Show only rows with errors" checked={onlyErr} onChange={setOnlyErr} /><CheckField label="Skip rows that still have errors" checked={skip} onChange={setSkip} /></div>
          <DataTable columns={[{ key: "row", label: "#", align: "right" }, { key: "name", label: "Payee" }, { key: "amount", label: "Amount", align: "right" }, { key: "rail", label: "Type", render: (r: any) => `${r.rail ?? ""} ${r.payment_subtype ?? ""}` }, { key: "value_date", label: "Date" },
            { key: "errors", label: "Check", render: (r: any) => (r.excluded ? <Badge>Excluded</Badge> : r.errors?.length ? <span className="text-bad">{r.errors[0]}{r.errors.length > 1 ? ` (+${r.errors.length - 1})` : ""}</span> : <Badge tone="ok">OK</Badge>) },
            { key: "act", label: "", render: (r: any) => d.status === "validated" && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => setEditRow(r)}>Fix</button><button className="btn btn-sm" onClick={() => excl.mutate(r.row)}>{r.excluded ? "Include" : "Exclude"}</button></span> }]}
            rows={d.rows} rowKey={(r: any) => String(r.row)} columnPicker={false} caption="Import rows" maxHeight="50vh" rowClass={(r: any) => (r.errors?.length && !r.excluded ? "bg-[var(--bad-bg)]" : undefined)} />
          {d.status === "validated" && <div className="mt-3 flex flex-wrap items-end gap-3">{!debit && <AccountPicker label="Debit account" value={debit} onChange={setDebit} perm="payments.import" className="w-72" />}<DateField label="Default value date" value={date} onChange={setDate} className="w-48" /><button className="btn btn-primary" disabled={submit.isPending || (!skip && d.rows_error > 0)} onClick={() => submit.mutate(undefined)}>Create payments and submit</button></div>}
          <Modal open={!!editRow} onClose={() => setEditRow(null)} title={`Fix row ${editRow?.row}`} footer={<><button className="btn" onClick={() => setEditRow(null)}>Cancel</button><button className="btn btn-primary" onClick={() => { fix.mutate({ row: editRow.row, fields: editRow.__changes ?? {} }); setEditRow(null); }}>Save and re-check</button></>}>
            {editRow && <div className="space-y-3">{editRow.errors?.length > 0 && <Alert tone="bad">{editRow.errors.join(" ")}</Alert>}<div className="grid gap-3 sm:grid-cols-2">{(prof.data?.standard_fields ?? ["name", "amount", "account_number", "routing_number"]).map((k: string) => <TextField key={k} label={k.replace(/_/g, " ")} defaultValue={editRow[k] ?? ""} onChange={(e) => (editRow.__changes = { ...(editRow.__changes ?? {}), [k]: e.target.value })} />)}</div></div>}
          </Modal>
        </>
      )}
      <div className="sr-only"><KV items={[]} /></div>
    </div>
  );
}
