import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { streamRun, type PlanStep } from "@/features/ai/useRun";

/** The cash agents run on the Agents 3.0 runtime: a session, a message, then server-sent events (plan, clarify, cash.answer, run.finished). */
export interface CashAnswer {
  kind: "simulator" | "navigator"; text: string; segments: any[]; facts: Record<string, any>; by: string; levers?: any[]; new_levers?: any[]; labels?: string[];
  fix?: any; invest?: any; understood?: boolean; intent?: string; blocks?: any[]; kpis?: any; notes?: string[];
}

export function useCashAgent(agent: "cash_simulator" | "cash_navigator") {
  const [status, setStatus] = useState<"idle" | "running" | "waiting" | "done" | "failed">("idle");
  const [plan, setPlan] = useState<PlanStep[]>([]);
  const [clarify, setClarify] = useState<{ question: string; options: string[] } | null>(null);
  const [answer, setAnswer] = useState<CashAnswer | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [usage, setUsage] = useState<{ cost_usd?: number; calls?: number; models?: string[] } | null>(null);
  const sid = useRef<string | null>(null), rid = useRef<string | null>(null), ac = useRef<AbortController | null>(null);
  useEffect(() => () => ac.current?.abort(), []);

  const ask = useCallback(async (text: string, context: Record<string, any> = {}) => {
    setStatus("running"); setNotice(null); setClarify(null); setPlan([]);
    try {
      if (!sid.current) sid.current = (await api.post<{ id: string }>("/ai/sessions", { agent })).id;
      const r = await api.post<{ run_id: string }>(`/ai/sessions/${sid.current}/messages`, { text, context });
      rid.current = r.run_id;
      ac.current?.abort(); const c = new AbortController(); ac.current = c;
      let out: CashAnswer | null = null;
      await streamRun(r.run_id, 0, (ev) => {
        const p = ev.payload as any;
        if (ev.type === "plan.updated") setPlan((p.steps ?? []).map((x: any) => ({ ...x, status: x.status === "running" ? "active" : x.status === "pending" ? "waiting" : x.status })));
        else if (ev.type === "clarify.requested") { setClarify({ question: p.question, options: p.options ?? [] }); setStatus("waiting"); }
        else if (ev.type === "cash.answer") { out = p; setAnswer(p); }
        else if (ev.type === "notice") setNotice(p.text);
        else if (ev.type === "run.finished") { setUsage({ cost_usd: p.cost_usd, calls: p.calls, models: p.models }); setStatus("done"); c.abort(); }
        else if (ev.type === "run.failed") { setNotice(p.reason ?? "Something went wrong. Try again."); setStatus("failed"); c.abort(); }
      }, c.signal).catch(() => undefined);
      return out as CashAnswer | null;
    } catch (e: any) { setNotice(e?.message ?? "Could not start."); setStatus("failed"); return null; }
  }, [agent]);

  const reply = useCallback(async (a: string) => {
    if (!rid.current) return;
    setClarify(null); setStatus("running");
    await api.post(`/ai/runs/${rid.current}/clarify`, { answer: a }).catch(() => undefined);
  }, []);

  return { status, plan, clarify, answer, notice, usage, ask, reply, clear: () => setAnswer(null) };
}
