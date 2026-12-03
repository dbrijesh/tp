import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Card, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { fmtMoney } from "@/lib/money";
import { fmtDate } from "@/lib/dates";
import { useCan } from "@/lib/store";
import { SeriesList } from "@/features/payments/Schedule";

const KINDS = [{ value: "internal", label: "Between my accounts" }, { value: "book", label: "To another Demo Bank client" }, { value: "loan_payment", label: "Loan payment" }, { value: "loan_drawdown", label: "Loan drawdown" }, { value: "card_payment", label: "Card balance payment" }];

export function TransferNew() {
  useScreen("transfers-new", "New transfer");
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [kind, setKind] = useState("internal");
  const [from, setFrom] = useState(sp.get("from") ?? "");
  const [fromAcct, setFromAcct] = useState<any>(null);
  const [to, setTo] = useState("");
  const [toAcct, setToAcct] = useState<any>(null);
  const [payee, setPayee] = useState("");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState("");
  const [memo, setMemo] = useState("");
  const [component, setComponent] = useState("split");
  const [quote, setQuote] = useState<any>(null);
  const [err, setErr] = useState<ApiError | null>(null);
  const [warns, setWarns] = useState<string[]>([]);
  const canFx = useCan("fx.quote");
  const cross = fromAcct && toAcct && fromAcct.currency !== toAcct.currency && kind === "internal";
  const earliest = useGet<any>("/payments/earliest-date", { rail: "book", same_day: false, currency: fromAcct?.currency ?? "USD" });
  useEffect(() => { if (!date && earliest.data?.date) setDate(earliest.data.date); }, [earliest.data, date]);
  useEffect(() => setQuote(null), [from, to, amount]);
  const send = useMut((v: { submit: boolean; next?: boolean }) => api.post("/transfers", { kind, debit_account_id: from, credit_account_id: kind === "book" ? undefined : to || undefined, payee_id: kind === "book" ? payee : undefined, amount, currency: cross ? toAcct.currency : undefined, value_date: date || undefined, remittance_text: memo || undefined, fx_quote_id: quote?.id, loan_component: component, submit: v.submit, accept_next_day: v.next }),
    { quiet: true, onOk: (r) => { setWarns(r.warnings ?? []); nav(`/payments/${r.id}`); } });
  const go = (submit: boolean, next?: boolean) => { setErr(null); send.mutate({ submit, next }, { onError: (e) => setErr(e as ApiError) }); };
  const getQuote = useMut(() => api.post("/fx/quotes", { buy_currency: toAcct.currency, sell_currency: fromAcct.currency, amount, side: "buy" }), { onOk: setQuote });
  const E = err?.fields ?? {};
  return (
    <div>
      <PageHeader screenId="transfers-new" title="New transfer" subtitle="Move money between accounts. The same limits and approvals as payments apply." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          {err && <div className="mb-3"><Alert tone="bad" title={err.code === "CUTOFF_PASSED" ? "The cut-off has passed" : "Please fix this first"} action={err.code === "CUTOFF_PASSED" ? <button className="btn btn-sm" onClick={() => go(true, true)}>Send on {fmtDate(err.details?.earliest)}</button> : undefined}>{err.message}</Alert></div>}
          {warns.map((w) => <Alert key={w} tone="warn">{w}</Alert>)}
          <div className="grid gap-4 sm:grid-cols-2">
            <SelectField label="Type of transfer" value={kind} onChange={(e) => { setKind(e.target.value); setTo(""); setToAcct(null); }} options={KINDS} className="sm:col-span-2" />
            <AccountPicker label="From account" value={from} onChange={(id, a) => { setFrom(id); setFromAcct(a); }} perm="transfers.internal.initiate" required error={E.debit_account_id} />
            {kind === "book" ? <PayeePicker label="To (Demo Bank client)" value={payee} onChange={setPayee} rail="book" required error={E.payee_id} /> : <AccountPicker label={kind === "loan_payment" ? "Loan account" : kind === "card_payment" ? "Card account" : "To account"} value={to} onChange={(id, a) => { setTo(id); setToAcct(a); }} exclude={from} required error={E.credit_account_id} />}
            {kind === "loan_payment" && <SelectField label="Apply to" value={component} onChange={(e) => setComponent(e.target.value)} options={[{ value: "split", label: "Principal and interest as scheduled" }, { value: "principal", label: "Principal only" }, { value: "interest", label: "Interest only" }, { value: "fees", label: "Fees only" }]} />}
            <AmountField label="Amount" value={amount} onChange={setAmount} currency={cross ? toAcct.currency : fromAcct?.currency} required error={E.amount} />
            <DateField label="Value date" value={date} onChange={setDate} help={earliest.data?.reason} error={E.value_date} />
            <TextField label="Memo" value={memo} onChange={(e) => setMemo(e.target.value)} className="sm:col-span-2" maxLength={140} />
          </div>
          {cross && (
            <div className="mt-3 rounded-lg bg-surface-alt p-3 text-sm"><p>These accounts use different currencies ({fromAcct.currency} to {toAcct.currency}).</p>
              {canFx && <button className="btn btn-sm mt-2" disabled={!amount} onClick={() => getQuote.mutate(undefined)}>Get FX quote</button>}{quote && <p className="mt-2">Rate {Number(quote.rate).toFixed(4)} · you pay {fmtMoney(quote.sell_amount, quote.sell_currency)}</p>}</div>)}
        </Card>
        <div className="flex flex-col gap-2 self-start">
          <button className="btn btn-primary" disabled={!from || !amount || send.isPending} onClick={() => go(true)}>Submit</button>
          <button className="btn" disabled={!from || !amount || send.isPending} onClick={() => go(false)}>Save as draft</button>
        </div>
      </div>
    </div>
  );
}

export function TransferMulti() {
  useScreen("transfers-multi", "Multi-transfer");
  const nav = useNavigate();
  const [from, setFrom] = useState("");
  const [date, setDate] = useState("");
  const [rows, setRows] = useState<{ credit_account_id: string; amount: string; memo: string }[]>([{ credit_account_id: "", amount: "", memo: "" }]);
  const [result, setResult] = useState<any>(null);
  const m = useMut(() => api.post("/transfers/bulk", { debit_account_id: from, value_date: date || undefined, rows: rows.filter((r) => r.credit_account_id && r.amount), skip_errors: true, submit: true, name: "Multi-transfer" }), { onOk: (r) => { setResult(r); if (!r.errors?.length) nav("/payments/batches"); } });
  return (
    <div>
      <PageHeader screenId="transfers-multi" title="Multi-transfer" subtitle="Several transfers from one account, approved together." />
      <Card>
        <div className="mb-4 grid gap-3 sm:grid-cols-2"><AccountPicker label="From account" value={from} onChange={setFrom} perm="transfers.internal.initiate" required /><DateField label="Value date" value={date} onChange={setDate} /></div>
        <div className="space-y-2">{rows.map((r, i) => (
          <div key={i} className="grid grid-cols-[1fr_9rem_1fr_auto] items-end gap-2">
            <AccountPicker label={i === 0 ? "To account" : "To account "} value={r.credit_account_id} onChange={(id) => setRows(rows.map((x, j) => (j === i ? { ...x, credit_account_id: id } : x)))} exclude={from} />
            <AmountField label={i === 0 ? "Amount" : "Amount "} value={r.amount} onChange={(v) => setRows(rows.map((x, j) => (j === i ? { ...x, amount: v } : x)))} /><TextField label={i === 0 ? "Memo" : "Memo "} value={r.memo} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, memo: e.target.value } : x)))} />
            <button className="btn btn-sm mb-1" aria-label={`Remove row ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button></div>))}</div>
        <div className="mt-3 flex gap-2"><button className="btn btn-sm" onClick={() => setRows([...rows, { credit_account_id: "", amount: "", memo: "" }])} disabled={rows.length >= 500}>Add row</button><button className="btn btn-primary ml-auto" disabled={!from || m.isPending || !rows.some((r) => r.credit_account_id && r.amount)} onClick={() => m.mutate(undefined)}>Submit all</button></div>
        {result?.errors?.length > 0 && <div className="mt-3"><Alert tone="warn" title={`${result.created} created, ${result.errors.length} skipped`}><ul>{result.errors.slice(0, 10).map((e: any, i: number) => <li key={i}>Row {e.row ?? i + 1}: {e.message ?? e.error}</li>)}</ul><button className="btn btn-sm mt-2" onClick={() => nav("/payments/batches")}>Open batches</button></Alert></div>}
      </Card>
    </div>
  );
}

export function TransferTemplates() {
  useScreen("transfer-templates", "Transfer templates");
  const nav = useNavigate();
  const canManage = useCan("templates.manage");
  const list = useGet<{ items: any[] }>("/payment-templates", { kind: "transfer" });
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ name: "", debit: "", credit: "", amount: "" });
  const create = useMut(() => api.post("/payment-templates", { name: f.name, template_type: "transfer", rail: "book", payment_type: "internal_transfer", payment_subtype: "same_currency", mode: "repetitive", kind: "transfer", debit_account_id: f.debit, payload: { credit_account_id: f.credit, amount: f.amount || undefined } }), { okMessage: "Template saved", onOk: () => setAdding(false) });
  const use = useMut((t: any) => api.post(`/payment-templates/${t.id}/use`, { amount: t.payload?.amount ?? undefined, submit: false }), { onOk: (p) => nav(`/payments/${p.id}`) });
  return (
    <div>
      <PageHeader screenId="transfer-templates" title="Transfer templates" subtitle="Save the transfers you repeat." actions={canManage && <button className="btn btn-primary" onClick={() => setAdding(!adding)}>New template</button>} />
      {adding && <Card className="mb-3"><div className="grid gap-3 sm:grid-cols-4"><TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /><AccountPicker label="From" value={f.debit} onChange={(id) => setF({ ...f, debit: id })} perm="transfers.internal.initiate" /><AccountPicker label="To" value={f.credit} onChange={(id) => setF({ ...f, credit: id })} exclude={f.debit} /><AmountField label="Amount (optional)" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /></div><button className="btn btn-primary mt-3" disabled={!f.name || !f.debit || !f.credit} onClick={() => create.mutate(undefined)}>Save</button></Card>}
      <DataTable columns={[{ key: "name", label: "Name", render: (t: any) => <span className="font-medium">{t.name}</span> }, { key: "amt", label: "Amount", align: "right", render: (t: any) => (t.payload?.amount ? <Money value={t.payload.amount} ccy="USD" /> : "Enter when used") }, { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status} /> }, { key: "a", label: "", render: (t: any) => <button className="btn btn-sm btn-primary" disabled={t.status !== "active"} onClick={() => use.mutate(t)}>Use</button> }]}
        rows={list.data?.items} rowKey={(t: any) => t.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="Transfer templates" emptyTitle="No templates yet" />
    </div>
  );
}

export const TransfersScheduled = () => <SeriesList kind="transfer" screen="transfers-scheduled" title="Scheduled and recurring transfers" />;

export function TransferHistory() {
  useScreen("transfers-history", "Transfer history");
  const nav = useNavigate();
  const q = useGet<any>(null);
  void q;
  const list = useMutLike();
  return (
    <div>
      <PageHeader screenId="transfers-history" title="Transfer history" subtitle="Transfers and book payments, newest first." />
      <DataTable columns={[{ key: "reference", label: "Reference" }, { key: "payment_type", label: "Type", render: (p: any) => p.type_label }, { key: "payee_name", label: "To" }, { key: "amount", label: "Amount", align: "right", render: (p: any) => <Money value={p.amount} ccy={p.currency} /> }, { key: "value_date", label: "Date", render: (p: any) => fmtDate(p.value_date) }, { key: "status", label: "Status", render: (p: any) => <StatusBadge status={p.status} /> },
        { key: "copy", label: "", render: (p: any) => <button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); api.post(`/payments/${p.id}/copy`).then((c) => nav(`/payments/new?edit=${c.id}`)); }}>Copy</button> }]}
        rows={list.data?.items} rowKey={(p: any) => p.id} loading={list.isLoading} error={list.error} onRowClick={(p: any) => nav(`/payments/${p.id}`)} columnPicker={false} caption="Transfer history" emptyTitle="No transfers yet" />
    </div>
  );
}

import { useQuery } from "@tanstack/react-query";
function useMutLike() {
  return useQuery<any, ApiError>({ queryKey: ["transfer-history"], queryFn: () => api.post("/payments/search", { filters: { rails: ["book"] }, tab: "all", limit: 200 }) });
}
