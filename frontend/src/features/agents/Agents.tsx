import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { TextArea, TextField } from "@/components/ui/Form";
import { ChartSpec } from "@/components/ui/ChartSpec";
import { Alert, Badge, Card, PageHeader, Skeleton, StatusBadge } from "@/components/ui/Layout";

/** Assistants and their proposals. An agent reads and suggests; nothing changes until a person accepts a proposal here. */
function Proposal({ p, onDone }: { p: any; onDone: () => void }) {
  const [note, setNote] = useState("");
  const accept = useMut(() => api.post(`/agents/proposals/${p.id}/accept`, {}), { okMessage: "Accepted. The normal approval steps still apply.", onOk: onDone });
  const reject = useMut(() => api.post(`/agents/proposals/${p.id}/reject`, { note }), { okMessage: "Declined", onOk: onDone });
  return (
    <Card title={p.summary} actions={<Badge tone="info">{p.agent} · {p.confidence}% sure</Badge>}>
      <details className="mb-2 text-sm"><summary className="cursor-pointer">What it is based on</summary><pre className="mt-2 overflow-auto rounded bg-surface-alt p-2 text-xs">{JSON.stringify(p.evidence, null, 2)}</pre></details>
      {p.status === "pending" ? (
        <div className="flex flex-wrap items-end gap-2">
          <TextField label="Reason (if declining)" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="btn btn-primary" disabled={accept.isPending} onClick={() => accept.mutate(undefined)}>Accept</button>
          <button className="btn btn-secondary" disabled={reject.isPending} onClick={() => reject.mutate(undefined)}>Decline</button>
        </div>
      ) : <StatusBadge status={p.status} />}
    </Card>
  );
}

export function AgentProposals() {
  useScreen("agent-proposals", "Assistant proposals");
  const q = useGet<any>("/agents/proposals", { status: "pending" });
  return (
    <div>
      <PageHeader screenId="agent-proposals" title="Assistant proposals" subtitle="Suggestions waiting for you. Nothing happens until you accept." />
      {q.isLoading ? <Skeleton /> : q.data?.items?.length ? <div className="space-y-3">{q.data.items.map((p: any) => <Proposal key={p.id} p={p} onDone={() => q.refetch()} />)}</div> : <Alert tone="info">No proposals are waiting.</Alert>}
    </div>
  );
}

export function Agents() {
  useScreen("agents", "Assistants");
  const list = useGet<any>("/agents");
  const [code, setCode] = useState("");
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [chart, setChart] = useState<any>(null);
  const run = useMut((v: any) => api.post(`/agents/${code}/run`, { text: v }), { quiet: false, onOk: async (r: any) => { setRes(r); setChart(null); const sp = r?.data?.spec; if (sp) { try { setChart(await api.post("/charts/render", { spec: sp })); } catch { /* the answer text still shows */ } } } });
  return (
    <div>
      <PageHeader screenId="agents" title="Assistants" subtitle="Ask in plain words. Every figure comes from your own data, with a link to where it came from." />
      <div className="grid gap-3 lg:grid-cols-3">
        <Card title="Pick an assistant">
          {list.isLoading ? <Skeleton /> : <ul className="space-y-1">{list.data?.items?.map((a: any) => (
            <li key={a.id}><button className={`w-full rounded p-2 text-left text-sm ${code === a.id ? "bg-brand-50 font-semibold" : "hover:bg-surface-alt"}`} onClick={() => { setCode(a.id); setRes(null); }}>{a.name}<span className="block text-xs font-normal text-ink-muted">{a.purpose}</span></button></li>
          ))}</ul>}
        </Card>
        <div className="space-y-3 lg:col-span-2">
          <Card title={code ? `Ask ${code}` : "Choose an assistant first"}>
            <TextArea label="Your question" rows={3} value={text} onChange={(e) => setText(e.target.value)} />
            <button className="btn btn-primary mt-2" disabled={!code || !text.trim() || run.isPending} onClick={() => run.mutate(text)}>Ask</button>
          </Card>
          {chart && <ChartSpec spec={chart} />}
          {res && (
            <Card title="Answer">
              <p className="whitespace-pre-wrap text-sm">{res.answer}</p>
              {res.sources?.length > 0 && <p className="mt-2 text-xs text-ink-muted">Sources: {res.sources.map((s: any) => s.label).join(", ")}</p>}
              {res.proposals?.length > 0 && <Alert tone="info" title="It made a suggestion">Open Assistant proposals to review it.</Alert>}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
