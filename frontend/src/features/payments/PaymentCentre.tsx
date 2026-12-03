import { Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useCatalogues, useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Bars } from "@/components/ui/Charts";
import { DataTable, type Col } from "@/components/ui/DataTable";
import { type DateSpec } from "@/components/ui/DateRange";
import { FilterPanel } from "@/components/ui/FilterPanel";
import { TextField } from "@/components/ui/Form";
import { Badge, Card, EmptyState, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { SavedSearches } from "@/features/transactions/Transactions";
import { fmtMoney } from "@/lib/money";
import { fmtDate } from "@/lib/dates";
import { useCan } from "@/lib/store";

const GROUP: Record<string, string> = { by_status: "status", by_value_date: "value_date", by_account: "debit_account", by_payee: "payee" };

export default function PaymentCentre({ history }: { history?: boolean }) {
  useScreen(history ? "payment-history" : "payment-centre", history ? "Payment history" : "Payment centre");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? (history ? "completed" : "all");
  const view = sp.get("view") ?? "list";
  const [filters, setFilters] = useState<Record<string, any>>(() => (sp.get("status") ? { statuses: [sp.get("status")] } : {}));
  const [date, setDate] = useState<DateSpec>({} as any);
  const [q, setQ] = useState("");
  const [saveOpen, setSaveOpen] = useState(false);
  const canInit = useCan("payments.view");
  const counts = useGet<any>("/payments/tab-counts");
  const eff = useMemo(() => ({ ...filters, ...(Object.values(date).some(Boolean) ? { date } : {}), ...(q ? (/^pay-/i.test(q.trim()) ? { reference: q.trim().toUpperCase() } : { payee: q.trim() }) : {}) }), [filters, date, q]);
  const tabKey = history ? (["completed", "rejected_returned", "all"].includes(tab) ? tab : "completed") : tab;
  const listView = view === "list";
  const list = useInfiniteQuery({ queryKey: ["pay-list", eff, tabKey], enabled: listView, initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.post<any>("/payments/search", { filters: eff, tab: tabKey, limit: 100, cursor: pageParam, with_total: true }), getNextPageParam: (l) => l.next_cursor ?? undefined });
  const gb = GROUP[view] ?? (view === "by_rail" ? "tree" : ["approval_queue", "cutoff", "charts"].includes(view) ? view : undefined);
  const tot = useQuery({ queryKey: ["pay-totals", eff, tabKey, gb], queryFn: () => api.post<any>("/payments/totals", { filters: eff, tab: tabKey, group_by: gb }), placeholderData: (p: any) => p });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const cols: Col<any>[] = [
    { key: "reference", label: "Reference", render: (p) => <span className="font-medium">{p.reference}</span> },
    { key: "type", label: "Type", render: (p) => <span>{p.type_label}<span className="block text-xs text-ink-muted">{p.subtype_label}{p.sec_code ? ` · ${p.sec_code}` : ""}</span></span> },
    { key: "payee_name", label: "Payee" },
    { key: "amount", label: "Amount", align: "right", render: (p) => <Money value={p.amount} ccy={p.currency} /> },
    { key: "value_date", label: "Value date", render: (p) => fmtDate(p.value_date) },
    { key: "status", label: "Status", render: (p) => <span className="flex flex-col items-start gap-0.5"><StatusBadge status={p.status} />{p.status === "PENDING_APPROVAL" && <span className="text-xs text-ink-muted">{p.approvals} approvals</span>}{p.format_error?.[0] && <span className="text-xs text-bad">{p.format_error[0].message ?? String(p.format_error[0])}</span>}{!p.format_error?.[0] && p.status_reason && p.status !== "ON_HOLD" && <span className="max-w-[28ch] text-xs text-ink-muted" title={p.status_reason}>{p.status_reason}</span>}</span> },
    { key: "created_by_name", label: "Created by", defaultHidden: true }, { key: "debit_account", label: "Debit account", defaultHidden: true, render: (p) => p.debit_account_id?.slice(-6) },
    { key: "customer_reference", label: "Customer ref", defaultHidden: true }, { key: "risk", label: "Risk", defaultHidden: true, render: (p) => (p.risk_band ? <Badge tone={p.risk_band === "low" ? "ok" : p.risk_band === "medium" ? "warn" : "bad"}>{p.risk_band}</Badge> : null) },
    { key: "actions", label: "", render: (p) => <span className="flex gap-1">{p.actions?.includes("approve") && <Link className="btn btn-sm btn-primary no-underline" to={`/payments/${p.id}`} onClick={(e) => e.stopPropagation()}>Review</Link>}{p.actions?.includes("release") && <Link className="btn btn-sm no-underline" to={`/payments/${p.id}`} onClick={(e) => e.stopPropagation()}>Release</Link>}{p.actions?.includes("edit") && p.status === "DRAFT" && <Link className="btn btn-sm no-underline" to={`/payments/new?edit=${p.id}`} onClick={(e) => e.stopPropagation()}>Edit</Link>}</span> },
  ];
  const t = tot.data;
  const tabs = (cat?.payments.tabs ?? []).filter((x: any) => !history || ["completed", "rejected_returned", "all"].includes(x.key));
  return (
    <div>
      <PageHeader screenId={history ? "payment-history" : "payment-centre"} title={history ? "Payment history" : "Payment centre"} subtitle={t ? `${t.count.toLocaleString()} payments · ${fmtMoney(t.base_total, "USD", { hideCcy: true })} USD · fees ${fmtMoney(t.fee_total, "USD", { hideCcy: true })}` : undefined}
        actions={<><button className="btn" onClick={() => setSaveOpen(true)}>Save search</button>{canInit && <Link to="/payments/new" className="btn btn-primary no-underline"><Plus size={14} aria-hidden /> New payment</Link>}</>} />
      <div data-tour-id="payment-tabs"><Tabs tabs={tabs.map((x: any) => ({ key: x.key, label: x.label }))} value={tabKey} onChange={(k) => setSp({ tab: k, view })} counts={counts.data} /></div>
      <SavedSearches screen="payments" current={eff} open={saveOpen} onClose={() => setSaveOpen(false)} onApply={(f) => { const { q: qq, date: d, ...rest } = f; setFilters(rest); setDate(d ?? {}); setQ(qq ?? ""); }} />
      <FilterPanel groups={cat?.payments.filters ?? []} value={filters} onChange={setFilters} date={date} onDate={setDate} dateDomain="payments"
        extra={<><div className="w-64"><TextField label="Search" placeholder="Payment reference (PAY-…) or payee name" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          <div className="w-56"><label className="label" htmlFor="pay-view">View</label><select id="pay-view" className="input" value={view} onChange={(e) => setSp({ tab: tabKey, view: e.target.value })}>{(cat?.payments.views ?? []).map((v: any) => <option key={v.key} value={v.key}>{v.label}</option>)}</select></div></>} />
      {listView && <DataTable columns={cols} rows={items} rowKey={(p) => p.id} loading={list.isLoading} error={list.error} onRetry={() => list.refetch()} total={list.data?.pages[0]?.total} onRowClick={(p) => nav(`/payments/${p.id}`)} storageKey="payments" caption="Payments" emptyTitle="No payments here" emptyHint="Try another tab or clear a filter." cursorMode hasMore={!!list.hasNextPage} onMore={() => list.fetchNextPage()} maxHeight="65vh" />}
      {view === "by_rail" && <div className="space-y-3">{(t?.tree ?? []).map((r: any) => <Card key={r.key} title={`${r.label} · ${r.count}`} actions={<span className="tabular-nums text-sm">{fmtMoney(r.base_total, "USD", { hideCcy: true })}</span>}>{r.types.map((ty: any) => <div key={ty.key} className="mb-2"><p className="text-sm font-semibold">{ty.label} <span className="font-normal text-ink-muted">· {ty.count}</span></p><ul className="ml-4 text-sm text-ink-soft">{ty.subtypes.map((s: any) => <li key={s.key ?? "none"} className="flex justify-between py-0.5"><button className="text-left underline-offset-2 hover:underline" onClick={() => { setFilters({ ...filters, rails: [r.key] }); setSp({ tab: tabKey, view: "list" }); }}>{s.label ?? "—"} · {s.count}</button><span className="tabular-nums">{fmtMoney(s.base_total, "USD", { hideCcy: true })}</span></li>)}</ul></div>)}</Card>)}{t && !t.tree?.length && <EmptyState title="No payments" />}</div>}
      {GROUP[view] && <DataTable columns={[{ key: "label", label: view === "by_status" ? "Status" : view === "by_value_date" ? "Value date" : view === "by_account" ? "Debit account" : "Payee", render: (g: any) => (view === "by_status" ? <StatusBadge status={g.key} /> : g.label ?? g.key ?? "—") }, { key: "count", label: "Payments", align: "right" }, { key: "base_total", label: "Total (USD)", align: "right", render: (g: any) => <Money value={g.base_total} ccy="USD" hideCcy /> }]}
        rows={t?.groups} rowKey={(g: any) => String(g.key)} columnPicker={false} caption="Grouped payments" onRowClick={(g: any) => { const k = GROUP[view]; setFilters({ ...filters, ...(k === "status" ? { statuses: [g.key] } : k === "value_date" ? {} : k === "debit_account" ? { debit_account_ids: [g.key] } : { payee: g.key }) }); if (k === "value_date") setDate({ preset: "custom", from_date: g.key, to_date: g.key } as any); setSp({ tab: tabKey, view: "list" }); }} />}
      {view === "approval_queue" && <div className="grid gap-3 md:grid-cols-2">{(t?.queue ?? []).map((l: any) => <Card key={l.level} title={`${l.level} · ${l.count}`} actions={<span className="tabular-nums text-sm">{fmtMoney(l.amount, "USD", { hideCcy: true })}</span>}><ul className="divide-y divide-line text-sm">{l.items.map((i: any) => <li key={i.request_id}><Link className="block py-1.5" to={`/payments/${i.object_id}`}>{i.summary}</Link></li>)}</ul></Card>)}{t && !t.queue?.length && <EmptyState title="Nothing is waiting for approval" />}</div>}
      {view === "cutoff" && <DataTable columns={[{ key: "rail", label: "Rail", render: (c: any) => `${c.rail.replace(/_/g, " ")}${c.same_day ? " (same day)" : ""}` }, { key: "count", label: "Due today", align: "right" }, { key: "base_total", label: "Total (USD)", align: "right", render: (c: any) => <Money value={c.base_total} ccy="USD" hideCcy /> }, { key: "cutoff", label: "Cut-off", render: (c: any) => <Badge tone={c.cutoff.open ? (c.cutoff.minutes_left < 30 ? "warn" : "ok") : "bad"}>{c.cutoff.open ? `${c.cutoff.minutes_left} min left` : "Passed"}</Badge> }]}
        rows={t?.cutoff} rowKey={(c: any) => c.rail + c.same_day} columnPicker={false} emptyTitle="Nothing due before a cut-off today" caption="Cut-off view" />}
      {view === "charts" && <div className="grid gap-3 lg:grid-cols-2"><Card title="Volume by day (USD)"><Bars data={Object.values((t?.volume ?? []).reduce((a: any, v: any) => { (a[v.period] ??= { p: v.period.slice(5) })[v.rail] = Number(v.base_total); return a; }, {}))} x="p" series={[...new Set<string>((t?.volume ?? []).map((v: any) => v.rail))].map((r) => ({ key: r, label: r.replace(/_/g, " ") }))} height={260} stacked /></Card>
        <Card title="ACH return rates"><ul className="space-y-1 text-sm">{(t?.return_rates ?? []).map((r: any) => <li key={r.sec_code} className="flex justify-between"><span>{r.sec_code}</span><span>{r.returned} of {r.total} returned ({r.rate}%)</span></li>)}</ul></Card></div>}
      {(view === "batches" || view === "files") && <Card><p className="text-sm">{view === "batches" ? "Batches are managed on their own page." : "Files you sent and received are on the Files page."} <Link to={view === "batches" ? "/payments/batches" : "/integration/files"}>Open {view}</Link></p></Card>}
    </div>
  );
}
