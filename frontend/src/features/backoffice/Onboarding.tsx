import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, Kpi, KV, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const word = (s: string) => s.replace(/_/g, " ");
const SLA_TONE: Record<string, "ok" | "warn" | "bad"> = { ok: "ok", amber: "warn", red: "bad" };
const BAND_TONE: Record<string, "ok" | "warn" | "bad" | "neutral"> = { healthy: "ok", watch: "warn", at_risk: "bad", low: "ok", medium: "warn", high: "bad" };

/** SAM-142..154: the case list and one case's stages, checks, owners, hits, documents, agreements and setup tasks. */
export function OnboardingCases() {
  useScreen("sam-onboarding", "Onboarding");
  const [open, setOpen] = useState<string>("");
  const list = useGet<any>("/sam/onboarding/cases");
  return (
    <div>
      <PageHeader screenId="sam-onboarding" title="Onboarding" subtitle="Applications from the web and from the bank, moving through checks, documents, agreements and setup." />
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="lg:col-span-2">
          <DataTable caption="Onboarding cases" rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => setOpen(r.id)} emptyTitle="No applications yet"
            columns={[{ key: "reference", label: "Reference" }, { key: "name", label: "Business" }, { key: "stage", label: "Stage", render: (r: any) => <Badge>{word(r.stage)}</Badge> },
              { key: "sla", label: "Timer", render: (r: any) => <Badge tone={SLA_TONE[r.sla.state]}>{r.sla.paused ? "waiting on client" : `${r.sla.elapsed_hours}h of ${r.sla.target_hours}h`}</Badge> },
              { key: "risk_rating", label: "Risk", render: (r: any) => r.risk_rating ? <Badge tone={BAND_TONE[r.risk_rating]}>{r.risk_rating}</Badge> : <span className="text-ink-muted">-</span> }]} />
        </div>
        <div className="lg:col-span-3">{open ? <CaseDetail id={open} /> : <Alert tone="info">Pick a case to see its checks and what blocks the next stage.</Alert>}</div>
      </div>
    </div>
  );
}

function CaseDetail({ id }: { id: string }) {
  const q = useGet<any>(`/sam/onboarding/cases/${id}`);
  const [tab, setTab] = useState("checks");
  const canWork = useCan("bo.onboarding.work"), canWaive = useCan("bo.onboarding.waive"), canActivate = useCan("bo.onboarding.activate"), canSanctions = useCan("bo.sanctions.act");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const post = useMut(async (v: { path: string; body?: any }) => api.post(`/sam/onboarding/cases/${id}${v.path}`, v.body ?? {}), {
    invalidate: [`/sam/onboarding/cases/${id}`, "/sam/onboarding/cases"], onSuccess: () => setMsg({ tone: "ok", text: "Done." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }),
  } as any);
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const c = q.data;
  const run = (path: string, body?: any) => { setMsg(null); post.mutate({ path, body }); };
  return (
    <Card title={`${c.name} (${c.reference})`}>
      <div className="mb-3 grid gap-2 sm:grid-cols-4">
        <Kpi label="Stage" value={word(c.stage)} /><Kpi label="Status" value={c.status} />
        <Kpi label="Risk" value={c.risk_rating ?? "not rated"} tone={c.risk_rating === "high" ? "bad" : undefined} /><Kpi label="Timer" value={c.sla.paused ? "Paused" : `${c.sla.elapsed_hours}h`} sub={`target ${c.sla.target_hours}h`} />
      </div>
      {c.blockers.length > 0 && <Alert tone="warn" title="This stage cannot finish yet"><ul className="list-disc pl-5">{c.blockers.map((b: string) => <li key={b}>{b}</li>)}</ul></Alert>}
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {canWork && c.status === "open" && (
        <div className="my-2 flex flex-wrap items-end gap-2">
          <button className="btn btn-secondary" onClick={() => run("/kyb/run")}>Run KYB checks</button>
          <button className="btn btn-primary" onClick={() => run("/complete")}>Finish this stage</button>
          {c.stage === "agreements" && <button className="btn btn-secondary" onClick={() => run("/envelopes")}>Send agreements</button>}
          {canActivate && c.stage === "activation" && <button className="btn btn-primary" onClick={() => run("/activate")}>Activate company</button>}
          {canWaive && <><TextField label="Reason to waive this stage" value={reason} onChange={(e) => setReason(e.target.value)} className="min-w-[16rem]" /><button className="btn btn-ghost" onClick={() => run("/waive", { stage: c.stage, reason })}>Waive</button></>}
        </div>
      )}
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "checks", label: "KYB" }, { key: "owners", label: "Owners" }, { key: "docs", label: "Documents" }, { key: "sign", label: "Agreements" }, { key: "setup", label: "Setup" }, { key: "history", label: "History" }, { key: "applicant", label: "Applicant view" }]} />
      <div className="mt-3">
        {tab === "checks" && <div className="space-y-2">
          <KV items={[["Rating", c.kyb.rating], ["Score", String(c.kyb.score)]]} />
          <ul className="text-sm">{c.kyb.reasons.map((r: any) => <li key={r.text}>{r.text} (+{r.points})</li>)}</ul>
          {Object.entries(c.kyb.checks).map(([k, v]: any) => <div key={k} className="flex items-center gap-2 text-sm"><b className="w-24 capitalize">{k}</b><Badge tone={v.status === "passed" ? "ok" : v.status === "failed" ? "bad" : "warn"}>{v.status}</Badge><span className="text-ink-muted">{(v.result.flags || []).map(word).join(", ")}</span></div>)}
          {c.hits.map((h: any) => <div key={h.id} className="rounded border border-line p-2 text-sm">
            <b>{h.party}</b> ({h.role}) matches <b>{h.entry}</b>, score {h.score}. <Badge tone={h.status === "open" ? "bad" : "ok"}>{h.status}</Badge>
            {canSanctions && h.status === "open" && <span className="ml-2"><button className="btn btn-secondary" onClick={() => run(`/hits/${h.id}`, { decision: "cleared", reason: reason || "" })}>Clear</button> <button className="btn btn-ghost" onClick={() => run(`/hits/${h.id}`, { decision: "confirmed", reason: reason || "" })}>Confirm match</button></span>}
          </div>)}
          {canSanctions && c.risk_rating === "high" && <button className="btn btn-secondary" onClick={() => run("/edd-sign-off", { text: reason })}>Sign off enhanced due diligence</button>}
        </div>}
        {tab === "owners" && <DataTable caption="Owners" rows={c.owners} rowKey={(r: any) => r.id} emptyTitle="No owners added" columns={[{ key: "name", label: "Name" }, { key: "ownership_pct", label: "Owns %" }, { key: "is_control_person", label: "Control", render: (r: any) => r.is_control_person ? "Yes" : "" }, { key: "id_number", label: "ID" }, { key: "country", label: "Country" }]} />}
        {tab === "docs" && <DataTable caption="Documents" rows={c.documents} rowKey={(r: any) => r.id} emptyTitle="The checklist starts after the KYB stage"
          columns={[{ key: "label", label: "Item" }, { key: "status", label: "Status", render: (r: any) => <Badge tone={r.status === "accepted" ? "ok" : r.status === "rejected" ? "bad" : "neutral"}>{r.status}</Badge> }, { key: "flags", label: "Flags", render: (r: any) => (r.flags || []).join("; ") },
            { key: "act", label: "", render: (r: any) => canWork && r.status === "uploaded" ? <span><button className="btn btn-secondary" onClick={() => run(`/documents/${r.id}`, { decision: "accepted" })}>Accept</button> <button className="btn btn-ghost" onClick={() => run(`/documents/${r.id}`, { decision: "rejected", reason })}>Reject</button></span> : null }]} />}
        {tab === "sign" && (c.envelopes.length ? c.envelopes.map((e: any) => <div key={e.ref} className="text-sm"><b>{e.agreement}</b> <Badge tone={e.status === "signed" ? "ok" : e.status === "declined" ? "bad" : "info"}>{e.status}</Badge>{e.signers.map((s: any) => <div key={s.email}>{s.name}: {s.status}</div>)}{e.certificate && <div className="font-mono text-xs">Certificate {e.certificate.slice(0, 16)}</div>}</div>) : <Alert tone="info">No agreements sent yet.</Alert>)}
        {tab === "setup" && (c.setup ? <ul className="text-sm">{c.setup.tasks.map((t: any) => <li key={t.name}>{t.done ? "Done: " : "To do: "}{t.name} {canWork && !t.done && <button className="btn btn-ghost" onClick={() => run(`/setup/${encodeURIComponent(t.name)}`)}>Mark done</button>}</li>)}</ul> : <Alert tone="info">Setup tasks are created when the case reaches setup.</Alert>)}
        {tab === "history" && <ul className="text-sm">{c.events.map((e: any, i: number) => <li key={i}>{fmtDateTime(e.at)}: {word(e.stage)} {e.event}{e.note ? ` (${e.note})` : ""}</li>)}</ul>}
        {tab === "applicant" && <div><Alert tone="info">This is exactly what the applicant sees. Internal notes and risk reasons are never shown.</Alert><p className="mt-2 text-sm">{c.applicant_view.next_step}</p><div className="mt-2 flex flex-wrap gap-2">{c.applicant_view.stages.map((s: any) => <Badge key={s.id} tone={s.state === "done" ? "ok" : s.state === "current" ? "info" : "neutral"}>{s.label}</Badge>)}</div></div>}
      </div>
    </Card>
  );
}

/** SAM-160..163: score per company from four parts with reasons, the RM portfolio sorted by movement, and next best product suggestions. */
export function ClientHealth() {
  useScreen("sam-client-health", "Client health");
  const [cid, setCid] = useState("");
  const pf = useGet<any>("/sam/health/portfolio");
  const canScore = useCan("bo.health.score");
  const det = useGet<any>(cid ? `/sam/health/companies/${cid}` : null);
  const act = useMut(async (v: { id: string; status: string; outcome?: string }) => api.post(`/sam/health/suggestions/${v.id}`, { status: v.status, outcome: v.outcome }), { invalidate: [`/sam/health/companies/${cid}`] } as any);
  return (
    <div>
      <PageHeader screenId="sam-client-health" title="Client health" subtitle="Adoption, product use, fraud risk and attrition risk for each company, and the products that suit them next."
        actions={canScore ? <button className="btn btn-secondary" onClick={() => api.post("/sam/health/refresh", {}).then(() => pf.refetch())}>Refresh scores</button> : undefined} />
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="lg:col-span-2">
          <DataTable caption="Portfolio" rows={pf.data?.items} rowKey={(r: any) => r.company_id} loading={pf.isLoading} error={pf.error} onRowClick={(r: any) => setCid(r.company_id)} emptyTitle="No companies in your portfolio"
            columns={[{ key: "name", label: "Company" }, { key: "overall", label: "Health", render: (r: any) => <Badge tone={BAND_TONE[r.band]}>{r.overall}</Badge> }, { key: "delta", label: "Change", render: (r: any) => r.delta ? `${r.delta > 0 ? "+" : ""}${r.delta}` : "-" }, { key: "driver", label: "Main driver", render: (r: any) => r.driver || (r.reasons?.[0] ?? "") }]} />
        </div>
        <div className="lg:col-span-3">
          {!cid ? <Alert tone="info">Pick a company to see how its score is made up.</Alert> : det.isLoading ? <Skeleton /> : det.error ? <ErrorState error={det.error} retry={() => det.refetch()} /> : (
            <Card title={`${det.data.name}: ${det.data.overall} (${word(det.data.band)})`}>
              <div className="grid gap-2 sm:grid-cols-4">
                <Kpi label="Adoption" value={det.data.adoption} /><Kpi label="Product use" value={det.data.usage} />
                <Kpi label="Fraud risk" value={det.data.fraud_risk} tone={det.data.fraud_risk >= 50 ? "bad" : undefined} /><Kpi label="Attrition risk" value={det.data.attrition_risk} tone={det.data.attrition_risk >= 55 ? "bad" : undefined} />
              </div>
              {Object.entries(det.data.reasons).map(([k, v]: any) => <div key={k} className="mt-2 text-sm"><b className="capitalize">{word(k)}</b><ul className="list-disc pl-5">{v.map((x: string) => <li key={x}>{x}</li>)}</ul></div>)}
              <h3 className="mt-4 text-base font-semibold">Next best product</h3>
              {det.data.suggestions.length === 0 ? <p className="text-sm text-ink-muted">No suggestions. Choose Refresh scores to look again.</p> : (
                <ul className="divide-y divide-line">{det.data.suggestions.map((s: any) => (
                  <li key={s.id} className="py-2 text-sm"><b>{word(s.product_code)}</b> <Badge>{s.status}</Badge><div className="text-ink-muted">{s.reason}</div>
                    {canScore && s.status === "open" && <span><button className="btn btn-secondary" onClick={() => act.mutate({ id: s.id, status: "accepted" })}>Accept</button> <button className="btn btn-ghost" onClick={() => { const why = window.prompt("Why is this not a fit?") || ""; act.mutate({ id: s.id, status: "dismissed", outcome: why }); }}>Dismiss</button></span>}</li>))}</ul>
              )}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
