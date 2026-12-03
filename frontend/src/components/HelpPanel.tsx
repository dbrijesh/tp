import { Compass, Search, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { Markdown } from "@/components/ui/Misc";
import { Spinner } from "@/components/ui/Layout";
import { useStore } from "@/lib/store";

interface TourStep { target: string; title: string; body: string }

/** Contextual help (HELP-03): articles tagged with the current screenId and release; tour launcher (HELP-02). */
export function HelpPanel() {
  const open = useStore((s) => s.helpOpen);
  const setOpen = useStore((s) => s.setHelpOpen);
  const screen = useStore((s) => s.helpScreen);
  const toast = useStore((s) => s.toast);
  const [q, setQ] = useState("");
  const ctx = useGet<any>(open && screen ? "/help/context" : null, { screen_id: screen });
  const search = useGet<any>(open && q.length >= 2 ? "/help/search" : null, { q });
  const [tour, setTour] = useState<TourStep[] | null>(null);
  useEffect(() => { if (!open) setQ(""); }, [open]);
  if (tour) return <TourOverlay steps={tour} onDone={() => setTour(null)} />;
  if (!open) return null;
  const vote = async (slug: string, helpful: boolean) => {
    try { await api.post(`/help/articles/${slug}/feedback`, { helpful }); toast("ok", "Thanks for the feedback."); } catch (e: any) { toast("err", e.message); }
  };
  return (
    <aside className="fixed bottom-0 right-0 top-14 z-40 flex w-full max-w-sm flex-col border-l border-line bg-surface shadow-pop" role="complementary" aria-label="Help">
      <header className="flex items-center justify-between border-b border-line px-4 py-3"><h2>Help</h2><button className="btn btn-ghost btn-sm" aria-label="Close help" onClick={() => setOpen(false)}><X size={18} /></button></header>
      <div className="relative border-b border-line p-3"><Search size={14} className="pointer-events-none absolute left-6 top-1/2 -translate-y-1/2 text-ink-muted" aria-hidden /><input className="input !pl-8" aria-label="Search help" placeholder="Search help, codes and terms" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <div className="flex-1 space-y-4 overflow-auto p-4">
        {q.length >= 2 ? (
          search.isFetching ? <Spinner /> : (search.data?.items ?? []).length === 0 ? <p className="text-sm text-ink-muted">Nothing found. Try another word.</p> :
            <ul className="space-y-2">{search.data.items.map((r: any) => <li key={r.slug}><Link to={`/help/${r.slug}`} onClick={() => setOpen(false)} className="block rounded-lg border border-line p-2.5 no-underline hover:bg-surface-alt"><span className="text-sm font-medium text-ink">{r.title}</span><span className="block truncate text-xs text-ink-muted">{r.snippet}</span></Link></li>)}</ul>
        ) : (
          <>
            {ctx.data?.tour && <button className="btn w-full" onClick={() => { setTour(ctx.data.tour.steps); setOpen(false); }}><Compass size={16} aria-hidden /> Take a tour of this screen</button>}
            {ctx.isLoading ? <Spinner /> : (ctx.data?.items ?? []).map((a: any) => (
              <article key={a.slug}><Markdown text={a.body_md} />
                <div className="mt-3 flex items-center gap-2 text-xs text-ink-muted">Was this helpful?
                  <button className="btn btn-sm" onClick={() => vote(a.slug, true)} aria-label="Helpful"><ThumbsUp size={12} /></button><button className="btn btn-sm" onClick={() => vote(a.slug, false)} aria-label="Not helpful"><ThumbsDown size={12} /></button></div>
              </article>))}
            {ctx.data && <p className="text-xs text-ink-muted">Help for release {ctx.data.version}. <Link to="/help" onClick={() => setOpen(false)}>Help centre</Link> · <Link to="/academy" onClick={() => setOpen(false)}>Academy</Link> · <Link to="/help/whats-new" onClick={() => setOpen(false)}>What's new</Link></p>}
          </>
        )}
      </div>
    </aside>
  );
}

/** Small tour engine keyed by data-tour-id: spotlights each target and walks through the steps. */
export function TourOverlay({ steps, onDone }: { steps: TourStep[]; onDone: () => void }) {
  const [i, setI] = useState(0);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const step = steps[i];
  useEffect(() => {
    const el = document.querySelector<HTMLElement>(`[data-tour-id="${step.target}"]`);
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
    const t = setTimeout(() => setRect(el?.getBoundingClientRect() ?? null), el ? 250 : 0);
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onDone(); };
    document.addEventListener("keydown", onKey);
    return () => { clearTimeout(t); document.removeEventListener("keydown", onKey); };
  }, [i, step.target, onDone]);
  const top = rect ? Math.min(window.innerHeight - 190, rect.bottom + 12) : window.innerHeight / 2 - 80;
  const left = rect ? Math.max(12, Math.min(window.innerWidth - 340, rect.left)) : window.innerWidth / 2 - 160;
  return (
    <div className="fixed inset-0 z-[70]" role="dialog" aria-modal="true" aria-label="Screen tour">
      <div className="absolute inset-0 bg-black/45" onClick={onDone} />
      {rect && <div className="pointer-events-none absolute rounded-lg ring-4 ring-brand-400" style={{ top: rect.top - 4, left: rect.left - 4, width: rect.width + 8, height: rect.height + 8, boxShadow: "0 0 0 9999px rgba(0,0,0,.45)" }} />}
      <div className="absolute w-80 rounded-xl bg-surface p-4 shadow-pop" style={{ top, left }}>
        <p className="text-xs text-ink-muted">Step {i + 1} of {steps.length}</p>
        <h3 className="mt-1">{step.title}</h3>
        <p className="mt-1 text-sm text-ink-soft">{step.body}{!rect && " (This part of the screen is not visible right now.)"}</p>
        <div className="mt-3 flex justify-between"><button className="btn btn-ghost btn-sm" onClick={onDone}>Skip</button><div className="flex gap-2">{i > 0 && <button className="btn btn-sm" onClick={() => setI(i - 1)}>Back</button>}<button className="btn btn-primary btn-sm" autoFocus onClick={() => (i + 1 < steps.length ? setI(i + 1) : onDone())}>{i + 1 < steps.length ? "Next" : "Done"}</button></div></div>
      </div>
    </div>
  );
}
