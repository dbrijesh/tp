import { Download, RefreshCw } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { useCatalogues, useMut, usePostQuery } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Badge, Card, PageHeader, StatusBadge, Tabs, Kpi, EmptyState } from "@/components/ui/Layout";
import { DataTable, type Col, type Sort } from "@/components/ui/DataTable";
import { MultiSelect, SelectField, TextField, CheckField } from "@/components/ui/Form";
import { Money } from "@/components/ui/Money";
import { Chips } from "@/components/ui/Form";
import { useCan } from "@/lib/store";
import { fmtMoney } from "@/lib/money";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { StructureMap, AccountTree } from "@/features/accounts/Views";
import { toast } from "@/lib/store";

const BAL_LABELS: Record<string, string> = {};

export default function Accounts() {
  useScreen("accounts", "Accounts");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const [sp, setSp] = useSearchParams();
  const view = sp.get("view") ?? "list";
  const [q, setQ] = useState("");
  const [f, setF] = useState<Record<string, any>>({ statuses: ["open"] });
  const [groupBy, setGroupBy] = useState("");
  const [sort, setSort] = useState<Sort>({ col: "nickname", dir: "asc" });
  const [page, setPage] = useState(0);
  const [size, setSize] = useState(50);
  const [balCols, setBalCols] = useState<string[]>(["current_ledger", "current_available"]);
  const canRefresh = useCan("accounts.refresh");
  const canExport = useCan("accounts.export");
  const filters = useMemo(() => ({ ...f, ...(q ? { q } : {}) }), [f, q]);
  const body = { filters, sort_by: sort.col, sort_dir: sort.dir, group_by: groupBy || undefined, limit: groupBy ? 2000 : size, offset: page * size, balance_columns: balCols };
  const res = usePostQuery<any>(view === "list" || view === "grouped" || view === "cards" ? "/accounts/search" : null, body);
  const matrix = usePostQuery<any>(view === "balance_matrix" ? "/accounts/views/balance-matrix" : null, { filters, limit: 300 });
  const dayc = usePostQuery<any>(view === "day_compare" ? "/accounts/views/day-compare" : null, { filters, limit: 500 });
  const exc = usePostQuery<any>(view === "exceptions" ? "/accounts/views/exceptions" : null, { filters, limit: 500 });
  const refresh = useMut(() => api.post("/accounts/refresh", {}), { okMessage: "Balances refreshed from the core system" });
  const exportJob = useMut(() => api.post("/export-jobs", { source: "accounts", format: "xlsx", filters, options: { balance_columns: balCols } }), { okMessage: "Export started. You will be notified when it is ready.", invalidate: [] });
  if (cat) cat.accounts.balance_types.forEach((b: any) => (BAL_LABELS[b.key] = b.label));

  const cols: Col<any>[] = [
    { key: "nickname", label: "Account", sortable: true, render: (a) => <span className="font-medium">{a.nickname}{a.cda && <span className="ml-1"><Badge tone="info">CDA</Badge></span>}</span> },
    { key: "number_masked", label: "Number", render: (a) => <span className="font-mono text-xs">{a.number_masked}</span> },
    { key: "legal_entity", label: "Legal entity", sortable: true }, { key: "bank_name", label: "Bank", sortable: true, defaultHidden: true },
    { key: "subtype_label", label: "Type", sortable: true }, { key: "currency", label: "Ccy", sortable: true },
    { key: "status", label: "Status", render: (a) => <StatusBadge status={a.status} /> },
    ...balCols.map((k) => ({ key: `bal_${k}`, label: BAL_LABELS[k] ?? k, align: "right" as const, sortable: ["current_ledger", "current_available"].includes(k), render: (a: any) => <Money value={a.balances?.[k]} ccy={a.currency} hideCcy /> })),
    { key: "base_current_ledger", label: "Ledger (USD)", align: "right", sortable: true, defaultHidden: true, render: (a) => <Money value={a.base_current_ledger} ccy="USD" hideCcy /> },
    { key: "source", label: "Source", defaultHidden: true }, { key: "last_activity_date", label: "Last activity", defaultHidden: true, render: (a) => fmtDate(a.last_activity_date) },
  ];
  const t = res.data?.totals;
  const chips = [...(f.currencies ?? []).map((c: string) => ({ key: `c:${c}`, label: c })), ...(f.account_subtypes ?? []).map((c: string) => ({ key: `s:${c}`, label: c.replace(/_/g, " ") })), ...(f.statuses ?? []).map((c: string) => ({ key: `st:${c}`, label: `Status ${c}` }))];
  const rm = (k: string) => { const [t2, v] = [k.split(":")[0], k.split(":").slice(1).join(":")]; const key = t2 === "c" ? "currencies" : t2 === "s" ? "account_subtypes" : "statuses"; setF({ ...f, [key]: (f[key] ?? []).filter((x: string) => x !== v) }); };

  return (
    <div>
      <PageHeader screenId="accounts" title="Accounts" subtitle={t ? `${t.count.toLocaleString()} accounts · ${fmtMoney(t.base_current_available, "USD")} available (USD)` : undefined}
        actions={<>{canRefresh && <button className="btn" onClick={() => refresh.mutate(undefined)} disabled={refresh.isPending}><RefreshCw size={14} aria-hidden /> Refresh balances</button>}{canExport && <button className="btn" onClick={() => exportJob.mutate(undefined)}><Download size={14} aria-hidden /> Export</button>}</>} />
      <Tabs tabs={(cat?.accounts.views ?? [{ key: "list", label: "List" }]).map((v: any) => ({ key: v.key, label: v.label }))} value={view} onChange={(k) => { setSp({ view: k }); setPage(0); }} />
      <div className="card mb-3 p-3" data-tour-id="account-filters">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <TextField label="Search" placeholder="Name, last 4 digits, bank or tag" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
          <MultiSelect label="Status" value={f.statuses ?? []} onChange={(v) => setF({ ...f, statuses: v.length ? v : undefined })} options={(cat?.accounts.statuses ?? []).map((s: string) => ({ value: s, label: s }))} />
          <MultiSelect label="Currency" value={f.currencies ?? []} onChange={(v) => setF({ ...f, currencies: v.length ? v : undefined })} options={(cat?.misc.currencies ?? []).map((s: string) => ({ value: s, label: s }))} />
          <MultiSelect label="Account type" value={f.account_subtypes ?? []} onChange={(v) => setF({ ...f, account_subtypes: v.length ? v : undefined })} options={(cat?.accounts.types ?? []).map((t2: any) => ({ value: t2.subtype, label: t2.label }))} />
          <MultiSelect label="Service" value={f.services ?? []} onChange={(v) => setF({ ...f, services: v.length ? v : undefined })} options={(cat?.accounts.services ?? []).map((s: any) => ({ value: s.key, label: s.label }))} />
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-4">
          <CheckField label="Overdrawn" checked={!!f.overdrawn} onChange={(v) => setF({ ...f, overdrawn: v || undefined })} />
          <CheckField label="Below target" checked={!!f.below_target} onChange={(v) => setF({ ...f, below_target: v || undefined })} />
          {(view === "list" || view === "grouped") && <SelectField label="Group by" className="w-52" value={groupBy} placeholder="No grouping" onChange={(e) => { setGroupBy(e.target.value); if (e.target.value && view === "list") setSp({ view: "grouped" }); }} options={(cat?.accounts.group_by ?? []).map((g: string) => ({ value: g, label: g.replace(/_/g, " ") }))} />}
          <MultiSelect label="Balance columns" className="w-60" value={balCols} onChange={(v) => setBalCols(v.length ? v : ["current_available"])} options={(cat?.accounts.balance_types ?? []).map((b: any) => ({ value: b.key, label: b.label }))} placeholder="Choose" />
        </div>
        <div className="mt-3"><Chips items={chips} onRemove={rm} /></div>
      </div>

      {t && (view === "list" || view === "grouped") && (
        <div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Ledger (USD)" value={fmtMoney(t.base_current_ledger, "USD", { hideCcy: true })} /><Kpi label="Available (USD)" value={fmtMoney(t.base_current_available, "USD", { hideCcy: true })} /><Kpi label="Currencies" value={t.by_currency.length} sub={t.by_currency.slice(0, 4).map((c: any) => c.currency).join(", ")} /></div>
      )}
      {(view === "list" || (view === "grouped" && !groupBy)) && (
        <DataTable columns={cols} rows={res.data?.items} rowKey={(a) => a.id} loading={res.isLoading} error={res.error} onRetry={() => res.refetch()} sort={sort} onSort={(s2) => { setSort(s2); setPage(0); }}
          page={page} pageSize={size} total={res.data?.total} onPage={setPage} onPageSize={(n) => { setSize(n); setPage(0); }} onRowClick={(a) => nav(`/accounts/${a.id}`)} storageKey="accounts" caption="Accounts" emptyTitle="No accounts match" />
      )}
      {view === "grouped" && groupBy && (
        <div className="space-y-3">
          {(res.data?.groups ?? []).map((g: any) => (
            <Card key={g.key ?? g.label} title={<span>{g.label} <span className="ml-2 text-xs font-normal text-ink-muted">{g.count} accounts</span></span>} actions={<span className="text-sm font-semibold tabular-nums">{fmtMoney(g.base_current_available, "USD", { hideCcy: true })} USD</span>} pad={false}>
              <DataTable columns={cols} rows={g.items ?? []} rowKey={(a) => a.id} onRowClick={(a) => nav(`/accounts/${a.id}`)} columnPicker={false} />
              <div className="flex flex-wrap gap-4 border-t border-line px-4 py-2 text-xs text-ink-muted">{(g.by_currency ?? []).map((c: any) => <span key={c.currency}>{c.currency}: {fmtMoney(c.current_available, c.currency, { hideCcy: true })}</span>)}</div>
            </Card>))}
          {(res.data?.groups ?? []).length === 0 && !res.isLoading && <EmptyState title="Nothing to group" />}
        </div>
      )}
      {view === "cards" && (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {(res.data?.items ?? []).map((a: any) => (
            <button key={a.id} onClick={() => nav(`/accounts/${a.id}`)} className="card p-4 text-left hover:shadow-pop">
              <div className="flex items-start justify-between"><div><p className="font-semibold">{a.nickname}</p><p className="text-xs text-ink-muted">{a.subtype_label} · ••••{a.last4}</p></div><StatusBadge status={a.status} /></div>
              <p className="mt-3 text-2xl font-semibold tabular-nums"><Money value={a.balances?.current_available} ccy={a.currency} /></p><p className="text-xs text-ink-muted">Available · {a.legal_entity}</p>
              {a.overdrawn && <p className="mt-1"><Badge tone="bad">Overdrawn</Badge></p>}
            </button>))}
        </div>
      )}
      {view === "tree" && <AccountTree />}
      {view === "structure_map" && <StructureMap />}
      {view === "currency_summary" && <CurrencySummary />}
      {view === "balance_matrix" && matrix.data && (
        <DataTable columns={[{ key: "nickname", label: "Account", render: (a: any) => a.nickname }, ...matrix.data.dates.map((d: string, i: number) => ({ key: d, label: d.slice(5), align: "right" as const, render: (a: any) => <Money value={a.series[i]} ccy={a.currency} hideCcy /> }))]}
          rows={matrix.data.items} rowKey={(a: any) => a.id} onRowClick={(a: any) => nav(`/accounts/${a.id}`)} columnPicker={false} caption="Closing ledger by day" />
      )}
      {view === "day_compare" && dayc.data && (
        <DataTable columns={[{ key: "nickname", label: "Account" }, { key: "currency", label: "Ccy" }, { key: "closing_ledger", label: "Prior-day close", align: "right", render: (a: any) => <Money value={a.balances.closing_ledger} ccy={a.currency} hideCcy /> },
          { key: "current_ledger", label: "Current ledger", align: "right", render: (a: any) => <Money value={a.balances.current_ledger} ccy={a.currency} hideCcy /> }, { key: "delta_ledger", label: "Change", align: "right", render: (a: any) => <Money value={a.delta_ledger} ccy={a.currency} hideCcy signed /> }]}
          rows={dayc.data.items} rowKey={(a: any) => a.id} onRowClick={(a: any) => nav(`/accounts/${a.id}`)} columnPicker={false} caption="Current day against prior day" />
      )}
      {view === "exceptions" && exc.data && (
        <DataTable columns={[{ key: "nickname", label: "Account" }, { key: "currency", label: "Ccy" }, { key: "reasons", label: "Why it is here", render: (a: any) => <span className="flex flex-wrap gap-1">{a.reasons.map((r: string) => <Badge key={r} tone={r === "overdrawn" ? "bad" : "warn"}>{r.replace(/_/g, " ")}</Badge>)}</span> },
          { key: "avail", label: "Available", align: "right", render: (a: any) => <Money value={a.balances.current_available} ccy={a.currency} hideCcy /> }]}
          rows={exc.data.items} rowKey={(a: any) => a.id} onRowClick={(a: any) => nav(`/accounts/${a.id}`)} columnPicker={false} emptyTitle="No account exceptions" caption="Account exceptions" />
      )}
    </div>
  );
}

function CurrencySummary() {
  const { data } = usePostQuery<any>("/accounts/search", { filters: { statuses: ["open"] }, limit: 1, include_items: false });
  const rows = data?.totals?.by_currency ?? [];
  return <DataTable columns={[{ key: "currency", label: "Currency", render: (r: any) => <span className="font-medium">{r.currency}</span> }, { key: "count", label: "Accounts", align: "right" }, { key: "current_ledger", label: "Ledger", align: "right", render: (r: any) => <Money value={r.current_ledger} ccy={r.currency} hideCcy /> },
    { key: "current_available", label: "Available", align: "right", render: (r: any) => <Money value={r.current_available} ccy={r.currency} hideCcy /> }, { key: "base_current_available", label: "Available (USD)", align: "right", render: (r: any) => <Money value={r.base_current_available} ccy="USD" hideCcy /> }]}
    rows={rows} rowKey={(r: any) => r.currency} columnPicker={false} caption="Balances by currency" />;
}

export const _a = { fmtDateTime, toast };
