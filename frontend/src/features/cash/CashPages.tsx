import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Alert, Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/Layout";
import { useCan, toast } from "@/lib/store";
import { FactProvider, Segments } from "@/features/ai/Facts";
import { compact } from "@/features/ai/Marks";
import { CashNav } from "./CashFlowStudio";
import { ForecastVsActual } from "./charts";

const n = (v: any) => Number(v ?? 0);
const M = (v: any, ccy?: string) => compact(n(v), ccy);
const pct = (bps: number | null | undefined) => (bps == null ? "–" : `${(bps / 100).toFixed(1)}%`);
const LAYERS: Record<string, string> = { L1: "Committed", L2: "Expected", L3: "Pattern", L4: "Planned", L5: "Scenario" };

// ---- CUI-02 Flow explorer -------------------------------------------------------------------------------------------------------------------------------
export function CashFlows() {
  useScreen("cash-flows", "Cash flows");
  const canEdit = useCan("liquidity.forecast.edit");
  const [sp, setSp] = useSearchParams();
  const [f, setF] = useState({ layer: "", category: "", q: "", deferrable: "" });
  const [page, setPage] = useState(1);
  const week = sp.get("week");
  const q = useGet<any>("/cash/flows", { ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)), week: week ?? undefined, page, size: 50 });
  const plans = useGet<any>("/cash/plan-items");
  const [form, setForm] = useState<any>(null);
  const save = async () => {
    try {
      if (form.id) await api.patch(`/cash/plan-items/${form.id}`, form); else await api.post("/cash/plan-items", form);
      toast("ok", "Saved. The projection updates on your next view."); setForm(null); plans.refetch(); q.refetch();
    } catch (e: any) { toast("err", e?.message ?? "Could not save."); }
  };
  const del = async (id: string) => { try { await api.del(`/cash/plan-items/${id}`); plans.refetch(); q.refetch(); toast("ok", "Removed."); } catch (e: any) { toast("err", e?.message); } };
  return (
    <div>
      <PageHeader screenId="cash-flows" title="Cash flows" subtitle="Every movement in the projection, where it comes from and how sure it is." />
      <CashNav />
      <Card title="Plan items" actions={canEdit && <button type="button" className="btn btn-primary btn-sm" onClick={() => setForm({ date: "", amount: "", direction: "out", category: "capex", description: "", deferrable: false, probability_bps: 10000 })}>Add a plan item</button>}>
        {form && <form className="mb-3 grid gap-2 rounded-lg border border-line p-3 md:grid-cols-4" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <label className="text-sm">Date<input className="input" type="date" required value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></label>
          <label className="text-sm">Amount<input className="input" inputMode="decimal" required value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></label>
          <label className="text-sm">Direction<select className="input" value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}><option value="out">Out</option><option value="in">In</option></select></label>
          <label className="text-sm">Category<select className="input" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>{(q.data?.categories ?? []).map((c: any) => <option key={c.code} value={c.code}>{c.name}</option>)}</select></label>
          <label className="text-sm md:col-span-2">Description<input className="input" required minLength={2} maxLength={160} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
          <label className="text-sm">Chance it happens (%)<input className="input" type="number" min={0} max={100} value={form.probability_bps / 100} onChange={(e) => setForm({ ...form, probability_bps: Math.round(Number(e.target.value) * 100) })} /></label>
          <label className="flex items-end gap-2 text-sm"><input type="checkbox" checked={form.deferrable} onChange={(e) => setForm({ ...form, deferrable: e.target.checked })} />Can be deferred</label>
          {form.deferrable && <label className="text-sm">Latest date<input className="input" type="date" value={form.latest_date ?? ""} onChange={(e) => setForm({ ...form, latest_date: e.target.value || null })} /></label>}
          <div className="flex items-end gap-2 md:col-span-4"><button className="btn btn-primary">Save</button><button type="button" className="btn btn-ghost" onClick={() => setForm(null)}>Cancel</button></div>
        </form>}
        {plans.data?.items?.length ? <table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Date</th><th>Description</th><th>Category</th><th>Deferrable</th><th className="text-right">Amount</th><th /></tr></thead>
          <tbody>{plans.data.items.map((p: any) => <tr key={p.id} className="border-t border-line"><td className="ai-num p-2">{p.date}</td><td>{p.description}{p.import_batch && <span className="ml-2 text-xs text-ink-muted">{p.import_batch}</span>}</td><td>{p.category}</td><td>{p.deferrable ? `Yes, until ${p.latest_date ?? "later"}` : "No"}</td>
            <td className="ai-num text-right">{p.direction === "out" ? "−" : "+"}{M(p.amount, p.currency)}</td><td className="text-right">{canEdit && <><button type="button" className="btn btn-ghost btn-sm" onClick={() => setForm(p)}>Edit</button><button type="button" className="btn btn-ghost btn-sm" onClick={() => del(p.id)}>Remove</button></>}</td></tr>)}</tbody></table>
          : <p className="text-sm text-ink-muted">No plan items. Add capex, dividends or other planned items, or import a budget on Data inputs.</p>}
      </Card>
      <Card title={week ? `Flows in week ${week}` : "All flows in the horizon"} className="mt-4" actions={week && <button type="button" className="btn btn-ghost btn-sm" onClick={() => { sp.delete("week"); setSp(sp); }}>Show all weeks</button>}>
        <div className="mb-3 flex flex-wrap gap-2">
          <input className="input !w-56" placeholder="Search label or counterparty" aria-label="Search flows" value={f.q} onChange={(e) => { setF({ ...f, q: e.target.value }); setPage(1); }} />
          <select className="input !w-auto" aria-label="Layer" value={f.layer} onChange={(e) => { setF({ ...f, layer: e.target.value }); setPage(1); }}><option value="">All layers</option>{Object.entries(LAYERS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
          <select className="input !w-auto" aria-label="Category" value={f.category} onChange={(e) => { setF({ ...f, category: e.target.value }); setPage(1); }}><option value="">All categories</option>{(q.data?.categories ?? []).map((c: any) => <option key={c.code} value={c.code}>{c.name}</option>)}</select>
          <select className="input !w-auto" aria-label="Deferrable" value={f.deferrable} onChange={(e) => { setF({ ...f, deferrable: e.target.value }); setPage(1); }}><option value="">Any</option><option value="true">Deferrable only</option></select>
        </div>
        {q.isLoading ? <Skeleton /> : q.error ? <ErrorState error={q.error} /> : <>
          <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Expected date</th><th>Item</th><th>Category</th><th>Layer</th><th>Chance</th><th className="text-right">Amount</th><th className="p-2 text-right">Expected (USD)</th></tr></thead>
            <tbody>{q.data.items.map((r: any) => <tr key={r.key} className="border-t border-line"><td className="ai-num p-2">{r.date}{r.spread_days ? <span className="ml-1 text-xs text-ink-muted">±{Math.round(r.spread_days / 2)}d</span> : null}</td>
              <td><div className="font-medium">{r.label}</div>{r.counterparty && <div className="text-xs text-ink-muted">{r.counterparty}{r.overdue ? " · overdue" : ""}</div>}</td><td>{r.category_label}</td>
              <td><span className={`cf-cert cf-cert-${LAYERS[r.layer]?.toLowerCase() === "planned" ? "planned" : r.layer === "L5" ? "scenario" : r.layer === "L2" ? "expected" : "committed"}`}>{LAYERS[r.layer] ?? r.layer}</span>{r.deferrable && <span className="ml-1 text-xs text-ink-muted">deferrable</span>}</td>
              <td className="ai-num">{pct(r.probability_bps)}</td><td className="ai-num text-right">{M(r.amount, r.currency)}</td><td className="ai-num p-2 text-right">{M(r.expected_usd)}</td></tr>)}</tbody></table></div>
          <div className="mt-2 flex items-center justify-between text-sm"><span className="text-ink-muted">{q.data.total.toLocaleString()} flows</span>
            <span className="flex gap-2"><button type="button" className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><button type="button" className="btn btn-ghost btn-sm" disabled={page * 50 >= q.data.total} onClick={() => setPage(page + 1)}>Next</button></span></div>
          {q.data.patterns?.length > 0 && <div className="mt-4"><h4 className="mb-1 text-sm font-semibold">Patterns learned from history (not tied to a record)</h4>
            <ul className="grid gap-1 text-sm md:grid-cols-2">{q.data.patterns.map((p: any, i: number) => <li key={i} className="flex justify-between border-b border-line py-1"><span>{p.label}</span><span className="ai-num">{M(p.expected_usd)}</span></li>)}</ul></div>}
        </>}
      </Card>
      <OpenItems />
    </div>
  );
}

function OpenItems() {
  const canEdit = useCan("liquidity.forecast.edit");
  const [kind, setKind] = useState<"ar" | "ap">("ar");
  const [q, setQ] = useState("");
  const r = useGet<any>("/cash/open-items", { kind, q: q || undefined });
  const [edit, setEdit] = useState<any>(null);
  const save = async () => { try { await api.patch(`/cash/open-items/${edit.id}`, edit.patch); toast("ok", "Saved."); setEdit(null); r.refetch(); } catch (e: any) { toast("err", e?.message); } };
  return (
    <Card title="Open invoices and bills" className="mt-4" actions={<div className="flex gap-2"><select className="input !w-auto" aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as any)}><option value="ar">Customer invoices</option><option value="ap">Supplier bills</option></select>
      <input className="input !w-48" placeholder="Search" aria-label="Search open items" value={q} onChange={(e) => setQ(e.target.value)} /></div>}>
      {r.isLoading ? <Skeleton /> : r.error ? <ErrorState error={r.error} /> : <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Ref</th><th>{kind === "ar" ? "Customer" : "Supplier"}</th><th>Due</th><th>{kind === "ar" ? "Promised date" : "Deferrable"}</th><th className="text-right">Amount</th><th /></tr></thead>
        <tbody>{r.data.items.map((i: any) => <tr key={i.id} className="border-t border-line"><td className="p-2">{i.ref}</td><td>{i.counterparty}</td><td className="ai-num">{i.due_date}</td>
          <td>{kind === "ar" ? (i.expected_date ? <span title={i.expected_note ?? ""}>{i.expected_date}</span> : <span className="text-ink-muted">–</span>) : i.deferrable ? `Yes, until ${i.latest_date ?? "–"}` : "No"}</td>
          <td className="ai-num text-right">{M(i.amount, i.currency)}</td>
          <td className="p-2 text-right">{canEdit && (edit?.id === i.id ? <form className="flex justify-end gap-1" onSubmit={(e) => { e.preventDefault(); save(); }}>
            {kind === "ar" ? <input type="date" className="input !w-40" aria-label="Promised date" required onChange={(e) => setEdit({ ...edit, patch: { ...edit.patch, expected_date: e.target.value } })} />
              : <><label className="text-xs"><input type="checkbox" defaultChecked={i.deferrable} onChange={(e) => setEdit({ ...edit, patch: { ...edit.patch, deferrable: e.target.checked } })} /> deferrable</label><input type="date" className="input !w-40" aria-label="Latest date" onChange={(e) => setEdit({ ...edit, patch: { ...edit.patch, latest_date: e.target.value } })} /></>}
            <button className="btn btn-primary btn-sm">Save</button></form> : <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEdit({ id: i.id, patch: {} })}>{kind === "ar" ? "Set promised date" : "Change"}</button>)}</td></tr>)}</tbody></table>
        <div className="mt-2 text-sm text-ink-muted">{r.data.total.toLocaleString()} open</div></div>}
    </Card>
  );
}

// ---- CUI-03 Scenario Lab ---------------------------------------------------------------------------------------------------------------------------------------
export function CashScenarios() {
  useScreen("cash-scenarios", "Scenarios");
  const canEdit = useCan("liquidity.forecast.edit");
  const list = useGet<any>("/cash/scenarios");
  const st = useGet<any>("/cash/stress-templates");
  const [pick, setPick] = useState<string[]>([]);
  const [tpl, setTpl] = useState<string[]>([]);
  const [cmp, setCmp] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<any>(null);
  const compare = async () => {
    setBusy(true);
    try { setCmp(await api.post("/cash/scenarios/compare", { ids: pick, scenarios: tpl.map((c) => ({ name: st.data.items.find((x: any) => x.code === c)?.name, levers: [{ type: "stress_template", template: c }] })) })); }
    catch (e: any) { toast("err", e?.message ?? "Could not compare."); } finally { setBusy(false); }
  };
  const openOne = async (id: string) => setOpen(await api.get(`/cash/scenarios/${id}`));
  const archive = async (id: string) => { try { await api.post(`/cash/scenarios/${id}/status`, { status: "archived" }); list.refetch(); } catch (e: any) { toast("err", e?.message); } };
  const optimise = async (id: string) => { try { setBusy(true); const r = await api.post<any>(`/cash/scenarios/${id}/optimise`, {}); toast(r.needed ? "info" : "ok", r.needed ? `Smallest fix found: ${r.actions.map((a: any) => a.label).join("; ") || "none possible"}` : "No fix needed for this scenario."); openOne(id); }
    catch (e: any) { toast("err", e?.message); } finally { setBusy(false); } };
  const selected = pick.length + tpl.length;
  return (
    <div>
      <PageHeader screenId="cash-scenarios" title="Scenarios" subtitle="Saved what-ifs, bank and built-in stress tests, side-by-side comparison and optimiser results." />
      <CashNav />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Saved scenarios">
          {list.isLoading ? <Skeleton /> : !list.data?.items?.length ? <EmptyState title="No saved scenarios yet">Move the levers in the Studio and choose Save scenario.</EmptyState> :
            <ul className="divide-y divide-line">{list.data.items.map((s: any) => <li key={s.id} className="flex items-start justify-between gap-2 py-2">
              <label className="flex gap-2"><input type="checkbox" checked={pick.includes(s.id)} disabled={!pick.includes(s.id) && selected >= 4} onChange={(e) => setPick(e.target.checked ? [...pick, s.id] : pick.filter((x) => x !== s.id))} />
                <span><span className="font-medium">{s.name}</span> <span className="text-xs text-ink-muted">v{s.version} · {s.status}</span><span className="block text-xs text-ink-muted">{s.levers.map((l: any) => l.label).join(" · ")}</span></span></label>
              <span className="flex shrink-0 gap-1"><button type="button" className="btn btn-ghost btn-sm" onClick={() => openOne(s.id)}>Open</button>{canEdit && <><button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => optimise(s.id)}>Find fix</button><button type="button" className="btn btn-ghost btn-sm" onClick={() => archive(s.id)}>Archive</button></>}</span></li>)}</ul>}
        </Card>
        <Card title="Stress tests">
          {st.isLoading ? <Skeleton /> : <ul className="divide-y divide-line">{st.data.items.map((t: any) => <li key={t.code} className="py-2"><label className="flex gap-2">
            <input type="checkbox" checked={tpl.includes(t.code)} disabled={!tpl.includes(t.code) && selected >= 4} onChange={(e) => setTpl(e.target.checked ? [...tpl, t.code] : tpl.filter((x) => x !== t.code))} />
            <span><span className="font-medium">{t.name}</span> <span className="text-xs text-ink-muted">{t.published_by === "bank" ? "published by the bank" : "built in"}</span><span className="block text-xs text-ink-muted">{t.description}</span></span></label></li>)}</ul>}
        </Card>
      </div>
      <div className="mt-3 flex items-center gap-3"><button type="button" className="btn btn-primary" disabled={!selected || busy} onClick={compare}>{busy ? "Simulating…" : `Compare ${selected || ""} side by side`}</button><span className="text-sm text-ink-muted">Up to four. Each is simulated, so this takes a few seconds.</span></div>
      {cmp && <Card title="Comparison" className="mt-4">
        <CompareChart cmp={cmp} />
        <div className="mt-3 overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Scenario</th><th className="text-right">Low point</th><th>Week</th><th className="text-right">Peak breach chance</th><th className="text-right">Bad case low (P10)</th><th className="text-right">Worst shortfall</th><th className="p-2 text-right">Days of cash</th></tr></thead>
          <tbody><tr className="border-t border-line"><td className="p-2 font-medium">Base case</td><td className="ai-num text-right">{M(cmp.base.low)}</td><td /><td className="ai-num text-right">{pct(cmp.base.peak_bps)}</td><td /><td /><td /></tr>
            {cmp.scenarios.map((s: any, i: number) => <tr key={i} className="border-t border-line"><td className="p-2 font-medium"><i className="mr-2 inline-block h-2.5 w-3.5 rounded-sm" style={{ background: CMP_COLORS[i] }} />{s.name}</td><td className="ai-num text-right">{M(s.low)}</td><td>W{s.low_week}</td>
              <td className="ai-num text-right">{pct(s.peak_bps)}</td><td className="ai-num text-right">{M(s.p10_low)}</td><td className="ai-num text-right">{M(s.shortfall)}</td><td className="ai-num p-2 text-right">{s.days_of_cash ?? "–"}</td></tr>)}</tbody></table></div>
      </Card>}
      {open && <Card title={open.name} className="mt-4" actions={<button type="button" className="btn btn-ghost btn-sm" onClick={() => setOpen(null)}>Close</button>}>
        <h4 className="text-sm font-semibold">Levers</h4><ul className="list-disc pl-5 text-sm">{open.levers.map((l: any, i: number) => <li key={i}>{l.label}</li>)}</ul>
        {open.metrics?.low && <p className="mt-2 text-sm">Last simulated: low point <span className="ai-num">{M(open.metrics.low)}</span> in week {open.metrics.low_week}, peak breach chance <span className="ai-num">{pct(open.metrics.peak_bps)}</span>.</p>}
        <h4 className="mt-3 text-sm font-semibold">History</h4><ul className="text-sm">{open.versions.map((v: any) => <li key={v.version}>v{v.version} · {new Date(v.at).toLocaleString()} · {v.note || "Changed"} · {v.levers.length} lever(s)</li>)}</ul>
        {open.opt_runs?.length > 0 && <><h4 className="mt-3 text-sm font-semibold">Optimiser runs</h4><ul className="text-sm">{open.opt_runs.map((o: any) => <li key={o.id}>{new Date(o.created_at).toLocaleString()} · {o.actions.map((a: any) => a.label).join("; ") || "no action needed"} · cost <span className="ai-num">{M(o.cost)}</span> · {o.verified ? "verified" : "not verified"} · {o.status}</li>)}</ul></>}
      </Card>}
    </div>
  );
}

const CMP_COLORS = ["var(--green-700)", "var(--neg-500)", "var(--cash-scenario)", "var(--warn-700)"];

function CompareChart({ cmp }: { cmp: any }) {
  const all = [...cmp.base.expected, ...cmp.scenarios.flatMap((s: any) => s.expected)].map(n);
  const lo = Math.min(...all) * 0.99, hi = Math.max(...all) * 1.01, x0 = 60, x1 = 880;
  const X = (i: number) => x0 + i * ((x1 - x0) / Math.max(cmp.base.expected.length - 1, 1)), Y = (v: number) => 16 + ((hi - v) / (hi - lo || 1)) * 200;
  const path = (a: string[]) => a.map((v, i) => `${i ? "L" : "M"}${X(i)},${Y(n(v)).toFixed(1)}`).join(" ");
  return (
    <svg viewBox="0 0 900 240" width="100%" role="img" aria-label="Expected cash for each scenario against the base case">
      <path d={path(cmp.base.expected)} fill="none" stroke="var(--cash-ghost)" strokeWidth={2} strokeDasharray="5 4" />
      {cmp.scenarios.map((s: any, i: number) => { const lw = s.low_week - 1; return <g key={i}><path d={path(s.expected)} fill="none" stroke={CMP_COLORS[i]} strokeWidth={2.6} /><circle cx={X(lw)} cy={Y(n(s.expected[lw]))} r={5} fill={CMP_COLORS[i]} stroke="#fff" strokeWidth={2} /></g>; })}
      {[lo, (lo + hi) / 2, hi].map((v) => <text key={v} x={x0 - 6} y={Y(v) + 4} textAnchor="end" fontSize={11} fill="var(--ink-muted)" className="ai-num">{compact(v)}</text>)}
      {cmp.base.expected.map((_: any, i: number) => (i % 2 === 0 ? <text key={i} x={X(i)} y={232} textAnchor="middle" fontSize={11} fill="var(--ink-muted)">W{i + 1}</text> : null))}
    </svg>
  );
}

// ---- CUI-04 Accuracy and the Forecast Coach -------------------------------------------------------------------------------------------------------------------
export function CashAccuracy() {
  useScreen("cash-accuracy", "Forecast accuracy");
  const canEdit = useCan("liquidity.forecast.edit");
  const a = useGet<any>("/cash/accuracy", undefined, { refetchInterval: (q: any) => (q.state.data?.running ? 5000 : false) } as any);
  const snaps = useGet<any>("/cash/snapshots", { kind: "backtest" });
  const [sel, setSel] = useState<string | null>(null);
  const one = useGet<any>(sel ? `/cash/accuracy/${sel}` : null);
  const coach = useGet<any>("/cash/coach");
  const run = async () => { try { await api.post("/cash/backtest", {}); toast("info", "Backtesting 26 weeks. This takes a minute or two."); a.refetch(); } catch (e: any) { toast("err", e?.message); } };
  const askCoach = async () => { try { await api.post("/cash/coach", {}); coach.refetch(); toast("ok", "The Coach's suggestions are in your proposals inbox."); } catch (e: any) { toast("err", e?.message); } };
  return (
    <div>
      <PageHeader screenId="cash-accuracy" title="Forecast accuracy" subtitle="How past projections compared with what happened, why they were wrong, and what to change." actions={canEdit && <button type="button" className="btn btn-secondary" onClick={run} disabled={!!a.data?.running}>{a.data?.running ? "Backtesting…" : "Rerun the backtest"}</button>} />
      <CashNav />
      {a.isLoading ? <Skeleton /> : a.error ? <ErrorState error={a.error} /> : !a.data.horizons.length ? <EmptyState title="No backtest yet" action={canEdit && <button type="button" className="btn btn-primary" onClick={run}>Run the backtest</button>}>The backtest reruns the engine as of each of the last 26 weeks, using only what was known then.</EmptyState> : <>
        <div className="grid gap-4 md:grid-cols-3">
          <div className="ai-card"><div className="text-sm text-ink-muted">Actuals inside the 80% range</div><div className="cf-kv" style={{ color: a.data.coverage_bps >= 7200 && a.data.coverage_bps <= 8800 ? "var(--green-900)" : "var(--neg-700)" }}>{pct(a.data.coverage_bps)}</div><div className="text-sm text-ink-muted">Target about 80% (72–88%) · {a.data.snapshots} backtested weeks</div></div>
          <div className="ai-card md:col-span-2"><div className="text-sm text-ink-muted">Error by horizon (net flow, WAPE) and bias</div>
            <table className="mt-1 w-full text-sm"><thead><tr className="text-left text-ink-muted"><th>Horizon</th><th className="text-right">Error</th><th className="text-right">Bias</th><th className="text-right">In range</th><th className="text-right">Snapshots</th></tr></thead>
              <tbody>{a.data.horizons.map((h: any) => <tr key={h.horizon} className="border-t border-line"><td className="py-1">{h.horizon}</td><td className="ai-num text-right">{pct(h.wape_bps)}</td><td className="ai-num text-right">{M(h.bias)}</td><td className="ai-num text-right">{pct(h.coverage_bps)}</td><td className="ai-num text-right">{h.n}</td></tr>)}</tbody></table></div>
        </div>
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <Card title="Where the error came from (last six backtests, four-week horizon)">
            <table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th>Category</th><th className="text-right">Timing</th><th className="text-right">Amount</th><th className="text-right">Missing</th><th className="text-right">Unexpected</th></tr></thead>
              <tbody>{Object.entries(a.data.attribution).map(([c, v]: any) => <tr key={c} className="border-t border-line"><td className="py-1">{a.data.names?.[c] ?? c}</td><td className="ai-num text-right">{M(v.timing)}</td><td className="ai-num text-right">{M(v.amount)}</td><td className="ai-num text-right">{M(v.missing)}</td><td className="ai-num text-right">{M(v.unexpected)}</td></tr>)}</tbody></table>
            <p className="mt-2 text-xs text-ink-muted">Timing: right amount, wrong week. Missing: cash no forecast item explained (new invoices are covered by the run rate). Unexpected: forecast items that did not happen.</p>
          </Card>
          <Card title="Forecast Coach" actions={canEdit && <button type="button" className="btn btn-secondary btn-sm" onClick={askCoach}>Make suggestions</button>}>
            {coach.isLoading ? <Skeleton rows={3} /> : coach.error ? <ErrorState error={coach.error} /> : <FactProvider facts={coach.data.facts}>
              <ul className="space-y-2 text-sm">{coach.data.notes.map((x: any, i: number) => <li key={i}><Segments segs={x.segments} /></li>)}{!coach.data.notes.length && <li className="text-ink-muted">Nothing to suggest right now.</li>}</ul>
              <p className="mt-2 text-xs text-ink-muted">Suggestions go to your proposals inbox. Nothing changes until you accept one.</p></FactProvider>}
          </Card>
        </div>
        <Card title="One backtest in detail" className="mt-4" actions={<select className="input !w-auto" aria-label="Backtest date" value={sel ?? ""} onChange={(e) => setSel(e.target.value || null)}><option value="">Pick a date</option>{(snaps.data?.items ?? []).map((s: any) => <option key={s.id} value={s.id}>{s.as_of}</option>)}</select>}>
          {!sel ? <p className="text-sm text-ink-muted">Pick a past date to see its range and expected line against what happened.</p> : one.isLoading ? <Skeleton /> : one.data && <>
            <ForecastVsActual weeks={one.data.weeks} />
            <p className="text-xs text-ink-muted">Shaded: the 80% range as projected on {one.data.snapshot.as_of}. Dashed: expected. Dark: actual week-end balances.</p></>}
        </Card>
      </>}
    </div>
  );
}

// ---- CUI-05 Assumptions --------------------------------------------------------------------------------------------------------------------------------------------
export function CashAssumptions() {
  useScreen("cash-assumptions", "Assumptions");
  const canEdit = useCan("liquidity.forecast.edit");
  const a = useGet<any>("/cash/assumptions");
  const [st, setSt] = useState<any>(null);
  const [buf, setBuf] = useState<Record<string, string>>({});
  const [ov, setOv] = useState<Record<string, string>>({});
  if (a.isLoading) return <Skeleton />;
  if (a.error) return <ErrorState error={a.error} />;
  const s = st ?? a.data.settings;
  const saveSt = async () => { try { await api.put("/cash/assumptions/settings", { comfort_bps: s.comfort_bps, paths: s.paths, interactive_paths: s.interactive_paths, balance_basis: s.balance_basis, fx_vol: s.fx_vol, bank_view_opt_in: !!s.bank_view_opt_in }); toast("ok", "Saved. The next refresh uses these settings."); a.refetch(); setSt(null); } catch (e: any) { toast("err", e?.message); } };
  const saveBuf = async (b: any) => { try { await api.post("/cash/assumptions/buffers", { scope_type: b.scope_type, scope_id: b.scope_id, kind: b.kind, amount: buf[b.id], currency: b.currency, label: b.label }); toast("ok", "Saved."); a.refetch(); } catch (e: any) { toast("err", e?.message); } };
  const saveOv = async (ref: string, clear = false) => { try { await api.put(`/cash/assumptions/profiles/${ref}`, clear ? { clear: true } : { mean_days: Number(ov[ref]), note: "Set on the Assumptions page" }); toast("ok", "Saved."); a.refetch(); } catch (e: any) { toast("err", e?.message); } };
  return (
    <div>
      <PageHeader screenId="cash-assumptions" title="Assumptions" subtitle="Buffers, covenants, simulation settings and how each customer pays." />
      <CashNav />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Buffers, covenants and ceilings">
          <table className="w-full text-sm"><tbody>{a.data.buffers.map((b: any) => <tr key={b.id} className="border-t border-line first:border-0"><td className="py-2"><div className="font-medium">{b.label || b.kind}</div><div className="text-xs text-ink-muted">{b.kind} · {b.scope_type}{b.source === "bank" ? " · set by the bank" : ""}</div></td>
            <td className="text-right">{canEdit ? <form className="flex justify-end gap-1" onSubmit={(e) => { e.preventDefault(); saveBuf(b); }}><input className="input !w-36 text-right" inputMode="decimal" aria-label={`${b.label} amount`} defaultValue={b.amount} onChange={(e) => setBuf({ ...buf, [b.id]: e.target.value })} /><button className="btn btn-ghost btn-sm" disabled={!buf[b.id]}>Save</button></form> : <span className="ai-num">{M(b.amount, b.currency)}</span>}</td></tr>)}</tbody></table>
        </Card>
        <Card title="Simulation settings">
          <div className="grid gap-2 sm:grid-cols-2 text-sm">
            <label>Comfort level for breach chance (%)<input className="input" type="number" min={1} max={50} step={0.5} disabled={!canEdit} value={s.comfort_bps / 100} onChange={(e) => setSt({ ...s, comfort_bps: Math.round(Number(e.target.value) * 100) })} /></label>
            <label>Simulated paths (refresh)<input className="input" type="number" min={200} max={5000} step={100} disabled={!canEdit} value={s.paths} onChange={(e) => setSt({ ...s, paths: Number(e.target.value) })} /></label>
            <label>Simulated paths (interactive)<input className="input" type="number" min={100} max={2000} step={100} disabled={!canEdit} value={s.interactive_paths} onChange={(e) => setSt({ ...s, interactive_paths: Number(e.target.value) })} /></label>
            <label>Balance basis<select className="input" disabled={!canEdit} value={s.balance_basis} onChange={(e) => setSt({ ...s, balance_basis: e.target.value })}><option value="available">Available</option><option value="ledger">Ledger</option><option value="collected">Collected</option></select></label>
            {Object.entries(s.fx_vol ?? {}).map(([c, v]: any) => <label key={c}>{c} volatility (a year, %)<input className="input" type="number" min={1} max={60} step={0.5} disabled={!canEdit} value={Math.round(v * 1000) / 10} onChange={(e) => setSt({ ...s, fx_vol: { ...s.fx_vol, [c]: Number(e.target.value) / 100 } })} /></label>)}
            <label className="flex items-center gap-2 sm:col-span-2"><input type="checkbox" disabled={!canEdit} checked={!!s.bank_view_opt_in} onChange={(e) => setSt({ ...s, bank_view_opt_in: e.target.checked })} />Let the bank see our liquidity risk (totals only)</label>
          </div>
          {canEdit && st && <div className="mt-3"><button type="button" className="btn btn-primary" onClick={saveSt}>Save settings</button></div>}
        </Card>
      </div>
      <Card title="How customers pay" className="mt-4">
        <p className="mb-2 text-sm text-ink-muted">Learned from the last 24 months of paid invoices: business days after the due date, on average. Customers with fewer than eight paid invoices use their segment or the company average. An override wins until you clear it.</p>
        <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Customer</th><th>Segment</th><th className="text-right">Days after due</th><th className="text-right">Paid within 90 days</th><th>Based on</th><th className="text-right">Override</th></tr></thead>
          <tbody>{a.data.profiles.map((p: any) => <tr key={p.ref} className="border-t border-line"><td className="p-2">{p.name}</td><td>{p.segment ?? "–"}</td><td className="ai-num text-right">{p.mean_days}</td><td className="ai-num text-right">{(p.pay_prob_90d * 100).toFixed(1)}%</td><td>{p.basis === "own" ? `${p.n} invoices` : p.basis}</td>
            <td className="p-2 text-right">{p.override ? <span className="ai-num">{p.override.mean_days} days {canEdit && <button type="button" className="btn btn-ghost btn-sm" onClick={() => saveOv(p.ref, true)}>Clear</button>}</span> : canEdit &&
              <form className="flex justify-end gap-1" onSubmit={(e) => { e.preventDefault(); saveOv(p.ref); }}><input className="input !w-20 text-right" type="number" step={0.5} min={-30} max={120} aria-label={`Override for ${p.name}`} onChange={(e) => setOv({ ...ov, [p.ref]: e.target.value })} /><button className="btn btn-ghost btn-sm" disabled={!ov[p.ref]}>Set</button></form>}</td></tr>)}</tbody></table></div>
      </Card>
      <Card title="Categories" className="mt-4"><div className="grid gap-1 text-sm md:grid-cols-3">{a.data.categories.map((c: any) => <div key={c.code}>{c.name} <span className="text-xs text-ink-muted">· {c.direction}{c.never_defer ? " · never deferred" : c.deferrable ? " · deferrable by default" : ""}</span></div>)}</div></Card>
    </div>
  );
}

// ---- CUI-06 Data inputs ----------------------------------------------------------------------------------------------------------------------------------------------
export function CashInputs() {
  useScreen("cash-inputs", "Data inputs");
  const canEdit = useCan("liquidity.forecast.edit");
  const r = useGet<any>("/cash/inputs");
  const [res, setRes] = useState<Record<string, any>>({});
  const upload = async (kind: string, file?: File | null) => {
    if (!file) return;
    const fd = new FormData(); fd.append("file", file);
    try { const out = await api.upload<any>(kind === "plan" ? "/cash/plan-items/import" : `/cash/inputs/${kind}`, fd); setRes({ ...res, [kind]: out }); toast(out.errors?.length ? "info" : "ok", `${out.loaded} rows loaded${out.errors?.length ? `, ${out.errors.length} need attention` : ""}.`); r.refetch(); }
    catch (e: any) { toast("err", e?.message ?? "Could not load the file."); }
  };
  const box = (kind: string, title: string, cols: string, info?: any) => (
    <Card title={title}>
      {info && <p className="text-sm">{kind === "plan" ? `${info.active} active plan items` : `${info.open} open · last loaded ${info.last_load ? new Date(info.last_load).toLocaleString() : "never"}`} <span className="text-xs text-ink-muted">· {info.interface}</span></p>}
      <p className="mt-1 text-xs text-ink-muted">CSV with columns: {cols}</p>
      {canEdit && <input type="file" accept=".csv,text/csv" className="mt-2 text-sm" aria-label={`Upload ${title}`} onChange={(e) => upload(kind, e.target.files?.[0])} />}
      {res[kind]?.errors?.length > 0 && <ul className="mt-2 text-xs text-[var(--neg-700)]">{res[kind].errors.slice(0, 8).map((x: any) => <li key={x.row}>Row {x.row}: {x.error}</li>)}</ul>}
    </Card>
  );
  return (
    <div>
      <PageHeader screenId="cash-inputs" title="Data inputs" subtitle="What feeds the projection and how fresh it is." />
      <CashNav />
      {r.isLoading ? <Skeleton /> : r.error ? <ErrorState error={r.error} /> : <>
        {r.data.snapshot ? <Alert tone="info" title={`Last refresh ${new Date(r.data.snapshot.created_at).toLocaleString()}`}>Sources: {Object.entries(r.data.snapshot.sources ?? {}).map(([k, v]: any) => `${k} ${Object.values(v).filter((x) => typeof x === "number").join("/")}`).join(" · ")}</Alert> : <Alert tone="warn">There is no saved projection yet.</Alert>}
        <div className="mt-4 grid gap-4 md:grid-cols-3">
          {box("ar", "Customer invoices (AR)", "ref, counterparty, currency, amount, issue_date, due_date (optional: paid_date, segment)", r.data.ar)}
          {box("ap", "Supplier bills (AP)", "ref, counterparty, currency, amount, issue_date, due_date (optional: paid_date)", r.data.ap)}
          {box("plan", "Budget and plan items", "date, amount, direction, category, description (optional: currency, probability_pct, deferrable, latest_date)", r.data.plan)}
        </div>
        <p className="mt-3 text-sm text-ink-muted">{r.data.erp.note} Balances, scheduled payments, recurring series, loan schedules, FX deals and issued checks come straight from the portal.</p>
      </>}
    </div>
  );
}

// ---- CUI-08 SAM: client liquidity risk ----------------------------------------------------------------------------------------------------------------------------------
export function BoCashRisk() {
  useScreen("bo-cash-risk", "Client liquidity risk");
  const r = useGet<any>("/sam/cash/overview");
  return (
    <div>
      <PageHeader screenId="bo-cash-risk" title="Client liquidity risk" subtitle="Clients who opted in, ranked by their chance of dropping below their own buffer. Totals only; never their flows or counterparties." />
      {r.isLoading ? <Skeleton /> : r.error ? <ErrorState error={r.error} /> : <>
        <Card title={`${r.data.opted_in} client${r.data.opted_in === 1 ? "" : "s"} sharing`} pad={false}>
          <table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Client</th><th>As of</th><th className="text-right">Lowest expected cash</th><th>Week</th><th className="text-right">Buffer</th><th className="p-2 text-right">Peak breach chance</th></tr></thead>
            <tbody>{r.data.items.map((c: any) => <tr key={c.company} className="border-t border-line"><td className="p-2 font-medium">{c.company}</td><td>{c.as_of ?? "–"}</td><td className="ai-num text-right">{M(c.low)}</td><td>{c.low_week ?? "–"}</td><td className="ai-num text-right">{M(c.buffer)}</td>
              <td className="ai-num p-2 text-right" style={{ color: (c.peak_bps ?? 0) > 1500 ? "var(--neg-700)" : undefined }}>{pct(c.peak_bps)}</td></tr>)}{!r.data.items.length && <tr><td colSpan={6} className="p-3 text-ink-muted">No client shares its projection yet.</td></tr>}</tbody></table>
        </Card>
        <Card title="Stress tests published by the bank" className="mt-4"><ul className="text-sm">{r.data.templates.map((t: any) => <li key={t.code}>{t.name} <span className="text-xs text-ink-muted">· {t.code}</span></li>)}{!r.data.templates.length && <li className="text-ink-muted">None yet.</li>}</ul>
          <p className="mt-2 text-xs text-ink-muted">Publish one with POST /sam/cash/stress-templates; every client sees it under Scenarios.</p></Card>
      </>}
    </div>
  );
}
