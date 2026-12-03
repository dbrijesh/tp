import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, MultiSelect, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { fmtDate } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { toast, useCan } from "@/lib/store";

export function Loans() {
  useScreen("loans", "Loans and credit");
  const nav = useNavigate();
  const q = useGet<any>("/loans");
  const lcs = useGet<any>("/letters-of-credit");
  return (
    <div>
      <PageHeader screenId="loans" title="Loans and credit" subtitle="Term loans, revolving lines and letters of credit." />
      {q.data && <div className="mb-3 grid gap-3 sm:grid-cols-2"><Kpi label="Outstanding principal" value={<Money value={q.data.totals.principal} ccy="USD" hideCcy />} /><Kpi label="Available credit" value={<Money value={q.data.totals.available_credit} ccy="USD" hideCcy />} tone="ok" /></div>}
      <DataTable columns={[{ key: "name", label: "Facility", render: (l: any) => <span className="font-medium">{l.name}</span> }, { key: "loan_type", label: "Type" }, { key: "principal", label: "Principal", align: "right", render: (l: any) => <Money value={l.principal} ccy={l.currency ?? "USD"} hideCcy /> }, { key: "available_credit", label: "Available", align: "right", render: (l: any) => (l.available_credit != null ? <Money value={l.available_credit} ccy="USD" hideCcy /> : "—") }, { key: "rate_pct", label: "Rate", render: (l: any) => `${l.rate_pct}%` }, { key: "next_due_date", label: "Next payment", render: (l: any) => (l.next_due_date ? `${fmtDate(l.next_due_date)} (${l.days_to_due} days)` : "—") }, { key: "status", label: "Status", render: (l: any) => <StatusBadge status={l.status === "active" ? "active" : l.status} /> }]}
        rows={q.data?.items} rowKey={(l: any) => l.id} loading={q.isLoading} error={q.error} onRowClick={(l: any) => nav(`/credit/loans/${l.id}`)} columnPicker={false} caption="Facilities" emptyTitle="No loans" />
      {(lcs.data?.items?.length ?? 0) > 0 && <><h2 className="mb-2 mt-6">Letters of credit</h2><DataTable columns={[{ key: "name", label: "Letter of credit" }, { key: "credit_limit", label: "Amount", align: "right", render: (l: any) => <Money value={l.credit_limit} ccy="USD" hideCcy /> }, { key: "maturity_date", label: "Expires", render: (l: any) => fmtDate(l.maturity_date) }, { key: "status", label: "Status", render: (l: any) => <StatusBadge status={l.status} /> }]} rows={lcs.data.items} rowKey={(l: any) => l.id} columnPicker={false} caption="Letters of credit" /></>}
    </div>
  );
}

export function LoanDetail() {
  const { id = "" } = useParams();
  useScreen("loan-detail", "Loan");
  const nav = useNavigate();
  const can = useCan("loans.payment");
  const canDraw = useCan("loans.drawdown");
  const q = useGet<any>(`/loans/${id}`);
  const [tab, setTab] = useState("schedule");
  const [mode, setMode] = useState<null | "pay" | "draw">(null);
  const [acct, setAcct] = useState("");
  const [amount, setAmount] = useState("");
  const [split, setSplit] = useState("split");
  const [recur, setRecur] = useState("");
  const go = useMut(() => (mode === "pay" ? api.post(`/loans/${id}/payment`, { from_account_id: acct, amount, split, recurring: recur ? { frequency: recur } : undefined }) : api.post(`/loans/${id}/drawdown`, { to_account_id: acct, amount })), { onOk: (r) => { setMode(null); toast("ok", "Draft created. Review and submit it."); nav(`/payments/${r.payment_id}`); } });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const l = q.data;
  return (
    <div>
      <PageHeader screenId="loan-detail" title={l.name} subtitle={`${l.loan_type} · ${l.rate_pct}%`} back={{ to: "/credit/loans", label: "Loans" }} actions={<>{can && <button className="btn btn-primary" onClick={() => setMode("pay")}>Make a payment</button>}{canDraw && l.loan_type === "revolver" && <button className="btn" onClick={() => setMode("draw")}>Draw down</button>}{l.loan_type === "term" && <button className="btn" onClick={() => api.download(`/loans/${id}/schedule.csv`, `amortisation_${l.name}.csv`)}>Download schedule</button>}</>} />
      <div className="mb-3 grid gap-3 sm:grid-cols-4"><Kpi label="Principal" value={<Money value={l.principal} ccy="USD" hideCcy />} />{l.available_credit != null && <Kpi label="Available credit" value={<Money value={l.available_credit} ccy="USD" hideCcy />} />}<Kpi label="Next payment" value={l.next_due_date ? fmtDate(l.next_due_date) : "—"} sub={l.next_due_date ? `${l.days_to_due} days` : undefined} /><Kpi label="Maturity" value={fmtDate(l.maturity_date)} /></div>
      <Tabs tabs={[{ key: "schedule", label: "Schedule" }, { key: "history", label: "Payment history" }, { key: "terms", label: "Terms" }]} value={tab} onChange={setTab} />
      {tab === "schedule" && <DataTable columns={[{ key: "seq", label: "#", align: "right" }, { key: "due_date", label: "Due", render: (s: any) => fmtDate(s.due_date) }, { key: "principal", label: "Principal", align: "right", render: (s: any) => <Money value={s.principal} ccy="USD" hideCcy /> }, { key: "interest", label: "Interest", align: "right", render: (s: any) => <Money value={s.interest} ccy="USD" hideCcy /> }, { key: "balance", label: "Balance", align: "right", render: (s: any) => <Money value={s.balance} ccy="USD" hideCcy /> }, { key: "paid", label: "Paid", render: (s: any) => (s.paid ? <Badge tone="ok">Paid</Badge> : "") }]} rows={l.schedule} rowKey={(s: any) => String(s.seq)} columnPicker={false} caption="Amortisation schedule" emptyTitle={l.loan_type === "term" ? "No schedule" : "Revolving lines have no fixed schedule"} maxHeight="60vh" />}
      {tab === "history" && <DataTable columns={[{ key: "date", label: "Date", render: (h: any) => fmtDate(h.date) }, { key: "type", label: "Description" }, { key: "amount", label: "Amount", align: "right", render: (h: any) => <Money value={h.amount} ccy="USD" dc={h.dc} /> }]} rows={l.payment_history} rowKey={(h: any) => h.date + h.type + h.amount} columnPicker={false} caption="Payment history" emptyTitle="No history" />}
      {tab === "terms" && <Card><KV items={[["Type", l.loan_type], ["Rate", `${l.rate_pct}%`], ["Credit limit", l.credit_limit ? fmtMoney(l.credit_limit, "USD") : "—"], ["Originated", fmtDate(l.origination_date)], ["Maturity", fmtDate(l.maturity_date)], ["Status", l.status]] as any} /></Card>}
      <Modal open={!!mode} onClose={() => setMode(null)} title={mode === "pay" ? "Make a loan payment" : "Draw down"} size="sm" footer={<><button className="btn" onClick={() => setMode(null)}>Cancel</button><button className="btn btn-primary" disabled={!acct || !amount || go.isPending} onClick={() => go.mutate(undefined)}>Create draft</button></>}>
        <div className="space-y-3"><AccountPicker label={mode === "pay" ? "Pay from" : "Send the money to"} value={acct} onChange={setAcct} perm="transfers.internal.initiate" /><AmountField label="Amount" value={amount} onChange={setAmount} />{mode === "pay" && <><SelectField label="Apply to" value={split} onChange={(e) => setSplit(e.target.value)} options={[{ value: "split", label: "Principal and interest as scheduled" }, { value: "principal", label: "Principal only" }, { value: "interest", label: "Interest only" }, { value: "fees", label: "Fees only" }]} /><SelectField label="Repeat" value={recur} placeholder="One time" onChange={(e) => setRecur(e.target.value)} options={["weekly", "biweekly", "monthly", "quarterly"]} /></>}</div>
      </Modal>
    </div>
  );
}

export function Cards() {
  useScreen("cards", "Cards");
  const can = useCan("cards.admin");
  const ov = useGet<any>("/cards/overview");
  const list = useGet<any>("/cards");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<any>({ holder_name: "", credit_limit: "", mcc_blocks: [] });
  const [limit, setLimit] = useState<any>(null);
  const [lim, setLim] = useState("");
  const create = useMut(() => api.post("/cards", f), { okMessage: "Card requested. The bank will issue it.", onOk: () => setAdding(false) });
  const act = useMut((v: { id: string; action: string }) => api.post(`/cards/${v.id}/action`, { action: v.action }), { okMessage: "Updated" });
  const chg = useMut(() => api.post(`/cards/${limit.id}/limit`, { credit_limit: lim }), { okMessage: "Limit change sent for approval", onOk: () => setLimit(null) });
  return (
    <div>
      <PageHeader screenId="cards" title="Cards" subtitle="Your card programme and the cards in it." actions={<>{can && <button className="btn btn-primary" onClick={() => setAdding(true)}>Request a card</button>}<Link className="btn no-underline" to="/credit/cards/virtual">Virtual card</Link><Link className="btn no-underline" to="/credit/cards/transactions">Transactions</Link></>} />
      {ov.data?.programs.map((p: any) => <div key={p.id} className="mb-3 grid gap-3 sm:grid-cols-4"><Kpi label={p.name} value={<Money value={p.credit_limit} ccy="USD" hideCcy />} sub="Programme limit" /><Kpi label="Statement balance" value={<Money value={p.statement_balance} ccy="USD" hideCcy />} /><Kpi label="Payment due" value={fmtDate(p.payment_due_date)} /><Kpi label="Cards" value={Object.entries(ov.data.cards_by_status).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")} /></div>)}
      <DataTable columns={[{ key: "holder_name", label: "Cardholder", render: (c: any) => <span className="font-medium">{c.holder_name}</span> }, { key: "last4", label: "Card", render: (c: any) => `••••${c.last4}` }, { key: "card_type", label: "Type" }, { key: "credit_limit", label: "Limit", align: "right", render: (c: any) => <span><Money value={c.credit_limit} ccy="USD" hideCcy />{c.pending_limit && <Badge tone="info">Pending {fmtMoney(c.pending_limit, "USD", { hideCcy: true })}</Badge>}</span> }, { key: "spend_mtd", label: "Spend this month", align: "right", render: (c: any) => <span>{fmtMoney(c.spend_mtd, "USD", { hideCcy: true })} <span className="text-xs text-ink-muted">({c.utilisation_pct}%)</span></span> }, { key: "status", label: "Status", render: (c: any) => <StatusBadge status={c.status === "active" ? "active" : c.status === "pending_issue" ? "PENDING_APPROVAL" : c.status} /> },
        { key: "a", label: "", render: (c: any) => can && <span className="flex gap-1">{c.status === "active" && <button className="btn btn-sm" onClick={() => act.mutate({ id: c.id, action: "suspend" })}>Suspend</button>}{c.status === "suspended" && <button className="btn btn-sm" onClick={() => act.mutate({ id: c.id, action: "unsuspend" })}>Resume</button>}{["active", "suspended"].includes(c.status) && <button className="btn btn-sm" onClick={() => { setLimit(c); setLim(c.credit_limit); }}>Limit</button>}{c.status !== "closed" && <button className="btn btn-sm" onClick={() => confirm("Close this card?") && act.mutate({ id: c.id, action: "close" })}>Close</button>}</span> }]}
        rows={list.data?.items} rowKey={(c: any) => c.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="Cards" emptyTitle="No cards" />
      <Modal open={adding} onClose={() => setAdding(false)} title="Request a card" size="sm" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={f.holder_name.length < 2 || !f.credit_limit} onClick={() => create.mutate(undefined)}>Request</button></>}>
        <div className="space-y-3"><TextField label="Cardholder name" value={f.holder_name} onChange={(e) => setF({ ...f, holder_name: e.target.value })} /><AmountField label="Credit limit" value={f.credit_limit} onChange={(v) => setF({ ...f, credit_limit: v })} /><MultiSelect label="Block these merchant types" value={f.mcc_blocks} onChange={(v) => setF({ ...f, mcc_blocks: v })} options={Object.entries(ov.data?.mcc_options ?? {}).map(([value, label]) => ({ value, label: String(label) }))} /></div>
      </Modal>
      <Modal open={!!limit} onClose={() => setLimit(null)} title={`Change limit for ${limit?.holder_name}`} size="sm" footer={<><button className="btn" onClick={() => setLimit(null)}>Cancel</button><button className="btn btn-primary" disabled={!lim} onClick={() => chg.mutate(undefined)}>Send for approval</button></>}><AmountField label="New limit" value={lim} onChange={setLim} /></Modal>
    </div>
  );
}

export function CardTransactions() {
  useScreen("card-transactions", "Card transactions");
  const [merchant, setMerchant] = useState("");
  const [flagged, setFlagged] = useState("");
  const [page, setPage] = useState(0);
  const q = useGet<any>(null);
  void q;
  const body = { merchant: merchant || undefined, flagged: flagged === "" ? undefined : flagged === "yes", limit: 50, offset: page * 50 };
  const res = useCardTxns(body);
  const flag = useMut((id: string) => api.post(`/card-transactions/${id}/flag`), { okMessage: "Updated" });
  return (
    <div>
      <PageHeader screenId="card-transactions" title="Card transactions" subtitle="All card activity. Flag anything that looks wrong." back={{ to: "/credit/cards", label: "Cards" }} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Merchant" value={merchant} onChange={(e) => { setMerchant(e.target.value); setPage(0); }} /><SelectField label="Flagged" value={flagged} placeholder="Any" onChange={(e) => setFlagged(e.target.value)} options={[{ value: "yes", label: "Flagged" }, { value: "no", label: "Not flagged" }]} /></div>
      <DataTable columns={[{ key: "at", label: "Date", render: (t: any) => fmtDate(t.at) }, { key: "holder", label: "Cardholder", render: (t: any) => `${t.holder} ••••${t.last4}` }, { key: "merchant", label: "Merchant" }, { key: "mcc", label: "Category", defaultHidden: true }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy="USD" /> }, { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status === "posted" ? "posted" : "pending"} /> }, { key: "f", label: "", render: (t: any) => <button className="btn btn-sm" aria-pressed={t.flagged} onClick={() => flag.mutate(t.id)}>{t.flagged ? "Unflag" : "Flag"}</button> }]}
        rows={res.data?.items} rowKey={(t: any) => t.id} loading={res.isLoading} error={res.error} total={res.data?.total} page={page} pageSize={50} onPage={setPage} columnPicker={false} caption="Card transactions" emptyTitle="No card transactions" />
    </div>
  );
}
import { useQuery } from "@tanstack/react-query";
function useCardTxns(body: any) {
  return useQuery<any>({ queryKey: ["card-txns", body], queryFn: () => api.post("/card-transactions/search", body), placeholderData: (p: any) => p });
}

export function VirtualCard() {
  useScreen("virtual-card", "Virtual card");
  const can = useCan("cards.admin");
  const [f, setF] = useState({ supplier: "", amount: "" });
  const [card, setCard] = useState<any>(null);
  const issue = useMut(() => api.post("/cards/virtual", f), { onOk: setCard });
  return (
    <div>
      <PageHeader screenId="virtual-card" title="Virtual card" subtitle="A single-use card number for one supplier payment." back={{ to: "/credit/cards", label: "Cards" }} />
      {!can ? <Alert tone="warn" title="Not available">You need card administration access to issue virtual cards.</Alert> : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Issue a virtual card"><div className="space-y-3"><TextField label="Supplier" value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })} /><AmountField label="Amount" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /><button className="btn btn-primary" disabled={f.supplier.length < 2 || !f.amount || issue.isPending} onClick={() => issue.mutate(undefined)}>Issue card</button></div></Card>
          {card && <Card title="Your card (shown once)"><p className="font-mono text-2xl tracking-wider" aria-label="Card number">{card.number}</p><p className="mt-2 text-sm">Expires {card.expires} · CVV {card.cvv} · limit {fmtMoney(card.limit, "USD")}</p><p className="mt-2 text-xs text-ink-muted">{card.note} Copy it now; it will not be shown again.</p><button className="btn btn-sm mt-2" onClick={() => navigator.clipboard?.writeText(card.number.replace(/\s/g, "")).then(() => toast("ok", "Copied"))}>Copy number</button></Card>}
        </div>)}
    </div>
  );
}
