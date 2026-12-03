import { useState } from "react";
import { Download, Pin, Save, Repeat } from "lucide-react";
import { api } from "@/api/client";
import { useMut } from "@/api/hooks";
import { toast } from "@/lib/store";
import { Chip, Rich, useFactCtx } from "./Facts";
import { Mark, ResultTable, compact } from "./Marks";
import type { ResultData } from "./useRun";

/** A Brief (spec 10, VIS-12..16): the answer first, the evidence under it, the trail on the side. Numbers are chips; every chart and table opens its rows. */
const num = (v: any) => Number(v ?? 0);

function DriverBars({ data }: { data: any }) {
  const rows: any[] = data.rows ?? []; const max = Math.max(...rows.map((r) => Math.abs(num(r.change))), 1);
  const { facts } = useFactCtx(); const total = data.total_fact;
  return (
    <div role="list" aria-label="What drove the change">
      {rows.map((r) => { const v = num(r.change); const w = (Math.abs(v) / max) * 48; return (
        <div role="listitem" key={r.label} className="grid grid-cols-[minmax(80px,1.2fr)_2.4fr_auto] items-center gap-3 py-1.5 text-sm">
          <span className="truncate" title={r.label}>{r.label}</span>
          <svg width="100%" height="16" role="presentation" viewBox="0 0 100 16" preserveAspectRatio="none"><line x1="50" x2="50" y1="0" y2="16" stroke="#94A3B8" strokeWidth="0.6" /><rect x={v >= 0 ? 50 : 50 - w} y="2" width={w} height="12" rx="1.5" fill={v >= 0 ? "#2E7D25" : "#E8590C"} /></svg>
          <span className="flex items-center gap-1">{r.fact && <Chip id={r.fact} mod="delta" />}{r.share_fact && <span className="text-xs text-ink-muted">(<Chip id={r.share_fact} />)</span>}</span>
        </div>); })}
      {total && facts[total] && (
        <div className="mt-1 grid grid-cols-[minmax(80px,1.2fr)_2.4fr_auto] items-center gap-3 border-t border-line pt-2 text-sm font-semibold"><span>Total change</span><span /><Chip id={total} /></div>)}
      {data.reconciles !== undefined && data.reconciles !== null && <p className={`mt-2 text-xs ${data.reconciles ? "text-[var(--green-700)]" : "text-[var(--neg-700)]"}`}>{data.reconciles ? "✓ The drivers add up to the total change." : "The drivers do not fully add up to the total change. Treat the split as a guide."}</p>}
    </div>
  );
}

const CONF: Record<string, { label: string; cls: string }> = { high: { label: "High confidence", cls: "bg-[var(--green-100)] text-[var(--green-900)]" }, medium: { label: "Medium confidence", cls: "bg-[var(--warn-50)] text-[var(--warn-700)]" }, low: { label: "Low confidence", cls: "bg-[var(--neg-50)] text-[var(--neg-700)]" } };

export function BriefView({ brief, briefId, results, confidence, onAsk, onExplainPoint, saved, trail, dashboards }: {
  brief: any; briefId?: string; results: Record<string, ResultData>; confidence?: { level: string; reason: string }; onAsk: (q: string) => void; onExplainPoint?: (p: { x: string; value: number; factId?: string }, resultId?: string) => void; saved?: boolean; trail?: ReactNodeLike; dashboards?: { id: string; title: string }[];
}) {
  const { facts, sessionId } = useFactCtx(); const hf = brief.headline_fact ? facts[brief.headline_fact] : null;
  const [recipeName, setRecipeName] = useState<string | null>(null);
  const save = useMut(() => api.post(`/ai/briefs/${briefId}/save`, {}), { okMessage: "Saved to your library" });
  const recipe = useMut(() => api.post(`/ai/recipes`, { brief_id: briefId, name: recipeName }), { okMessage: "Recipe saved. It re-runs with no model call.", onOk: () => setRecipeName(null) });
  const [pinOpen, setPinOpen] = useState<{ resultId: string; title: string; chart: any } | null>(null);
  const pin = async (did: string) => { if (!pinOpen) return; try { await api.post(`/ai/dashboards/${did}/pin`, { result_id: pinOpen.resultId, title: pinOpen.title || "Pinned chart", session_id: sessionId, chart: pinOpen.chart }); toast("ok", "Pinned to the dashboard."); setPinOpen(null); } catch (e: any) { toast("err", e.message); } };
  const sign = hf ? (hf.delta_text ? (hf.delta_text.startsWith("−") ? "neg" : "pos") : hf.sign < 0 ? "neg" : hf.sign > 0 ? "pos" : "") : "";
  const headFig = hf ? (brief.mode === "investigation" && hf.delta_text ? hf.delta_text : hf.text) : null;
  return (
    <article className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_260px]" aria-label={brief.title}>
      <div className="min-w-0 space-y-5">
        <header>
          <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted"><span className="rounded-full bg-white px-2.5 py-1 ring-1 ring-[var(--card-line)]">{brief.scope}</span><span className="rounded-full bg-white px-2.5 py-1 ring-1 ring-[var(--card-line)]">As of {brief.as_of}</span>
            {confidence && <span className={`rounded-full px-2.5 py-1 ${CONF[confidence.level]?.cls}`} title={confidence.reason}>{CONF[confidence.level]?.label}</span>}</div>
          <h1 className="mt-2 text-2xl font-semibold">{brief.title}</h1>
          <p className="text-sm text-ink-muted">{brief.question}</p>
        </header>
        <section className="ai-card flex flex-wrap items-center gap-6" aria-label="The answer">
          {headFig && <button type="button" onClick={() => {}} className={`ai-num ai-headline-fig ${sign}`} aria-label={`Headline figure ${headFig}`}>{headFig}</button>}
          <p className="min-w-[240px] flex-1 text-xl leading-snug"><Rich text={brief.headline} /></p>
        </section>
        {confidence && confidence.level !== "high" && <p className="rounded-lg bg-[var(--warn-50)] px-3 py-2 text-sm text-[var(--warn-700)]">{confidence.reason}</p>}
        {(brief.freshness_notes ?? []).map((n: string) => <p key={n} className="text-xs text-ink-muted">{n}</p>)}
        {brief.key_findings?.length > 0 && <section aria-label="Key findings"><h2 className="mb-2 text-sm font-semibold text-ink-muted">What stands out</h2><ul className="space-y-2">{brief.key_findings.map((f: any, i: number) => <li key={i} className="ai-card !py-3 text-[15px]"><Rich text={f.text} /></li>)}</ul></section>}
        {brief.sections?.map((sec: any, si: number) => (
          <section key={si} className="space-y-3">
            {sec.heading && <h2 className="text-lg font-semibold">{sec.heading}</h2>}
            {sec.blocks.map((b: any) => {
              const r = b.result_id ? results[b.result_id] : undefined;
              if (b.type === "text") return <p key={b.id}><Rich text={b.text} /></p>;
              if (b.type === "callout") return <p key={b.id} className={`rounded-lg px-3 py-2 text-sm ${b.tone === "warning" ? "bg-[var(--neg-50)] text-[var(--neg-700)]" : "bg-[var(--green-50)]"}`}><Rich text={b.text} /></p>;
              if (b.type === "driver_bars") return <div key={b.id} className="ai-card"><h3>{b.title}</h3><DriverBars data={b.data} /></div>;
              if (b.type === "waterfall" && r) return <div key={b.id} className="ai-card"><h3>{b.title}</h3><Mark spec={{ mark: "waterfall", x: "label", y: "amount" }} result={r} onPoint={(p) => onExplainPoint?.(p, b.result_id)} /></div>;
              if (b.type === "chart" && r && b.chart) return (
                <figure key={b.id} className="ai-card"><figcaption className="mb-2 flex items-center justify-between gap-2"><h3>{b.title}</h3>
                  <span className="flex gap-1">{dashboards && dashboards.length > 0 && <button type="button" className="btn btn-ghost btn-sm" onClick={() => setPinOpen({ resultId: b.result_id, title: b.title ?? "", chart: b.chart })}><Pin size={14} aria-hidden /> Pin</button>}</span></figcaption>
                  <Mark spec={b.chart} result={r} onPoint={(p) => onExplainPoint?.(p, b.result_id)} />
                  {r.description && <p className="mt-2 text-xs text-ink-muted">{r.description}</p>}</figure>);
              if (b.type === "table" && r) return <div key={b.id} className="ai-card"><h3 className="mb-2">{b.title}</h3><ResultTable result={r} columns={b.columns} /></div>;
              return null;
            })}
          </section>
        ))}
        {pinOpen && <div className="ai-card" role="dialog" aria-label="Pin to a dashboard"><p className="mb-2 text-sm font-medium">Pin to which dashboard?</p><div className="flex flex-wrap gap-2">{dashboards?.map((d) => <button key={d.id} className="btn btn-secondary btn-sm" onClick={() => pin(d.id)}>{d.title}</button>)}<button className="btn btn-ghost btn-sm" onClick={() => setPinOpen(null)}>Cancel</button></div></div>}
        {brief.next_questions?.length > 0 && <section aria-label="Go further"><h2 className="mb-2 text-sm font-semibold text-ink-muted">Go further</h2><div className="flex flex-wrap gap-2">{brief.next_questions.map((q: string) => <button key={q} type="button" className="btn btn-secondary btn-sm" onClick={() => onAsk(q)}>{q}</button>)}</div></section>}
        {briefId && (
          <footer className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
            {!saved && <button className="btn btn-secondary btn-sm" onClick={() => save.mutate(undefined)}><Save size={14} aria-hidden /> Save</button>}
            <button className="btn btn-secondary btn-sm" onClick={() => api.download(`/ai/briefs/${briefId}/export`, `brief.pdf`, { format: "pdf" })}><Download size={14} aria-hidden /> PDF</button>
            <button className="btn btn-secondary btn-sm" onClick={() => api.download(`/ai/briefs/${briefId}/export`, `brief.xlsx`, { format: "xlsx" })}><Download size={14} aria-hidden /> Excel</button>
            <button className="btn btn-secondary btn-sm" onClick={() => setRecipeName(brief.title)}><Repeat size={14} aria-hidden /> Keep as a Recipe</button>
            {recipeName !== null && <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); recipe.mutate(undefined); }}><input className="input" value={recipeName} onChange={(e) => setRecipeName(e.target.value)} aria-label="Recipe name" /><button className="btn btn-primary btn-sm" type="submit">Save recipe</button></form>}
          </footer>)}
      </div>
      <aside className="space-y-4 text-sm" aria-label="How this was made">
        {trail}
        {brief.method?.length > 0 && <section className="ai-card"><h3 className="mb-2 text-sm">Where the numbers come from</h3><ul className="space-y-2">{brief.method.map((m: string) => <li key={m} className="rounded-lg bg-[var(--green-50)] px-2.5 py-1.5 text-xs">{m}</li>)}</ul></section>}
      </aside>
    </article>
  );
}
type ReactNodeLike = React.ReactNode;
void compact;
