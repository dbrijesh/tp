import { Maximize, Minimize } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Badge, Kpi, PageHeader, Skeleton } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { fmtMoney } from "@/lib/money";
import { fmtTime } from "@/lib/dates";
import { onRealtime } from "@/lib/ws";

/** Treasury Monitor (DASH-05): wall-screen view that refreshes when the event bus reports activity. */
export default function Monitor() {
  useScreen("monitor", "Treasury monitor");
  const qc = useQueryClient();
  const root = useRef<HTMLDivElement>(null);
  const [full, setFull] = useState(false);
  const [threshold, setThreshold] = useState(250000);
  const { data, isLoading, dataUpdatedAt } = useGet<any>("/monitor", { large_value: threshold }, { refetchInterval: 30_000 });
  const [live, setLive] = useState(false);
  useEffect(() => onRealtime((t) => { if (["balance.updated", "transaction.posted", "payment.status_changed"].includes(t)) { setLive(true); qc.invalidateQueries({ queryKey: ["/monitor"] }); setTimeout(() => setLive(false), 1500); } }), [qc]);
  useEffect(() => { const h = () => setFull(!!document.fullscreenElement); document.addEventListener("fullscreenchange", h); return () => document.removeEventListener("fullscreenchange", h); }, []);
  if (isLoading || !data) return <Skeleton />;
  const m = data.movements;
  return (
    <div ref={root} className={full ? "min-h-screen bg-surface p-6" : ""}>
      <PageHeader screenId="monitor" title="Treasury monitor" subtitle={`Business date ${data.business_date} · updated ${fmtTime(new Date(dataUpdatedAt).toISOString())}`}
        actions={<>
          <label className="flex items-center gap-2 text-sm">Large value from <select className="input !w-auto !min-h-0 !py-1" value={threshold} onChange={(e) => setThreshold(Number(e.target.value))}>{[100000, 250000, 500000, 1000000].map((n) => <option key={n} value={n}>{fmtMoney(n, "USD", { hideCcy: true })}</option>)}</select></label>
          <Badge tone={live ? "ok" : "neutral"}>{live ? "Live update" : "Live"}</Badge>
          <button className="btn" onClick={() => (document.fullscreenElement ? document.exitFullscreen() : root.current?.requestFullscreen())}>{full ? <Minimize size={14} aria-hidden /> : <Maximize size={14} aria-hidden />} {full ? "Exit full screen" : "Full screen"}</button>
        </>} />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi label="Global available (USD)" value={<Money value={data.cash.base_current_available ?? data.cash.base_current_ledger} ccy="USD" hideCcy />} sub={`${data.cash.account_count ?? data.cash.count} accounts`} />
        <Kpi label="Inflows today" value={<Money value={m.inflow} ccy="USD" hideCcy />} sub={`${m.inflow_count} items`} tone="ok" />
        <Kpi label="Outflows today" value={<Money value={m.outflow} ccy="USD" hideCcy />} sub={`${m.outflow_count} items`} />
        <Kpi label="Net movement" value={<Money value={m.net} ccy="USD" hideCcy signed />} tone={Number(m.net) < 0 ? "bad" : "ok"} />
      </div>
      <div className="mt-3 grid gap-3 lg:grid-cols-3">
        <section className="card lg:col-span-2" aria-label="Large value items"><header className="border-b border-line px-4 py-3"><h2 className="text-sm font-semibold">Large-value items (last 3 days)</h2></header>
          <ul className="max-h-[420px] divide-y divide-line overflow-auto" aria-live="polite">
            {data.large_value.length === 0 && <li className="p-4 text-sm text-ink-muted">No items above the threshold.</li>}
            {data.large_value.map((t: any) => <li key={t.id} className="flex items-center justify-between gap-3 px-4 py-2 text-sm"><span className="min-w-0"><span className="block truncate font-medium">{t.description}</span><span className="text-xs text-ink-muted">{t.account} · {t.counterparty ?? "—"} · {fmtTime(t.at)}</span></span><Money value={t.amount} ccy={t.currency} dc={t.dc} /></li>)}
          </ul></section>
        <div className="space-y-3">
          <section className="card" aria-label="Exceptions"><header className="border-b border-line px-4 py-3"><h2 className="text-sm font-semibold">Exceptions</h2></header>
            <ul className="divide-y divide-line text-sm">{[["Positive pay to decide", data.exceptions.positive_pay_open], ["Payments on hold", data.exceptions.held_payments], ["Waiting for approval", data.exceptions.pending_approvals], ["Overdrawn accounts", data.exceptions.overdrawn_accounts]].map(([l, v]: any) => <li key={l} className="flex justify-between px-4 py-2"><span>{l}</span><span className={`font-semibold tabular-nums ${v > 0 ? "text-warn" : ""}`}>{v}</span></li>)}</ul></section>
          <section className="card" aria-label="Cut-off clocks"><header className="border-b border-line px-4 py-3"><h2 className="text-sm font-semibold">Cut-off clocks</h2></header>
            <ul className="divide-y divide-line text-sm">{(data.cutoffs ?? []).map((c: any) => <li key={c.rail ?? c.label} className="flex justify-between px-4 py-2"><span>{c.label}</span><Badge tone={c.open ? (c.minutes_left < 30 ? "warn" : "ok") : "neutral"}>{c.open ? `${c.minutes_left ?? ""} min` : "passed"}</Badge></li>)}</ul></section>
          <section className="card" aria-label="FX"><header className="border-b border-line px-4 py-3"><h2 className="text-sm font-semibold">FX</h2></header>
            <ul className="divide-y divide-line text-sm">{data.fx.map((r: any) => <li key={r.pair} className="flex justify-between px-4 py-2"><span>{r.pair}</span><span className="tabular-nums">{Number(r.rate).toFixed(4)}</span></li>)}</ul></section>
        </div>
      </div>
    </div>
  );
}
