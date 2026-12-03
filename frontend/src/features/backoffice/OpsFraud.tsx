import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Bars } from "@/components/ui/Charts";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, ErrorState, KV, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { FileDrop } from "@/components/ui/Misc";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { fmtDate, fmtDateTime, timeAgo } from "@/lib/dates";
import { fmtMoney } from "@/lib/money";
import { toast, useCan } from "@/lib/store";

/* ------------------------------------------------ payment operations */
/** The simulated network gives each rail its own time; show them as "Instant 1s, ACH credit 4s". */
const speedText = (m: any) => typeof m === "object" && m ? Object.entries(m).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}s`).join(", ") : `${m}s`;

export function BoOps({ view }: { view?: "queues" | "hub" | "pospay" }) {
  useScreen("bo-ops", "Operations queue");
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const tab = view ?? "queues";
  const key = sp.get("q") ?? "";
  const canAct = useCan("bo.ops.act");
  const queues = useGet<any>("/bo/ops/queues");
  const items = useGet<any>(key ? `/bo/ops/queues/${key}` : null);
  const [act, setAct] = useState<any>(null);
  const run = useMut(() => api.post(`/bo/ops/payments/${act.p.id}/action`, { action: act.action, reason: act.reason, changes: act.changes ? JSON.parse(act.changes) : {}, date: act.date || undefined }), { quiet: true, onOk: () => { toast("ok", "Done"); setAct(null); } });
  const go = () => { try { if (act.changes) JSON.parse(act.changes); } catch { toast("err", "The changes must be valid JSON, for example {\"bic\": \"DEUTDEFF\"}."); return; } run.mutate(undefined, { onError: (e: any) => toast("err", e.message) }); };
  const hub = useGet<any>(tab === "hub" ? "/bo/hub/monitor" : null);
  const pp = useGet<any>(tab === "pospay" ? "/bo/pospay/progress" : null);
  const [file, setFile] = useState<File | null>(null);
  const [pres, setPres] = useState<any>(null);
  const presM = useMut(() => { const f = new FormData(); f.append("file", file!); return api.upload("/bo/pospay/presentment", f); }, { onOk: (r) => { setPres(r); setFile(null); } });
  const defaults = useMut((force: boolean) => api.post(`/bo/pospay/apply-defaults?force=${force}`), { onOk: (r) => toast("ok", `${r.applied} items decided by client defaults`) });
  const tabs = [{ key: "queues", label: "Queues" }, { key: "hub", label: "Payment hub" }, { key: "pospay", label: "Positive pay operations" }];
  return (
    <div>
      <PageHeader screenId="bo-ops" title={tab === "hub" ? "Payment hub monitor" : tab === "pospay" ? "Positive pay operations" : "Operations queues"} subtitle="Payments that need the bank to act." />
      <Tabs tabs={tabs} value={tab} onChange={(k) => nav(k === "queues" ? "/backoffice/ops" : `/backoffice/${k === "hub" ? "hub" : "pospay"}`)} />
      {tab === "queues" && <div className="grid gap-3 lg:grid-cols-3">
        <Card title="Queues" pad={false} className="lg:col-span-1"><ul className="divide-y divide-line">{(queues.data?.items ?? []).map((i: any) => <li key={i.key}><button className={`flex w-full items-center justify-between px-4 py-2 text-left text-sm ${key === i.key ? "bg-brand-50" : "hover:bg-surface-alt"}`} onClick={() => setSp({ q: i.key })}><span>{i.label}</span><Badge tone={i.count ? "warn" : "neutral"}>{i.count}</Badge></button></li>)}</ul></Card>
        <div className="lg:col-span-2">{!key ? <EmptyState title="Choose a queue" /> : <DataTable columns={[{ key: "reference", label: "Payment", render: (p: any) => <span className="font-medium">{p.reference}</span> }, { key: "company", label: "Client" }, { key: "rail", label: "Rail", render: (p: any) => p.rail.replace(/_/g, " ") }, { key: "amount", label: "Amount", align: "right", render: (p: any) => <Money value={p.amount} ccy={p.currency} /> }, { key: "status_reason", label: "Why", render: (p: any) => <span className="text-xs">{p.status_reason}</span> }, { key: "updated_at", label: "Waiting", render: (p: any) => timeAgo(p.updated_at) },
          { key: "a", label: "", render: (p: any) => canAct && <span className="flex flex-wrap gap-1">{p.status === "ON_HOLD" && ["bank_release", "funds", "cool_off", "warehouse"].includes(p.hold_type) && <button className="btn btn-sm btn-primary" onClick={() => setAct({ p, action: "release", reason: "" })}>Release</button>}{p.status === "FORMAT_REJECTED" && <button className="btn btn-sm" onClick={() => setAct({ p, action: "repair", reason: "", changes: "" })}>Repair</button>}<button className="btn btn-sm" onClick={() => setAct({ p, action: "reject", reason: "" })}>Reject</button><button className="btn btn-sm" onClick={() => setAct({ p, action: "warehouse", reason: "", date: "" })}>Warehouse</button></span> }]}
          rows={items.data?.items} rowKey={(p: any) => p.id} loading={items.isLoading} error={items.error} total={items.data?.total} columnPicker={false} caption={items.data?.label ?? "Queue"} emptyTitle="Queue is empty" />}</div></div>}
      {tab === "hub" && (hub.isLoading ? <Skeleton /> : hub.data && <><div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Window" value={`${hub.data.hours} hours`} /><Kpi label="Acknowledgement" value={speedText(hub.data.speed.ack)} sub="simulated network" /><Kpi label="Completion" value={speedText(hub.data.speed.complete)} sub={`speed ×${hub.data.speed.speed}`} /></div>
        <DataTable columns={[{ key: "rail", label: "Rail" }, { key: "total", label: "Payments", align: "right" }, { key: "completed", label: "Completed", align: "right" }, { key: "in_flight", label: "In flight", align: "right" }, { key: "rejected", label: "Rejected", align: "right" }, { key: "returned", label: "Returned", align: "right" }, { key: "reject_rate_pct", label: "Reject rate", align: "right", render: (r: any) => `${r.reject_rate_pct}%` }, { key: "avg_completion_seconds", label: "Average (s)", align: "right" }, { key: "p95_completion_seconds", label: "95th pct (s)", align: "right" }]} rows={hub.data.rails} rowKey={(r: any) => r.rail} columnPicker={false} caption="Hub monitor" emptyTitle="No traffic" />
        <Card title="Queue depths" className="mt-3"><Bars data={Object.entries(hub.data.queue_depths).map(([k, v]) => ({ q: k.replace(/_/g, " "), Items: Number(v) }))} x="q" series={[{ key: "Items", label: "Items" }]} height={200} /></Card></>)}
      {tab === "pospay" && (pp.isLoading ? <Skeleton /> : pp.data && <>
        <Alert tone={pp.data.cutoff.open ? "info" : "warn"} title={pp.data.cutoff.open ? `Client decision cut-off in ${pp.data.cutoff.minutes_left ?? "?"} minutes` : "The client decision cut-off has passed"}>Undecided items follow each client's default after the cut-off.</Alert>
        <div className="mt-3"><DataTable columns={[{ key: "company", label: "Client" }, { key: "open", label: "Open", align: "right" }, { key: "decided", label: "Decided", align: "right" }, { key: "defaulted", label: "Defaulted", align: "right" }, { key: "percent_decided", label: "Done", render: (r: any) => <span className="flex items-center gap-2"><span className="h-2 w-24 overflow-hidden rounded bg-surface-sunken"><span className="block h-full bg-brand-500" style={{ width: `${r.percent_decided}%` }} /></span>{r.percent_decided}%</span> }]} rows={pp.data.companies} rowKey={(r: any) => r.company_id} columnPicker={false} caption="Decision progress" emptyTitle="No exceptions today" /></div>
        <div className="mt-3 grid gap-3 lg:grid-cols-2"><Card title="Load a presentment file"><FileDrop onFile={setFile} accept=".csv" label={file ? file.name : "Drop a CSV: account_last4, company_code, check_number, amount, payee, presentment"} /><button className="btn btn-primary mt-2" disabled={!file || presM.isPending} onClick={() => presM.mutate(undefined)}>Load and match</button>{pres && <Alert tone={pres.errors.length ? "warn" : "ok"} title={`${pres.paid} paid, ${pres.exception} exceptions, ${pres.stop_hit} stop hits`}>{pres.errors.slice(0, 5).map((e: any, i: number) => <p key={i}>Row {e.row}: {e.message}</p>)}</Alert>}</Card>
          <Card title="End of day"><div className="flex flex-wrap gap-2"><button className="btn" onClick={() => defaults.mutate(false)}>Apply defaults after cut-off</button><button className="btn" onClick={() => defaults.mutate(true)}>Apply now (demo)</button><button className="btn" onClick={() => api.download("/bo/pospay/return-file", "return-file.csv")}>Download return file</button></div></Card></div></>)}
      <Modal open={!!act} onClose={() => setAct(null)} title={`${act?.action ? act.action[0].toUpperCase() + act.action.slice(1) : ""}: ${act?.p.reference ?? ""}`} size="sm" footer={<><button className="btn" onClick={() => setAct(null)}>Cancel</button><button className="btn btn-primary" disabled={!act || act.reason.length < 3 || run.isPending} onClick={go}>Confirm</button></>}>
        {act && <div className="space-y-3"><p className="text-sm">{act.p.company} · {fmtMoney(act.p.amount, act.p.currency)} · {act.p.payee_name}</p>{act.action === "repair" && <TextArea label='Fields to repair (JSON)' value={act.changes} onChange={(e) => setAct({ ...act, changes: e.target.value })} placeholder='{"bic": "DEUTDEFF"}' />}{act.action === "warehouse" && <DateField label="Release on" value={act.date} onChange={(v) => setAct({ ...act, date: v })} />}<TextField label="Reason (recorded and shown to the client)" value={act.reason} onChange={(e) => setAct({ ...act, reason: e.target.value })} /></div>}
      </Modal>
    </div>
  );
}

/* ------------------------------------------------ fraud workspace */
export function BoFraud() {
  useScreen("bo-fraud", "Fraud workspace");
  const [tab, setTab] = useState("queue");
  const canAct = useCan("bo.fraud.act");
  const canRules = useCan("bo.fraud.rules");
  const canModels = useCan("bo.fraud.models");
  const queue = useGet<any>(tab === "queue" ? "/bo/fraud/queue" : null);
  const cases = useGet<any>(tab === "cases" ? "/bo/fraud/cases" : null, { status: "open" });
  const rules = useGet<any>(tab === "rules" ? "/bo/fraud/rules" : null);
  const models = useGet<any>(tab === "models" && canModels ? "/bo/fraud/models" : null);
  const mon = useGet<any>(tab === "monitoring" ? "/bo/fraud/monitoring" : null, { days: 30 });
  const country = useGet<any>(tab === "country" ? "/bo/country-risk" : null);
  const cash = useGet<any>(tab === "cash" ? "/bo/compliance/cash-structuring" : null);
  const [pay, setPay] = useState<string | null>(null);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [rule, setRule] = useState<any>(null);
  const [bt, setBt] = useState<any>(null);
  const retrain = useMut(() => api.post("/bo/fraud/models/retrain"), { onOk: () => toast("ok", "Models retrained") });
  const saveRule = useMut(() => api.patch(`/bo/fraud/rules/${rule.id}`, { weight: Number(rule.weight), active: rule.active, action: rule.action }), { onOk: () => { toast("ok", "Rule saved"); setRule(null); } });
  const propose = useMut(() => api.post(`/bo/fraud/rules/${rule.id}/propose`, { weight: Number(rule.weight), active: rule.active, action: rule.action, reason: rule.reason }), { onOk: (r) => { toast("ok", "Proposed. A second analyst approves it."); setBt(r.backtest); setRule(null); } });
  const backtest = useMut((id: string) => api.post(`/bo/fraud/rules/${id}/backtest`, { days: 30 }), { onOk: setBt });
  const setCountry = useMut((v: { code: string; risk_level: string }) => api.put(`/bo/country-risk/${v.code}`, { risk_level: v.risk_level }), { okMessage: "Saved" });
  return (
    <div>
      <PageHeader screenId="bo-fraud" title="Fraud workspace" subtitle="Held payments, cases, rules, models and monitoring." actions={canModels && <button className="btn" onClick={() => retrain.mutate(undefined)} disabled={retrain.isPending}>Retrain models</button>} />
      <Tabs tabs={[{ key: "queue", label: "Held payments" }, { key: "cases", label: "Cases" }, { key: "rules", label: "Rules" }, { key: "models", label: "Models" }, { key: "monitoring", label: "Monitoring" }, { key: "country", label: "Country risk" }, { key: "cash", label: "Cash and structuring" }]} value={tab} onChange={setTab} />
      {tab === "queue" && <DataTable columns={[{ key: "reference", label: "Payment", render: (p: any) => <span className="font-medium">{p.reference}</span> }, { key: "company", label: "Client" }, { key: "amount", label: "Amount", align: "right", render: (p: any) => <Money value={p.amount} ccy={p.currency} /> }, { key: "payee_name", label: "Payee" }, { key: "hold_type", label: "Hold", render: (p: any) => <Badge tone="warn">{p.hold_type}</Badge> }, { key: "score", label: "Score", align: "right", render: (p: any) => <Badge tone={p.band === "high" || p.band === "critical" ? "bad" : "warn"}>{p.score ?? "—"}</Badge> }, { key: "top_factors", label: "Why", render: (p: any) => <span className="text-xs">{p.top_factors.join(" ")}</span> }]}
        rows={queue.data?.items} rowKey={(p: any) => p.id} loading={queue.isLoading} error={queue.error} onRowClick={(p: any) => setPay(p.id)} columnPicker={false} caption="Held payments" emptyTitle="Nothing held for review" />}
      {tab === "cases" && <DataTable columns={[{ key: "number", label: "Case", render: (c: any) => <span className="font-medium">{c.number}</span> }, { key: "company", label: "Client" }, { key: "type", label: "Type", render: (c: any) => c.type?.replace(/_/g, " ") }, { key: "severity", label: "Severity", render: (c: any) => <StatusBadge status={c.severity} /> }, { key: "status", label: "Status" }, { key: "sla", label: "SLA", render: (c: any) => (c.sla_overdue ? <Badge tone="bad">Overdue</Badge> : c.sla_minutes_left != null ? `${c.sla_minutes_left} min` : "") }]}
        rows={cases.data?.items} rowKey={(c: any) => c.id} loading={cases.isLoading} error={cases.error} onRowClick={(c: any) => setCaseId(c.id)} columnPicker={false} caption="Open cases" emptyTitle="No open cases" />}
      {tab === "rules" && <><Alert tone="info" title="Score bands">{rules.data ? `Alert from ${rules.data.bands.alert}, step-up from ${rules.data.bands.step_up}, hold from ${rules.data.bands.hold}, block from ${rules.data.bands.block}.` : ""}</Alert><div className="mt-3"><DataTable columns={[{ key: "code", label: "Rule", render: (r: any) => <span className="font-medium">{r.name ?? r.code}{r.company_id && <Badge tone="info">company</Badge>}</span> }, { key: "weight", label: "Weight", align: "right" }, { key: "action", label: "Action" }, { key: "active", label: "Active", render: (r: any) => (r.active ? <Badge tone="ok">On</Badge> : <Badge>Off</Badge>) }, { key: "rule_version", label: "Version", align: "right" },
        { key: "a", label: "", render: (r: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => backtest.mutate(r.id)}>Back-test</button>{canRules && <button className="btn btn-sm" onClick={() => setRule({ id: r.id, name: r.name ?? r.code, weight: r.weight, active: r.active, action: r.action, reason: "" })}>Change</button>}</span> }]} rows={rules.data?.items} rowKey={(r: any) => r.id} loading={rules.isLoading} columnPicker={false} caption="Fraud rules" /></div></>}
      {tab === "models" && (canModels ? (models.isLoading ? <Skeleton /> : models.data && <><Card title="Global model" className="mb-3"><pre className="overflow-auto text-xs">{JSON.stringify(models.data.global, null, 1)}</pre></Card><DataTable columns={[{ key: "company", label: "Client" }, { key: "model", label: "Isolation forest", render: (m: any) => (m.model ? `trained ${fmtDate(m.model.trained_at ?? m.model.at)}` : "not trained") }, { key: "scored_recent", label: "Recent scored", align: "right" }, { key: "drift", label: "Drift", render: (m: any) => <Badge tone={m.drift?.status === "stable" ? "ok" : m.drift?.status === "drift" ? "bad" : "warn"}>{m.drift?.status ?? "n/a"}{m.drift?.psi != null ? ` (PSI ${m.drift.psi})` : ""}</Badge> }]} rows={models.data.companies} rowKey={(m: any) => m.company_id} columnPicker={false} caption="Per-client models" /></>) : <Alert tone="warn" title="No access">You need model management access.</Alert>)}
      {tab === "monitoring" && (mon.isLoading ? <Skeleton /> : mon.data && <><div className="mb-3 grid gap-3 sm:grid-cols-3"><Kpi label="Scored in 30 days" value={mon.data.scored} /><Kpi label="Hold rate" value={`${mon.data.hold_rate_pct}%`} /></div><Card title="Score distribution"><Bars data={mon.data.distribution.map((d: any) => ({ r: d.range, Payments: d.count }))} x="r" series={[{ key: "Payments", label: "Payments" }]} height={240} /></Card></>)}
      {tab === "country" && <DataTable columns={[{ key: "country", label: "Country" }, { key: "risk_level", label: "Risk", render: (c: any) => canRules ? <select aria-label={`Risk for ${c.country}`} className="input !w-40 !min-h-0 !py-1" value={c.risk_level} onChange={(e) => setCountry.mutate({ code: c.country, risk_level: e.target.value })}>{["standard", "elevated", "high", "sanctioned", "embargoed"].map((x) => <option key={x}>{x}</option>)}</select> : c.risk_level }, { key: "note", label: "Note" }]} rows={country.data?.items} rowKey={(c: any) => c.country} loading={country.isLoading} columnPicker={false} caption="Country risk" />}
      {tab === "cash" && (cash.isLoading ? <Skeleton /> : cash.data && <><Alert tone="info">{cash.data.note}</Alert><div className="mt-3 grid gap-3 lg:grid-cols-2">{[["Large cash", cash.data.large_cash], ["Possible structuring", cash.data.possible_structuring]].map(([t, rows]: any) => <Card key={t} title={t} pad={false}><DataTable columns={[{ key: "company", label: "Client" }, { key: "account", label: "Account" }, { key: "count", label: "Items", align: "right" }, { key: "total", label: "Total", align: "right", render: (r: any) => <Money value={r.total} ccy="USD" hideCcy /> }]} rows={rows} rowKey={(r: any) => r.account_id} columnPicker={false} caption={t} emptyTitle="None" /></Card>)}</div></>)}
      {pay && <HeldPayment id={pid(pay)} onClose={() => setPay(null)} canAct={canAct} />}
      {caseId && <CaseDrawer id={caseId} onClose={() => setCaseId(null)} canAct={canAct} />}
      <Modal open={!!rule} onClose={() => setRule(null)} title={`Change rule: ${rule?.name}`} size="sm" footer={<><button className="btn" onClick={() => setRule(null)}>Cancel</button><button className="btn" disabled={!rule || rule.reason.length < 5} onClick={() => propose.mutate(undefined)}>Propose (second analyst approves)</button><button className="btn btn-primary" onClick={() => saveRule.mutate(undefined, { onError: (e: any) => toast("err", e.message) })}>Apply directly</button></>}>
        {rule && <div className="space-y-3"><TextField label="Weight (0 to 1000)" type="number" value={rule.weight} onChange={(e) => setRule({ ...rule, weight: e.target.value })} /><SelectField label="Action" value={rule.action} onChange={(e) => setRule({ ...rule, action: e.target.value })} options={["score", "hold", "block", "callback"]} /><CheckField label="Active" checked={rule.active} onChange={(v) => setRule({ ...rule, active: v })} /><TextField label="Reason (for a proposal)" value={rule.reason} onChange={(e) => setRule({ ...rule, reason: e.target.value })} /></div>}
      </Modal>
      <Modal open={!!bt} onClose={() => setBt(null)} title="Back-test result" size="sm">{bt && (bt.supported === false ? <p className="text-sm">{bt.note}</p> : <KV cols={1} items={[["Rule", bt.rule ?? bt.rule], ["Window", `${bt.window_days ?? 30} days`], ["Payments evaluated", bt.payments_evaluated], ["Would have hit", bt.hits], ["Hit rate", `${bt.hit_rate_pct}%`]] as any} />)}</Modal>
    </div>
  );
}
const pid = (s: string) => s;

function HeldPayment({ id, onClose, canAct }: { id: string; onClose: () => void; canAct: boolean }) {
  const q = useGet<any>(`/bo/fraud/payments/${id}`);
  const [reason, setReason] = useState("");
  const act = useMut((a: string) => api.post(`/bo/fraud/payments/${id}/${a}`, { reason }), { okMessage: "Done", onOk: onClose });
  const d = q.data;
  return (
    <Modal open onClose={onClose} title={d ? `${d.payment.reference} · ${d.payment.company}` : "Payment"} size="xl" footer={canAct && d ? <><TextField label="" aria-label="Reason" className="mr-auto w-96" placeholder="Reason (at least 5 characters)" value={reason} onChange={(e) => setReason(e.target.value)} /><button className="btn btn-danger" disabled={reason.length < 5} onClick={() => act.mutate("reject")}>Reject</button><button className="btn btn-primary" disabled={reason.length < 5} onClick={() => act.mutate("release")}>Release</button></> : undefined}>
      {!d ? <Skeleton /> : <div className="space-y-3"><KV items={[["Amount", fmtMoney(d.payment.amount, d.payment.currency)], ["Payee", d.payment.payee_name], ["Rail", d.payment.rail], ["Status", d.payment.status], ["Hold", d.payment.hold_type], ["Score", `${d.score} (${d.band})`]] as any} />
        <Card title="Every factor, with points" pad={false}><DataTable columns={[{ key: "reason", label: "Factor" }, { key: "points", label: "Points", align: "right" }, { key: "code", label: "Rule", render: (f: any) => <span className="font-mono text-xs">{f.code ?? f.rule ?? ""}</span> }]} rows={d.factors} rowKey={(f: any) => JSON.stringify(f)} columnPicker={false} caption="Risk factors" emptyTitle="No factors recorded" /></Card>
        {d.screening_hits.length > 0 && <Alert tone="warn" title="Sanctions screening hits">{d.screening_hits.map((h: any) => <p key={h.id}>{h.matched_text} matched {h.list_name} at {h.score}%</p>)}</Alert>}
        {d.case_id && <p className="text-sm">Linked case: <button className="underline" onClick={onClose}>{d.case_id.slice(-8)}</button></p>}</div>}
    </Modal>
  );
}

function CaseDrawer({ id, onClose, canAct }: { id: string; onClose: () => void; canAct: boolean }) {
  const q = useGet<any>(`/bo/fraud/cases/${id}`);
  const [note, setNote] = useState("");
  const [internal, setInternal] = useState(true);
  const [status, setStatus] = useState("");
  const [cb, setCb] = useState<any>(null);
  const addNote = useMut(() => api.post(`/bo/fraud/cases/${id}/notes`, { body: note, internal }), { okMessage: "Note added", onOk: () => setNote("") });
  const patch = useMut(() => api.patch(`/bo/fraud/cases/${id}`, { status }), { okMessage: "Case updated" });
  const callback = useMut(() => api.post(`/bo/fraud/cases/${id}/callback`, cb), { okMessage: "Call-back recorded", onOk: () => setCb(null) });
  const rec = useMut((v: { action: string; payment_id?: string }) => api.post(`/bo/fraud/cases/${id}/recovery`, v), { onOk: (r) => toast("ok", r.message ?? "Recovery action started") });
  const c = q.data;
  return (
    <Modal open onClose={onClose} title={c ? `${c.number} · ${c.company}` : "Case"} size="xl">
      {!c ? <Skeleton /> : <div className="grid gap-3 lg:grid-cols-3">
        <div className="space-y-3 lg:col-span-2"><KV items={[["Type", c.type], ["Severity", c.severity], ["Status", c.status], ["Assignee", c.assignee ?? "Unassigned"], ["Loss", fmtMoney(c.loss_amount ?? 0, "USD")], ["Recovered", fmtMoney(c.recovered_amount ?? 0, "USD")]] as any} cols={3} />
          <p className="text-sm">{c.summary}</p>
          <Card title="Linked items"><ul className="text-sm">{c.links.map((l: any) => <li key={l.id} className="flex items-center justify-between py-1"><span>{l.label}</span>{canAct && l.type === "payment" && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => rec.mutate({ action: "recall", payment_id: l.id })}>Recall</button></span>}</li>)}</ul></Card>
          <Card title="Notes and messages"><ul className="space-y-2 text-sm">{c.notes.map((n: any) => <li key={n.id} className={`rounded-lg p-2 ${n.internal ? "bg-surface-alt" : "bg-brand-50"}`}>{n.body}<span className="block text-xs text-ink-muted">{n.author_type}{n.internal ? " · internal" : " · visible to client"} · {fmtDateTime(n.at)}</span></li>)}</ul>
            {canAct && <div className="mt-3 space-y-2"><TextArea label="Add a note" value={note} onChange={(e) => setNote(e.target.value)} /><div className="flex items-center gap-3"><CheckField label="Internal only" checked={internal} onChange={setInternal} /><button className="btn btn-primary btn-sm" disabled={!note.trim()} onClick={() => addNote.mutate(undefined)}>Add</button></div></div>}</Card></div>
        {canAct && <div className="space-y-3"><Card title="Actions"><div className="space-y-2"><SelectField label="Move to" value={status} placeholder="Choose status" onChange={(e) => setStatus(e.target.value)} options={["investigating", "client_contacted", "closed_loss", "closed_no_loss", "closed_recovered"]} /><button className="btn w-full" disabled={!status} onClick={() => patch.mutate(undefined)}>Update status</button><button className="btn w-full" onClick={() => setCb({ outcome: "confirmed", contact: "", note: "" })}>Record a call-back</button></div></Card></div>}
      </div>}
      <Modal open={!!cb} onClose={() => setCb(null)} title="Record the call-back" size="sm" footer={<><button className="btn" onClick={() => setCb(null)}>Cancel</button><button className="btn btn-primary" onClick={() => callback.mutate(undefined)}>Save</button></>}>{cb && <div className="space-y-3"><SelectField label="Outcome" value={cb.outcome} onChange={(e) => setCb({ ...cb, outcome: e.target.value })} options={[{ value: "confirmed", label: "Client confirmed the payment" }, { value: "not_confirmed", label: "Client did not confirm" }]} /><TextField label="Who you spoke to" value={cb.contact} onChange={(e) => setCb({ ...cb, contact: e.target.value })} /><TextField label="Note" value={cb.note} onChange={(e) => setCb({ ...cb, note: e.target.value })} /></div>}</Modal>
    </Modal>
  );
}

/* ------------------------------------------------ sanctions and watch lists */
export function BoSanctions() {
  useScreen("bo-sanctions", "Sanctions queue");
  const can = useCan("bo.sanctions.act");
  const [status, setStatus] = useState("open");
  const q = useGet<any>("/bo/sanctions/hits", { status });
  const lists = useGet<any>("/bo/sanctions/lists");
  const wl = useGet<any>("/bo/sanctions/whitelist");
  const [open, setOpen] = useState<string | null>(null);
  const hit = useGet<any>(open ? `/bo/sanctions/hits/${open}` : null);
  const [reason, setReason] = useState("");
  const [white, setWhite] = useState(false);
  const [text, setText] = useState("");
  const [thr, setThr] = useState("");
  const screen = useMut(() => api.post("/bo/sanctions/screen", { text }), { invalidate: [] });
  const decide = useMut((d: string) => api.post(`/bo/sanctions/hits/${open}/decide`, { decision: d, reason, whitelist: white }), { okMessage: "Decision recorded", onOk: () => { setOpen(null); setReason(""); } });
  const setT = useMut(() => api.put("/bo/sanctions/threshold", { threshold: Number(thr) }), { okMessage: "Threshold saved" });
  const delW = useMut((id: string) => api.del(`/bo/sanctions/whitelist/${id}`), { okMessage: "Removed" });
  return (
    <div>
      <PageHeader screenId="bo-sanctions" title="Sanctions queue" subtitle="Potential matches to decide, with what-if screening and the lists in use." />
      <Tabs tabs={[{ key: "open", label: "Open" }, { key: "all", label: "All" }]} value={status} onChange={setStatus} />
      <DataTable columns={[{ key: "matched_text", label: "Screened text" }, { key: "company", label: "Client" }, { key: "list_name", label: "List" }, { key: "list_entry", label: "Matched entry" }, { key: "score", label: "Score", align: "right", render: (h: any) => <Badge tone={h.score >= 95 ? "bad" : "warn"}>{h.score}%</Badge> }, { key: "status", label: "Status", render: (h: any) => <StatusBadge status={h.status === "open" ? "PENDING_APPROVAL" : "COMPLETED"} /> }]}
        rows={q.data?.items} rowKey={(h: any) => h.id} loading={q.isLoading} error={q.error} onRowClick={(h: any) => setOpen(h.id)} columnPicker={false} caption="Screening hits" emptyTitle="No hits" />
      <div className="mt-4 grid gap-3 lg:grid-cols-3">
        <Card title="Try a name"><div className="space-y-2"><TextField label="Name to screen" value={text} onChange={(e) => setText(e.target.value)} /><button className="btn btn-sm" disabled={text.length < 2} onClick={() => screen.mutate(undefined)}>Screen</button><ul className="text-sm">{screen.data?.matches.map((m: any, i: number) => <li key={i}>{m.entry ?? m.name} · {m.list} · {m.score}%</li>)}{screen.data && screen.data.matches.length === 0 && <li className="text-ink-muted">No matches.</li>}</ul></div></Card>
        <Card title="Lists in use"><ul className="text-sm">{lists.data?.items.map((l: any) => <li key={l.list} className="flex justify-between py-0.5"><span>{l.list}</span><span>{l.entries} entries</span></li>)}</ul>{can && <div className="mt-3 flex items-end gap-2"><TextField label={`Match threshold (now ${lists.data?.threshold ?? "?"})`} type="number" min={70} max={100} value={thr} onChange={(e) => setThr(e.target.value)} /><button className="btn btn-sm" disabled={!thr} onClick={() => setT.mutate(undefined)}>Save</button></div>}</Card>
        <Card title="Whitelist"><ul className="divide-y divide-line text-sm">{wl.data?.items.map((w: any) => <li key={w.id} className="flex items-center justify-between py-1.5"><span>{w.matched_text ?? w.text ?? w.name}</span>{can && <button className="btn btn-sm" onClick={() => delW.mutate(w.id)}>Remove</button>}</li>)}{wl.data?.items.length === 0 && <li className="py-1.5 text-ink-muted">Empty.</li>}</ul></Card></div>
      <Modal open={!!open} onClose={() => setOpen(null)} title="Decide this hit" size="lg" footer={can && hit.data?.hit.status === "open" ? <><button className="btn" disabled={reason.length < 5} onClick={() => decide.mutate("false_positive")}>False positive</button><button className="btn btn-danger" disabled={reason.length < 5} onClick={() => decide.mutate("true_positive")}>True positive: block</button></> : undefined}>
        {hit.data && <div className="space-y-3"><KV items={[["Screened", hit.data.screened.text], ["Role", hit.data.screened.role], ["Matched", hit.data.hit.list_entry], ["List", hit.data.hit.list_name], ["Score", `${hit.data.hit.score}%`]] as any} />{can && hit.data.hit.status === "open" && <><TextField label="Reason (at least 5 characters)" value={reason} onChange={(e) => setReason(e.target.value)} /><CheckField label="Whitelist this name for the future (false positives only)" checked={white} onChange={setWhite} /></>}</div>}
      </Modal>
    </div>
  );
}

export function BoWatchlists() {
  useScreen("bo-fraud", "Watch lists");
  const can = useCan("bo.watchlists.edit");
  const q = useGet<any>("/bo/watchlists/accounts");
  const [f, setF] = useState({ account_number: "", list_type: "mule", name: "", note: "" });
  const add = useMut(() => api.post("/bo/watchlists/accounts", f), { okMessage: "Added", onOk: () => setF({ account_number: "", list_type: "mule", name: "", note: "" }) });
  const del = useMut((id: string) => api.del(`/bo/watchlists/accounts/${id}`), { okMessage: "Removed" });
  return (
    <div>
      <PageHeader screenId="bo-fraud" title="Watch lists" subtitle="Accounts known for mule or fraud activity. Payments to them are scored higher." back={{ to: "/backoffice/fraud", label: "Fraud workspace" }} />
      {can && <Card title="Add an account" className="mb-3"><div className="grid gap-3 sm:grid-cols-5"><TextField label="Account number" value={f.account_number} onChange={(e) => setF({ ...f, account_number: e.target.value })} /><SelectField label="List" value={f.list_type} onChange={(e) => setF({ ...f, list_type: e.target.value })} options={["mule", "fraud", "blocked"]} /><TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /><TextField label="Note" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /><button className="btn btn-primary mt-6" disabled={f.account_number.length < 4} onClick={() => add.mutate(undefined)}>Add</button></div></Card>}
      <DataTable columns={[{ key: "last4", label: "Account", render: (w: any) => `••••${w.last4}` }, { key: "list_type", label: "List" }, { key: "name", label: "Name" }, { key: "note", label: "Note" }, { key: "added", label: "Added", render: (w: any) => fmtDate(w.added) }, { key: "a", label: "", render: (w: any) => can && <button className="btn btn-sm" onClick={() => del.mutate(w.id)}>Remove</button> }]} rows={q.data?.items} rowKey={(w: any) => w.id} loading={q.isLoading} columnPicker={false} caption="Watch lists" emptyTitle="Nothing on a watch list" />
    </div>
  );
}

export const _o = { Link, useParams, ErrorState, AmountField, fmtDate };
