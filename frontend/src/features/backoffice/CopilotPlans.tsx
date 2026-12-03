import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

type Msg = { tone: "ok" | "bad"; text: string } | null;
const row = (r: any, i: number) => ({ ...r, _k: i });

/** SAM-309, 310: plans the copilot drafts. Nothing runs until a person approves the plan, and each step then still goes to its own checker. */
export function CopilotPlans() {
  useScreen("sam-copilot-plans", "Copilot plans");
  const canUse = useCan("bo.copilot.use"), canApprove = useCan("bo.copilot.plan");
  const q = useGet<any>("/sam/copilot/plans");
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); q.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const decide = (id: string, step: "approve" | "reject") => {
    const note = window.prompt(step === "approve" ? "Why approve this plan?" : "Why reject it?"); if (!note) return;
    act(api.post(`/sam/copilot/plans/${id}/${step}`, { note }), step === "approve" ? "Plan approved. Each step now waits for its own checker where one is needed." : "Plan rejected. Nothing was changed.");
  };
  return (
    <div>
      <PageHeader screenId="sam-copilot-plans" title="Copilot plans" subtitle="Say what you want changed. The copilot drafts the steps. You approve the plan, then each step still needs its usual second person." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {canUse && <Card title="New plan">
        <div className="flex gap-2">
          <input className="input flex-1" aria-label="What should change" placeholder="For example: extend the ACH cut-off by 30 minutes" value={text} onChange={(e) => setText(e.target.value)} />
          <button className="btn btn-primary" disabled={!text.trim()} onClick={() => act(api.post("/sam/copilot/plans", { text }).then(() => setText("")), "Plan drafted. Check the steps, then approve or reject it.")}>Draft plan</button>
        </div>
        <p className="text-xs text-ink-muted">Steps it can plan: {Object.values(q.data?.kinds ?? {}).join(", ")}.</p>
      </Card>}
      <Card title="Plans">
        <DataTable caption="Copilot plans" rows={q.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={q.isLoading} emptyTitle="No plans yet"
          columns={[{ key: "at", label: "Drafted", render: (r: any) => r.at.slice(0, 16).replace("T", " ") }, { key: "text", label: "Request" },
            { key: "steps", label: "Steps", render: (r: any) => r.steps.map((s: any, i: number) => <div key={i}>{s.label}: {s.status}{s.result?.error ? ` (${s.result.error})` : ""}</div>) },
            { key: "band", label: "Risk", render: (r: any) => <Badge tone={r.band === "high" ? "bad" : r.band === "medium" ? "warn" : "ok"}>{r.score} {r.band}</Badge> }, { key: "status", label: "Status" },
            { key: "act", label: "", render: (r: any) => r.status === "draft" && canApprove ? <span className="flex gap-2"><button className="btn btn-primary" onClick={() => decide(r.id, "approve")}>Approve</button><button className="btn btn-secondary" onClick={() => decide(r.id, "reject")}>Reject</button></span> : "" }]} />
      </Card>
    </div>
  );
}
