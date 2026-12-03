import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Alert, Card, ErrorState, PageHeader, Skeleton } from "@/components/ui/Layout";
import { useCan, toast } from "@/lib/store";
import { FactProvider, Segments } from "@/features/ai/Facts";
import { PlanList } from "@/features/ai/Parts";
import { compact } from "@/features/ai/Marks";
import { BreachStrip, ChangeWaterfall, DailyChart, FanChart, FLOW_LEGEND, MirrorBars, Tornado } from "./charts";
import { useCashAgent } from "./useCashAgent";

/** CUI-01 Cash Flow Studio: the 13-week projection, what-if levers that rerun live, the Scenario Simulator and the Cash Navigator. */
const n = (v: any) => Number(v ?? 0);
const M = (v: any) => compact(n(v));
const pct = (bps: number) => (bps < 100 ? "<1%" : `${Math.round(bps / 100)}%`);

export function CashNav() {
  const tabs = [["/liquidity/forecast", "Studio"], ["/liquidity/forecast/flows", "Flows"], ["/liquidity/forecast/scenarios", "Scenarios"], ["/liquidity/forecast/accuracy", "Accuracy"],
    ["/liquidity/forecast/assumptions", "Assumptions"], ["/liquidity/forecast/inputs", "Data inputs"]];
  const here = typeof window !== "undefined" ? window.location.pathname : "";
  return <nav aria-label="Cash projection" className="mb-4 flex flex-wrap gap-1">{tabs.map(([to, l]) => <Link key={to} to={to} className={`rounded-lg px-3 py-1.5 text-sm ${here === to ? "bg-[var(--green-50)] font-semibold text-[var(--green-900)]" : "text-ink-muted hover:text-ink"}`}>{l}</Link>)}</nav>;
}

export function CashFlowStudio() {
  useScreen("forecast", "Cash Flow Studio");
  const canEdit = useCan("liquidity.forecast.edit");
  const nav = useNavigate();
  const [scope, setScope] = useState("company");
  const [horizon, setHorizon] = useState<"13w" | "14d">("13w");
  const [view, setView] = useState<"band" | "paths">("band");
  const [values, setValues] = useState<Record<string, any>>({});
  const [setBy, setSetBy] = useState<Record<string, boolean>>({});
  const [extra, setExtra] = useState<any[]>([]);
  const [data, setData] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [fix, setFix] = useState<any>(null);
  const [saveName, setSaveName] = useState<string | null>(null);
  const base = useGet<any>("/cash/projection", { scope, horizon }, { retry: false });
  const ctl = useGet<any>("/cash/controls", undefined, { retry: false });
  const status = useGet<any>("/cash/status", undefined, { refetchInterval: (q: any) => (q.state.data?.running ? 4000 : false) } as any);
  const changed = Object.values(values).some((v) => v && v !== 0) || extra.length > 0;
  const levers = extra;
  const seq = useRef(0);

  const rerun = useCallback(async (simulate: boolean) => {
    const my = ++seq.current;
    if (!changed) { setData(null); return; }
    try {
      setBusy(true);
      const r = await api.post<any>("/cash/run", { scope, horizon, controls: values, levers, simulate });
      if (my === seq.current) setData(r);
    } catch (e: any) { toast("err", e?.message ?? "Could not rerun the projection."); }
    finally { if (my === seq.current) setBusy(false); }
  }, [scope, horizon, values, levers, changed]);

  useEffect(() => { // CP-33: fast path at once, the Monte Carlo after a pause
    const a = setTimeout(() => rerun(false), 90);
    const b = setTimeout(() => rerun(true), 700);
    return () => { clearTimeout(a); clearTimeout(b); };
  }, [rerun]);

  const shown = changed ? data ?? base.data : base.data;
  const sim = useCashAgent("cash_simulator");
  const navg = useCashAgent("cash_navigator");
  const [mode, setMode] = useState<"whatif" | "ask">("whatif");
  const [q, setQ] = useState("");

  const applyLevers = useCallback((lv: any[]) => {
    const controls: any[] = ctl.data?.controls ?? [];
    const nv: Record<string, any> = {}; const sb: Record<string, boolean> = {}; const rest: any[] = [];
    for (const l of lv) {
      const c = controls.find((c) => (c.id === "late" && l.type === "delay_receipts" && l.counterparty === c.lever.counterparty) || (c.id === "haircut" && l.type === "receipts_haircut" && !l.weeks && !l.counterparty)
        || (c.id === "fx" && l.type === "fx_shock" && l.currency === "EUR") || (c.id === "revolver" && l.type === "facility_draw") || (c.id === "capex" && l.type === "defer_payment" && l.flow_key === c.lever.flow_key)
        || (c.id === "tax" && l.type === "prepay_payment" && l.flow_key === c.lever.flow_key));
      if (!c) { rest.push(l); continue; }
      nv[c.id] = c.kind === "toggle" ? true : c.id === "revolver" ? Math.round(n(l.amount) / 1_000_000) : c.id === "late" ? l.weeks : Math.abs(n(l.pct)) * (c.id === "fx" ? Math.sign(n(l.pct)) : 1);
      sb[c.id] = true;
    }
    setValues(nv); setSetBy(sb); setExtra(rest); setFix(null);
  }, [ctl.data]);

  const askAgent = async () => {
    const text = q.trim(); if (!text) return;
    if (mode === "ask") { await navg.ask(text, { scope }); return; }
    const out = await sim.ask(text, { scope, levers: currentLevers() });
    if (out?.understood && out.levers) applyLevers(out.levers);
    if (out?.fix) setFix(out.fix);
  };
  const currentLevers = () => { // what the panel holds, as typed levers (the Simulator adds to these)
    const controls: any[] = ctl.data?.controls ?? [];
    const out: any[] = [];
    for (const c of controls) { const v = values[c.id]; if (!v) continue; const lv: any = {}; for (const [k, x] of Object.entries(c.lever)) lv[k] = typeof x === "string" ? (x === "$v" ? v : x.replace("$v", String(v))) : x; out.push(lv); }
    return [...out, ...extra];
  };

  const findFix = async () => {
    try { setBusy(true); const r = await api.post<any>("/cash/optimise", { controls: values, levers }); setFix(r); if (!r.needed) toast("ok", "No fix is needed: the risk is already within the comfort level."); }
    catch (e: any) { toast("err", e?.message ?? "The optimiser could not run."); } finally { setBusy(false); }
  };
  const applyFix = () => { if (!fix?.levers?.length) return; applyLevers([...currentLevers(), ...fix.levers]); };
  const sendFix = async () => {
    try { const r = await api.post<any>(`/cash/opt-runs/${fix.opt_run_id}/propose`, {}); toast("ok", "Sent for approval. It is in your proposals inbox; accepting it creates drafts that go through normal approvals."); setFix({ ...fix, proposal_id: r.proposal_id }); }
    catch (e: any) { toast("err", e?.message ?? "Could not send it."); }
  };
  const save = async () => {
    if (!saveName?.trim()) return;
    try { await api.post("/cash/scenarios", { name: saveName.trim(), levers: currentLevers(), note: "Saved from the Studio" }); toast("ok", "Scenario saved. Find it under Scenarios."); setSaveName(null); }
    catch (e: any) { toast("err", e?.message ?? "Could not save the scenario."); }
  };
  const reset = () => { setValues({}); setSetBy({}); setExtra([]); setFix(null); sim.clear(); };
  const refresh = async () => { try { await api.post("/cash/refresh", {}); toast("info", "Refreshing the projection. This takes a few seconds."); status.refetch(); } catch (e: any) { toast("err", e?.message ?? "Could not refresh."); } };
  useEffect(() => { if (status.data && !status.data.running && status.data.fresh) { base.refetch(); ctl.refetch(); } }, [status.data?.running]); // eslint-disable-line react-hooks/exhaustive-deps

  const facts = useMemo(() => ({ ...(shown?.narrative?.facts ?? {}), ...(sim.answer?.facts ?? {}), ...(navg.answer?.facts ?? {}) }), [shown, sim.answer, navg.answer]);

  if (base.isLoading) return <div><PageHeader screenId="forecast" title="Cash Flow Studio" /><Skeleton rows={8} /></div>;
  if (base.error) return <div><PageHeader screenId="forecast" title="Cash Flow Studio" /><CashNav /><ErrorState error={base.error} retry={() => base.refetch()} /></div>;
  const d = shown;
  const k = d.kpis;
  const buffer = n(d.buffer);
  const cur = d.scenario ?? d.base;
  const weeks = d.weeks;
  return (
    <FactProvider facts={facts}>
      <PageHeader screenId="forecast" title={horizon === "14d" ? "14-day cash projection" : "13-week cash projection"}
        subtitle={<>{d.scope_label} · {d.currency} · {d.saved ? `refreshed ${new Date(status.data?.snapshot?.created_at ?? d.as_of).toLocaleString()}` : "not saved yet: refreshing in the background"} · {d.paths.toLocaleString()} simulated paths</>}
        actions={<div className="flex flex-wrap items-center gap-2">
          <select className="input !w-auto" aria-label="Scope" value={scope} onChange={(e) => setScope(e.target.value)}>{d.scopes.map((s: any) => <option key={s.id} value={s.id}>{s.label}</option>)}</select>
          <div className="seg inline-flex overflow-hidden rounded-lg border border-line" role="group" aria-label="Horizon">
            {(["13w", "14d"] as const).map((h) => <button key={h} type="button" className={`px-3 py-1.5 text-sm ${horizon === h ? "bg-[var(--ink)] text-white" : "bg-white"}`} onClick={() => setHorizon(h)}>{h === "13w" ? "13 weeks" : "14 days"}</button>)}
          </div>
          {horizon === "13w" && <div className="inline-flex overflow-hidden rounded-lg border border-line" role="group" aria-label="View">
            {(["band", "paths"] as const).map((v) => <button key={v} type="button" className={`px-3 py-1.5 text-sm ${view === v ? "bg-[var(--ink)] text-white" : "bg-white"}`} onClick={() => setView(v)}>{v === "band" ? "Range" : "Paths"}</button>)}
          </div>}
          <button type="button" className="btn btn-secondary" onClick={reset} disabled={!changed}>Reset to base</button>
          {canEdit && (saveName == null ? <button type="button" className="btn btn-primary" onClick={() => setSaveName("")} disabled={!changed}>Save scenario</button> :
            <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); save(); }}><input className="input !w-48" autoFocus aria-label="Scenario name" placeholder="Name this scenario" value={saveName} onChange={(e) => setSaveName(e.target.value)} maxLength={120} /><button className="btn btn-primary">Save</button><button type="button" className="btn btn-ghost" onClick={() => setSaveName(null)}>Cancel</button></form>)}
          {canEdit && <button type="button" className="btn btn-ghost" onClick={refresh} disabled={!!status.data?.running}>{status.data?.running ? "Refreshing…" : "Refresh"}</button>}
        </div>} />
      <CashNav />
      {d.notes?.length > 0 && <Alert tone="warn">{d.notes.join(" ")}</Alert>}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="ai-card"><div className="text-sm text-ink-muted">Cash today</div><div className="cf-kv">{M(k.cash_today)}</div><div className="text-sm text-ink-muted">Opening balance, {d.scope_label.toLowerCase()}</div></div>
        <div className="ai-card"><div className="text-sm text-ink-muted">Lowest point (expected)</div><div className="cf-kv" style={{ color: n(k.low) < buffer ? "var(--neg-700)" : undefined }}>{M(k.low)}</div><div className="text-sm text-ink-muted">Week {k.low_week} · w/c {weeks[k.low_week - 1]?.label}</div></div>
        <div className="ai-card"><div className="text-sm text-ink-muted">Chance of going below buffer</div><div className="cf-kv" style={{ color: k.peak_bps > d.comfort_bps ? "var(--neg-700)" : "var(--green-900)" }}>{pct(k.peak_bps)}</div><div className="text-sm text-ink-muted">{buffer ? <>Buffer <span className="ai-num font-semibold">{M(buffer)}</span> · comfort {pct(d.comfort_bps)}</> : "No buffer set for this scope"}</div></div>
        <div className="ai-card"><div className="text-sm text-ink-muted">Headroom at the low point</div><div className="cf-kv">{M(k.headroom)}</div><div className="text-sm text-ink-muted">Cash{scope === "company" ? ` + undrawn revolver (${M(d.facility.undrawn)})` : ""} − buffer</div></div>
      </div>

      <div className="mt-4 flex flex-wrap items-start gap-5">
        <div className="flex min-w-0 flex-[999_1_720px] flex-col gap-4">
          <section className="ai-card" aria-label="Projection chart">
            <div className="flex flex-wrap items-baseline justify-between gap-2"><h3>Projected cash · next {horizon === "14d" ? "14 business days" : "13 weeks"}</h3>
              <span className="text-sm text-ink-muted">Expected line with 80% range{d.actuals?.length ? " · actuals for the last 4 weeks" : ""}{busy ? " · updating…" : d.scenario && !d.scenario_from_paths ? " · quick estimate, simulating…" : ""}</span></div>
            {horizon === "14d" && d.daily ? <DailyChart days={d.daily.days} p10={d.daily.p10} p50={d.daily.p50} p90={d.daily.p90} scenario={d.daily.scenario} buffer={buffer} /> :
              <FanChart weeks={weeks} base={d.base} scenario={d.scenario} actuals={d.actuals ?? []} buffer={buffer} view={view} paths={d.paths_sample} />}
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-muted">
              <span><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: "var(--ink)" }} />Actual</span>
              <span><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: "var(--green-700)" }} />{d.scenario ? "Scenario (expected)" : "Expected"}</span>
              <span><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: "var(--cash-band)" }} />80% range</span>
              {d.scenario && <span><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: "var(--cash-ghost)" }} />Base case</span>}
              {buffer > 0 && <span><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: "var(--cash-buffer)" }} />Buffer {M(buffer)}</span>}
            </div>
          </section>
          <section className="ai-card" aria-label="Chance of breach by period">
            <div className="flex items-baseline justify-between gap-2"><h3>Chance of dropping below the buffer, by {horizon === "14d" ? "day" : "week"}</h3><span className="text-sm text-ink-muted">From {d.paths.toLocaleString()} simulated paths</span></div>
            {horizon === "14d" && d.daily ? <BreachStrip values={d.daily.breach_bps} labels={d.daily.days.map((x: string) => x.slice(8))} comfort={d.comfort_bps} /> : <BreachStrip values={cur.breach_bps} labels={weeks.map((w: any) => `W${w.n}`)} comfort={d.comfort_bps} />}
          </section>
          <div className="grid gap-4 md:grid-cols-2">
            <section className="ai-card" aria-label="Weekly inflows and outflows">
              <h3>What comes in and goes out</h3><div className="text-sm text-ink-muted">Inflows up, outflows down, net as dots · click a bar for its flows</div>
              <MirrorBars groups={d.flows.groups} net={d.flows.net} onPick={(w) => nav(`/liquidity/forecast/flows?week=${w}`)} />
              <div className="mt-2 flex flex-wrap gap-3 text-xs text-ink-muted">{FLOW_LEGEND.map((x) => <span key={x.c}><i className="mr-1.5 inline-block h-2.5 w-3.5 rounded-sm align-[-1px]" style={{ background: x.color }} />{x.l}</span>)}</div>
            </section>
            <section className="ai-card" aria-label="What moves the low point most">
              <h3>What moves the low point most</h3><div className="text-sm text-ink-muted">Change in lowest expected cash if each lever is pushed to its limit</div>
              {ctl.data ? <Tornado items={ctl.data.tornado} /> : <Skeleton rows={4} />}
            </section>
          </div>
          <section className="ai-card" aria-label="Largest known items">
            <div className="flex items-baseline justify-between gap-2"><h3>Largest known items in the window</h3><Link className="text-sm" to="/liquidity/forecast/flows">All flows</Link></div>
            <div className="mt-2 overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-ink-muted"><th className="p-2">Week</th><th>Item</th><th>Source</th><th>Certainty</th><th className="p-2 text-right">Amount</th></tr></thead>
              <tbody>{d.known_items.map((r: any, i: number) => <tr key={i} className="border-t border-line"><td className="ai-num p-2">W{r.week} · {new Date(r.date + "T00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" })}</td><td className="font-medium">{r.label}</td>
                <td className="text-ink-muted">{r.source}</td><td><span className={`cf-cert cf-cert-${r.certainty.toLowerCase()}`}>{r.certainty}</span></td>
                <td className="ai-num p-2 text-right font-semibold" style={{ color: n(r.amount) < 0 ? "var(--neg-700)" : "var(--green-900)" }}>{(n(r.amount) < 0 ? "−" : "+") + M(Math.abs(n(r.amount)))}</td></tr>)}</tbody></table></div>
          </section>
        </div>

        <aside className="flex min-w-0 flex-[1_1_340px] flex-col gap-4">
          <section className="cf-agent" aria-label="Cash assistants">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2"><Sparkles size={18} aria-hidden color="var(--green-300)" /><strong className="font-semibold" style={{ fontFamily: "Space Grotesk" }}>{mode === "whatif" ? "Scenario Simulator" : "Cash Navigator"}</strong></div>
              <div className="inline-flex overflow-hidden rounded-lg border border-[#3a4a36] text-xs" role="group" aria-label="Assistant">
                <button type="button" className={`px-2.5 py-1 ${mode === "whatif" ? "bg-[#2a3a27]" : ""}`} onClick={() => setMode("whatif")}>What if</button>
                <button type="button" className={`px-2.5 py-1 ${mode === "ask" ? "bg-[#2a3a27]" : ""}`} onClick={() => setMode("ask")}>Ask</button>
              </div>
            </div>
            <div aria-live="polite">
              {mode === "whatif" ? <p><Segments segs={sim.answer?.understood ? sim.answer.segments : d.narrative.segments} />{sim.answer && !sim.answer.understood ? <span> {sim.answer.text}</span> : null}</p>
                : navg.answer ? <p><Segments segs={navg.answer.segments} /></p> : <p>Ask about the projection: “When is our lowest point?”, “What drives week 6?”, “What changed since Friday?”</p>}
            </div>
            {(mode === "whatif" ? sim : navg).plan.length > 0 && (mode === "whatif" ? sim : navg).status === "running" && <div className="mt-2 text-sm text-[#dde6db]"><PlanList steps={(mode === "whatif" ? sim : navg).plan} /></div>}
            {(mode === "whatif" ? sim : navg).clarify && <div className="mt-3 rounded-lg bg-[#2a3a27] p-3 text-sm"><div className="font-semibold">{(mode === "whatif" ? sim : navg).clarify!.question}</div>
              <div className="mt-2 flex flex-wrap gap-2">{(mode === "whatif" ? sim : navg).clarify!.options.map((o) => <button key={o} type="button" className="cf-agent-btn" onClick={() => (mode === "whatif" ? sim : navg).reply(o)}>{o}</button>)}</div></div>}
            {(mode === "whatif" ? sim : navg).notice && <p className="!text-[#ffb27a]">{(mode === "whatif" ? sim : navg).notice}</p>}
            {mode === "ask" && navg.answer?.blocks?.map((b: any, i: number) => b.type === "waterfall" ? <div key={i} className="mt-3 rounded-lg bg-white p-2"><ChangeWaterfall from={n(b.data.from)} to={n(b.data.to)} causes={b.data.causes} /></div> : null)}
            <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); askAgent(); }}>
              <input className="input min-w-0 flex-1 !text-sm" value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} aria-label={mode === "whatif" ? "Describe a what-if" : "Ask about the projection"}
                placeholder={mode === "whatif" ? "What if EUR drops 8% and we defer the plant capex?" : "Why is week 5 lower than Friday's forecast?"} />
              <button className="cf-agent-btn" disabled={(mode === "whatif" ? sim : navg).status === "running" || !q.trim()}>{(mode === "whatif" ? sim : navg).status === "running" ? "…" : "Go"}</button>
            </form>
            {mode === "whatif" && <div className="mt-3 flex flex-wrap gap-2"><button type="button" className="cf-agent-btn" onClick={findFix} disabled={busy}>Find the smallest fix</button></div>}
            {fix && mode === "whatif" && (
              <div className="mt-3 rounded-lg bg-[#2a3a27] p-3 text-sm">
                {!fix.needed ? <div>No fix needed: the peak risk is already within the comfort level.</div> : !fix.actions?.length ? <div>The revolver and the deferrable items together cannot bring the risk under the comfort level. This needs a funding decision.</div> : <>
                  <div className="font-semibold">Smallest fix {fix.verified ? "(checked by simulation)" : "(not fully verified)"}</div>
                  <ul className="mt-1 list-disc pl-5">{fix.actions.map((a: any, i: number) => <li key={i}>{a.label}{a.kind === "revolver_draw" ? <> · <span className="ai-num">{M(a.amount)}</span></> : null} <span className="text-[#9fb09c]">cost <span className="ai-num">{M(a.cost)}</span></span></li>)}</ul>
                  <div className="mt-1 text-[#dde6db]">Peak risk <span className="ai-num">{pct(fix.before.peak_bps)}</span> → <span className="ai-num">{pct(fix.after.peak_bps)}</span> · total cost about <span className="ai-num">{M(fix.cost)}</span></div>
                  <div className="mt-2 flex flex-wrap gap-2"><button type="button" className="cf-agent-btn" onClick={applyFix}>Set these levers</button>
                    {canEdit && <button type="button" className="cf-agent-btn" onClick={sendFix} disabled={!!fix.proposal_id}>{fix.proposal_id ? "Sent for approval" : "Send for approval"}</button>}</div>
                  <div className="mt-1 text-xs text-[#9fb09c]">Nothing is executed. Accepting the proposal creates drafts that go through normal approvals.</div></>}
              </div>)}
            <div className="ai-num mt-3 text-xs text-[#9fb09c]">Numbers come from the cash engine · the assistant writes the words{(mode === "whatif" ? sim : navg).usage?.models?.length ? ` · ${(mode === "whatif" ? sim : navg).usage!.models!.join(", ")}` : ""}</div>
          </section>

          <section className="ai-card" aria-label="Scenario levers">
            <h3>What if…</h3><div className="mb-1.5 text-sm text-ink-muted">Move a lever; the projection reruns instantly</div>
            {!ctl.data ? <Skeleton rows={5} /> : ctl.data.controls.map((c: any) => <Lever key={c.id} c={c} value={values[c.id]} setBy={!!setBy[c.id]} onChange={(v) => { setValues((x) => ({ ...x, [c.id]: v })); setSetBy((x) => ({ ...x, [c.id]: false })); }} />)}
            {extra.length > 0 && <div className="cf-lever"><div className="text-sm font-semibold">Also in this scenario</div>
              <ul className="mt-1 space-y-1">{extra.map((l, i) => <li key={i} className="flex items-center justify-between gap-2 text-sm"><span>{l.label ?? describe(l)}<span className="cf-set-by">set by Simulator</span></span>
                <button type="button" className="btn btn-ghost btn-sm" aria-label="Remove this change" onClick={() => setExtra((x) => x.filter((_, j) => j !== i))}>×</button></li>)}</ul></div>}
            <div className="mt-2 text-xs text-ink-muted">More levers and stress tests are in <Link to="/liquidity/forecast/scenarios">Scenarios</Link>.</div>
          </section>
        </aside>
      </div>
      <p className="mt-4 text-sm text-ink-muted">Projection as of {new Date(d.as_of + "T00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}. Every number comes from the cash engine; the range is where eight in ten simulated futures land.</p>
    </FactProvider>
  );
}

function describe(l: any): string {
  const t: Record<string, string> = { fx_shock: `${l.currency} ${n(l.pct) > 0 ? "+" : ""}${l.pct}%`, rate_shock: `Rates ${n(l.bps) > 0 ? "+" : ""}${l.bps} bps`, receipts_haircut: `Receipts ${l.pct}% lower`,
    delay_receipts: `Receipts ${l.weeks} week(s) late`, volume_shock: `${l.category} ${l.pct}%`, stress_template: `Stress test: ${l.template}`, facility_freeze: "Revolver unavailable", customer_default: "Customer does not pay" };
  return t[l.type] ?? l.type;
}

function Lever({ c, value, setBy, onChange }: { c: any; value: any; setBy: boolean; onChange: (v: any) => void }) {
  if (c.kind === "toggle") return (
    <div className="cf-lever"><label className="flex cursor-pointer items-center gap-2.5 font-semibold"><input type="checkbox" className="h-5 w-5 accent-[var(--green-700)]" checked={!!value} onChange={(e) => onChange(e.target.checked)} />{c.label}{setBy && <span className="cf-set-by">set by Simulator</span>}</label></div>);
  const v = Number(value ?? 0);
  const badge = !v ? c.zero : c.unit === "weeks" ? `${v} wk${v > 1 ? "s" : ""}` : c.unit === "pct_down" ? `−${v}%` : c.unit === "pct" ? `${v > 0 ? "+" : ""}${v}%` : c.unit === "musd" ? compact(v * 1_000_000) : String(v);
  const id = `lever-${c.id}`;
  return (
    <div className="cf-lever">
      <label htmlFor={id} className="flex justify-between gap-2 font-semibold"><span>{c.label}{setBy && <span className="cf-set-by">set by Simulator</span>}</span><span className="cf-badge">{badge}</span></label>
      <div className="text-xs text-ink-muted">{c.hint}</div>
      <input id={id} type="range" className="cf-range" min={c.min} max={c.max} step={c.step} value={v} onChange={(e) => onChange(Number(e.target.value))} aria-valuetext={badge} />
    </div>
  );
}
