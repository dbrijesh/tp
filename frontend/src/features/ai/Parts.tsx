import { useState } from "react";
import { ThumbsDown, ThumbsUp, X } from "lucide-react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { toast } from "@/lib/store";
import type { PlanStep, RunState } from "./useRun";

/** Plan checklist (VIS-16): done is a filled tick, active a spinning ring, waiting an outline. */
export function PlanList({ steps }: { steps: PlanStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="space-y-2" aria-label="What I am doing">
      {steps.map((s) => (
        <li key={s.id} className="ai-step">
          <span className={`ai-dot ${s.status === "done" ? "ai-dot-done" : s.status === "active" ? "ai-dot-active" : s.status === "failed" ? "ai-dot-failed" : ""}`} aria-hidden />
          <span><span className={s.status === "waiting" ? "text-ink-muted" : ""}>{s.label}</span>{s.note && <span className="block text-xs text-ink-muted">{s.note}</span>}<span className="sr-only"> {s.status}</span></span>
        </li>
      ))}
    </ol>
  );
}

/** The agent asked one question. Real options; the run waits for the answer. */
export function ClarifyCard({ q, onAnswer }: { q: { question: string; options: string[] }; onAnswer: (a: string) => void }) {
  const [text, setText] = useState("");
  return (
    <div className="ai-card ai-arrive" role="group" aria-label="A quick question">
      <p className="text-sm font-medium">{q.question}</p>
      <div className="mt-2 flex flex-wrap gap-2">{q.options.map((o) => <button key={o} type="button" className="btn btn-secondary btn-sm" onClick={() => onAnswer(o)}>{o}</button>)}</div>
      <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAnswer(text.trim()); }}>
        <input className="input flex-1" value={text} onChange={(e) => setText(e.target.value)} placeholder="Or type your own answer" aria-label="Your answer" />
        <button className="btn btn-primary btn-sm" type="submit" disabled={!text.trim()}>Answer</button>
      </form>
    </div>
  );
}

export function Notices({ items }: { items: { kind: string; text: string }[] }) {
  return <>{items.map((n, i) => <p key={i} role="status" className="rounded-lg bg-[var(--warn-50)] px-3 py-2 text-sm text-[var(--warn-700)]">{n.text}</p>)}</>;
}

/** Cost and models used, shown quietly at the foot of a result (spec 5, GW-22). */
export function CostFooter({ s, onOpen }: { s: RunState; onOpen?: () => void }) {
  if (s.status === "idle") return null;
  const u = s.usage;
  return (
    <p className="text-xs text-ink-muted">
      {s.basicMode ? "Built from the catalogue (the assistant model was not available). " : ""}
      {u ? `${u.calls} model ${u.calls === 1 ? "call" : "calls"} · ${u.cost_usd < 0.0005 && u.calls === 0 ? "no model cost" : `$${u.cost_usd.toFixed(4)}`} · ${u.seconds}s` : ""}
      {s.models?.length ? ` · ${s.models.join(", ")}` : u?.calls === 0 ? " · built-in analysis" : ""}
      {onOpen && <> · <button type="button" className="underline" onClick={onOpen}>How was this made?</button></>}
    </p>
  );
}

export function Feedback({ runId, target, targetId }: { runId?: string | null; target: "answer" | "widget" | "brief"; targetId?: string }) {
  const [done, setDone] = useState<number | null>(null);
  const [reason, setReason] = useState(false);
  const send = async (rating: 1 | -1, reasons: string[] = []) => { try { await api.post("/ai/feedback", { run_id: runId, target_type: target, target_id: targetId, rating, reasons }); setDone(rating); setReason(false); toast("ok", "Thanks, that helps."); } catch { toast("err", "Could not send feedback."); } };
  if (done) return <span className="text-xs text-ink-muted">Thanks for the feedback.</span>;
  return (
    <span className="inline-flex items-center gap-1">
      <button type="button" className="btn btn-ghost btn-sm !px-1.5" aria-label="This was helpful" onClick={() => send(1)}><ThumbsUp size={15} aria-hidden /></button>
      <button type="button" className="btn btn-ghost btn-sm !px-1.5" aria-label="This was not helpful" onClick={() => setReason(true)}><ThumbsDown size={15} aria-hidden /></button>
      {reason && <span className="flex flex-wrap gap-1" role="group" aria-label="What went wrong">{["Wrong numbers", "Missed the point", "Hard to read", "Too slow"].map((r) => <button key={r} type="button" className="btn btn-secondary btn-sm" onClick={() => send(-1, [r])}>{r}</button>)}</span>}
    </span>
  );
}

/** Run inspector (RT-10): what was asked, which tools ran, which model answered, what it cost. Redacted requests are never shown here. */
export function RunInspector({ runId, onClose }: { runId: string; onClose: () => void }) {
  const q = useGet<any>(`/ai/runs/${runId}`);
  const d = q.data;
  return (
    <aside className="fixed inset-y-0 right-0 z-50 w-full max-w-md overflow-auto border-l border-line bg-white p-5 shadow-xl" role="dialog" aria-label="How this was made">
      <div className="mb-3 flex items-center justify-between"><h2 className="text-base font-semibold">How this was made</h2><button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close"><X size={16} /></button></div>
      {!d ? <p className="text-sm text-ink-muted">Loading…</p> : (
        <div className="space-y-4 text-sm">
          <p><span className="text-ink-muted">Asked: </span>{d.request}</p>
          <p className="text-ink-muted">{d.mode === "offline" ? "Built-in analysis (no model key set)." : `Mode: ${d.mode}.`} {d.model_calls} model {d.model_calls === 1 ? "call" : "calls"}, {d.tool_calls} tool calls, ${d.cost_usd.toFixed(4)}.{d.basic_mode ? " The assistant model was not available, so the catalogue was used." : ""}</p>
          <section><h3 className="mb-1 font-medium">Steps</h3><ol className="space-y-2">{d.tools.map((t: any) => (
            <li key={t.seq} className="rounded-lg border border-line p-2"><p className="font-medium">{t.label || t.tool}</p><p className="text-xs text-ink-muted">{t.tool}{t.rows != null ? ` · ${t.rows} rows` : ""} · {t.ms} ms{t.error ? ` · ${t.error}` : ""}</p>
              <details className="text-xs"><summary className="cursor-pointer">Request</summary><pre className="mt-1 max-h-40 overflow-auto rounded bg-surface-alt p-2">{JSON.stringify(t.args, null, 1)}</pre></details></li>))}</ol></section>
          {d.steps.length > 0 && <section><h3 className="mb-1 font-medium">Model calls</h3><table className="w-full text-xs"><thead><tr className="text-left text-ink-muted"><th>Role</th><th>Model</th><th className="text-right">In</th><th className="text-right">Out</th><th className="text-right">Cost</th></tr></thead>
            <tbody>{d.steps.map((s: any) => <tr key={s.seq} className="border-t border-line"><td>{s.role}</td><td>{s.via === "offline" ? "built-in" : s.model}</td><td className="ai-num text-right">{s.tokens_in}</td><td className="ai-num text-right">{s.tokens_out}</td><td className="ai-num text-right">${s.cost_usd.toFixed(5)}</td></tr>)}</tbody></table></section>}
        </div>
      )}
    </aside>
  );
}
