import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

const SAMPLE = JSON.stringify({ name: "Passkey nudge", purpose: "adoption_nudge", channels: ["banner", "email"], content: { banner: { title: "Sign in faster", body: "{{user.first_name}}, set up a passkey in a minute." }, email: { title: "Sign in faster", body: "Set up a passkey under your profile." } },
  audience: { rules: { fact: "authenticator", op: "eq", value: "password" } }, freq: { per_day: 1, total: 3 }, goal_metric: "passkey_enrolled" }, null, 2);

/** SAM-218..229: make a campaign, preview who it reaches, send it for compliance review, and watch how it does. Pause one campaign or all marketing. */
export function CampaignStudio() {
  useScreen("sam-campaigns", "Campaigns");
  const canEdit = useCan("bo.engage.edit"), canApprove = useCan("bo.engage.approve"), canKill = useCan("bo.engage.kill");
  const list = useGet<any>("/sam/campaigns");
  const [text, setText] = useState(SAMPLE);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [pv, setPv] = useState<any>(null);
  const [perf, setPerf] = useState<any>(null);
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); list.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const parse = () => { try { return JSON.parse(text); } catch { setMsg({ tone: "bad", text: "That is not valid JSON." }); return null; } };
  const decide = (id: string, approve: boolean) => { const note = approve ? "Checked" : window.prompt("What needs to change?") || ""; act(api.post(`/sam/campaigns/${id}/decision`, { approve, note }), approve ? "Approved." : "Sent back."); };
  return (
    <div>
      <PageHeader screenId="sam-campaigns" title="Campaigns" subtitle="Notices, offers and nudges to clients. Someone from compliance approves each one before it can start."
        actions={canKill ? <button className="btn btn-secondary" onClick={() => act(api.post("/sam/marketing/pause", { on: !list.data?.marketing_paused, reason: "Paused from the campaign screen" }), list.data?.marketing_paused ? "Marketing is back on." : "All marketing is paused. Service and regulatory notices stay on.")}>{list.data?.marketing_paused ? "Resume marketing" : "Pause all marketing"}</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {list.data?.marketing_paused && <Alert tone="warn">All marketing campaigns are paused. Service and regulatory notices are still going out.</Alert>}
      <Card title="Campaigns">
        <DataTable caption="Campaigns" rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} emptyTitle="No campaigns yet"
          columns={[{ key: "name", label: "Campaign" }, { key: "purpose", label: "Purpose", render: (r: any) => r.purpose.replace("_", " ") }, { key: "channels", label: "Channels", render: (r: any) => r.channels.join(", ") },
            { key: "status", label: "Status", render: (r: any) => <Badge tone={r.status === "active" ? "ok" : r.status === "rejected" ? "bad" : "neutral"}>{r.status.replace("_", " ")}</Badge> },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex gap-2">
                <button className="underline" onClick={() => api.get(`/sam/campaigns/${r.id}`).then(setPerf)}>Results</button>
                <button className="underline" onClick={() => setText(JSON.stringify({ name: r.name, purpose: r.purpose, channels: r.channels, content: r.content, audience: r.audience, freq: r.freq, goal_metric: r.goal_metric, placement: r.placement }, null, 2))}>Copy to editor</button>
                {canEdit && ["draft", "rejected"].includes(r.status) && <button className="underline" onClick={() => act(api.post(`/sam/campaigns/${r.id}/submit`, {}), "Sent for compliance review.")}>Send for review</button>}
                {canApprove && r.status === "in_review" && <><button className="underline" onClick={() => decide(r.id, true)}>Approve</button><button className="underline" onClick={() => decide(r.id, false)}>Send back</button></>}
                {canKill && r.status === "active" && <button className="underline" onClick={() => act(api.post(`/sam/campaigns/${r.id}/pause`, {}), "Paused.")}>Pause</button>}
                {canKill && r.status === "paused" && <button className="underline" onClick={() => act(api.post(`/sam/campaigns/${r.id}/resume`, {}), "Resumed.")}>Resume</button>}
              </span>) }]} />
        {perf && <Alert tone="info" title={perf.name}>Delivered {perf.performance.delivered_total}, shown {perf.performance.impressions} times, {perf.performance.clicks} clicks ({perf.performance.click_rate}%), {perf.performance.dismissals} dismissed, {perf.performance.acknowledgements} acknowledged, {perf.performance.conversions} reached the goal.</Alert>}
      </Card>
      {canEdit && (
        <Card title="Write a campaign">
          <textarea className="input w-full font-mono text-xs" rows={14} aria-label="Campaign as JSON" value={text} onChange={(e) => setText(e.target.value)} />
          <p className="text-xs text-ink-muted mt-1">Limits: text message {list.data?.config?.limits?.sms_body} characters, push title {list.data?.config?.limits?.push_title}. Variables: {list.data?.config?.variables?.join(", ")}. A product offer needs: “{list.data?.config?.disclaimers?.[0]}”.</p>
          <div className="mt-2 flex gap-2">
            <button className="btn btn-secondary" onClick={() => { const b = parse(); if (b) api.post("/sam/campaigns/audience/preview", { audience: b.audience || {} }).then(setPv).catch((e) => setMsg({ tone: "bad", text: e.message })); }}>Preview the audience</button>
            <button className="btn btn-primary" onClick={() => { const b = parse(); if (b) act(api.post("/sam/campaigns", b), "Draft saved."); }}>Save as draft</button>
          </div>
          {pv && <Alert tone="info" title="Audience">{pv.users} people at {pv.companies} companies. Sample: {pv.sample.map((s: any) => s.company).slice(0, 5).join(", ")}.</Alert>}
        </Card>
      )}
    </div>
  );
}
