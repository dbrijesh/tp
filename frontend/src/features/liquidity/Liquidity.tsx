import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Bars, LineArea } from "@/components/ui/Charts";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { fmtDate } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { useCan } from "@/lib/store";

export function CashPosition() {
  useScreen("cash-position", "Cash position");
  const canEdit = useCan("liquidity.forecast.edit");
  const [group, setGroup] = useState("account");
  const q = useGet<any>("/liquidity/cash-position", { group_by: group });
  const [adj, setAdj] = useState<any>(null);
  const [f, setF] = useState({ label: "", amount: "" });
  const add = useMut(() => api.post("/liquidity/adjustments", { account_id: adj.account_id, label: f.label, amount: f.amount }), { okMessage: "Adjustment added", onOk: () => { setAdj(null); setF({ label: "", amount: "" }); } });
  const del = useMut((id: string) => api.del(`/liquidity/adjustments/${id}`), { okMessage: "Adjustment removed" });
  const d = q.data;
  const n = (v: any) => Number(v ?? 0);
  return (
    <div>
      <PageHeader screenId="cash-position" title="Cash position" subtitle={d ? `Projected closing for ${fmtDate(d.as_of)}: opening + expected receipts − expected disbursements + your adjustments.` : undefined} actions={<SelectField label="" aria-label="Group by" value={group} onChange={(e) => setGroup(e.target.value)} options={[{ value: "account", label: "By account" }, { value: "entity", label: "By legal entity" }, { value: "currency", label: "By currency" }, { value: "bank", label: "By bank" }]} />} />
      {q.isLoading ? <Skeleton rows={6} /> : d && (
        <>
          <div className="mb-3 grid gap-3 sm:grid-cols-4"><Kpi label="Opening available" value={<Money value={d.total_usd.opening_available} ccy="USD" hideCcy />} sub="USD" /><Kpi label="Expected receipts" value={<Money value={d.total_usd.expected_receipts} ccy="USD" hideCcy />} tone="ok" /><Kpi label="Expected disbursements" value={<Money value={d.total_usd.expected_disbursements} ccy="USD" hideCcy />} /><Kpi label="Projected closing" value={<Money value={d.total_usd.projected_closing} ccy="USD" hideCcy />} /></div>
          {d.group_by !== "account" && d.note && <p className="mb-2 text-xs text-ink-muted">{d.note}</p>}
          <DataTable columns={[{ key: "label", label: group === "account" ? "Account" : group, render: (g: any) => <span className="font-medium">{g.label}</span> }, { key: "currency", label: "Ccy" }, { key: "opening_available", label: "Opening", align: "right", render: (g: any) => <Money value={g.opening_available} ccy={g.currency} hideCcy /> }, { key: "expected_receipts", label: "Receipts", align: "right", render: (g: any) => <Money value={g.expected_receipts} ccy={g.currency} hideCcy /> }, { key: "expected_disbursements", label: "Disbursements", align: "right", render: (g: any) => <Money value={g.expected_disbursements} ccy={g.currency} hideCcy /> },
            { key: "manual_adjustments", label: "Adjustments", align: "right", render: (g: any) => <Money value={g.manual_adjustments} ccy={g.currency} hideCcy /> }, { key: "projected_closing", label: "Projected closing", align: "right", render: (g: any) => <Money value={g.projected_closing} ccy={g.currency} hideCcy className="font-semibold" /> }, { key: "target_balance", label: "Target", align: "right", render: (g: any) => (g.has_target ? <Money value={g.target_balance} ccy={g.currency} hideCcy /> : "—") },
            { key: "surplus_deficit", label: "Surplus / deficit", align: "right", render: (g: any) => (g.surplus_deficit == null ? "—" : <Money value={g.surplus_deficit} ccy={g.currency} hideCcy signed className={n(g.surplus_deficit) < 0 ? "text-bad" : "text-ok"} />) },
            { key: "a", label: "", render: (g: any) => canEdit && group === "account" && <button className="btn btn-sm" onClick={() => setAdj(g.rows[0])}>Adjust</button> }]}
            rows={d.groups} rowKey={(g: any) => g.key} columnPicker={false} caption="Cash position" emptyTitle="No accounts" />
          {group === "account" && d.groups.some((g: any) => g.rows[0].adjustments.length) && <Card title="Your adjustments today" className="mt-3"><ul className="divide-y divide-line text-sm">{d.groups.flatMap((g: any) => g.rows[0].adjustments.map((a: any) => <li key={a.id} className="flex items-center justify-between py-1.5"><span>{g.label}: {a.label}</span><span className="flex items-center gap-2"><Money value={a.amount} ccy={g.currency} hideCcy signed />{canEdit && <button className="btn btn-sm" onClick={() => del.mutate(a.id)}>Remove</button>}</span></li>))}</ul></Card>}
        </>)}
      <Modal open={!!adj} onClose={() => setAdj(null)} title={`Adjust ${adj?.account}`} size="sm" footer={<><button className="btn" onClick={() => setAdj(null)}>Cancel</button><button className="btn btn-primary" disabled={f.label.length < 2 || !f.amount || add.isPending} onClick={() => add.mutate(undefined)}>Add</button></>}>
        <div className="space-y-3"><TextField label="What is it?" value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="Expected customer wire" /><AmountField label="Amount (use minus for an outflow)" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} allowNegative /></div>
      </Modal>
    </div>
  );
}

export function Sweeps({ concentration }: { concentration?: boolean }) {
  useScreen(concentration ? "concentration" : "sweeps", concentration ? "Cash concentration structures" : "Sweeps");
  const canEdit = useCan("liquidity.sweeps.edit");
  const q = useGet<any>("/liquidity/sweeps/structures");
  const hist = useGet<any>(concentration ? null : "/liquidity/sweeps/history", { limit: 100 });
  const [edit, setEdit] = useState<any>(null);
  const [adding, setAdding] = useState<any>(null);
  const run = useMut(() => api.post("/liquidity/sweeps/run"), { okMessage: "Sweeps ran" });
  const patch = useMut(() => api.patch(`/liquidity/sweeps/rules/${edit.rule_id}`, { target: edit.target || undefined, threshold: edit.threshold || undefined, direction: edit.direction, active: edit.active }), { okMessage: "Rule saved", onOk: () => setEdit(null) });
  const del = useMut((id: string) => api.del(`/liquidity/sweeps/rules/${id}`), { okMessage: "Rule removed", onOk: () => setEdit(null) });
  const create = useMut(() => api.post("/liquidity/sweeps/rules", adding), { okMessage: "Rule added", onOk: () => setAdding(null) });
  return (
    <div>
      <PageHeader screenId={concentration ? "concentration" : "sweeps"} title={concentration ? "Cash concentration structures" : "Sweeps"} subtitle="Rules that move cash between accounts at the end of the day." actions={!concentration && canEdit && <button className="btn" onClick={() => run.mutate(undefined)} disabled={run.isPending}>Run sweeps now</button>} />
      {q.isLoading ? <Skeleton /> : (q.data.items.length === 0 ? <EmptyState title="No sweep structures" /> : (
        <div className="grid gap-3 lg:grid-cols-2">{q.data.items.map((s: any) => (
          <Card key={s.id} title={`${s.name}`} actions={<Badge tone="info">{s.type}</Badge>}>
            {s.master && <p className="mb-2 flex justify-between text-sm font-semibold"><span>Master: {s.master.name}</span><Money value={s.master.available} ccy={s.master.currency} /></p>}
            <ul className="space-y-2">{s.links.map((l: any) => (
              <li key={l.rule_id} className="flex items-center gap-2 rounded-lg border border-line p-2 text-sm"><span className="text-ink-muted" aria-hidden>{l.direction === "to_master" ? "↑" : l.direction === "from_master" ? "↓" : "↕"}</span>
                <span className="min-w-0 flex-1"><span className="block truncate font-medium">{l.sub.name}</span><span className="block text-xs text-ink-muted">{l.type}{l.target ? ` · target ${fmtMoney(l.target, l.sub.currency, { hideCcy: true })}` : ""}{l.threshold ? ` · threshold ${fmtMoney(l.threshold, l.sub.currency, { hideCcy: true })}` : ""} · {l.schedule}{l.active ? "" : " · paused"}</span></span>
                <Money value={l.sub.available} ccy={l.sub.currency} hideCcy />{canEdit && <button className="btn btn-sm" onClick={() => setEdit({ rule_id: l.rule_id, target: l.target ?? "", threshold: l.threshold ?? "", direction: l.direction, active: l.active, name: l.sub.name })}>Edit</button>}</li>))}</ul>
            {canEdit && s.master && <button className="btn btn-sm mt-3" onClick={() => setAdding({ master_account_id: s.master.account_id, sub_account_id: "", type: "target", direction: "to_master", structure_id: s.id, schedule: "daily", target: "", threshold: "" })}>Add a sub-account</button>}
          </Card>))}</div>))}
      {!concentration && <><h2 className="mb-2 mt-6">Recent sweep movements</h2><DataTable columns={[{ key: "business_date", label: "Date", render: (h: any) => fmtDate(h.business_date) }, { key: "from", label: "From" }, { key: "to", label: "To" }, { key: "amount", label: "Amount", align: "right", render: (h: any) => <Money value={h.amount} ccy={h.currency ?? "USD"} hideCcy /> }, { key: "status", label: "Status", render: (h: any) => <StatusBadge status={h.status ?? "done"} /> }]} rows={hist.data?.items} rowKey={(h: any) => h.id} loading={hist.isLoading} columnPicker={false} caption="Sweep history" emptyTitle="No sweeps yet" /></>}
      <Modal open={!!edit} onClose={() => setEdit(null)} title={`Edit rule: ${edit?.name}`} size="sm" footer={<><button className="btn btn-danger mr-auto" onClick={() => confirm("Remove this rule?") && del.mutate(edit.rule_id)}>Remove</button><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" onClick={() => patch.mutate(undefined)}>Save</button></>}>
        {edit && <div className="space-y-3"><AmountField label="Target balance" value={edit.target} onChange={(v) => setEdit({ ...edit, target: v })} /><AmountField label="Threshold" value={edit.threshold} onChange={(v) => setEdit({ ...edit, threshold: v })} /><SelectField label="Direction" value={edit.direction} onChange={(e) => setEdit({ ...edit, direction: e.target.value })} options={(q.data?.directions ?? []).map((d: string) => ({ value: d, label: d.replace(/_/g, " ") }))} /><CheckField label="Active" checked={edit.active} onChange={(v) => setEdit({ ...edit, active: v })} /></div>}
      </Modal>
      <Modal open={!!adding} onClose={() => setAdding(null)} title="Add a sub-account" size="sm" footer={<><button className="btn" onClick={() => setAdding(null)}>Cancel</button><button className="btn btn-primary" disabled={!adding?.sub_account_id} onClick={() => create.mutate(undefined)}>Add</button></>}>
        {adding && <div className="space-y-3"><AccountPicker label="Sub-account" value={adding.sub_account_id} onChange={(id) => setAdding({ ...adding, sub_account_id: id })} exclude={adding.master_account_id} /><SelectField label="Rule type" value={adding.type} onChange={(e) => setAdding({ ...adding, type: e.target.value })} options={q.data.types} /><SelectField label="Direction" value={adding.direction} onChange={(e) => setAdding({ ...adding, direction: e.target.value })} options={q.data.directions} /><AmountField label="Target balance" value={adding.target ?? ""} onChange={(v) => setAdding({ ...adding, target: v })} /></div>}
      </Modal>
    </div>
  );
}

export function NotionalPool() {
  useScreen("notional-pool", "Notional pooling");
  const q = useGet<any>("/liquidity/notional-pool");
  const d = q.data;
  return (
    <div>
      <PageHeader screenId="notional-pool" title="Notional pooling" subtitle="A read-only view of the pool across currencies." />
      {q.isLoading ? <Skeleton /> : d && <>
        <div className="mb-3 grid gap-3 sm:grid-cols-4"><Kpi label="Net position (USD)" value={<Money value={d.net_position} ccy="USD" hideCcy />} /><Kpi label="Positive balances" value={<Money value={d.gross_positive} ccy="USD" hideCcy />} /><Kpi label="Negative balances" value={<Money value={d.gross_negative} ccy="USD" hideCcy />} /><Kpi label="Estimated benefit a year" value={<Money value={d.optimisation_estimate_annual} ccy="USD" hideCcy />} tone="ok" /></div>
        <Alert tone="info" title="How the estimate works">Interest on each account on its own is {fmtMoney(d.interest_standalone_daily, "USD")} a day. Interest on the pooled net is {fmtMoney(d.interest_pooled_daily, "USD")} a day (credit {d.credit_rate}, debit {d.debit_rate}). {d.note}</Alert>
        <div className="mt-3"><DataTable columns={[{ key: "account", label: "Account" }, { key: "currency", label: "Ccy" }, { key: "ledger", label: "Ledger", align: "right", render: (a: any) => <Money value={a.ledger} ccy={a.currency} hideCcy /> }, { key: "usd", label: "In USD", align: "right", render: (a: any) => <Money value={a.usd} ccy="USD" hideCcy /> }]} rows={d.accounts.map((a: any, i: number) => ({ ...a, _k: i }))} rowKey={(a: any) => String(a._k)} columnPicker={false} caption="Pool accounts" /></div></>}
    </div>
  );
}

export function Forecast() {
  useScreen("forecast", "Cash forecast");
  const canEdit = useCan("liquidity.forecast.edit");
  const cat = useCatalogues().data;
  const [ccy, setCcy] = useState("USD");
  const [entity, setEntity] = useState("");
  const [delay, setDelay] = useState<string[]>([]);
  const [days, setDays] = useState("14");
  const [scenario, setScenario] = useState("base");
  const accts = useGet<any>("/accounts/picker", { limit: 200 });
  const entities = [...new Map<string, string>((accts.data?.items ?? []).map((a: any) => [a.legal_entity_id, a.legal_entity])).entries()];
  const pays = useGet<any>("/payments/search", undefined, { enabled: false });
  void pays;
  const upcoming = useQuery({ queryKey: ["fc-pay"], queryFn: () => api.post<any>("/payments/search", { tab: "scheduled", limit: 30 }) });
  const fc = useQuery({ queryKey: ["forecast", ccy, entity, delay, days, scenario], queryFn: () => api.post<any>("/liquidity/forecast", { currency: ccy, entity_id: entity || undefined, delay_payment_ids: delay, delay_days: Number(days), scenario }), retry: false });
  const entries = useGet<any>("/liquidity/forecast/entries");
  const [e, setE] = useState({ date: "", category: "", amount: "", description: "" });
  const add = useMut(() => api.post("/liquidity/forecast/entries", { ...e, currency: ccy, entity_id: entity || undefined, scenario }), { okMessage: "Entry added", onOk: () => { setE({ date: "", category: "", amount: "", description: "" }); fc.refetch(); } });
  const del = useMut((id: string) => api.del(`/liquidity/forecast/entries/${id}`), { onOk: () => fc.refetch() });
  const d = fc.data;
  useEffect(() => undefined, []);
  return (
    <div>
      <PageHeader screenId="forecast" title="Cash forecast" subtitle="Thirteen weeks ahead, from history, scheduled payments and what you add yourself." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-4"><SelectField label="Currency" value={ccy} onChange={(e) => setCcy(e.target.value)} options={cat?.misc.currencies ?? ["USD"]} /><SelectField label="Legal entity" value={entity} placeholder="All entities" onChange={(e) => setEntity(e.target.value)} options={entities.map(([value, label]) => ({ value, label }))} /><SelectField label="Scenario" value={scenario} onChange={(e) => setScenario(e.target.value)} options={[{ value: "base", label: "Base" }, { value: "downside", label: "Downside" }, { value: "upside", label: "Upside" }]} /></div>
      {fc.isLoading ? <Skeleton rows={6} /> : fc.error ? <Alert tone="warn" title="No forecast for this selection">{(fc.error as any).message}</Alert> : d && (
        <>
          <div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Opening balance" value={<Money value={d.opening} ccy={d.currency} hideCcy />} /><Kpi label="Lowest point" value={<Money value={d.lowest.closing} ccy={d.currency} hideCcy />} sub={`week of ${fmtDate(d.lowest.week)}`} tone={Number(d.lowest.closing) < 0 ? "bad" : undefined} /><Kpi label="Method" value={<span className="text-sm font-medium">{d.model}</span>} sub={`${d.history_weeks} weeks of history`} /></div>
          <Card title="Projected closing balance" className="mb-3"><LineArea area data={d.weeks.map((w: any) => ({ week: w.week.slice(5), Closing: Number(w.closing) }))} x="week" series={[{ key: "Closing", label: "Projected closing" }]} height={260} /></Card>
          <DataTable columns={[{ key: "week", label: "Week of", render: (w: any) => fmtDate(w.week) }, { key: "baseline", label: "Baseline", align: "right", render: (w: any) => <Money value={w.baseline} ccy={d.currency} hideCcy signed /> }, { key: "scheduled", label: "Scheduled", align: "right", render: (w: any) => <Money value={w.scheduled} ccy={d.currency} hideCcy signed /> }, { key: "recurring", label: "Recurring", align: "right", render: (w: any) => <Money value={w.recurring} ccy={d.currency} hideCcy signed /> }, { key: "manual", label: "Manual", align: "right", render: (w: any) => <Money value={w.manual} ccy={d.currency} hideCcy signed /> }, { key: "closing", label: "Closing", align: "right", render: (w: any) => <Money value={w.closing} ccy={d.currency} hideCcy className="font-semibold" /> }]} rows={d.weeks} rowKey={(w: any) => w.week} columnPicker={false} caption="Weekly forecast" />
          {d.variance && <Card title={`How accurate was it? (mean error ${d.variance.mape_pct}%)`} className="mt-3"><Bars data={d.variance.weeks.map((w: string, i: number) => ({ w: w.slice(5), Forecast: d.variance.forecast[i], Actual: d.variance.actual[i] }))} x="w" series={[{ key: "Forecast", label: "Forecast" }, { key: "Actual", label: "Actual", color: "#9b6b1e" }]} height={220} /></Card>}
        </>)}
      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <Card title="Try a scenario: delay payments"><p className="mb-2 text-sm text-ink-soft">Pick scheduled payments to delay and see the effect above.</p><div className="mb-2 w-40"><TextField label="Delay by (days)" type="number" min={1} max={90} value={days} onChange={(e) => setDays(e.target.value)} /></div>
          <ul className="max-h-48 space-y-1 overflow-auto text-sm">{(upcoming.data?.items ?? []).filter((p: any) => p.currency === ccy).map((p: any) => <li key={p.id}><CheckField label={`${p.payee_name} · ${fmtMoney(p.amount, p.currency)} · ${fmtDate(p.value_date)}`} checked={delay.includes(p.id)} onChange={(v) => setDelay(v ? [...delay, p.id] : delay.filter((x) => x !== p.id))} /></li>)}{upcoming.data?.items?.length === 0 && <li className="text-ink-muted">No scheduled payments.</li>}</ul>{d?.shifted?.length > 0 && <p className="mt-2 text-xs text-ink-muted">{d.shifted.length} payment(s) moved in this view.</p>}</Card>
        <Card title="Manual entries">{canEdit && <div className="mb-3 grid gap-2 sm:grid-cols-4"><DateField label="Date" value={e.date} onChange={(v) => setE({ ...e, date: v })} /><TextField label="Category" value={e.category} onChange={(ev) => setE({ ...e, category: ev.target.value })} /><AmountField label="Amount" value={e.amount} onChange={(v) => setE({ ...e, amount: v })} allowNegative /><button className="btn btn-primary mt-6" disabled={!e.date || e.category.length < 2 || !e.amount || add.isPending} onClick={() => add.mutate(undefined)}>Add</button></div>}
          <ul className="divide-y divide-line text-sm">{(entries.data?.items ?? []).map((x: any) => <li key={x.id} className="flex items-center justify-between py-1.5"><span>{fmtDate(x.date)} · {x.category}</span><span className="flex items-center gap-2"><Money value={x.amount} ccy={x.currency} hideCcy signed />{canEdit && <button className="btn btn-sm" onClick={() => del.mutate(x.id)}>×</button>}</span></li>)}{entries.data?.items.length === 0 && <li className="py-2 text-ink-muted">None yet.</li>}</ul></Card>
      </div>
    </div>
  );
}

export function Investments() {
  useScreen("investments", "Investment sweeps");
  const q = useGet<any>("/liquidity/investments");
  return (
    <div>
      <PageHeader screenId="investments" title="Investment sweeps" subtitle="Money market and investment accounts: balance, yield and movements." />
      {q.isLoading ? <Skeleton /> : q.data.items.length === 0 ? <EmptyState title="No investment accounts" /> : <div className="space-y-3">{q.data.items.map((a: any) => (
        <Card key={a.account_id} title={a.name} actions={<Badge tone="ok">Yield {a.yield_pct}%</Badge>}><div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Balance" value={<Money value={a.balance} ccy={a.currency} />} /><Kpi label="Interest accrued" value={<Money value={a.interest_accrued} ccy={a.currency} />} /></div>
          <DataTable columns={[{ key: "date", label: "Date", render: (h: any) => fmtDate(h.date) }, { key: "type", label: "Type" }, { key: "description", label: "Description" }, { key: "amount", label: "Amount", align: "right", render: (h: any) => <Money value={h.amount} ccy={a.currency} hideCcy /> }]} rows={a.history} rowKey={(h: any) => h.date + h.amount + h.type + h.description} columnPicker={false} caption="Purchases and redemptions" emptyTitle="No movements" /></Card>))}</div>}
    </div>
  );
}

export function Fx() {
  useScreen("fx", "FX");
  const canQuote = useCan("fx.quote");
  const canBook = useCan("fx.book");
  const cat = useCatalogues().data;
  const rates = useGet<any>("/fx/rates", undefined, { refetchInterval: 20_000 });
  const deals = useGet<any>("/fx/deals");
  const exp = useGet<any>("/fx/exposure");
  const [tab, setTab] = useState("rates");
  const [f, setF] = useState({ buy: "EUR", sell: "USD", amount: "", side: "buy", tenor: "SPOT" });
  const [quote, setQuote] = useState<any>(null);
  const [secs, setSecs] = useState(0);
  useEffect(() => { if (!quote) return; const t = setInterval(() => setSecs(Math.max(0, Math.floor((new Date(quote.expires_at).getTime() - Date.now()) / 1000))), 500); return () => clearInterval(t); }, [quote]);
  const get = useMut(() => api.post("/fx/quotes", { buy_currency: f.buy, sell_currency: f.sell, amount: f.amount, side: f.side, tenor: f.tenor }), { onOk: setQuote, invalidate: [] });
  const book = useMut(() => api.post("/fx/deals", { quote_id: quote.id }), { okMessage: "Deal booked", onOk: () => setQuote(null) });
  const ccys: string[] = cat?.misc.currencies ?? ["USD", "EUR"];
  return (
    <div>
      <PageHeader screenId="fx" title="FX" subtitle="Indicative rates are not tradeable. Request a quote to get a firm rate for 30 seconds." />
      <Tabs tabs={[{ key: "rates", label: "Rates and quote" }, { key: "deals", label: "Deals and forwards" }, { key: "exposure", label: "Exposure" }]} value={tab} onChange={setTab} />
      {tab === "rates" && (
        <div className="grid gap-3 lg:grid-cols-2">
          <Card title="Indicative rates" pad={false}><ul className="divide-y divide-line">{(rates.data?.items ?? []).map((r: any) => <li key={r.pair} className="flex justify-between px-4 py-2 text-sm"><span className="font-medium">{r.pair}</span><span className="tabular-nums">{Number(r.rate).toFixed(4)} <span className={r.change_pct >= 0 ? "text-ok" : "text-bad"}>{r.change_pct >= 0 ? "▲" : "▼"} {Math.abs(r.change_pct)}%</span></span></li>)}</ul></Card>
          <Card title="Request a quote">{!canQuote ? <p className="text-sm text-ink-muted">You do not have permission to request quotes.</p> : <>
            <div className="grid gap-3 sm:grid-cols-2"><SelectField label="Buy" value={f.buy} onChange={(e) => setF({ ...f, buy: e.target.value })} options={ccys} /><SelectField label="Sell" value={f.sell} onChange={(e) => setF({ ...f, sell: e.target.value })} options={ccys} /><AmountField label="Amount" value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /><SelectField label="Amount is" value={f.side} onChange={(e) => setF({ ...f, side: e.target.value })} options={[{ value: "buy", label: "The amount to buy" }, { value: "sell", label: "The amount to sell" }]} /><SelectField label="Tenor" value={f.tenor} onChange={(e) => setF({ ...f, tenor: e.target.value })} options={["SPOT", "1W", "1M", "3M", "6M", "12M"]} /></div>
            <button className="btn btn-primary mt-3" disabled={!f.amount || f.buy === f.sell || get.isPending} onClick={() => get.mutate(undefined)}>Get quote</button>
            {quote && <div className="mt-3 rounded-lg border border-line bg-surface-alt p-3 text-sm"><p>Buy <strong>{fmtMoney(quote.buy_amount, quote.buy_currency)}</strong> and sell <strong>{fmtMoney(quote.sell_amount, quote.sell_currency)}</strong></p><p>Rate {Number(quote.rate).toFixed(4)} (mid {Number(quote.mid_rate).toFixed(4)}, spread {quote.spread_bps} bps) · value {fmtDate(quote.value_date)}</p><p className={secs > 0 ? "" : "text-bad"} role="timer">{secs > 0 ? `Valid for ${secs} seconds` : "This quote expired. Get a new one."}</p>{canBook && <button className="btn btn-primary mt-2" disabled={secs === 0 || book.isPending} onClick={() => book.mutate(undefined)}>Book this deal</button>}</div>}</>}</Card>
        </div>)}
      {tab === "deals" && <DataTable columns={[{ key: "deal_reference", label: "Deal" }, { key: "pair", label: "Pair" }, { key: "buy_amount", label: "Bought", align: "right", render: (d: any) => <Money value={d.buy_amount} ccy={d.buy_currency} /> }, { key: "sell_amount", label: "Sold", align: "right", render: (d: any) => <Money value={d.sell_amount} ccy={d.sell_currency} /> }, { key: "rate", label: "Rate", render: (d: any) => Number(d.rate).toFixed(4) }, { key: "value_date", label: "Value date", render: (d: any) => fmtDate(d.value_date) }, { key: "forward", label: "Type", render: (d: any) => (d.forward ? <Badge tone="info">Forward {d.tenor}</Badge> : "Spot") }, { key: "remaining", label: "Remaining", align: "right", render: (d: any) => <Money value={d.remaining} ccy={d.buy_currency} hideCcy /> }, { key: "status", label: "Status", render: (d: any) => <StatusBadge status={d.status} /> }]} rows={deals.data?.items} rowKey={(d: any) => d.id} loading={deals.isLoading} columnPicker={false} caption="FX deals" emptyTitle="No deals" />}
      {tab === "exposure" && <DataTable columns={[{ key: "currency", label: "Currency" }, { key: "count", label: "Accounts", align: "right" }, { key: "current_ledger", label: "Ledger balance", align: "right", render: (e: any) => <Money value={e.current_ledger} ccy={e.currency} hideCcy /> }, { key: "forward_position", label: "Forwards", align: "right", render: (e: any) => <Money value={e.forward_position} ccy={e.currency} hideCcy signed /> }, { key: "net_after_forwards", label: "Net after forwards", align: "right", render: (e: any) => <Money value={e.net_after_forwards} ccy={e.currency} hideCcy className="font-semibold" /> }, { key: "base_current_ledger", label: "In USD", align: "right", render: (e: any) => <Money value={e.base_current_ledger} ccy="USD" hideCcy /> }]} rows={exp.data?.exposures} rowKey={(e: any) => e.currency} loading={exp.isLoading} columnPicker={false} caption="Exposure by currency" emptyTitle="No foreign-currency balances" />}
    </div>
  );
}
