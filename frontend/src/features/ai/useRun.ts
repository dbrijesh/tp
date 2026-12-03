import { useCallback, useEffect, useReducer, useRef } from "react";
import { BASE, api } from "@/api/client";
import { token } from "@/lib/store";

/** Run state built from the server's event stream (spec 5, 9). The stream is resumable: a reload passes the last sequence it saw. */
export interface PlanStep { id: string; label: string; status: "waiting" | "active" | "done" | "failed"; note?: string }
export interface FactPub { id: string; label: string; text: string; delta_text?: string | null; pct_text?: string | null; unit: string; currency?: string | null; sign: number; source?: any; as_of?: string | null; exact?: string }
export interface Seg { t: "text" | "fact"; v?: string; id?: string; mod?: string | null; text?: string; sign?: number }
export interface ResultData { result_id: string; columns: { name: string; label: string; kind: string; money?: boolean; pct?: boolean }[]; rows: Record<string, any>[]; row_count: number; truncated?: boolean; description?: string; range?: any; as_of?: string }
export interface WidgetPayload { id: string; type: string; title: string; layout: { x: number; y: number; w: number; h: number }; purpose?: string; caption?: { text: string; segments: Seg[]; by: string } | null; notes: string[]; error?: string | null; chart?: any; result?: ResultData; result_id?: string; description?: string; as_of?: string; fact_ids?: string[]; anomalies?: any[]; insight_rows?: any[]; existing?: any; text?: Seg[] | null }
export interface RunState {
  status: "idle" | "running" | "waiting" | "finished" | "failed" | "cancelled"; seq: number; plan: PlanStep[]; widgets: Record<string, WidgetPayload>; placeholders: { id: string; type: string; title: string; layout: WidgetPayload["layout"] }[];
  title?: string; subtitle?: string; facts: Record<string, FactPub>; clarify?: { question: string; options: string[] }; notices: { kind: string; text: string }[]; usage?: { cost_usd: number; calls: number; tool_calls: number; seconds: number };
  spec?: any; issues: any[]; brief?: any; briefId?: string; confidence?: { level: string; reason: string }; briefResults: Record<string, ResultData>; textBy?: string; catalogueMatch?: { report_id: string; name: string; text: string };
  sketch?: any[]; error?: string; basicMode?: boolean; models: string[]; summary?: string; labels: string[];
}
const init: RunState = { status: "idle", seq: 0, plan: [], widgets: {}, placeholders: [], facts: {}, notices: [], issues: [], briefResults: {}, models: [], labels: [] };

type Ev = { seq: number; type: string; payload: any };
function reduce(s: RunState, a: { type: "event"; ev: Ev } | { type: "reset" } | { type: "start" } | { type: "set"; patch: Partial<RunState> }): RunState {
  if (a.type === "reset") return init;
  if (a.type === "start") return { ...init, status: "running" };
  if (a.type === "set") return { ...s, ...a.patch };
  const { seq, type, payload: p } = a.ev;
  const n = { ...s, seq: Math.max(s.seq, seq) };
  switch (type) {
    case "run.started": return { ...n, status: "running" };
    case "plan.updated": return { ...n, plan: p.steps };
    case "canvas.placeholders": return { ...n, placeholders: p.widgets, title: p.title, subtitle: p.subtitle };
    case "widget.ready": return { ...n, widgets: { ...n.widgets, [p.id]: p } };
    case "caption.updated": return n.widgets[p.id] ? { ...n, widgets: { ...n.widgets, [p.id]: { ...n.widgets[p.id], caption: p.caption } } } : n;
    case "facts.added": return { ...n, facts: { ...n.facts, ...Object.fromEntries((p.facts as FactPub[]).map((f) => [f.id, f])) } };
    case "clarify.requested": return { ...n, status: "waiting", clarify: p };
    case "notice": return { ...n, notices: [...n.notices, p] };
    case "usage": return { ...n, usage: p };
    case "catalogue.match": return { ...n, catalogueMatch: p };
    case "sketch.read": return { ...n, sketch: p.regions };
    case "dashboard.ready": return { ...n, spec: p.spec, issues: p.issues ?? [] };
    case "brief.ready": return { ...n, brief: p.brief, briefId: p.brief_id, confidence: p.confidence, briefResults: p.results ?? {}, textBy: p.text_by, issues: p.issues ?? [] };
    case "run.finished": return { ...n, status: "finished", clarify: undefined, summary: p.summary, basicMode: p.basic_mode, models: p.models ?? [], usage: { cost_usd: p.cost_usd, calls: p.calls, tool_calls: n.usage?.tool_calls ?? 0, seconds: p.seconds } };
    case "run.failed": return { ...n, status: "failed", clarify: undefined, error: p.reason ?? "Something went wrong." };
    case "run.cancelled": return { ...n, status: "cancelled", clarify: undefined };
    default: return n;
  }
}

/** Reads one run's server-sent events with fetch so the auth header can be sent. Resumes from `after` after a drop. */
export async function streamRun(runId: string, after: number, onEvent: (e: Ev) => void, signal: AbortSignal): Promise<void> {
  const r = await fetch(`${BASE}/ai/runs/${runId}/events?after=${after}`, { headers: { Authorization: `Bearer ${token() ?? ""}`, Accept: "text/event-stream" }, credentials: "include", signal });
  if (!r.ok || !r.body) throw new Error("Could not open the live view.");
  const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const id = /^id: (\d+)$/m.exec(block)?.[1]; const ev = /^event: (.+)$/m.exec(block)?.[1]; const data = /^data: (.+)$/m.exec(block)?.[1];
      if (ev && data) onEvent({ seq: id ? Number(id) : 0, type: ev, payload: JSON.parse(data) });
    }
  }
}

export function useRun(opts: { onDone?: (s: RunState, runId: string | null) => void } = {}) {
  const [state, dispatch] = useReducer(reduce, init);
  const abort = useRef<AbortController | null>(null);
  const runId = useRef<string | null>(null);
  const seqRef = useRef(0);
  const stateRef = useRef(state); stateRef.current = state;
  const doneRef = useRef(opts.onDone); doneRef.current = opts.onDone;

  const watch = useCallback(async (id: string, reset = true) => {
    abort.current?.abort();
    const ac = new AbortController(); abort.current = ac; runId.current = id;
    if (reset) { seqRef.current = 0; dispatch({ type: "start" }); }
    for (let attempt = 0; attempt < 4 && !ac.signal.aborted; attempt++) {
      try {
        await streamRun(id, seqRef.current, (ev) => { seqRef.current = Math.max(seqRef.current, ev.seq); dispatch({ type: "event", ev }); if (["run.finished", "run.failed", "run.cancelled"].includes(ev.type)) setTimeout(() => doneRef.current?.(stateRef.current, runId.current), 0); }, ac.signal);
        return;
      } catch (e: any) { if (ac.signal.aborted) return; await new Promise((r) => setTimeout(r, 800 * (attempt + 1))); }
    }
    dispatch({ type: "set", patch: { status: "failed", error: "The live view was interrupted. Reload the page to see the result." } });
  }, []);

  const send = useCallback(async (sessionId: string, text: string, context: Record<string, any> = {}) => {
    dispatch({ type: "start" });
    try {
      const r = await api.post<{ run_id: string }>(`/ai/sessions/${sessionId}/messages`, { text, context });
      await watch(r.run_id, false);
      return r.run_id;
    } catch (e: any) { dispatch({ type: "set", patch: { status: "failed", error: e?.message ?? "Could not start." } }); return null; }
  }, [watch]);

  const cancel = useCallback(async () => { if (runId.current) await api.post(`/ai/runs/${runId.current}/cancel`, {}).catch(() => {}); }, []);
  const answer = useCallback(async (a: string) => { if (runId.current) { await api.post(`/ai/runs/${runId.current}/clarify`, { answer: a }); dispatch({ type: "set", patch: { status: "running", clarify: undefined } }); } }, []);
  useEffect(() => () => abort.current?.abort(), []);
  return { state, send, watch, cancel, answer, reset: () => dispatch({ type: "reset" }), runId, setFacts: (f: Record<string, FactPub>) => dispatch({ type: "set", patch: { facts: { ...stateRef.current.facts, ...f } } }) };
}
