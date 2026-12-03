import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

type Msg = { tone: "ok" | "bad"; text: string } | null;
const row = (r: any, i: number) => ({ ...r, _k: i });
const tone = (b: string) => (b === "critical" || b === "high" ? "bad" : b === "medium" ? "warn" : "ok");

/** SAM-317..326: scored admin changes, the callbacks for held ones, the sequence rules, and the link to the fraud module. */
export function ChangeRisk() {
  useScreen("sam-change-risk", "Change risk");
  const canAct = useCan("bo.fraud.act");
  const q = useGet<any>("/sam/change-risk");
  const rules = useGet<any>("/sam/change-risk/rules");
  const tuning = useGet<any>("/sam/change-risk/tuning");
  const signals = useGet<any>("/sam/change-risk/signals");
  const [msg, setMsg] = useState<Msg>(null);
  const refresh = () => { q.refetch(); signals.refetch(); tuning.refetch(); };
  const call = (id: string) => {
    const outcome = window.prompt("What did the client say? Type verified, denied or escalated.", "verified"); if (!outcome) return;
    const note = window.prompt("Write what they told you."); if (!note) return;
    api.post(`/sam/change-risk/callbacks/${id}`, { outcome, note }).then(() => { setMsg({ tone: "ok", text: "Callback recorded." }); refresh(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  };
  return (
    <div>
      <PageHeader screenId="sam-change-risk" title="Change risk" subtitle="Admin changes that look unusual, what we did about them, and the calls still to make." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title={`Changes (${q.data?.open_callbacks ?? 0} callbacks open)`}>
        <DataTable caption="Scored admin changes" rows={q.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={q.isLoading} emptyTitle="No admin changes scored yet"
          columns={[{ key: "at", label: "When", render: (r: any) => r.at.slice(0, 16).replace("T", " ") }, { key: "company", label: "Company" }, { key: "summary", label: "Change" },
            { key: "score", label: "Score", render: (r: any) => <Badge tone={tone(r.band)}>{r.score} {r.band}</Badge> },
            { key: "reasons", label: "Why", render: (r: any) => r.reasons.map((x: any) => x.label).join("; ") },
            { key: "status", label: "Status" },
            { key: "callback", label: "Callback", render: (r: any) => r.callback?.status === "open" && canAct ? <button className="btn btn-secondary" onClick={() => call(r.callback.id)}>Record call</button> : (r.callback?.status ?? "") }]} />
      </Card>
      <Card title="Sequence rules">
        <DataTable caption="Sequence rules" rows={rules.data?.rules?.map(row)} rowKey={(r: any) => r._k} loading={rules.isLoading} emptyTitle="No rules"
          columns={[{ key: "name", label: "Rule" }, { key: "window_hours", label: "Window", render: (r: any) => `${r.window_hours} h` }, { key: "band", label: "Holds at", render: (r: any) => <Badge tone={tone(r.band)}>{r.band}</Badge> }]} />
        <p className="text-xs text-ink-muted">{rules.data?.tests?.filter((t: any) => t.passed).length ?? 0} of {rules.data?.tests?.length ?? 0} rule tests pass. A rule whose tests fail is not loaded.</p>
      </Card>
      <Card title="Tuning, last 30 days">
        <DataTable caption="Rule tuning" rows={tuning.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={tuning.isLoading} emptyTitle="Nothing to tune yet"
          columns={[{ key: "rule", label: "Rule" }, { key: "changes", label: "Changes" }, { key: "holds", label: "Holds" }, { key: "callbacks", label: "Calls made" }, { key: "confirmed_fraud", label: "Fraud" }, { key: "false_positives", label: "False alarms" },
            { key: "false_positive_rate", label: "False alarm rate", render: (r: any) => r.false_positive_rate == null ? "" : `${r.false_positive_rate}%` }]} />
      </Card>
      <Card title="Fraud module link">
        <DataTable caption="Fraud module signals" rows={signals.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={signals.isLoading} emptyTitle="No signals yet"
          columns={[{ key: "at", label: "When", render: (r: any) => r.at.slice(0, 16).replace("T", " ") }, { key: "direction", label: "Direction", render: (r: any) => r.direction === "in" ? "From the fraud module" : "To the fraud module" },
            { key: "kind", label: "Kind" }, { key: "company", label: "Company" }, { key: "action", label: "What we did" }]} />
      </Card>
    </div>
  );
}
