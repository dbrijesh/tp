import { Download, Save } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Bars, LineArea } from "@/components/ui/Charts";
import { DataTable, type Col } from "@/components/ui/DataTable";
import { type DateSpec } from "@/components/ui/DateRange";
import { FilterPanel } from "@/components/ui/FilterPanel";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, Kpi, PageHeader, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker } from "@/components/ui/Pickers";
import { useCan } from "@/lib/store";
import { fmtMoney } from "@/lib/money";
import { fmtDate } from "@/lib/dates";
import { TransactionDrawer } from "@/features/transactions/TransactionDetail";

const GROUP_VIEWS: Record<string, string> = { by_account: "account", by_bai: "bai", by_rail: "rail", by_counterparty: "counterparty", by_date: "date" };

export default function Transactions() {
  useScreen("transactions", "Transactions");
  const nav = useNavigate();
  const { id: openId } = useParams();
  const cat = useCatalogues().data;
  const [sp, setSp] = useSearchParams();
  const view = sp.get("view") ?? "all";
  const [filters, setFilters] = useState<Record<string, any>>(() => { try { return JSON.parse(sp.get("f") ?? "{}"); } catch { return {}; } });
  const [date, setDate] = useState<DateSpec>({ preset: "last_30_days" } as any);
  const [q, setQ] = useState("");
  const [chips, setChips] = useState<string[]>([]);
  const [largeFrom, setLargeFrom] = useState("250000");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [saveOpen, setSaveOpen] = useState(false);
  const [tagOpen, setTagOpen] = useState(false);
  const [limit, setLimit] = useState(100);
  const canEdit = useCan("transactions.edit");
  const canExport = useCan("transactions.export");

  const effective = useMemo(() => {
    const f: Record<string, any> = { ...filters, date, ...(q ? { q } : {}) };
    if (view === "current_day") f.date = { preset: "current_day" };
    if (view === "prior_day") f.date = { preset: "prior_day" };
    if (view === "pending") f.statuses = ["pending", "memo", "float"];
    if (view === "checks") f.rails = ["check_paid", "check_deposit"];
    if (view === "deposits") f.bai_groups = ["deposit", "lockbox"];
    if (view === "reconciliation") f.reconciled = false;
    if (view === "large_value") f.amount_min = largeFrom;
    if (chips.includes("debits")) f.dc = "D";
    if (chips.includes("credits")) f.dc = "C";
    const rails = [["ach", "ach"], ["wires", "wire"], ["checks", "check_paid"], ["instant", "rtp"]].filter(([c]) => chips.includes(c)).map(([, r]) => r);
    if (rails.length) f.rails = [...(f.rails ?? []), ...rails];
    if (chips.includes("pending")) f.statuses = ["pending", "memo", "float"];
    if (chips.includes("unreconciled")) f.reconciled = false;
    if (chips.includes("with_notes")) f.has_note = true;
    if (chips.includes("over_x")) f.amount_min = largeFrom;
    return f;
  }, [filters, date, q, view, chips, largeFrom]);

  useEffect(() => { setSelected(new Set()); }, [effective]);
  const listView = ["all", "current_day", "prior_day", "pending", "debits_credits", "checks", "deposits", "large_value", "reconciliation"].includes(view);
  const sortFor = view === "large_value" ? [{ col: "base_amount", desc: true }] : undefined;
  const list = useInfiniteQuery({
    queryKey: ["txns", effective, limit, view], enabled: listView, initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.post<any>("/transactions/search", { filters: effective, limit, cursor: pageParam, sort: sortFor }),
    getNextPageParam: (l) => l.next_cursor ?? undefined,
  });
  const gb = GROUP_VIEWS[view];
  const totals = useQuery({ queryKey: ["txn-totals", effective, gb], queryFn: () => api.post<any>("/transactions/totals", { filters: effective, group_by: gb }), placeholderData: (p: any) => p });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];

  const cols: Col<any>[] = useMemo(() => {
    const render: Record<string, (t: any) => any> = {
      status: (t) => <StatusBadge status={t.status} />, amount: (t) => <Money value={t.amount} ccy={t.currency} dc={t.dc} />, base_amount: (t) => <Money value={t.base_amount} ccy="USD" hideCcy />,
      running_ledger: (t) => <Money value={t.running_ledger} ccy={t.currency} hideCcy />, running_available: (t) => <Money value={t.running_available} ccy={t.currency} hideCcy />,
      posted_date: (t) => fmtDate(t.posted_date), value_date: (t) => fmtDate(t.value_date), image: (t) => (t.has_image ? <Badge tone="info">Image</Badge> : null), tags: (t) => (t.tags ?? []).map((x: string) => <Badge key={x}>{x}</Badge>),
      reconciled: (t) => (t.reconciled ? "Yes" : "No"), has_note: (t) => (t.has_note ? "Yes" : ""), same_day: (t) => (t.same_day ? "Yes" : ""), dc: (t) => (t.dc === "D" ? "Debit" : "Credit"),
    };
    return (cat?.transactions.columns ?? []).map((c: any) => ({ key: c.key, label: c.label, align: c.align === "right" ? "right" : "left", defaultHidden: !c.default, sortable: false, render: render[c.key] } as Col<any>));
  }, [cat]);

  const exportJob = useMut((format: string) => api.post("/export-jobs", { source: "transactions", format, filters: effective }), { okMessage: "Export started. It will appear under Exports when it is ready.", invalidate: [] });
  const reconcile = useMut((v: boolean) => api.post("/transactions/reconcile", { transaction_ids: [...selected], reconciled: v }), { okMessage: "Updated", onOk: () => { setSelected(new Set()); list.refetch(); } });
  const t = totals.data;

  return (
    <div>
      <PageHeader screenId="transactions" title="Transactions" subtitle={t ? `${t.count.toLocaleString()} matching · credits ${fmtMoney(t.credit_total_base, "USD", { hideCcy: true })} · debits ${fmtMoney(t.debit_total_base, "USD", { hideCcy: true })} (USD)` : undefined}
        actions={<><button className="btn" onClick={() => setSaveOpen(true)}><Save size={14} aria-hidden /> Save search</button>{canExport && <select className="input !w-auto" aria-label="Export" value="" onChange={(e) => e.target.value && exportJob.mutate(e.target.value)}><option value="">Export…</option>{["csv", "xlsx", "pdf", "bai2", "mt940", "camt053", "qbo", "iif"].map((f) => <option key={f} value={f}>{f.toUpperCase()}</option>)}</select>}{canExport && <Download className="hidden" />}</>} />
      <Tabs tabs={(cat?.transactions.views ?? []).slice(0, 17).map((v: any) => ({ key: v.key, label: v.label }))} value={view} onChange={(k) => setSp({ view: k })} />
      <SavedSearches screen="transactions" onApply={(f) => { const { date: d, q: qq, ...rest } = f; setFilters(rest); if (d) setDate(d); setQ(qq ?? ""); }} current={effective} open={saveOpen} onClose={() => setSaveOpen(false)} />
      <FilterPanel groups={cat?.transactions.filters ?? []} value={filters} onChange={setFilters} date={date} onDate={setDate} dateDomain="transactions"
        extra={<><div className="w-64"><TextField label="Search text" placeholder="Description, reference, counterparty" value={q} onChange={(e) => setQ(e.target.value)} /></div></>} />
      <div className="mb-3 flex flex-wrap items-center gap-2" role="group" aria-label="Quick filters">
        {(cat?.transactions.chips ?? []).map((c: any) => (
          <button key={c.key} aria-pressed={chips.includes(c.key)} className={`chip cursor-pointer ${chips.includes(c.key) ? "bg-brand-600 text-white" : "bg-surface-sunken text-ink-soft"}`} onClick={() => setChips(chips.includes(c.key) ? chips.filter((x) => x !== c.key) : [...chips, c.key])}>{c.label}{c.key === "over_x" ? ` ${largeFrom}` : ""}</button>))}
        {(view === "large_value" || chips.includes("over_x")) && <TextField label="" aria-label="Large value threshold" className="w-32" value={largeFrom} onChange={(e) => setLargeFrom(e.target.value.replace(/[^0-9.]/g, ""))} />}
      </div>

      {listView && (
        <>
          {selected.size > 0 && canEdit && (
            <div className="mb-2 flex items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm" role="status"><strong>{selected.size} selected</strong>
              <button className="btn btn-sm" onClick={() => setTagOpen(true)}>Tag or note</button><button className="btn btn-sm" onClick={() => reconcile.mutate(true)}>Mark reconciled</button><button className="btn btn-sm" onClick={() => reconcile.mutate(false)}>Mark unreconciled</button>
              <button className="btn btn-ghost btn-sm ml-auto" onClick={() => setSelected(new Set())}>Clear</button></div>
          )}
          {view === "debits_credits" ? (
            <div className="grid gap-3 lg:grid-cols-2">
              {(["C", "D"] as const).map((dc) => <div key={dc}><h2 className="mb-1 text-sm font-semibold">{dc === "C" ? "Credits" : "Debits"}</h2><DataTable columns={cols.filter((c) => ["posted_date", "description", "amount"].includes(c.key))} rows={items.filter((i) => i.dc === dc)} rowKey={(x) => x.id} onRowClick={(x) => nav(`/transactions/${x.id}?view=${view}`)} columnPicker={false} caption={dc === "C" ? "Credits" : "Debits"} /></div>)}
            </div>
          ) : (
            <DataTable columns={cols} rows={items} rowKey={(x) => x.id} loading={list.isLoading} error={list.error} onRetry={() => list.refetch()} selectable={canEdit} selected={selected} onSelect={setSelected}
              total={t?.count} onRowClick={(x) => nav(`/transactions/${x.id}?view=${view}`)} storageKey="transactions" caption="Transactions" emptyTitle="No transactions match these filters" emptyHint="Widen the date range or clear a filter."
              cursorMode hasMore={!!list.hasNextPage} onMore={() => list.fetchNextPage()} pageSize={limit} onPageSize={setLimit} maxHeight="65vh" />
          )}
        </>
      )}
      {gb && <Grouped groups={t?.groups} loading={totals.isLoading} onOpen={(g) => { setChips([]); setFilters({ ...filters, ...(gb === "account" ? { account_ids: [g.key] } : gb === "bai" ? { bai_codes: [g.key] } : gb === "rail" ? { rails: [g.key] } : gb === "counterparty" ? { q: g.key } : {}) }); if (gb === "date") setDate({ preset: "custom", from_date: g.key, to_date: g.key } as any); setSp({ view: "all" }); }} />}
      {view === "statement" && <StatementView filters={effective} />}
      {view === "heatmap" && <Heatmap filters={effective} />}
      {view === "charts" && <ChartsView filters={effective} />}
      {openId && <TransactionDrawer id={openId} onClose={() => nav(`/transactions?view=${view}`)} />}
      <TagModal open={tagOpen} onClose={() => setTagOpen(false)} ids={[...selected]} onDone={() => { setTagOpen(false); setSelected(new Set()); list.refetch(); }} />
    </div>
  );
}

function Grouped({ groups, loading, onOpen }: { groups?: any[]; loading: boolean; onOpen: (g: any) => void }) {
  if (loading) return <p className="p-6 text-sm text-ink-muted">Loading groups…</p>;
  if (!groups?.length) return <EmptyState title="Nothing to group" />;
  return <DataTable columns={[{ key: "label", label: "Group", render: (g: any) => <span className="font-medium">{g.label ?? g.key ?? "—"}</span> }, { key: "count", label: "Items", align: "right" }, { key: "credit", label: "Credits (USD)", align: "right", render: (g: any) => <Money value={g.credit_total_base} ccy="USD" hideCcy /> },
    { key: "debit", label: "Debits (USD)", align: "right", render: (g: any) => <Money value={g.debit_total_base} ccy="USD" hideCcy /> }, { key: "net", label: "Net (USD)", align: "right", render: (g: any) => <Money value={g.net_base} ccy="USD" hideCcy signed /> }]}
    rows={groups} rowKey={(g: any) => String(g.key)} onRowClick={onOpen} columnPicker={false} caption="Grouped transactions" emptyTitle="Nothing to group" />;
}

function StatementView({ filters }: { filters: Record<string, any> }) {
  const [account, setAccount] = useState<string>(filters.account_ids?.[0] ?? "");
  const [preset, setPreset] = useState("last_month");
  const s = useGet<any>(account ? "/transactions/statement" : null, { account_id: account, preset });
  return (
    <Card title="Statement-style view">
      <div className="mb-3 flex flex-wrap gap-3"><div className="w-72"><AccountPicker label="Account" value={account} onChange={setAccount} /></div>
        <SelectField label="Period" className="w-48" value={preset} onChange={(e) => setPreset(e.target.value)} options={[["last_month", "Last month"], ["this_month", "This month"], ["last_quarter", "Last quarter"], ["last_30_days", "Last 30 days"]].map(([value, label]) => ({ value, label }))} /></div>
      {!account && <Alert tone="info" title="Choose an account">The statement view shows one account at a time, with opening and closing balances.</Alert>}
      {s.data && (
        <div>
          <div className="mb-2 flex justify-between text-sm"><span>Opening balance <strong><Money value={s.data.opening_balance} ccy={s.data.account.currency} /></strong></span><span>Closing balance <strong><Money value={s.data.closing_balance} ccy={s.data.account.currency} /></strong></span></div>
          <DataTable columns={[{ key: "posted_date", label: "Date", render: (t: any) => fmtDate(t.posted_date) }, { key: "description", label: "Description" }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.effect} ccy={t.currency} hideCcy signed /> }, { key: "running_ledger", label: "Balance", align: "right", render: (t: any) => <Money value={t.running_ledger} ccy={t.currency} hideCcy /> }]}
            rows={s.data.lines} rowKey={(t: any) => t.id} columnPicker={false} caption="Statement lines" maxHeight="55vh" />
        </div>)}
    </Card>
  );
}

function Heatmap({ filters }: { filters: Record<string, any> }) {
  const [metric, setMetric] = useState("volume");
  const h = useQuery({ queryKey: ["heat", filters, metric], queryFn: () => api.post<any>("/transactions/analytics", { filters, kind: "heatmap", metric }) });
  const days = h.data?.days ?? [];
  const max = Math.max(1, ...days.map((d: any) => (metric === "volume" ? d.count : Math.abs(Number(d.net)))));
  return (
    <Card title="Calendar heatmap" actions={<select className="input !w-auto" aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value)}><option value="volume">Number of items</option><option value="net">Net amount</option></select>}>
      <ol className="flex flex-wrap gap-1" aria-label="Days">
        {days.map((d: any) => { const v = metric === "volume" ? d.count : Math.abs(Number(d.net)); const a = 0.15 + 0.85 * (v / max); return (
          <li key={d.date} title={`${d.date}: ${d.count} items, net ${fmtMoney(d.net, "USD", { hideCcy: true })}`} className="flex h-12 w-14 flex-col items-center justify-center rounded text-[11px]" style={{ background: `rgba(53,128,45,${a})`, color: a > 0.5 ? "#fff" : "#102016" }}><span>{d.date.slice(5)}</span><span className="font-semibold">{d.count}</span></li>); })}
      </ol>
      {days.length === 0 && <EmptyState title="No activity in this range" />}
    </Card>
  );
}

function ChartsView({ filters }: { filters: Record<string, any> }) {
  const [gran, setGran] = useState("day");
  const flow = useQuery({ queryKey: ["flow", filters, gran], queryFn: () => api.post<any>("/transactions/analytics", { filters, kind: "flow", granularity: gran }) });
  const top = useQuery({ queryKey: ["top", filters], queryFn: () => api.post<any>("/transactions/analytics", { filters, kind: "top_counterparties", top: 8 }) });
  const mix = useQuery({ queryKey: ["mix", filters], queryFn: () => api.post<any>("/transactions/analytics", { filters, kind: "rail_mix" }) });
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <Card title="Inflow and outflow (USD)" actions={<select className="input !w-auto" aria-label="Granularity" value={gran} onChange={(e) => setGran(e.target.value)}><option value="day">Daily</option><option value="week">Weekly</option><option value="month">Monthly</option></select>}>
        <Bars data={(flow.data?.series ?? []).map((s: any) => ({ p: s.period.slice(-5), Inflow: Number(s.inflow), Outflow: Number(s.outflow) }))} x="p" series={[{ key: "Inflow", label: "Inflow" }, { key: "Outflow", label: "Outflow", color: "#9b6b1e" }]} height={240} /></Card>
      <Card title="Mix by rail (USD)"><Bars data={(mix.data?.items ?? []).slice(0, 10).map((r: any) => ({ r: r.rail, Total: Number(r.total) }))} x="r" series={[{ key: "Total", label: "Total" }]} height={240} /></Card>
      <Card title="Top payees">{(top.data?.out ?? []).map((r: any) => <p key={r.name} className="flex justify-between py-1 text-sm"><span>{r.name}</span><span className="tabular-nums">{fmtMoney(r.total, "USD", { hideCcy: true })}</span></p>)}</Card>
      <Card title="Top payers">{(top.data?.in ?? []).map((r: any) => <p key={r.name} className="flex justify-between py-1 text-sm"><span>{r.name}</span><span className="tabular-nums">{fmtMoney(r.total, "USD", { hideCcy: true })}</span></p>)}</Card>
    </div>
  );
}

function TagModal({ open, onClose, ids, onDone }: { open: boolean; onClose: () => void; ids: string[]; onDone: () => void }) {
  const [tag, setTag] = useState(""); const [note, setNote] = useState("");
  const m = useMut(() => api.post("/transactions/tags", { transaction_ids: ids, add: tag ? tag.split(",").map((t) => t.trim()).filter(Boolean) : [], note: note || undefined }), { okMessage: "Saved", onOk: onDone });
  return (
    <Modal open={open} onClose={onClose} title={`Tag or note ${ids.length} transactions`} size="sm" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!tag && !note} onClick={() => m.mutate(undefined)}>Apply</button></>}>
      <TextField label="Tags (comma separated)" value={tag} onChange={(e) => setTag(e.target.value)} /><div className="mt-3"><TextField label="Note" value={note} onChange={(e) => setNote(e.target.value)} /></div>
    </Modal>
  );
}

/** Saved searches (TXN-03): per-user or shared, pick one to re-apply. */
export function SavedSearches({ screen, current, onApply, open, onClose }: { screen: string; current: Record<string, any>; onApply: (f: Record<string, any>) => void; open: boolean; onClose: () => void }) {
  const list = useGet<{ items: any[] }>("/saved-searches", { screen });
  const [name, setName] = useState(""); const [shared, setShared] = useState(false);
  const save = useMut(() => api.post("/saved-searches", { screen, name, filters: current, shared }), { okMessage: "Search saved", invalidate: [["/saved-searches"]], onOk: () => { setName(""); onClose(); } });
  const del = useMut((id: string) => api.del(`/saved-searches/${id}`), { invalidate: [["/saved-searches"]] });
  return (
    <>
      {(list.data?.items.length ?? 0) > 0 && <div className="mb-2 flex flex-wrap items-center gap-2 text-sm"><span className="text-ink-muted">Saved searches:</span>{list.data!.items.map((s) => <span key={s.id} className="chip bg-surface-sunken"><button className="underline-offset-2 hover:underline" onClick={() => onApply(s.filters_json)}>{s.name}</button>{s.owner_name && s.shared && <span className="text-ink-muted"> · {s.owner_name}</span>}<button aria-label={`Delete saved search ${s.name}`} className="ml-1 text-ink-muted hover:text-bad" onClick={() => del.mutate(s.id)}>×</button></span>)}</div>}
      <Modal open={open} onClose={onClose} title="Save this search" size="sm" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!name.trim()} onClick={() => save.mutate(undefined)}>Save</button></>}>
        <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} autoFocus /><div className="mt-3"><CheckField label="Share with everyone in the company" checked={shared} onChange={setShared} /></div>
      </Modal>
    </>
  );
}

export const _t = { Kpi, LineArea };
