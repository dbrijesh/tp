import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Send, Square } from "lucide-react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Alert, Card, EmptyState, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { BriefView } from "./BriefView";
import { FactProvider } from "./Facts";
import { ClarifyCard, CostFooter, Feedback, Notices, PlanList, RunInspector } from "./Parts";
import { useRun, type FactPub, type ResultData } from "./useRun";

/** Report Analyst (spec 10): ask, watch it work, read the Brief, ask the next thing. */
const SUGGESTIONS = [
  "Why did APAC outflows jump in the last 30 days?",
  "What is my total available balance by entity?",
  "Show payments by rail for last month",
  "Which accounts are below target?",
  "What is the ACH return rate by SEC code this quarter?",
];

interface Done { q: string; brief: any; briefId?: string; results: Record<string, ResultData>; confidence?: { level: string; reason: string }; runId: string | null }

async function newSession(agent = "report_analyst") { return (await api.post<{ id: string }>("/ai/sessions", { agent })).id; }

export function Analyst() {
  useScreen("analyst", "Report Analyst");
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const [sid, setSid] = useState<string | null>(null);
  const [text, setText] = useState(""); const [asked, setAsked] = useState(""); const [done, setDone] = useState<Done[]>([]); const [facts, setFacts] = useState<Record<string, FactPub>>({}); const [inspect, setInspect] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const status = useGet<any>("/ai/status");
  const dashboards = useGet<{ items: any[] }>("/ai/dashboards");
  const run = useRun({ onDone: (s, rid) => { if (s.brief) setDone((d) => [{ q: askedRef.current, brief: s.brief, briefId: s.briefId, results: s.briefResults, confidence: s.confidence, runId: rid }, ...d]); } });
  const askedRef = useRef(""); askedRef.current = asked;
  const s = run.state;
  useEffect(() => { setFacts((f) => ({ ...f, ...s.facts })); }, [s.facts]);
  useEffect(() => { newSession().then(setSid).catch(() => setErr("Could not start a session.")); }, []);

  const watch = useCallback(async (runId: string, label: string) => { setAsked(label); await run.watch(runId); }, [run]);
  const ask = useCallback(async (q: string, context: Record<string, any> = {}) => {
    if (!sid || !q.trim()) return; setErr(null); setAsked(q); setText("");
    await run.send(sid, q.trim(), context);
  }, [sid, run]);

  // arrive with ?q=, ?pack= or ?recipe= (from the Ask bar and the library)
  const started = useRef(false);
  useEffect(() => {
    if (!sid || started.current) return;
    const q = params.get("q"), pack = params.get("pack"), recipe = params.get("recipe"), period = params.get("period");
    if (!q && !pack && !recipe) return;
    started.current = true; setParams({}, { replace: true });
    (async () => {
      try {
        if (q) await ask(q);
        else if (pack) { const r = await api.post<{ run_id: string }>(`/ai/packs/${pack}/run`, { period }); await watch(r.run_id, "Pack"); }
        else if (recipe) { const r = await api.post<{ run_id: string }>(`/ai/recipes/${recipe}/run`, { period }); await watch(r.run_id, "Recipe"); }
      } catch (e: any) { setErr(e.message); }
    })();
  }, [sid, params, ask, setParams, watch]);

  const explain = useCallback(async (body: { fact_id?: string; point?: string; result_id?: string }) => {
    if (!sid) return;
    try { const r = await api.post<{ run_id: string }>(`/ai/sessions/${sid}/explain`, { kind: "why", ...body }); await watch(r.run_id, "Why did it change?"); } catch (e: any) { setErr(e.message); }
  }, [sid, watch]);

  const running = s.status === "running" || s.status === "waiting";
  const latest = done[0];
  return (
    <div className="ai-page -m-4 min-h-full p-4 md:p-6">
      <PageHeader screenId="analyst" title="Report Analyst" subtitle="Ask about cash, payments or exceptions. You get a short answer with the evidence under it." actions={<Link className="btn btn-secondary btn-sm" to="/analyst/library">Library</Link>} />
      {status.data?.offline_note && <Alert tone="info">{status.data.offline_note}</Alert>}
      <form className="ai-card my-4 flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
        <input className="input flex-1 !border-0 !text-base focus:!ring-0" value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask in plain words, for example: why did outflows jump last week?" aria-label="Your question" maxLength={2000} disabled={!sid || running} autoFocus />
        {running ? <button type="button" className="btn btn-secondary" onClick={() => run.cancel()}><Square size={14} aria-hidden /> Stop</button> : <button type="submit" className="btn btn-primary" disabled={!sid || !text.trim()}><Send size={14} aria-hidden /> Ask</button>}
      </form>
      {err && <Alert tone="bad">{err}</Alert>}
      <FactProvider facts={facts} sessionId={sid} onExplain={(id) => explain({ fact_id: id })}>
        {running && (
          <div className="ai-card ai-arrive mb-4 space-y-3" aria-live="polite"><p className="text-sm font-medium">{asked}</p><PlanList steps={s.plan} />{s.plan.length === 0 && <Skeleton rows={2} />}
            {s.catalogueMatch && <p className="rounded-lg bg-[var(--green-50)] px-3 py-2 text-sm">{s.catalogueMatch.text} <Link to="/reports/catalogue">Open the catalogue</Link></p>}
            <Notices items={s.notices} />{s.clarify && <ClarifyCard q={s.clarify} onAnswer={(a) => run.answer(a)} />}</div>)}
        {s.status === "failed" && <Alert tone="bad" title="That did not work">{s.error}</Alert>}
        {s.status === "finished" && !s.brief && <Alert tone="warn" title="I could not answer that"><Notices items={s.notices} /> Try naming a measure, such as payments, balances or returns, and a period.</Alert>}
        {!running && !latest && s.status === "idle" && (
          <EmptyState title="What would you like to know?"><div className="mt-3 flex flex-wrap justify-center gap-2">{SUGGESTIONS.map((q) => <button key={q} className="btn btn-secondary btn-sm" onClick={() => ask(q)} disabled={!sid}>{q}</button>)}</div></EmptyState>)}
        {latest && !running && (
          <div className="ai-fade space-y-3">
            <BriefView brief={latest.brief} briefId={latest.briefId} results={latest.results} confidence={latest.confidence} onAsk={(q) => ask(q)} onExplainPoint={(p, rid) => explain({ point: p.x, result_id: rid, fact_id: p.factId })} dashboards={dashboards.data?.items?.filter((d) => d.mine)} />
            <div className="flex flex-wrap items-center justify-between gap-2"><CostFooter s={s} onOpen={latest.runId ? () => setInspect(latest.runId) : undefined} /><Feedback runId={latest.runId} target="brief" targetId={latest.briefId} /></div>
          </div>)}
        {done.length > 1 && <section className="mt-8" aria-label="Earlier answers"><h2 className="mb-2 text-sm font-semibold text-ink-muted">Earlier in this conversation</h2>
          <ul className="space-y-2">{done.slice(1).map((d, i) => <li key={i}><button className="ai-card w-full text-left" onClick={() => setDone((x) => [d, ...x.filter((y) => y !== d)])}><span className="text-sm font-medium">{d.brief.title}</span><span className="block text-xs text-ink-muted">{d.q}</span></button></li>)}</ul></section>}
      </FactProvider>
      {inspect && <RunInspector runId={inspect} onClose={() => setInspect(null)} />}
      <span className="hidden">{nav.length}</span>
    </div>
  );
}

/** A saved Brief opened from the library. Numbers re-open their provenance from the saved facts. */
export function BriefPage() {
  useScreen("brief", "Brief");
  const { id } = useParams();
  const q = useGet<any>(`/ai/briefs/${id}`);
  const nav = useNavigate();
  const dashboards = useGet<{ items: any[] }>("/ai/dashboards");
  if (q.isLoading) return <Skeleton />;
  if (!q.data) return <Alert tone="bad">That Brief was not found.</Alert>;
  const d = q.data;
  return (
    <div className="ai-page -m-4 min-h-full p-4 md:p-6">
      <PageHeader screenId="brief" title="Brief" back={{ to: "/analyst/library", label: "Library" }} />
      <FactProvider facts={d.facts ?? {}} sessionId={d.session_id}>
        <BriefView brief={d.brief} briefId={d.id} saved={d.saved} results={d.results} onAsk={(qq) => nav(`/analyst?q=${encodeURIComponent(qq)}`)} dashboards={dashboards.data?.items?.filter((x) => x.mine)} />
      </FactProvider>
    </div>
  );
}

/** Saved Briefs, Recipes (repeatable, no model) and Packs. */
export function AiLibrary() {
  useScreen("ai-library", "Briefs, Recipes and packs");
  const [tab, setTab] = useState("briefs");
  const briefs = useGet<{ items: any[] }>("/ai/briefs"); const recipes = useGet<{ items: any[] }>("/ai/recipes"); const packs = useGet<{ items: any[] }>("/ai/packs");
  const del = useMut((id: string) => api.del(`/ai/recipes/${id}`), { okMessage: "Recipe deleted" });
  const [period, setPeriod] = useState("");
  const nav = useNavigate();
  const periods = ["last_7_days", "last_30_days", "last_month", "last_quarter", "this_month", "this_quarter", "year_to_date"];
  return (
    <div>
      <PageHeader screenId="ai-library" title="Briefs, Recipes and packs" subtitle="Keep what you asked. Recipes and packs run again with no model, so they are free and the numbers are always fresh." actions={<Link className="btn btn-primary btn-sm" to="/analyst">Ask a question</Link>} />
      <Tabs tabs={[{ key: "briefs", label: "Saved Briefs" }, { key: "recipes", label: "Recipes" }, { key: "packs", label: "Packs" }]} value={tab} onChange={setTab} />
      {tab !== "briefs" && <label className="mb-3 flex items-center gap-2 text-sm">Period <select className="input !w-auto" value={period} onChange={(e) => setPeriod(e.target.value)}><option value="">Use the original</option>{periods.map((p) => <option key={p} value={p}>{p.replace(/_/g, " ")}</option>)}</select></label>}
      {tab === "briefs" && (briefs.isLoading ? <Skeleton /> : briefs.data?.items.length ? <div className="grid gap-3 md:grid-cols-2">{briefs.data.items.map((b) => <Link key={b.id} to={`/analyst/briefs/${b.id}`} className="ai-card block"><h3>{b.title}</h3><p className="mt-1 text-sm text-ink-muted">{b.created_at.slice(0, 10)}</p></Link>)}</div> : <EmptyState title="No saved Briefs yet">Ask a question, then choose Save on the Brief.</EmptyState>)}
      {tab === "recipes" && (recipes.isLoading ? <Skeleton /> : recipes.data?.items.length ? <div className="grid gap-3 md:grid-cols-2">{recipes.data.items.map((r) => (
        <Card key={r.id} title={r.name} actions={<button className="btn btn-ghost btn-sm" onClick={() => del.mutate(r.id)}>Delete</button>}><p className="text-sm text-ink-muted">{r.question}</p>{r.status !== "active" && <p className="mt-1 text-sm text-[var(--neg-700)]">{r.status_reason}</p>}
          <button className="btn btn-primary btn-sm mt-3" onClick={() => nav(`/analyst?recipe=${r.id}${period ? `&period=${period}` : ""}`)}>Run now</button></Card>))}</div> : <EmptyState title="No Recipes yet">Open a Brief and choose Keep as a Recipe.</EmptyState>)}
      {tab === "packs" && (packs.isLoading ? <Skeleton /> : <div className="grid gap-3 md:grid-cols-2">{packs.data?.items.map((p) => (
        <Card key={p.id} title={p.name}><p className="text-sm text-ink-muted">{p.description}</p><ul className="mt-2 list-disc pl-5 text-sm">{p.sections.map((s: string) => <li key={s}>{s}</li>)}</ul>
          <button className="btn btn-primary btn-sm mt-3" onClick={() => nav(`/analyst?pack=${p.id}${period ? `&period=${period}` : ""}`)}>Build pack</button></Card>))}</div>)}
    </div>
  );
}
