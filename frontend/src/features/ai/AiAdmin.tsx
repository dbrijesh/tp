import { useScreen } from "@/app/useScreen";
import { useGet } from "@/api/hooks";
import { Alert, Card, PageHeader, Skeleton } from "@/components/ui/Layout";

/** Bank staff view of the agents: which models are in use, what they cost, how runs ended. No prompts or client data. */
export function AiAdmin() {
  useScreen("bo-ai", "AI models and usage");
  const q = useGet<any>("/ai/admin/overview", { days: 14 });
  const d = q.data;
  const total = d?.usage?.reduce((t: number, u: any) => t + u.cost_usd, 0) ?? 0;
  return (
    <div>
      <PageHeader screenId="bo-ai" title="AI models and usage" subtitle="Which models answer, what they cost and how runs ended. The key is never shown in full." />
      {q.isLoading ? <Skeleton /> : q.error ? <Alert tone="bad">{q.error.message}</Alert> : d && (
        <div className="space-y-4">
          <Alert tone={d.mode === "offline" ? "warn" : "info"} title={`Mode: ${d.mode}`}>{d.mode === "offline" ? "No model key is set. Agents use the built-in analysis." : `Key ending ${d.key_hint ?? "set"}. Privacy: ${d.privacy}.`}</Alert>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Models by job"><table className="w-full text-sm"><tbody>{Object.entries(d.models ?? {}).map(([role, m]: any) => <tr key={role} className="border-t border-line first:border-0"><th scope="row" className="py-1.5 pr-3 text-left font-medium">{role}</th><td>{m.model}<span className="block text-xs text-ink-muted">Then: {(m.fallbacks ?? []).join(", ") || "none"}</span></td></tr>)}</tbody></table></Card>
            <Card title="Limits and budgets"><ul className="space-y-1 text-sm"><li>Per run: {d.limits.max_model_calls} model calls, {d.limits.max_tool_calls} tool calls, {d.limits.max_seconds}s, ${d.budgets.run_usd}</li><li>Per user per day: ${d.budgets.user_daily_usd}</li><li>Whole environment per day: ${d.budgets.daily_usd}</li><li>Last 14 days: ${total.toFixed(4)}</li></ul></Card>
          </div>
          <Card title="Spend by day and model" pad={false}><div className="overflow-auto"><table className="w-full text-sm"><thead><tr className="text-left text-xs text-ink-muted"><th className="p-2">Day</th><th>Agent</th><th>Model</th><th className="text-right">Calls</th><th className="text-right">In</th><th className="text-right">Out</th><th className="p-2 text-right">Cost</th></tr></thead>
            <tbody>{d.usage.map((u: any, i: number) => <tr key={i} className="border-t border-line"><td className="p-2">{u.day}</td><td>{u.agent}</td><td>{u.model}</td><td className="ai-num text-right">{u.calls}</td><td className="ai-num text-right">{u.tokens_in}</td><td className="ai-num text-right">{u.tokens_out}</td><td className="ai-num p-2 text-right">${u.cost_usd.toFixed(4)}</td></tr>)}{!d.usage.length && <tr><td className="p-3 text-ink-muted" colSpan={7}>No usage yet.</td></tr>}</tbody></table></div></Card>
          <Card title="Runs" pad={false}><table className="w-full text-sm"><thead><tr className="text-left text-xs text-ink-muted"><th className="p-2">Agent</th><th>Status</th><th>Mode</th><th className="p-2 text-right">Runs</th></tr></thead><tbody>{d.runs.map((r: any, i: number) => <tr key={i} className="border-t border-line"><td className="p-2">{r.agent}</td><td>{r.status}</td><td>{r.mode}</td><td className="ai-num p-2 text-right">{r.count}</td></tr>)}</tbody></table></Card>
        </div>)}
    </div>
  );
}
