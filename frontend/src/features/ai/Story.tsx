import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { api } from "@/api/client";
import { useScreen } from "@/app/useScreen";
import { Alert, Skeleton } from "@/components/ui/Layout";
import { FactProvider, Rich } from "./Facts";
import { KpiTile, Mark } from "./Marks";
import type { FactPub, WidgetPayload } from "./useRun";

/** Story mode (spec 8, VIS-17): a dashboard as a guided walk. One visual on a white card, the point of it on the right, numbers still chips. */
export function StoryPage() {
  useScreen("studio-story", "Story mode");
  const { id } = useParams(); const nav = useNavigate();
  const [d, setD] = useState<{ title: string; steps: { widget: string; note: string }[]; widgets: Record<string, WidgetPayload>; facts: Record<string, FactPub>; sid: string } | null>(null);
  const [err, setErr] = useState<string | null>(null); const [i, setI] = useState(0);
  useEffect(() => {
    api.get<any>(`/ai/dashboards/${id}/refresh`).then((r) => setD({ title: r.title, steps: r.story ?? [], widgets: Object.fromEntries(r.widgets.map((w: WidgetPayload) => [w.id, w])), facts: r.facts, sid: r.session_id })).catch((e) => setErr(e.message));
  }, [id]);
  const n = d?.steps.length ?? 0;
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "ArrowRight") setI((x) => Math.min(n - 1, x + 1)); else if (e.key === "ArrowLeft") setI((x) => Math.max(0, x - 1)); else if (e.key === "Escape") nav(`/studio/${id}`); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [n, nav, id]);
  if (err) return <div className="p-6"><Alert tone="bad">{err}</Alert></div>;
  if (!d) return <div className="p-6"><Skeleton /></div>;
  if (!n) return <div className="p-6"><Alert tone="info">This dashboard has no story yet. Ask Studio to “add a story”.</Alert></div>;
  const step = d.steps[i]; const w = d.widgets[step.widget];
  return (
    <FactProvider facts={d.facts} sessionId={d.sid}>
      <div className="ai-story" role="region" aria-label={`Story: ${d.title}`}>
        <div key={i} className="ai-story-card ai-fade" aria-live="polite">
          {w?.type === "kpi" ? <div style={{ minHeight: 160 }}><KpiTile title={w.title} factId={w.fact_ids?.[0]} deltaFactId={w.fact_ids?.[0] && d.facts[w.fact_ids[0]]?.delta_text ? w.fact_ids[0] : undefined} /></div>
            : w?.chart && w.result ? <><h3 className="mb-2 text-base font-semibold">{w.title}</h3><Mark spec={w.chart} result={w.result} height={340} anomalies={w.anomalies} /></> : <p className="text-sm">{w?.error ?? "This widget has no data."}</p>}
        </div>
        <div className="flex flex-col justify-center">
          <button className="absolute right-6 top-6 rounded-full p-2 text-white/80 hover:bg-white/10" aria-label="Leave story mode" onClick={() => nav(`/studio/${id}`)}><X size={22} /></button>
          <p className="text-sm uppercase tracking-wide text-[var(--green-300)]">Step {i + 1} of {n}</p>
          <h2 className="ai-num mt-2 text-[40px] font-semibold leading-tight">{w?.title ?? "Overview"}</h2>
          <p className="mt-4 text-xl leading-relaxed text-white/90 [&_.ai-chip]:!bg-white/10 [&_.ai-chip]:!text-white"><Rich text={step.note} /></p>
          <div className="mt-8 flex items-center gap-2" role="tablist" aria-label="Progress">{d.steps.map((_, k) => <button key={k} role="tab" aria-selected={k === i} aria-label={`Go to step ${k + 1}`} onClick={() => setI(k)} className={`h-2 rounded-full transition-all ${k === i ? "w-8 bg-[var(--green-500)]" : "w-2 bg-white/30"}`} />)}</div>
          <div className="mt-6 flex gap-3"><button className="btn !bg-white/10 !text-white !px-6 !py-3 text-lg" disabled={i === 0} onClick={() => setI(i - 1)}><ChevronLeft aria-hidden /> Previous</button><button className="btn btn-primary !px-6 !py-3 text-lg" disabled={i === n - 1} onClick={() => setI(i + 1)}>Next <ChevronRight aria-hidden /></button></div>
        </div>
      </div>
    </FactProvider>
  );
}
