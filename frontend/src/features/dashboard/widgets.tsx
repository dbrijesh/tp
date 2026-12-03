import clsx from "clsx";
import { Link } from "react-router-dom";
import { Donut, LineArea, Bars } from "@/components/ui/Charts";
import { Money } from "@/components/ui/Money";
import { Badge, StatusBadge } from "@/components/ui/Layout";
import { Markdown } from "@/components/ui/Misc";
import { FactProvider, Segments } from "@/features/ai/Facts";
import { fmtCompact, fmtMoney } from "@/lib/money";
import { fmtDate, fmtTime, timeAgo } from "@/lib/dates";

const num = (v: any) => Number(v ?? 0);
const Row = ({ children, to }: { children: React.ReactNode; to?: string }) => to ? <li><Link to={to} className="flex items-center justify-between gap-3 rounded px-1 py-1.5 text-sm text-ink no-underline hover:bg-surface-alt">{children}</Link></li> : <li className="flex items-center justify-between gap-3 px-1 py-1.5 text-sm">{children}</li>;
const Muted = ({ children }: { children: React.ReactNode }) => <span className="text-xs text-ink-muted">{children}</span>;
const Empty = ({ text }: { text: string }) => <p className="py-6 text-center text-sm text-ink-muted">{text}</p>;

type R = (p: { d: any; s: any }) => JSX.Element;

export const RENDERERS: Record<string, R> = {
  cash_position: ({ d }) => (
    <div className="space-y-2">
      <p className="text-3xl font-semibold tabular-nums">{fmtMoney(d.base_current_available ?? d.base_current_ledger, "USD")}</p>
      <p className="text-xs text-ink-muted">Available across {d.account_count} accounts, in USD</p>
      <div className="grid grid-cols-2 gap-3 pt-2 text-sm">
        <div><p className="text-xs text-ink-muted">Ledger</p><Money value={d.base_current_ledger} ccy="USD" /></div>
        <div><p className="text-xs text-ink-muted">Change since prior close</p><Money value={d.change_since_close} ccy="USD" signed className={num(d.change_since_close) < 0 ? "text-bad" : "text-ok"} /></div>
      </div>
      {d.by_currency && <ul className="mt-2 space-y-0.5">{d.by_currency.slice(0, 4).map((c: any) => <li key={c.currency} className="flex justify-between text-xs"><span>{c.currency}</span><Money value={c.current_available ?? c.current_ledger} ccy={c.currency} hideCcy /></li>)}</ul>}
    </div>
  ),
  balances_by_group: ({ d }) => (d.groups?.length ? <ul className="divide-y divide-line">{d.groups.map((g: any) => <Row key={g.label}><span className="truncate">{g.label} <Muted>{g.count} accounts</Muted></span><Money value={g.base_current_available} ccy="USD" hideCcy /></Row>)}</ul> : <Empty text="No accounts match." />),
  account_list: ({ d }) => (d.items?.length ? <ul className="divide-y divide-line">{d.items.map((a: any) => <Row key={a.id} to={`/accounts/${a.id}`}><span className="truncate">{a.nickname} <Muted>••••{a.last4}</Muted></span><Money value={a.balances?.current_available} ccy={a.currency} /></Row>)}</ul> : <Empty text="No accounts." />),
  intraday_trend: ({ d }) => <LineArea data={(d.points ?? []).map((p: any) => ({ hour: `${p.hour}:00`, Today: p.today === null ? null : num(p.today), "Same day last week": num(p.last_week) }))} x="hour" series={[{ key: "Today", label: "Today" }, { key: "Same day last week", label: "Same day last week", color: "#8aa496" }]} height={190} />,
  balance_history: ({ d }) => <LineArea area data={(d.points ?? []).map((p: any) => ({ date: p.date.slice(5), Ledger: num(p.base_ledger) }))} x="date" series={[{ key: "Ledger", label: "Ledger (USD)" }]} height={190} />,
  cash_forecast: ({ d }) => (d.weeks?.length ? (
    <div className="space-y-2">
      <LineArea data={d.weeks.map((w: any) => ({ week: w.week.slice(5), Closing: num(w.closing) }))} x="week" series={[{ key: "Closing", label: "Projected closing" }]} height={d.commentary ? 150 : 190} />
      {d.commentary?.segments?.length > 0 && <FactProvider facts={d.commentary.facts ?? {}}><p className="text-[13px] text-ink-soft"><Segments segs={d.commentary.segments} /> <Link to="/liquidity/forecast">Open Cash Studio</Link></p></FactProvider>}
    </div>
  ) : <Empty text={d.note ?? "No forecast yet."} />),
  pending_approvals: ({ d }) => (d.items?.length ? <ul className="divide-y divide-line">{d.items.slice(0, 6).map((a: any) => <Row key={a.id} to="/approvals"><span className="truncate">{a.summary}</span><Muted>{a.object_type}</Muted></Row>)}</ul> : <Empty text="Nothing is waiting for you." />),
  payments_in_flight: ({ d }) => (d.items?.length ? <ul className="divide-y divide-line">{d.items.map((i: any) => <Row key={i.status} to={`/payments?status=${i.status}`}><StatusBadge status={i.status} /><span className="tabular-nums">{i.count} <Muted>{fmtCompact(i.base_total ?? 0)}</Muted></span></Row>)}</ul> : <Empty text="No payments in flight." />),
  upcoming_payments: ({ d }) => (
    <ul className="divide-y divide-line">{[...(d.payments ?? []).map((p: any) => <Row key={p.id} to={`/payments/${p.id}`}><span className="truncate">{p.payee} <Muted>{fmtDate(p.value_date)}</Muted></span><Money value={p.amount} ccy={p.currency} /></Row>), ...(d.recurring ?? []).map((r: any) => <Row key={r.id} to="/payments/recurring"><span className="truncate">{r.name}</span><Muted>next {fmtDate(r.next_run_date)}</Muted></Row>)].slice(0, 8)}</ul>
  ),
  pospay_exceptions: ({ d }) => (
    <div><div className="mb-2 flex items-center justify-between"><p className="text-3xl font-semibold">{d.count}</p>{d.cutoff?.open !== undefined && <Badge tone={d.cutoff.open ? "warn" : "bad"}>{d.cutoff.open ? `${d.cutoff.minutes_left ?? ""} min to cut-off` : "Cut-off passed"}</Badge>}</div>
      {d.items?.length ? <ul className="divide-y divide-line">{d.items.slice(0, 4).map((e: any) => <Row key={e.id} to="/positive-pay/exceptions"><span className="truncate">{e.kind === "check" ? `Check ${e.check_number}` : e.originator_name}</span><Money value={e.amount} /></Row>)}</ul> : <Empty text="No exceptions to decide." />}</div>
  ),
  fraud_alerts: ({ d }) => (
    <div className="space-y-2"><div className="flex items-baseline gap-2"><p className="text-3xl font-semibold">{d.held_payments}</p><Muted>payments on hold</Muted></div>
      {d.open_cases?.length ? <ul className="divide-y divide-line">{d.open_cases.slice(0, 4).map((c: any) => <Row key={c.id} to={`/fraud`}><span>{c.number} <Muted>{c.type}</Muted></span><StatusBadge status={c.severity} /></Row>)}</ul> : <Muted>No open cases.</Muted>}</div>
  ),
  recent_alerts: ({ d }) => (d.items?.length ? <ul className="divide-y divide-line">{d.items.map((a: any) => <Row key={a.id} to={a.link ?? "/alerts"}><span className={clsx("truncate", !a.read && "font-semibold")}>{a.title}</span><Muted>{timeAgo(a.created_at)}</Muted></Row>)}</ul> : <Empty text="No alerts." />),
  messages: ({ d }) => <div><div className="flex gap-6"><div><p className="text-3xl font-semibold">{d.unread}</p><Muted>unread messages</Muted></div><div><p className="text-3xl font-semibold">{d.open_requests}</p><Muted>open requests</Muted></div></div>{d.items?.length > 0 && <ul className="mt-3 divide-y divide-line">{d.items.slice(0, 3).map((m: any) => <Row key={m.id} to={`/messages/${m.id}`}><span className="truncate">{m.subject}</span><StatusBadge status={m.status} /></Row>)}</ul>}</div>,
  cda_presentment: ({ d }) => (
    <div className="space-y-2 text-sm"><div className="grid grid-cols-2 gap-2"><div><Muted>First presentment</Muted><p><Money value={d.totals?.cda_first_presentment} ccy="USD" /></p></div><div><Muted>Funding required</Muted><p><Money value={d.totals?.cda_funding_requirement} ccy="USD" className={num(d.totals?.cda_funding_requirement) > 0 ? "font-semibold text-bad" : ""} /></p></div></div>
      <Link to="/checks/cda">Open controlled disbursement</Link></div>
  ),
  loan_summary: ({ d }) => (
    <div className="space-y-2 text-sm"><div className="grid grid-cols-2 gap-2"><div><Muted>Outstanding</Muted><p className="text-lg font-semibold"><Money value={d.outstanding} ccy="USD" hideCcy /></p></div><div><Muted>Available credit</Muted><p className="text-lg font-semibold"><Money value={d.available_credit} ccy="USD" hideCcy /></p></div></div>
      <ul className="divide-y divide-line">{(d.next_payments ?? []).map((n: any) => <Row key={n.id} to={`/credit/loans`}><span className="truncate">{n.name}</span><Muted>{fmtDate(n.due)} · {fmtMoney(n.amount, "USD", { hideCcy: true })}</Muted></Row>)}</ul></div>
  ),
  fx_watchlist: ({ d }) => <ul className="divide-y divide-line">{(d.items ?? []).map((r: any) => <Row key={r.pair} to="/fx"><span className="font-medium">{r.pair}</span><span className="tabular-nums">{Number(r.rate).toFixed(4)} <span className={clsx("text-xs", r.change_pct >= 0 ? "text-ok" : "text-bad")}>{r.change_pct >= 0 ? "▲" : "▼"} {Math.abs(r.change_pct)}%</span></span></Row>)}</ul>,
  cutoff_clock: ({ d }) => <ul className="divide-y divide-line" data-tour-id="cutoff-clock">{(d.items ?? []).map((c: any) => <Row key={c.rail}><span className="truncate">{c.label}</span><Badge tone={c.open ? (c.minutes_left != null && c.minutes_left < 30 ? "warn" : "ok") : "neutral"}>{c.open ? (c.minutes_left != null ? `${c.minutes_left} min left` : "open") : c.business_day === false ? "closed today" : "passed"}</Badge></Row>)}</ul>,
  quick_actions: ({ d }) => <div className="grid grid-cols-2 gap-2">{(d.items ?? []).map((a: any) => <Link key={a.key} to={a.path} className="btn justify-start no-underline">{a.label}</Link>)}</div>,
  bulletins: ({ d }) => (d.items?.length ? <ul className="space-y-3">{d.items.slice(0, 3).map((b: any) => <li key={b.id}><p className="flex items-center gap-2 text-sm font-semibold">{b.title}{b.priority === "important" && <Badge tone="warn">Important</Badge>}</p><div className="text-xs text-ink-soft"><Markdown text={b.body_md} /></div></li>)}</ul> : <Empty text="No bulletins right now." />),
  academy_next: ({ d }) => (d.lesson ? <div className="space-y-2 text-sm"><Muted>{d.completed} of {d.total} lessons done</Muted><div className="h-2 overflow-hidden rounded bg-surface-sunken"><div className="h-full bg-brand-500" style={{ width: `${(100 * d.completed) / Math.max(d.total, 1)}%` }} /></div><p className="font-medium">{d.lesson.title}</p><Muted>{d.lesson.course} · {d.lesson.duration_min} min</Muted><Link className="btn btn-primary btn-sm no-underline" to={`/academy/lessons/${d.lesson.id}`}>Continue</Link></div> : <Empty text="You have finished every lesson." />),
  top_counterparties: ({ d }) => (
    <div className="grid grid-cols-2 gap-3 text-sm">{[["Payments out", d.payments_out], ["Receipts in", d.receipts_in]].map(([t, l]: any) => <div key={t}><p className="mb-1 text-xs font-semibold text-ink-muted">{t}</p><ul className="space-y-1">{(l ?? []).slice(0, 5).map((r: any) => <li key={r.name} className="flex justify-between gap-2"><span className="truncate">{r.name}</span><span className="tabular-nums">{fmtCompact(r.total)}</span></li>)}</ul></div>)}</div>
  ),
  cards_spend: ({ d }) => (
    <div className="space-y-2 text-sm">{(d.programs ?? []).map((p: any) => <div key={p.name}><div className="flex justify-between"><span>{p.name}</span><Muted>{fmtCompact(p.spend_mtd)} of {fmtCompact(p.limit)}</Muted></div><div className="mt-1 h-2 overflow-hidden rounded bg-surface-sunken"><div className="h-full bg-brand-500" style={{ width: `${Math.min(100, (100 * num(p.spend_mtd)) / Math.max(num(p.limit), 1))}%` }} /></div></div>)}
      <Bars data={(d.top_merchants ?? []).map((m: any) => ({ m: m.merchant.slice(0, 10), Spend: num(m.total) }))} x="m" series={[{ key: "Spend", label: "Spend" }]} height={120} /></div>
  ),
};

export function WidgetBody({ type, data, settings }: { type: string; data: any; settings: any }) {
  const R = RENDERERS[type];
  return R ? <R d={data} s={settings} /> : <pre className="text-xs">{JSON.stringify(data, null, 1)}</pre>;
}

export const _unused = { Donut, fmtTime };
