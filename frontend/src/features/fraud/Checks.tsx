import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { TransactionDrawer } from "@/features/transactions/TransactionDetail";
import { fmtDate } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { useCan } from "@/lib/store";
import { FraudCase } from "@/features/fraud/Fraud";

export function FraudCasePage() {
  const { id = "" } = useParams();
  useScreen("positive-pay", "Fraud case");
  return <FraudCase id={id} />;
}

export function StopPayments() {
  useScreen("stop-payments", "Stop payments");
  const can = useCan("stop.initiate");
  const canCancel = useCan("stop.cancel");
  const list = useGet<any>("/stop-payments");
  const fee = useGet<any>("/stop-payments/fee");
  const [open, setOpen] = useState(false);
  const [f, setF] = useState<any>({ account_id: "", check_from: "", check_to: "", amount: "", reason: "", duration_months: 6, auto_renew: false });
  const [warn, setWarn] = useState<string | null>(null);
  const place = useMut(() => api.post("/stop-payments", { ...f, check_to: f.check_to || undefined, amount: f.amount || undefined, duration_months: Number(f.duration_months) }), { okMessage: "Stop payment placed", onOk: (r) => { setWarn(r.warning); if (!r.warning) setOpen(false); } });
  const cancel = useMut((id: string) => api.post(`/stop-payments/${id}/cancel`), { okMessage: "Stop payment cancelled" });
  return (
    <div>
      <PageHeader screenId="stop-payments" title="Stop payments" subtitle="Ask the bank not to pay a check or a range of checks." actions={can && <button className="btn btn-primary" onClick={() => { setOpen(true); setWarn(null); }}>Place a stop payment</button>} />
      <DataTable columns={[{ key: "account", label: "Account" }, { key: "range", label: "Check(s)", render: (s: any) => (s.check_to && s.check_to !== s.check_from ? `#${s.check_from} to #${s.check_to}` : `#${s.check_from}`) }, { key: "amount", label: "Amount", align: "right", render: (s: any) => (s.amount ? <Money value={s.amount} ccy="USD" /> : "Any") }, { key: "reason", label: "Reason" }, { key: "expires_at", label: "Expires", render: (s: any) => fmtDate(s.expires_at) }, { key: "status", label: "Status", render: (s: any) => <StatusBadge status={s.status === "active" ? "active" : s.status} /> },
        { key: "a", label: "", render: (s: any) => canCancel && s.status === "active" && <button className="btn btn-sm" onClick={() => confirm("Cancel this stop payment?") && cancel.mutate(s.id)}>Cancel</button> }]}
        rows={list.data?.items} rowKey={(s: any) => s.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="Stop payments" emptyTitle="No stop payments" />
      <Modal open={open} onClose={() => setOpen(false)} title="Place a stop payment" footer={<><button className="btn" onClick={() => setOpen(false)}>{warn ? "Close" : "Cancel"}</button>{!warn && <button className="btn btn-primary" disabled={!f.account_id || !f.check_from || f.reason.length < 3 || place.isPending} onClick={() => place.mutate(undefined)}>Place stop ({fee.data ? fmtMoney(fee.data.fee, "USD") : "fee applies"})</button>}</>}>
        {warn && <div className="mb-3"><Alert tone="warn" title="Placed, but note this">{warn}</Alert></div>}
        <div className="grid gap-3 sm:grid-cols-2"><div className="sm:col-span-2"><AccountPicker label="Account" value={f.account_id} onChange={(id) => setF({ ...f, account_id: id })} perm="stop.initiate" required /></div><TextField label="Check number" inputMode="numeric" value={f.check_from} onChange={(e) => setF({ ...f, check_from: e.target.value.replace(/\D/g, "") })} required /><TextField label="Last check in range (optional)" inputMode="numeric" value={f.check_to} onChange={(e) => setF({ ...f, check_to: e.target.value.replace(/\D/g, "") })} />
          <AmountField label="Amount (optional)" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /><SelectField label="Duration" value={String(f.duration_months)} onChange={(e) => setF({ ...f, duration_months: e.target.value })} options={[{ value: "6", label: "6 months" }, { value: "12", label: "12 months" }]} /><div className="sm:col-span-2"><TextField label="Reason" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} required /></div><div className="sm:col-span-2"><CheckField label="Renew automatically" checked={f.auto_renew} onChange={(v) => setF({ ...f, auto_renew: v })} /></div></div>
      </Modal>
    </div>
  );
}

export function CheckSearch() {
  useScreen("check-search", "Check search");
  const nav = useNavigate();
  const { id: openId } = useParams();
  const [f, setF] = useState<any>({ account_ids: [], check_number: "", check_from: "", check_to: "", amount_min: "", amount_max: "" });
  const [applied, setApplied] = useState<any>(null);
  const q = useGet<any>(null);
  void q;
  const res = useSearch(applied);
  return (
    <div>
      <PageHeader screenId="check-search" title="Check search" subtitle="Find paid checks by number, range, amount or date and see the images." />
      <Card className="mb-3"><div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><AccountPicker label="Account" value={f.account_ids[0] ?? ""} onChange={(id) => setF({ ...f, account_ids: id ? [id] : [] })} /><TextField label="Check number" value={f.check_number} onChange={(e) => setF({ ...f, check_number: e.target.value.replace(/\D/g, "") })} /><TextField label="From number" value={f.check_from} onChange={(e) => setF({ ...f, check_from: e.target.value.replace(/\D/g, "") })} /><TextField label="To number" value={f.check_to} onChange={(e) => setF({ ...f, check_to: e.target.value.replace(/\D/g, "") })} /><AmountField label="Amount from" value={f.amount_min} onChange={(v) => setF({ ...f, amount_min: v })} /><AmountField label="Amount to" value={f.amount_max} onChange={(v) => setF({ ...f, amount_max: v })} /><div className="flex items-end"><button className="btn btn-primary" onClick={() => setApplied({ ...f, account_ids: f.account_ids, check_number: f.check_number || undefined, check_from: f.check_from || undefined, check_to: f.check_to || undefined, amount_min: f.amount_min || undefined, amount_max: f.amount_max || undefined })}>Search</button></div></div></Card>
      {!applied ? <EmptyState title="Enter what you know about the check">Search by number, range or amount.</EmptyState> :
        <DataTable columns={[{ key: "check_number", label: "Check", render: (t: any) => `#${t.check_number}` }, { key: "posted_date", label: "Paid", render: (t: any) => fmtDate(t.posted_date) }, { key: "counterparty_name", label: "Payee" }, { key: "account", label: "Account" }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy={t.currency} /> }, { key: "img", label: "Image", render: (t: any) => (t.has_image ? <Badge tone="info">Image</Badge> : null) }]}
          rows={res.data?.items} rowKey={(t: any) => t.id} loading={res.isLoading} error={res.error} total={res.data?.total} onRowClick={(t: any) => nav(`/checks/search/${t.id}`)} columnPicker={false} caption="Paid checks" emptyTitle="No paid checks match" />}
      {openId && <TransactionDrawer id={openId} onClose={() => nav("/checks/search")} />}
    </div>
  );
}
import { useQuery } from "@tanstack/react-query";
function useSearch(body: any) {
  return useQuery<any>({ queryKey: ["check-search", body], enabled: !!body, queryFn: () => api.post("/checks/search", body) });
}

export function Cda() {
  useScreen("cda", "Controlled disbursement");
  const nav = useNavigate();
  const canFund = useCan("transfers.internal.initiate");
  const q = useGet<any>("/cda/presentment");
  const [fund, setFund] = useState<any>(null);
  const [from, setFrom] = useState("");
  const draft = useMut(() => api.post("/cda/fund", { cda_account_id: fund.id, from_account_id: from }), { okMessage: "Draft transfer created. Review and submit it.", onOk: (r) => nav(`/payments/${r.payment_id}`) });
  return (
    <div>
      <PageHeader screenId="cda" title="Controlled disbursement" subtitle={q.data ? `Presentment for ${fmtDate(q.data.business_date)}` : undefined} />
      {q.data?.items.length === 0 && <EmptyState title="No controlled disbursement accounts" />}
      <div className="space-y-3">{q.data?.items.map((a: any) => (
        <Card key={a.id} title={a.nickname} actions={canFund && Number(a.balances.cda_funding_requirement) > 0 && <button className="btn btn-primary btn-sm" onClick={() => setFund(a)}>Fund {fmtMoney(a.balances.cda_funding_requirement, a.currency)}</button>}>
          <div className="grid gap-3 sm:grid-cols-4 text-sm"><div><p className="text-xs text-ink-muted">Available</p><Money value={a.balances.current_available} ccy={a.currency} /></div><div><p className="text-xs text-ink-muted">First presentment</p><Money value={a.balances.cda_first_presentment} ccy={a.currency} /></div><div><p className="text-xs text-ink-muted">Second presentment</p><Money value={a.balances.cda_second_presentment} ccy={a.currency} /></div><div><p className="text-xs text-ink-muted">Funding required</p><Money value={a.balances.cda_funding_requirement} ccy={a.currency} className={Number(a.balances.cda_funding_requirement) > 0 ? "font-semibold text-bad" : ""} /></div></div>
          <p className="mt-2 text-xs text-ink-muted">{a.early_morning_notification.message}</p>
          {a.presented.length > 0 && <details className="mt-2"><summary className="cursor-pointer text-sm">{a.presented.length} items presented</summary><ul className="mt-1 text-sm">{a.presented.map((p: any, i: number) => <li key={i} className="flex justify-between py-0.5"><span>#{p.check_number} · {p.presentment}</span><span><Money value={p.amount} ccy={a.currency} hideCcy /> <span className="text-ink-muted">{p.status}</span></span></li>)}</ul></details>}
        </Card>))}</div>
      <Modal open={!!fund} onClose={() => setFund(null)} title="Fund the account" size="sm" footer={<><button className="btn" onClick={() => setFund(null)}>Cancel</button><button className="btn btn-primary" disabled={!from || draft.isPending} onClick={() => draft.mutate(undefined)}>Create draft transfer</button></>}>
        <p className="mb-3 text-sm">A draft transfer for exactly the funding requirement is created. You review and submit it before the cut-off.</p><AccountPicker label="Fund from" value={from} onChange={setFrom} perm="transfers.internal.initiate" exclude={fund?.id} />
      </Modal>
    </div>
  );
}

export function ReturnedDeposits() {
  useScreen("returned-deposits", "Returned deposits");
  const nav = useNavigate();
  const { id: openId } = useParams();
  const q = useGet<any>("/deposits/returned");
  return (
    <div>
      <PageHeader screenId="returned-deposits" title="Returned deposits" subtitle="Deposit corrections and returned items from the last 90 days." />
      <DataTable columns={[{ key: "posted_date", label: "Date", render: (t: any) => fmtDate(t.posted_date) }, { key: "description", label: "Description" }, { key: "bai_type_code", label: "BAI2" }, { key: "account", label: "Account" }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy={t.currency} dc={t.dc} /> }]}
        rows={q.data?.items} rowKey={(t: any) => t.id} loading={q.isLoading} error={q.error} total={q.data?.total} onRowClick={(t: any) => nav(`/checks/returned/${t.id}`)} columnPicker={false} caption="Returned deposits" emptyTitle="No returned deposits" />
      {openId && <TransactionDrawer id={openId} onClose={() => nav("/checks/returned")} />}
      <div className="sr-only"><Link to="/">home</Link><DateField label="x" value="" onChange={() => undefined} /></div>
    </div>
  );
}
