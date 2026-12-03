import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { FileDrop } from "@/components/ui/Misc";
import { Drawer, Modal } from "@/components/ui/Overlay";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { AuthImage, TransactionDrawer } from "@/features/transactions/TransactionDetail";
import { PaymentForm } from "@/features/payments/PaymentForm";
import { fmtDate } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { toast, useCan } from "@/lib/store";

export function Lockbox() {
  useScreen("lockbox", "Lockbox");
  const can = useCan("lockbox.decision");
  const [exOnly, setExOnly] = useState(false);
  const list = useGet<any>("/lockbox/batches", { exceptions_only: exOnly || undefined });
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div>
      <PageHeader screenId="lockbox" title="Lockbox" subtitle={list.data ? `${list.data.totals.items} items · ${fmtMoney(list.data.totals.amount, "USD")}` : undefined} actions={<CheckField label="Only batches with exceptions" checked={exOnly} onChange={setExOnly} />} />
      <DataTable columns={[{ key: "batch_date", label: "Date", render: (b: any) => fmtDate(b.batch_date) }, { key: "lockbox_number", label: "Lockbox" }, { key: "batch_number", label: "Batch" }, { key: "item_count", label: "Items", align: "right" }, { key: "total", label: "Total", align: "right", render: (b: any) => <Money value={b.total} ccy="USD" hideCcy /> }, { key: "exception_count", label: "Exceptions", align: "right", render: (b: any) => (b.exception_count ? <Badge tone="warn">{b.exception_count}</Badge> : "0") }]}
        rows={list.data?.items} rowKey={(b: any) => b.id} loading={list.isLoading} error={list.error} onRowClick={(b: any) => setOpen(b.id)} columnPicker={false} caption="Lockbox batches" emptyTitle="No batches" />
      {open && <BatchDrawer id={open} onClose={() => setOpen(null)} canDecide={can} />}
    </div>
  );
}

function BatchDrawer({ id, onClose, canDecide }: { id: string; onClose: () => void; canDecide: boolean }) {
  const q = useGet<any>(`/lockbox/batches/${id}`);
  const [img, setImg] = useState<any>(null);
  const [note, setNote] = useState("");
  const decide = useMut((v: { id: string; decision: string }) => api.post(`/lockbox/items/${v.id}/decision`, { decision: v.decision, note: note || undefined }), { okMessage: "Decision saved", onOk: () => setNote("") });
  const b = q.data;
  return (
    <Drawer open onClose={onClose} title={b ? `Lockbox ${b.lockbox_number} · batch ${b.batch_number}` : "Batch"} width="max-w-3xl" footer={b && <><button className="btn" onClick={() => api.download("/lockbox/export", `lockbox_${b.batch_date}_${b.batch_number}.csv`, { batch_id: id, format: "csv" })}>Export CSV</button><button className="btn" onClick={() => api.download("/lockbox/export", `lockbox_${b.batch_date}_${b.batch_number}.bai`, { batch_id: id, format: "bai2" })}>Export BAI2</button></>}>
      {!b ? <Skeleton /> : (
        <>
          <DataTable columns={[{ key: "sequence", label: "#", align: "right" }, { key: "payer_name", label: "Payer" }, { key: "check_number", label: "Check" }, { key: "amount", label: "Amount", align: "right", render: (i: any) => <Money value={i.amount} ccy="USD" hideCcy /> }, { key: "invoice_numbers", label: "Invoices", render: (i: any) => (i.invoice_numbers ?? []).join(", ") || "—" },
            { key: "remittance_status", label: "Remittance", render: (i: any) => <Badge tone={i.remittance_status === "matched" ? "ok" : "warn"}>{i.remittance_status.replace(/_/g, " ")}</Badge> },
            { key: "a", label: "", render: (i: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => setImg(i)}>Images</button>{canDecide && i.remittance_status !== "matched" && !["apply", "reject"].includes(i.decision) && <><button className="btn btn-sm btn-primary" onClick={() => decide.mutate({ id: i.id, decision: "apply" })}>Apply</button><button className="btn btn-sm" onClick={() => note.trim() ? decide.mutate({ id: i.id, decision: "reject" }) : toast("err", "Write a reason in the note box below first.")}>Reject</button></>}{i.decision && <Badge>{i.decision}</Badge>}</span> }]}
            rows={b.items} rowKey={(i: any) => i.id} columnPicker={false} caption="Lockbox items" />
          {canDecide && <div className="mt-3 w-80"><TextField label="Note (needed to reject)" value={note} onChange={(e) => setNote(e.target.value)} /></div>}
          <Modal open={!!img} onClose={() => setImg(null)} title={`Item ${img?.sequence}`} size="lg">{img && <div className="grid gap-3 sm:grid-cols-2"><AuthImage path={`/lockbox/items/${img.id}/image`} query={{ kind: "front" }} alt="Check front" /><AuthImage path={`/lockbox/items/${img.id}/image`} query={{ kind: "back" }} alt="Check back" />{img.has_remittance && <AuthImage path={`/lockbox/items/${img.id}/image`} query={{ kind: "remittance" }} alt="Remittance advice" />}</div>}</Modal>
        </>)}
    </Drawer>
  );
}

export function Rdc() {
  useScreen("rdc", "Remote deposit");
  const can = useCan("rdc.initiate");
  const nav = useNavigate();
  const limits = useGet<any>("/rdc/limits");
  const list = useGet<any>("/rdc/deposits");
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [acct, setAcct] = useState("");
  const [items, setItems] = useState([{ check_number: "", amount: "", car_amount: "", lar_amount: "" }]);
  const dep = useGet<any>(open ? `/rdc/deposits/${open}` : null);
  const create = useMut(() => api.post("/rdc/deposits", { account_id: acct, items: items.filter((i) => i.check_number && i.amount).map((i) => ({ ...i, car_amount: i.car_amount || undefined, lar_amount: i.lar_amount || undefined })) }), { okMessage: "Deposit received", onOk: () => { setAdding(false); setItems([{ check_number: "", amount: "", car_amount: "", lar_amount: "" }]); } });
  void nav;
  return (
    <div>
      <PageHeader screenId="rdc" title="Remote deposit" subtitle="Deposit checks by entering what the scanner read. Duplicates are caught and mismatches go to review." actions={can && <button className="btn btn-primary" onClick={() => setAdding(true)}>New deposit</button>} />
      {limits.data && <div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Daily limit" value={fmtMoney(limits.data.daily_limit, "USD", { hideCcy: true })} /><Kpi label="Used today" value={fmtMoney(limits.data.used_today, "USD", { hideCcy: true })} /><Kpi label="Per-item limit" value={fmtMoney(limits.data.item_limit, "USD", { hideCcy: true })} /></div>}
      <DataTable columns={[{ key: "reference", label: "Reference" }, { key: "deposit_date", label: "Date", render: (d: any) => fmtDate(d.deposit_date) }, { key: "item_count", label: "Items", align: "right" }, { key: "total", label: "Total", align: "right", render: (d: any) => <Money value={d.total} ccy="USD" hideCcy /> }, { key: "status", label: "Status", render: (d: any) => <StatusBadge status={d.status === "accepted" ? "active" : d.status === "review" ? "PENDING_APPROVAL" : "REJECTED_BY_BANK"} /> }]}
        rows={list.data?.items} rowKey={(d: any) => d.id} loading={list.isLoading} error={list.error} onRowClick={(d: any) => setOpen(d.id)} columnPicker={false} caption="Remote deposits" emptyTitle="No remote deposits" />
      <Drawer open={!!open} onClose={() => setOpen(null)} title={dep.data?.reference ?? "Deposit"} width="max-w-2xl">{dep.data && <DataTable columns={[{ key: "check_number", label: "Check" }, { key: "amount", label: "Amount", align: "right", render: (i: any) => <Money value={i.amount} ccy="USD" hideCcy /> }, { key: "car", label: "CAR / LAR", render: (i: any) => (i.car_amount ? `${i.car_amount} / ${i.lar_amount ?? "?"}` : "—") }, { key: "status", label: "Result", render: (i: any) => <span className="flex gap-1"><Badge tone={i.status === "accepted" ? "ok" : i.status === "review" ? "warn" : "bad"}>{i.status}</Badge>{i.duplicate && <Badge tone="bad">Duplicate</Badge>}{i.car_lar_mismatch && <Badge tone="warn">Amount mismatch</Badge>}</span> }]} rows={dep.data.items} rowKey={(i: any) => i.id} columnPicker={false} caption="Deposit items" />}</Drawer>
      <Modal open={adding} onClose={() => setAdding(false)} title="New remote deposit" size="lg" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={!acct || create.isPending} onClick={() => create.mutate(undefined)}>Deposit</button></>}>
        <div className="mb-3 w-80"><AccountPicker label="Deposit into" value={acct} onChange={setAcct} perm="rdc.initiate" currency="USD" /></div>
        {items.map((it, i) => <div key={i} className="mb-2 grid grid-cols-2 items-end gap-2 sm:grid-cols-[8rem_9rem_9rem_9rem_auto]"><TextField label={i === 0 ? "Check number" : "Check number "} value={it.check_number} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, check_number: e.target.value.replace(/\D/g, "") } : x)))} /><AmountField label={i === 0 ? "Amount" : "Amount "} value={it.amount} onChange={(v) => setItems(items.map((x, j) => (j === i ? { ...x, amount: v } : x)))} /><AmountField label={i === 0 ? "Scanned (numbers)" : "Scanned "} value={it.car_amount} onChange={(v) => setItems(items.map((x, j) => (j === i ? { ...x, car_amount: v } : x)))} /><AmountField label={i === 0 ? "Scanned (words)" : "Scanned  "} value={it.lar_amount} onChange={(v) => setItems(items.map((x, j) => (j === i ? { ...x, lar_amount: v } : x)))} /><button className="btn btn-sm mb-1" aria-label={`Remove check ${i + 1}`} onClick={() => setItems(items.filter((_, j) => j !== i))}>×</button></div>)}
        <button className="btn btn-sm" onClick={() => setItems([...items, { check_number: "", amount: "", car_amount: "", lar_amount: "" }])}>Add check</button>
        <p className="mt-2 text-xs text-ink-muted">Images are generated by the demo when you look at an item. Accepted checks credit as float, available next business day.</p>
      </Modal>
    </div>
  );
}

export function Incoming() {
  useScreen("incoming-payments", "Incoming payments");
  const [open, setOpen] = useState<string | null>(null);
  const [rails, setRails] = useState("");
  const [cp, setCp] = useState("");
  const q = useInfiniteQuery({ queryKey: ["incoming", rails, cp], initialPageParam: null as string | null, queryFn: ({ pageParam }) => api.post<any>("/incoming-payments/search", { rails: rails ? [rails] : undefined, counterparty: cp || undefined, cursor: pageParam, limit: 100 }), getNextPageParam: (l) => l.next_cursor ?? undefined });
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <div>
      <PageHeader screenId="incoming-payments" title="Incoming payments" subtitle="ACH, wires and instant payments you received." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><SelectField label="Rail" value={rails} placeholder="All" onChange={(e) => setRails(e.target.value)} options={[{ value: "ach", label: "ACH" }, { value: "wire", label: "Wire" }, { value: "intl_wire", label: "International wire" }, { value: "rtp", label: "RTP" }, { value: "fednow", label: "FedNow" }]} /><TextField label="Payer" value={cp} onChange={(e) => setCp(e.target.value)} /></div>
      <DataTable columns={[{ key: "posted_date", label: "Date", render: (t: any) => fmtDate(t.posted_date) }, { key: "counterparty_name", label: "From" }, { key: "rail", label: "Rail" }, { key: "account", label: "Account" }, { key: "remittance_text", label: "Remittance", render: (t: any) => (t.remittance_text ?? t.customer_ref ?? "").slice(0, 60) }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy={t.currency} /> }]}
        rows={items} rowKey={(t: any) => t.id} loading={q.isLoading} error={q.error} onRowClick={(t: any) => setOpen(t.id)} total={q.data?.pages[0]?.total} cursorMode hasMore={!!q.hasNextPage} onMore={() => q.fetchNextPage()} columnPicker={false} caption="Incoming payments" emptyTitle="No incoming payments" />
      {open && <TransactionDrawer id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

export function VirtualAccounts() {
  useScreen("virtual-accounts", "Virtual accounts");
  const can = useCan("virtual.edit");
  const list = useGet<any>("/virtual-accounts");
  const rec = useGet<any>("/virtual-accounts/reconciliation");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ parent_account_id: "", name: "", purpose: "", reference: "" });
  const [recv, setRecv] = useState<any>(null);
  const [amt, setAmt] = useState("");
  const create = useMut(() => api.post("/virtual-accounts", f), { okMessage: "Virtual account created", onOk: () => setAdding(false) });
  const close = useMut((id: string) => api.post(`/virtual-accounts/${id}/close`), { okMessage: "Closed" });
  const receive = useMut(() => api.post(`/virtual-accounts/${recv.id}/receive`, { amount: amt, payer: "Demo customer" }), { okMessage: "Receipt simulated", onOk: () => { setRecv(null); setAmt(""); } });
  const r = Object.fromEntries((rec.data?.items ?? []).map((x: any) => [x.id, x]));
  return (
    <div>
      <PageHeader screenId="virtual-accounts" title="Virtual accounts" subtitle="Give each customer or invoice its own account number. Receipts land in your real account, tagged." actions={can && <button className="btn btn-primary" onClick={() => setAdding(true)}>New virtual account</button>} />
      <DataTable columns={[{ key: "name", label: "Name", render: (v: any) => <span className="font-medium">{v.name}</span> }, { key: "virtual_number", label: "Number", render: (v: any) => <span className="font-mono text-xs">{v.virtual_number}</span> }, { key: "purpose", label: "Purpose" }, { key: "balance", label: "Received", align: "right", render: (v: any) => <Money value={v.balance} ccy="USD" hideCcy /> }, { key: "rec", label: "Matches the real account", render: (v: any) => (r[v.id] ? <Badge tone={Number(r[v.id].ledger_credits) === Number(r[v.id].tracked_balance) ? "ok" : "warn"}>{r[v.id].credits} credits · {fmtMoney(r[v.id].ledger_credits, "USD", { hideCcy: true })}</Badge> : null) }, { key: "status", label: "Status", render: (v: any) => <StatusBadge status={v.status} /> },
        { key: "a", label: "", render: (v: any) => can && v.status === "active" && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => setRecv(v)}>Simulate receipt</button><button className="btn btn-sm" onClick={() => confirm("Close this virtual account?") && close.mutate(v.id)}>Close</button></span> }]}
        rows={list.data?.items} rowKey={(v: any) => v.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="Virtual accounts" emptyTitle="No virtual accounts" />
      <Modal open={adding} onClose={() => setAdding(false)} title="New virtual account" size="sm" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={!f.parent_account_id || f.name.length < 2} onClick={() => create.mutate(undefined)}>Create</button></>}>
        <div className="space-y-3"><AccountPicker label="Real account" value={f.parent_account_id} onChange={(id) => setF({ ...f, parent_account_id: id })} perm="virtual.edit" /><TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /><TextField label="Purpose" value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /><TextField label="Reference" value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></div>
      </Modal>
      <Modal open={!!recv} onClose={() => setRecv(null)} title={`Simulate a receipt to ${recv?.name}`} size="sm" footer={<><button className="btn" onClick={() => setRecv(null)}>Cancel</button><button className="btn btn-primary" disabled={!amt} onClick={() => receive.mutate(undefined)}>Post receipt</button></>}><AmountField label="Amount" value={amt} onChange={setAmt} /><p className="mt-2 text-xs text-ink-muted">In production the bank posts these. This button stands in for a customer paying.</p></Modal>
    </div>
  );
}

export function ReceivablesMatching() {
  useScreen("receivables-matching", "Receivables matching");
  const can = useCan("receivables.match");
  const [tab, setTab] = useState("suggested");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const inv = useGet<any>("/receivables/invoices", { status: "open" });
  const matches = useGet<any>("/receivables/matches", { status: tab === "matched" ? "matched" : "suggested" });
  const unmatched = useGet<any>(tab === "manual" ? "/receivables/unmatched" : null);
  const up = useMut(() => { const f = new FormData(); f.append("file", file!); return api.upload("/receivables/invoices/upload", f); }, { onOk: (r) => { setRes(r); setFile(null); } });
  const run = useMut(() => api.post("/receivables/match/run?days=30"), { onOk: (r) => toast("ok", `${r.matched} matched automatically, ${r.suggested} suggested`) });
  const confirm_ = useMut((v: { id: string; accept: boolean }) => api.post(`/receivables/matches/${v.id}/confirm?accept=${v.accept}`), { okMessage: "Saved" });
  const [pick, setPick] = useState<any>(null);
  const manual = useMut((v: { transaction_id: string; invoice_id: string }) => api.post("/receivables/matches", v), { okMessage: "Matched", onOk: () => setPick(null) });
  return (
    <div>
      <PageHeader screenId="receivables-matching" title="Receivables matching" subtitle="Match receipts to your open invoices by amount, reference and payer." actions={<><button className="btn" onClick={() => api.download("/receivables/export", "receivables_matches.csv")}>Export results</button>{can && <button className="btn btn-primary" onClick={() => run.mutate(undefined)} disabled={run.isPending}>Run matching</button>}</>} />
      {can && <Card title="Open invoices" className="mb-3"><div className="flex flex-wrap items-end gap-3"><div className="w-80"><FileDrop onFile={setFile} accept=".csv" label={file ? file.name : "Upload invoices (CSV)"} hint="invoice_number, customer_name, amount, due_date" /></div><button className="btn" disabled={!file || up.isPending} onClick={() => up.mutate(undefined)}>Upload</button><span className="text-sm text-ink-soft">{inv.data?.items.length ?? 0} open invoices</span></div>{res && <div className="mt-2"><Alert tone={res.errors.length ? "warn" : "ok"} title={`${res.created} invoices added`}>{res.errors.slice(0, 5).map((e: any, i: number) => <p key={i}>Row {e.row}: {e.message}</p>)}</Alert></div>}</Card>}
      <Tabs tabs={[{ key: "suggested", label: "Suggested" }, { key: "matched", label: "Matched" }, { key: "manual", label: "Unmatched receipts" }]} value={tab} onChange={setTab} />
      {tab !== "manual" ? <DataTable columns={[{ key: "invoice_number", label: "Invoice" }, { key: "customer", label: "Customer" }, { key: "invoice_amount", label: "Invoice amount", align: "right", render: (m: any) => <Money value={m.invoice_amount} ccy="USD" hideCcy /> }, { key: "payer", label: "Receipt from" }, { key: "amount", label: "Received", align: "right", render: (m: any) => <Money value={m.amount} ccy="USD" hideCcy /> }, { key: "confidence", label: "Confidence", render: (m: any) => <Badge tone={m.confidence >= 90 ? "ok" : "warn"}>{m.confidence}% · {m.method}</Badge> },
        { key: "a", label: "", render: (m: any) => can && m.status === "suggested" && <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={() => confirm_.mutate({ id: m.id, accept: true })}>Confirm</button><button className="btn btn-sm" onClick={() => confirm_.mutate({ id: m.id, accept: false })}>Decline</button></span> }]}
        rows={matches.data?.items} rowKey={(m: any) => m.id} loading={matches.isLoading} columnPicker={false} caption="Matches" emptyTitle={tab === "suggested" ? "No suggestions. Run matching." : "Nothing matched yet"} /> :
        <DataTable columns={[{ key: "date", label: "Date", render: (t: any) => fmtDate(t.date) }, { key: "payer", label: "Payer" }, { key: "rail", label: "Rail" }, { key: "reference", label: "Reference" }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy="USD" hideCcy /> }, { key: "a", label: "", render: (t: any) => can && <button className="btn btn-sm" onClick={() => setPick(t)}>Match to invoice</button> }]} rows={unmatched.data?.items} rowKey={(t: any) => t.id} loading={unmatched.isLoading} columnPicker={false} caption="Unmatched receipts" emptyTitle="Everything is matched" />}
      <Modal open={!!pick} onClose={() => setPick(null)} title="Choose the invoice" size="md"><ul className="max-h-72 divide-y divide-line overflow-auto text-sm">{(inv.data?.items ?? []).map((i: any) => <li key={i.id}><button className="flex w-full justify-between py-2 text-left hover:bg-surface-alt" onClick={() => manual.mutate({ transaction_id: pick.id, invoice_id: i.id })}><span>{i.invoice_number} · {i.customer_name}</span><span>{fmtMoney(i.amount, i.currency)}</span></button></li>)}</ul></Modal>
    </div>
  );
}

/** REC-06: ACH debits. Stored authorisations are not kept in this prototype, so the user confirms they hold one for every debit. */
export function Collections() {
  useScreen("collections", "Collections");
  const nav = useNavigate();
  const can = useCan("payments.ach.initiate");
  const [attest, setAttest] = useState(false);
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["collections"], queryFn: () => api.post<any>("/payments/search", { filters: { rails: ["ach_debit"] }, tab: "all", limit: 100 }) });
  return (
    <div>
      <PageHeader screenId="collections" title="Collections" subtitle="Originate ACH debits from your customers' accounts and follow them until they settle or return." actions={can && <button className="btn btn-primary" onClick={() => setCreating(true)}>New collection</button>} />
      <Alert tone="info" title="About authorisations">This demo does not store your customers' signed authorisations. Each debit asks you to confirm that you hold one. Returns appear with their return code on the payment.</Alert>
      <div className="mt-3"><DataTable columns={[{ key: "reference", label: "Reference" }, { key: "payee_name", label: "Customer" }, { key: "sec_code", label: "SEC" }, { key: "amount", label: "Amount", align: "right", render: (p: any) => <Money value={p.amount} ccy={p.currency} /> }, { key: "value_date", label: "Date", render: (p: any) => fmtDate(p.value_date) }, { key: "status", label: "Status", render: (p: any) => <StatusBadge status={p.status} /> }]}
        rows={list.data?.items} rowKey={(p: any) => p.id} loading={list.isLoading} onRowClick={(p: any) => nav(`/payments/${p.id}`)} columnPicker={false} caption="ACH debits" emptyTitle="No collections yet" /></div>
      <Modal open={creating} onClose={() => setCreating(false)} title="New ACH collection" size="xl"><div className="mb-3"><CheckField label="I hold a valid authorisation from this customer to debit their account for this amount." checked={attest} onChange={setAttest} /></div>{attest ? <PaymentForm sel={{ rail: "ach_debit", payment_type: "corporate_debit", payment_subtype: "ccd_debit" }} embedded onDone={(p) => { setCreating(false); nav(`/payments/${p.id}`); }} /> : <p className="text-sm text-ink-muted">Confirm the authorisation to continue.</p>}</Modal>
    </div>
  );
}

export function Rfp() {
  useScreen("rfp", "Request for payment");
  const can = useCan("rfp.send");
  const [dir, setDir] = useState("sent");
  const list = useGet<any>("/rfp", { direction: dir });
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ network: "RTP", counterparty_name: "", account_id: "", amount: "", message: "", expires_hours: 24 });
  const [payFor, setPayFor] = useState<any>(null);
  const [from, setFrom] = useState("");
  const send = useMut(() => api.post("/rfp", { ...f, expires_hours: Number(f.expires_hours) }), { okMessage: "Request sent", onOk: () => setAdding(false) });
  const act = useMut((v: { id: string; a: string }) => api.post(`/rfp/${v.id}/${v.a}`), { okMessage: "Updated" });
  const pay = useMut(() => api.post(`/rfp/${payFor.id}/pay`, { debit_account_id: from }), { okMessage: "Payment created", onOk: () => setPayFor(null) });
  return (
    <div>
      <PageHeader screenId="rfp" title="Request for payment" subtitle="Ask a payer to pay you instantly, or answer requests you received." actions={can && <button className="btn btn-primary" onClick={() => setAdding(true)}>New request</button>} />
      <Tabs tabs={[{ key: "sent", label: "Sent" }, { key: "received", label: "Received" }]} value={dir} onChange={setDir} />
      <DataTable columns={[{ key: "counterparty_name", label: dir === "sent" ? "Payer" : "From" }, { key: "network", label: "Network" }, { key: "amount", label: "Amount", align: "right", render: (r: any) => <Money value={r.amount} ccy="USD" /> }, { key: "message", label: "Message" }, { key: "expires_at", label: "Expires", render: (r: any) => fmtDate(r.expires_at) }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status === "paid" ? "COMPLETED" : r.status === "pending" ? "PENDING_APPROVAL" : "CANCELLED"} /> },
        { key: "a", label: "", render: (r: any) => r.status === "pending" && <span className="flex gap-1">{dir === "sent" ? <button className="btn btn-sm" onClick={() => act.mutate({ id: r.id, a: "cancel" })}>Cancel</button> : <><button className="btn btn-sm btn-primary" onClick={() => setPayFor(r)}>Pay</button><button className="btn btn-sm" onClick={() => act.mutate({ id: r.id, a: "decline" })}>Decline</button></>}</span> }]}
        rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} columnPicker={false} caption="Requests for payment" emptyTitle="Nothing here" />
      <Modal open={adding} onClose={() => setAdding(false)} title="New request for payment" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={!f.counterparty_name || !f.account_id || !f.amount} onClick={() => send.mutate(undefined)}>Send</button></>}>
        <div className="grid gap-3 sm:grid-cols-2"><TextField label="Payer name" value={f.counterparty_name} onChange={(e) => setF({ ...f, counterparty_name: e.target.value })} /><SelectField label="Network" value={f.network} onChange={(e) => setF({ ...f, network: e.target.value })} options={["RTP", "FedNow"]} /><div className="sm:col-span-2"><AccountPicker label="Pay into" value={f.account_id} onChange={(id) => setF({ ...f, account_id: id })} /></div><AmountField label="Amount" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /><SelectField label="Expires in" value={String(f.expires_hours)} onChange={(e) => setF({ ...f, expires_hours: Number(e.target.value) })} options={[{ value: "4", label: "4 hours" }, { value: "24", label: "24 hours" }, { value: "72", label: "3 days" }]} /><div className="sm:col-span-2"><TextField label="Message" value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} /></div></div>
      </Modal>
      <Modal open={!!payFor} onClose={() => setPayFor(null)} title="Pay this request" size="sm" footer={<><button className="btn" onClick={() => setPayFor(null)}>Cancel</button><button className="btn btn-primary" disabled={!from} onClick={() => pay.mutate(undefined)}>Pay {payFor ? fmtMoney(payFor.amount, "USD") : ""}</button></>}><AccountPicker label="Pay from" value={from} onChange={setFrom} perm="payments.instant.initiate" /></Modal>
      <div className="sr-only"><PayeePicker label="x" value="" onChange={() => undefined} /><EmptyState title="x" /></div>
    </div>
  );
}
