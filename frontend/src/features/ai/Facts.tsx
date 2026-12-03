import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "@/api/client";
import type { FactPub } from "./useRun";

/** Every number in agent prose is a chip drawn from a fact (spec 5, VIS-15). The chip never contains text a model wrote. */
interface Ctx { facts: Record<string, FactPub>; sessionId?: string | null; selected: string | null; select: (id: string | null) => void; onExplain?: (factId: string) => void }
const FactCtx = createContext<Ctx>({ facts: {}, selected: null, select: () => {} });
export const useFactCtx = () => useContext(FactCtx);

export function FactProvider({ facts, sessionId, onExplain, children }: { facts: Record<string, FactPub>; sessionId?: string | null; onExplain?: (id: string) => void; children: ReactNode }) {
  const [selected, select] = useState<string | null>(null);
  return <FactCtx.Provider value={{ facts, sessionId, selected, select, onExplain }}>{children}</FactCtx.Provider>;
}

const TOKEN = /\{\{(F\d+)(?:\|(delta|pct|label|signed))?\}\}/g;

function textFor(f: FactPub | undefined, mod?: string | null): string {
  if (!f) return "…";
  if (mod === "delta") return f.delta_text ?? f.text;
  if (mod === "pct") return f.pct_text ?? f.text;
  if (mod === "label") return f.label;
  return f.text;
}

export function Chip({ id, mod, forceSign }: { id: string; mod?: string | null; forceSign?: number }) {
  const { facts, selected, select } = useFactCtx();
  const f = facts[id];
  const sign = forceSign ?? (mod === "delta" || mod === "pct" ? Math.sign(Number((mod === "pct" ? f?.pct_text : f?.delta_text)?.replace("−", "-").replace("%", "")) || 0) : f?.sign ?? 0);
  const isSel = selected === id;
  const tone = isSel ? "ai-chip-sel" : sign > 0 ? "ai-chip-pos" : sign < 0 ? "ai-chip-neg" : "";
  return (
    <span className="relative inline-block">
      <button type="button" className={`ai-chip ${tone}`} onClick={() => select(isSel ? null : id)} aria-expanded={isSel} aria-label={`${textFor(f, mod)}. Show where this number comes from.`}>{textFor(f, mod)}</button>
      {isSel && <Provenance id={id} />}
    </span>
  );
}

/** Text with `{{F#}}` tokens drawn as chips. Pass `plain` to get strings (for aria labels). */
export function Rich({ text }: { text?: string | null }) {
  if (!text) return null;
  const out: ReactNode[] = []; let last = 0; let m: RegExpExecArray | null; TOKEN.lastIndex = 0;
  while ((m = TOKEN.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(<Chip key={`${m.index}`} id={m[1]} mod={m[2]} />);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return <>{out}</>;
}

export function Segments({ segs }: { segs?: { t: string; v?: string; id?: string; mod?: string | null }[] | null }) {
  if (!segs) return null;
  return <>{segs.map((s, i) => (s.t === "fact" && s.id ? <Chip key={i} id={s.id} mod={s.mod} /> : <span key={i}>{s.v}</span>))}</>;
}

function Provenance({ id }: { id: string }) {
  const { sessionId, select, onExplain, facts } = useFactCtx();
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (sessionId) api.get(`/ai/sessions/${sessionId}/facts/${id}`).then(setD).catch(() => setErr(true)); }, [id, sessionId]);
  useEffect(() => { const k = (e: KeyboardEvent) => { if (e.key === "Escape") select(null); }; window.addEventListener("keydown", k); ref.current?.focus(); return () => window.removeEventListener("keydown", k); }, [select]);
  const f = d ?? facts[id];
  return (
    <div ref={ref} tabIndex={-1} role="dialog" aria-label="Where this number comes from" className="ai-prov">
      <p className="ai-prov-label">{f?.label}</p>
      <p className="ai-num ai-prov-value">{d?.exact ?? f?.text}</p>
      {(d?.description ?? f?.source?.description) && <p className="ai-prov-q"><span className="ai-prov-k">{d ? "Query" : "Source"}</span>{d?.description ?? f?.source?.description}</p>}
      {f?.source?.row_key && <p className="ai-prov-q"><span className="ai-prov-k">Row</span>{f.source.row_key}</p>}
      <p className="ai-prov-meta">{f?.as_of ? `As of ${String(f.as_of).slice(0, 10)}` : ""}{err ? "Details are not available for this number." : ""}</p>
      {d?.rows?.length ? <details className="mt-1 text-xs"><summary className="cursor-pointer">Open the rows</summary><pre className="mt-1 max-h-40 overflow-auto rounded bg-white p-2">{JSON.stringify(d.rows, null, 1)}</pre></details> : null}
      <div className="mt-2 flex gap-2">
        {onExplain && <button type="button" className="btn btn-sm btn-secondary" onClick={() => { select(null); onExplain(id); }}>Why did it change?</button>}
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => select(null)}>Close</button>
      </div>
    </div>
  );
}
