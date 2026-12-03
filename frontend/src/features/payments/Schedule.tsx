import { ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, StatusBadge } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { fmtDate } from "@/lib/dates";
import { useCan } from "@/lib/store";

const FREQ = [["daily_business", "Every business day"], ["weekly", "Weekly"], ["biweekly", "Every two weeks"], ["semimonthly", "Twice a month"], ["monthly_day", "Monthly on the same day"], ["monthly_last_business", "Monthly, last business day"], ["quarterly", "Quarterly"], ["annually", "Yearly"]].map(([value, label]) => ({ value, label }));

export function SeriesList({ kind, screen, title }: { kind: "payment" | "transfer"; screen: string; title: string }) {
  useScreen(screen, title);
  const can = useCan("payments.recurring");
  const list = useGet<{ items: any[] }>("/recurring-series");
  const [creating, setCreating] = useState(false);
  const [prev, setPrev] = useState<{ name: string; dates: string[] } | null>(null);
  const status = useMut((v: { id: string; action: string }) => api.post(`/recurring-series/${v.id}/status`, { action: v.action }), { okMessage: "Updated" });
  const items = (list.data?.items ?? []).filter((s) => (s.kind ?? "payment") === kind);
  return (
    <div>
      <PageHeader screenId={screen} title={title} subtitle="New series and changes to a series go through approval. Each run creates a payment that is approved as usual unless the series allows it to proceed." actions={can && <button className="btn btn-primary" onClick={() => setCreating(true)}>New {kind === "transfer" ? "schedule" : "series"}</button>} />
      <DataTable columns={[{ key: "name", label: "Name", render: (s: any) => <span className="font-medium">{s.name}</span> }, { key: "frequency", label: "Repeats" }, { key: "payment", label: "Amount", align: "right", render: (s: any) => <Money value={s.payment?.amount} ccy={s.payment?.currency ?? "USD"} /> }, { key: "next_run_date", label: "Next run", render: (s: any) => fmtDate(s.next_run_date) }, { key: "status", label: "Status", render: (s: any) => <StatusBadge status={s.status === "active" ? "active" : s.status === "pending_approval" ? "PENDING_APPROVAL" : s.status} /> },
        { key: "a", label: "", render: (s: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => api.get(`/recurring-series/${s.id}/preview`, { count: 8 }).then((r) => setPrev({ name: s.name, dates: r.dates }))}>Preview</button>{can && s.status === "active" && <button className="btn btn-sm" onClick={() => status.mutate({ id: s.id, action: "pause" })}>Pause</button>}{can && s.status === "paused" && <button className="btn btn-sm" onClick={() => status.mutate({ id: s.id, action: "resume" })}>Resume</button>}{can && ["active", "paused"].includes(s.status) && <button className="btn btn-sm" onClick={() => confirm("End this series?") && status.mutate({ id: s.id, action: "end" })}>End</button>}</span> }]}
        rows={items} rowKey={(s: any) => s.id} loading={list.isLoading} error={list.error} columnPicker={false} caption={title} emptyTitle="Nothing scheduled" />
      <Modal open={!!prev} onClose={() => setPrev(null)} title={`Upcoming runs: ${prev?.name}`} size="sm"><ol className="list-decimal space-y-1 pl-5 text-sm">{prev?.dates.map((d) => <li key={d}>{fmtDate(d)}</li>)}</ol></Modal>
      <SeriesDialog open={creating} onClose={() => setCreating(false)} kind={kind} />
    </div>
  );
}

function SeriesDialog({ open, onClose, kind }: { open: boolean; onClose: () => void; kind: "payment" | "transfer" }) {
  const cat = useCatalogues().data;
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [debit, setDebit] = useState("");
  const [credit, setCredit] = useState("");
  const [payee, setPayee] = useState("");
  const [amount, setAmount] = useState("");
  const [freq, setFreq] = useState("monthly_day");
  const [start, setStart] = useState("");
  const [endType, setEndType] = useState("never");
  const [endDate, setEndDate] = useState("");
  const [endCount, setEndCount] = useState("");
  const [lead, setLead] = useState("3");
  const [rule, setRule] = useState("after");
  const nodes = (cat?.payments.tree ?? []).filter((n: any) => !n.view_only && (kind === "transfer" ? n.rail === "book" && n.payment_type === "internal_transfer" && n.payment_subtype === "same_currency" : n.rail !== "book" && n.rail !== "card" && n.rail !== "check"));
  const node = kind === "transfer" ? nodes[0] : nodes.find((n: any) => `${n.rail}|${n.payment_type}|${n.payment_subtype}` === key);
  const m = useMut(() => api.post("/recurring-series", { name, kind, frequency: freq, start, holiday_rule: rule, end_type: endType, end_date: endType === "date" ? endDate : undefined, end_count: endType === "count" ? Number(endCount) : undefined, lead_days: Number(lead),
    payment: { rail: node.rail, payment_type: node.payment_type, payment_subtype: node.payment_subtype, debit_account_id: debit, credit_account_id: credit || undefined, payee_id: payee || undefined, amount, currency: "USD" } }),
    { okMessage: "Saved. It will start after approval.", onOk: onClose });
  return (
    <Modal open={open} onClose={onClose} title={kind === "transfer" ? "New transfer schedule" : "New recurring payment"} size="lg" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!name || !node || !debit || !amount || !start || m.isPending} onClick={() => m.mutate(undefined)}>Save</button></>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} required />
        {kind === "payment" && <SelectField label="Payment type" value={key} placeholder="Choose" onChange={(e) => setKey(e.target.value)} options={nodes.map((n: any) => ({ value: `${n.rail}|${n.payment_type}|${n.payment_subtype}`, label: `${n.type_label} · ${n.subtype_label}` }))} />}
        <AccountPicker label="From account" value={debit} onChange={setDebit} perm={kind === "transfer" ? "transfers.internal.initiate" : `${node?.permission ?? "payments.ach"}.initiate`} required />
        {kind === "transfer" ? <AccountPicker label="To account" value={credit} onChange={setCredit} exclude={debit} required /> : <PayeePicker label="Payee" value={payee} onChange={setPayee} rail={node?.rail} required />}
        <AmountField label="Amount" value={amount} onChange={setAmount} required />
        <SelectField label="Repeats" value={freq} onChange={(e) => setFreq(e.target.value)} options={FREQ} />
        <DateField label="First run" value={start} onChange={setStart} required />
        <SelectField label="If the date is a holiday" value={rule} onChange={(e) => setRule(e.target.value)} options={[{ value: "after", label: "Move to the next business day" }, { value: "before", label: "Move to the previous business day" }]} />
        <SelectField label="Ends" value={endType} onChange={(e) => setEndType(e.target.value)} options={[{ value: "never", label: "Never" }, { value: "date", label: "On a date" }, { value: "count", label: "After a number of runs" }]} />
        {endType === "date" && <DateField label="Last date" value={endDate} onChange={setEndDate} />}{endType === "count" && <TextField label="Number of runs" type="number" min={1} value={endCount} onChange={(e) => setEndCount(e.target.value)} />}
        <TextField label="Create the payment this many days ahead" type="number" min={0} max={30} value={lead} onChange={(e) => setLead(e.target.value)} />
      </div>
    </Modal>
  );
}

export function PaymentCalendar() {
  useScreen("payment-calendar", "Payment calendar");
  const nav = useNavigate();
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [rail, setRail] = useState("ach_credit");
  const [day, setDay] = useState<any>(null);
  const cal = useGet<any>("/payments/calendar", { month, rail });
  const cat = useCatalogues().data;
  const shift = (n: number) => { const [y, m] = month.split("-").map(Number); const d = new Date(Date.UTC(y, m - 1 + n, 1)); setMonth(d.toISOString().slice(0, 7)); setDay(null); };
  const lead = useMemo(() => { const d = cal.data?.days?.[0]; return d ? (d.weekday + 0) % 7 : 0; }, [cal.data]);
  return (
    <div>
      <PageHeader screenId="payment-calendar" title="Payment calendar" subtitle="Business days, holidays and what is scheduled to go out." actions={<SelectField label="" aria-label="Rail" value={rail} onChange={(e) => setRail(e.target.value)} options={(cat?.payments.rails ?? []).map((r: any) => ({ value: r.key, label: r.label }))} />} />
      <div className="mb-2 flex items-center gap-2"><button className="btn btn-sm" aria-label="Previous month" onClick={() => shift(-1)}><ChevronLeft size={14} /></button><h2 className="min-w-[8rem] text-center text-base">{new Date(month + "-01T12:00:00Z").toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" })}</h2><button className="btn btn-sm" aria-label="Next month" onClick={() => shift(1)}><ChevronRight size={14} /></button></div>
      <div className="grid gap-3 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <div className="grid grid-cols-7 gap-1 text-center text-xs font-semibold text-ink-muted" aria-hidden>{["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => <div key={d}>{d}</div>)}</div>
          <ol className="mt-1 grid grid-cols-7 gap-1" aria-label="Days of the month">
            {Array.from({ length: lead }).map((_, i) => <li key={`b${i}`} aria-hidden />)}
            {cal.data?.days.map((d: any) => (
              <li key={d.date}><button onClick={() => setDay(d)} aria-label={`${fmtDate(d.date)}${d.holiday ? ", holiday " + d.holiday : ""}${!d.business_day ? ", not a business day" : ""}, ${d.payments.length} payments`}
                className={`flex h-16 w-full flex-col items-start rounded-lg border p-1 text-left text-xs ${day?.date === d.date ? "border-brand-600 ring-1 ring-brand-600" : "border-line"} ${d.holiday ? "bg-[var(--warn-bg)]" : d.business_day ? "bg-surface" : "bg-surface-sunken text-ink-muted"}`}>
                <span className="font-semibold">{Number(d.date.slice(8))}</span>{d.holiday && <span className="truncate text-[10px]">{d.holiday}</span>}{d.payments.length > 0 && <Badge tone="info">{d.payments.length}</Badge>}</button></li>))}
          </ol>
        </div>
        <div className="space-y-3">
          <Card title={day ? fmtDate(day.date) : "Pick a day"}>
            {!day ? <p className="text-sm text-ink-muted">Choose a day to see what is scheduled.</p> : <>
              {!day.business_day && <Alert tone="warn">{day.holiday ?? "Weekend"}: this is not a business day for this payment type.</Alert>}
              <ul className="mt-2 divide-y divide-line text-sm">{day.payments.map((p: any) => <li key={p.id}><Link to={`/payments/${p.id}`} className="flex justify-between py-1.5"><span>{p.payee ?? p.reference}</span><span className="tabular-nums">{p.amount} {p.currency}</span></Link></li>)}{day.payments.length === 0 && <li className="py-2 text-ink-muted">Nothing scheduled.</li>}</ul>
              <button className="btn btn-sm mt-3" onClick={() => nav(`/payments/new?date=${day.date}`)}>New payment for this date</button></>}
          </Card>
          <Card title="Cut-offs today"><ul className="space-y-1 text-sm">{cal.data?.cutoffs.map((c: any) => <li key={c.rail} className="flex justify-between"><span>{c.rail.replace(/_/g, " ")}</span><Badge tone={c.open ? "ok" : "neutral"}>{c.open ? `${c.minutes_left ?? ""} min` : "passed"}</Badge></li>)}</ul></Card>
        </div>
      </div>
    </div>
  );
}

export const _s = { CheckField };
