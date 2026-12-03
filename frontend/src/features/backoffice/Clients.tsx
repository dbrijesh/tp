import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, MultiSelect, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { Stepper, FileDrop } from "@/components/ui/Misc";
import { Bars } from "@/components/ui/Charts";
import { fmtDateTime, timeAgo } from "@/lib/dates";
import { toast, useCan, useStore } from "@/lib/store";

const SERVICES = ["info_reporting", "transfers", "ach", "tax_payments", "child_support", "wires_domestic", "wires_intl", "instant", "check_services", "fx", "payees", "positive_pay", "ach_positive_pay", "stop_payments", "liquidity", "lockbox", "rdc", "virtual_accounts", "receivables", "loans", "cards", "reports", "files", "open_api", "alerts", "messaging", "fraud_view", "admin", "assistant", "dashboard", "academy"];

export function BoHome() {
  useScreen("bo-home", "Back Office home");
  const q = useGet<any>("/bo/ops/queues");
  const health = useGet<any>("/bo/health", undefined, { retry: false });
  const changes = useGet<any>("/bo/changes", { status: "pending" }, { retry: false });
  const sanc = useGet<any>("/bo/sanctions/hits", { status: "open" }, { retry: false });
  const fraud = useGet<any>("/bo/fraud/queue", undefined, { retry: false });
  const crm = useGet<any>("/bo/crm/cases", { status: "open", limit: 5 }, { retry: false });
  const me = useStore((s) => s.session?.user);
  const tile = (label: string, value: any, to: string, tone?: "warn" | "bad") => <Link to={to} className="no-underline"><Kpi label={label} value={value ?? "—"} tone={tone} /></Link>;
  return (
    <div>
      <PageHeader screenId="bo-home" title={`Welcome, ${me?.display_name ?? "colleague"}`} subtitle="What needs the bank's attention now." />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {tile("Held for fraud", fraud.data?.items.length, "/backoffice/fraud", fraud.data?.items.length ? "warn" : undefined)}
        {tile("Sanctions hits", sanc.data?.items.length, "/backoffice/sanctions", sanc.data?.items.length ? "bad" : undefined)}
        {tile("Changes to approve", changes.data?.items.filter((c: any) => c.can_decide).length, "/backoffice/changes")}
        {tile("Open client cases", crm.data?.items.length, "/backoffice/crm")}
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Payment operations queues"><ul className="divide-y divide-line text-sm">{(q.data?.items ?? []).map((i: any) => <li key={i.key}><Link to={`/backoffice/ops?q=${i.key}`} className="flex items-center justify-between py-2 no-underline"><span>{i.label}</span><span className="flex items-center gap-2">{i.count > 0 && i.oldest && <span className="text-xs text-ink-muted">oldest {timeAgo(i.oldest)}</span>}<Badge tone={i.count ? "warn" : "neutral"}>{i.count}</Badge></span></Link></li>)}</ul></Card>
        <Card title="System health">{health.data ? <KV cols={1} items={[["Requests served", health.data.api.requests], ["Average response", health.data.api.avg_latency_ms != null ? `${health.data.api.avg_latency_ms} ms` : "—"], ["Server errors", health.data.api.errors_5xx], ["Jobs failed", health.data.jobs.failed], ["Live connections", health.data.websocket_connections], ["Demo clock", fmtDateTime(health.data.simulator.clock_now)]] as any} /> : <p className="text-sm text-ink-muted">You do not have access to system health.</p>}<Link to="/backoffice/health" className="mt-2 inline-block text-sm">Open system health</Link></Card>
      </div>
    </div>
  );
}

export function BoClients() {
  useScreen("bo-clients", "Clients");
  const nav = useNavigate();
  const can = useCan("bo.clients.edit");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const list = useGet<any>("/bo/clients", { q, status, limit: 200 });
  return (
    <div>
      <PageHeader screenId="bo-clients" title="Clients" subtitle="Client 360, onboarding and maker-checker changes." actions={<>{can && <Link to="/backoffice/clients/onboard" className="btn btn-primary no-underline">Onboard a client</Link>}<Link to="/backoffice/changes" className="btn no-underline">Changes to approve</Link></>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or short code" /><SelectField label="Status" value={status} placeholder="Any" onChange={(e) => setStatus(e.target.value)} options={["active", "onboarding", "suspended", "closed"]} /></div>
      <DataTable columns={[{ key: "name", label: "Client", render: (c: any) => <span className="font-medium">{c.name}</span> }, { key: "short_code", label: "Code" }, { key: "segment", label: "Segment" }, { key: "tier", label: "Tier" }, { key: "environment", label: "Env" }, { key: "users", label: "Users", align: "right" }, { key: "accounts", label: "Accounts", align: "right" }, { key: "status", label: "Status", render: (c: any) => <StatusBadge status={c.status === "active" ? "active" : c.status === "onboarding" ? "PENDING_APPROVAL" : c.status} /> }]}
        rows={list.data?.items} rowKey={(c: any) => c.id} loading={list.isLoading} error={list.error} total={list.data?.total} onRowClick={(c: any) => nav(`/backoffice/clients/${c.id}`)} columnPicker={false} caption="Clients" emptyTitle="No clients match" />
    </div>
  );
}

export function Client360() {
  const { id = "" } = useParams();
  useScreen("bo-clients", "Client");
  const can = useCan("bo.clients.edit");
  const approve = useCan("bo.clients.approve");
  const impersonate = useCan("bo.support.impersonate");
  const q = useGet<any>(`/bo/clients/${id}`);
  const [tab, setTab] = useState("overview");
  const [change, setChange] = useState<any>(null);
  const [view, setView] = useState<any>(null);
  const [sec, setSec] = useState<any>(null);
  const secq = useGet<any>(sec ? `/bo/clients/${id}/users/${sec.id}/security` : null);
  const propose = useMut(() => api.post(`/bo/clients/${id}/changes`, { type: change.type, payload: change.payload, reason: change.reason }), { onOk: () => { toast("ok", "Proposed. A second member of staff must approve it."); setChange(null); } });
  const activate = useMut(() => api.post(`/bo/clients/${id}/activate`), { okMessage: "Client activated and administrators invited" });
  const unlock = useMut((uid: string) => api.post(`/bo/clients/${id}/users/${uid}/unlock`), { okMessage: "Unlocked" });
  const invite = useMut((uid: string) => api.post(`/bo/clients/${id}/users/${uid}/resend-invitation`), { onOk: (r) => toast("ok", `Invitation sent to ${r.sent_to}`) });
  const viewAs = useMut((v: { uid: string; case: string }) => api.post(`/bo/clients/${id}/users/${v.uid}/view-as`, { case: v.case }), { onOk: (r) => setView({ ...r }) });
  const [caseNo, setCaseNo] = useState("");
  const kyc = useMut((v: { key: string; file: File }) => { const f = new FormData(); f.append("file", v.file); return api.upload(`/bo/clients/${id}/kyc/${v.key}`, f); }, { okMessage: "Document recorded" });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const c = q.data;
  const ob = c.onboarding;
  return (
    <div>
      <PageHeader screenId="bo-clients" title={c.profile.name} subtitle={`${c.profile.short_code} · ${c.profile.segment} · ${c.profile.tier} · ${c.profile.environment}`} back={{ to: "/backoffice/clients", label: "Clients" }}
        actions={<>{can && <><button className="btn" onClick={() => setChange({ type: "tier_change", payload: { tier: "preferred" }, reason: "" })}>Change tier</button><button className="btn" onClick={() => setChange({ type: "company_limit", payload: { rail: "*", per_txn: "", daily: "" }, reason: "" })}>Company limit</button><button className="btn" onClick={() => setChange({ type: "status_change", payload: { status: c.profile.status === "suspended" ? "active" : "suspended" }, reason: "" })}>{c.profile.status === "suspended" ? "Reactivate" : "Suspend"}</button></>}{approve && c.profile.status === "onboarding" && <button className="btn btn-primary" onClick={() => activate.mutate(undefined)}>Activate</button>}</>} />
      <div className="mb-3 flex gap-2"><StatusBadge status={c.profile.status === "active" ? "active" : "PENDING_APPROVAL"} /><Badge>{c.accounts.total} accounts</Badge><Badge>{c.users.length} users</Badge><Badge>Fees 30 days: {c.fees_30d}</Badge></div>
      <Tabs tabs={[{ key: "overview", label: "Overview" }, { key: "users", label: "Users" }, { key: "accounts", label: "Accounts" }, { key: "services", label: "Services" }, { key: "risk", label: "Risk and cases" }, { key: "activity", label: "Activity" }, ...(ob ? [{ key: "kyc", label: "Onboarding and KYC" }] : [])]} value={tab} onChange={setTab} />
      {tab === "overview" && <div className="grid gap-3 lg:grid-cols-2"><Card title="Legal entities"><ul className="divide-y divide-line text-sm">{c.entities.map((e: any) => <li key={e.id} className="py-2">{e.name} <span className="text-ink-muted">· {e.country}</span></li>)}</ul></Card><Card title="Open work"><ul className="text-sm">{c.open_cases.map((x: any) => <li key={x.case_number} className="py-1">{x.case_number}: {x.subject} <Badge>{x.status}</Badge></li>)}{c.fraud_cases.map((x: any) => <li key={x.case_number} className="py-1">{x.case_number}: {x.type} <Badge tone="warn">{x.severity}</Badge></li>)}{!c.open_cases.length && !c.fraud_cases.length && <li className="text-ink-muted">Nothing open.</li>}</ul></Card></div>}
      {tab === "users" && <><DataTable columns={[{ key: "name", label: "Name" }, { key: "login", label: "User ID" }, { key: "status", label: "Status", render: (u: any) => <span className="flex gap-1"><StatusBadge status={u.status} />{u.locked && <Badge tone="bad">Locked</Badge>}</span> }, { key: "last_login", label: "Last sign-in", render: (u: any) => fmtDateTime(u.last_login) }, { key: "a", label: "", render: (u: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => setSec(u)}>Security</button>{u.locked && <button className="btn btn-sm" onClick={() => unlock.mutate(u.id)}>Unlock</button>}{u.status === "pending_activation" && <button className="btn btn-sm" onClick={() => invite.mutate(u.id)}>Resend invitation</button>}{impersonate && u.status === "active" && <button className="btn btn-sm" onClick={() => { const n = prompt("Case number for this read-only view?"); if (n) viewAs.mutate({ uid: u.id, case: n }); }}>View as</button>}</span> }]} rows={c.users} rowKey={(u: any) => u.id} columnPicker={false} caption="Client users" /></>}
      {tab === "accounts" && <DataTable columns={[{ key: "nickname", label: "Account" }, { key: "subtype", label: "Type" }, { key: "currency", label: "Ccy" }, { key: "last4", label: "Number", render: (a: any) => `••••${a.last4}` }, { key: "ledger", label: "Ledger", align: "right", render: (a: any) => <Money value={a.ledger} ccy={a.currency} hideCcy /> }, { key: "status", label: "Status" }]} rows={c.accounts.items} rowKey={(a: any) => a.id} columnPicker={false} caption="Accounts" />}
      {tab === "services" && <Card title="Services" actions={can && <button className="btn btn-sm" onClick={() => setChange({ type: "service_change", payload: { services: {} }, reason: "", services: c.services })}>Change services</button>}><ul className="flex flex-wrap gap-1">{Object.entries(c.services).map(([k, on]: any) => <li key={k}><Badge tone={on ? "ok" : "neutral"}>{k.replace(/_/g, " ")}</Badge></li>)}</ul></Card>}
      {tab === "risk" && <Card title="Fraud score by week (90 days)"><Bars data={c.fraud_score_history.map((w: any) => ({ w: w.week.slice(5), Average: w.avg, Highest: w.max }))} x="w" series={[{ key: "Average", label: "Average score" }, { key: "Highest", label: "Highest score", color: "#9b6b1e" }]} height={240} /></Card>}
      {tab === "activity" && <DataTable columns={[{ key: "at", label: "When", render: (a: any) => fmtDateTime(a.at) }, { key: "action", label: "Action", render: (a: any) => <span className="font-mono text-xs">{a.action}</span> }, { key: "actor_type", label: "By" }, { key: "object", label: "On" }]} rows={c.recent_activity} rowKey={(a: any) => a.at + a.action} columnPicker={false} caption="Recent activity" />}
      {tab === "kyc" && ob && <Card title="KYC checklist"><ul className="divide-y divide-line text-sm">{ob.kyc.checklist.map((i: any) => <li key={i.key} className="flex items-center justify-between py-2"><span>{i.label}{i.required && <span className="text-bad"> *</span>}</span><span className="flex items-center gap-2">{i.received ? <Badge tone="ok">Received</Badge> : <Badge tone="warn">Needed</Badge>}{can && !i.received && <label className="btn btn-sm cursor-pointer">Upload<input type="file" className="sr-only" aria-label={`Upload ${i.label}`} onChange={(e) => e.target.files?.[0] && kyc.mutate({ key: i.key, file: e.target.files[0] })} /></label>}</span></li>)}</ul><p className="mt-2 text-xs text-ink-muted">Created by a different member of staff than the one who activates.</p></Card>}
      <Modal open={!!change} onClose={() => setChange(null)} title={`Propose: ${change?.type.replace(/_/g, " ")}`} size="md" footer={<><button className="btn" onClick={() => setChange(null)}>Cancel</button><button className="btn btn-primary" disabled={!change || change.reason.length < 5 || propose.isPending} onClick={() => propose.mutate(undefined)}>Propose change</button></>}>
        {change && <div className="space-y-3">{change.type === "tier_change" && <SelectField label="New tier" value={change.payload.tier} onChange={(e) => setChange({ ...change, payload: { tier: e.target.value } })} options={["standard", "preferred", "premier"]} />}{change.type === "status_change" && <p className="text-sm">Set the status to <strong>{change.payload.status}</strong>. Suspending signs every user out.</p>}{change.type === "company_limit" && <div className="grid grid-cols-3 gap-2"><SelectField label="Rail" value={change.payload.rail} onChange={(e) => setChange({ ...change, payload: { ...change.payload, rail: e.target.value } })} options={[{ value: "*", label: "All" }, "ach_credit", "ach_debit", "wire_domestic", "wire_intl"]} /><AmountField label="Per transaction" value={change.payload.per_txn} onChange={(v) => setChange({ ...change, payload: { ...change.payload, per_txn: v } })} /><AmountField label="Daily" value={change.payload.daily} onChange={(v) => setChange({ ...change, payload: { ...change.payload, daily: v } })} /></div>}
          {change.type === "service_change" && <div className="grid max-h-64 gap-1 overflow-auto sm:grid-cols-2">{Object.entries(change.services).map(([k, on]: any) => <CheckField key={k} label={k.replace(/_/g, " ")} checked={k in change.payload.services ? change.payload.services[k] : on} onChange={(v) => setChange({ ...change, payload: { services: { ...change.payload.services, [k]: v } } })} />)}</div>}
          <TextArea label="Reason (recorded)" value={change.reason} onChange={(e) => setChange({ ...change, reason: e.target.value })} /></div>}
      </Modal>
      <Modal open={!!sec} onClose={() => setSec(null)} title={`Security: ${sec?.name ?? ""}`} size="lg">{secq.data && <div className="space-y-3"><KV items={[["Status", secq.data.status], ["Failed attempts", secq.data.failed_attempts], ["Locked until", fmtDateTime(secq.data.locked_until)]] as any} /><DataTable columns={[{ key: "at", label: "When", render: (l: any) => fmtDateTime(l.at) }, { key: "outcome", label: "Result" }, { key: "ip", label: "IP" }, { key: "new_device", label: "", render: (l: any) => (l.new_device ? <Badge tone="warn">New device</Badge> : null) }]} rows={secq.data.logins} rowKey={(l: any) => l.at + l.outcome} columnPicker={false} caption="Sign-ins" /></div>}</Modal>
      <Modal open={!!view} onClose={() => setView(null)} title="Read-only view-as session" size="sm"><p className="text-sm">A 30-minute read-only session was opened as <strong>{view?.user?.name}</strong>. The client was alerted and this is audited.</p><p className="mt-2 break-all rounded bg-surface-sunken p-2 font-mono text-xs">{view?.access_token}</p><p className="mt-2 text-xs text-ink-muted">Use it as a bearer token against the client API to reproduce what they see.</p></Modal>
    </div>
  );
}

export function Onboard() {
  useScreen("bo-clients", "Onboard a client");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const [step, setStep] = useState(0);
  const [f, setF] = useState<any>({ name: "", short_code: "", segment: "corporate", tier: "standard", environment: "prod", entities: [{ name: "", tax_id: "", country: "US" }], services: ["info_reporting", "transfers", "ach", "payees", "alerts", "messaging", "dashboard", "reports"], accounts: [], admins: [{ login_id: "", display_name: "", email: "" }, { login_id: "", display_name: "", email: "" }] });
  const [err, setErr] = useState<ApiError | null>(null);
  const create = useMut(() => api.post("/bo/clients/onboard", { ...f, accounts: f.accounts.filter((a: any) => a.nickname).map((a: any) => ({ ...a, entity_index: Number(a.entity_index) })) }), { quiet: true, onOk: (r) => { toast("ok", "Client created in onboarding. A second member of staff activates it."); nav(`/backoffice/clients/${r.company_id ?? r.id}`); } });
  const go = () => { setErr(null); create.mutate(undefined, { onError: (e) => setErr(e as ApiError) }); };
  const ok = [f.name.length >= 2 && /^[a-z0-9-]{3,32}$/.test(f.short_code) && f.entities.every((e: any) => e.name.length >= 2), f.services.length > 0, f.admins.length >= 2 && f.admins.every((a: any) => a.login_id.length >= 3 && a.display_name.length >= 2 && /@/.test(a.email)), true];
  return (
    <div>
      <PageHeader screenId="bo-clients" title="Onboard a client" subtitle="Two client administrators are required. A second member of staff activates the client once KYC is complete." back={{ to: "/backoffice/clients", label: "Clients" }} />
      <Stepper steps={["Client", "Services and accounts", "Administrators", "Review"]} current={step} />
      <Card className="mt-3">
        {err && <div className="mb-3"><Alert tone="bad" title="Could not create the client">{err.message}</Alert></div>}
        {step === 0 && <div className="space-y-3"><div className="grid gap-3 sm:grid-cols-3"><TextField label="Client name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required /><TextField label="Short code (sign-in company ID)" value={f.short_code} onChange={(e) => setF({ ...f, short_code: e.target.value.toLowerCase() })} help="lower-case letters, numbers and dashes" required /><SelectField label="Environment" value={f.environment} onChange={(e) => setF({ ...f, environment: e.target.value })} options={["prod", "uat", "dev"]} /><SelectField label="Segment" value={f.segment} onChange={(e) => setF({ ...f, segment: e.target.value })} options={["corporate", "mid_market", "small_business", "public", "healthcare"]} /><SelectField label="Tier" value={f.tier} onChange={(e) => setF({ ...f, tier: e.target.value })} options={["standard", "preferred", "premier"]} /></div>
          <h3 className="text-sm font-semibold">Legal entities</h3>{f.entities.map((e: any, i: number) => <div key={i} className="grid gap-2 sm:grid-cols-[1fr_1fr_6rem_auto]"><TextField label={`Entity ${i + 1}`} value={e.name} onChange={(ev) => setF({ ...f, entities: f.entities.map((x: any, j: number) => (j === i ? { ...x, name: ev.target.value } : x)) })} /><TextField label="Tax ID" value={e.tax_id} onChange={(ev) => setF({ ...f, entities: f.entities.map((x: any, j: number) => (j === i ? { ...x, tax_id: ev.target.value } : x)) })} /><TextField label="Country" maxLength={2} value={e.country} onChange={(ev) => setF({ ...f, entities: f.entities.map((x: any, j: number) => (j === i ? { ...x, country: ev.target.value.toUpperCase() } : x)) })} />{i > 0 && <button className="btn btn-sm mt-6" onClick={() => setF({ ...f, entities: f.entities.filter((_: any, j: number) => j !== i) })}>×</button>}</div>)}<button className="btn btn-sm" onClick={() => setF({ ...f, entities: [...f.entities, { name: "", tax_id: "", country: "US" }] })}>Add an entity</button></div>}
        {step === 1 && <div className="space-y-3"><MultiSelect label="Services" value={f.services} onChange={(v) => setF({ ...f, services: v })} options={SERVICES.map((s) => ({ value: s, label: s.replace(/_/g, " ") }))} />
          <h3 className="text-sm font-semibold">Opening accounts</h3>{f.accounts.map((a: any, i: number) => <div key={i} className="grid gap-2 sm:grid-cols-[1fr_1fr_6rem_8rem_auto]"><TextField label="Nickname" value={a.nickname} onChange={(e) => setF({ ...f, accounts: f.accounts.map((x: any, j: number) => (j === i ? { ...x, nickname: e.target.value } : x)) })} /><SelectField label="Type" value={a.subtype} onChange={(e) => setF({ ...f, accounts: f.accounts.map((x: any, j: number) => (j === i ? { ...x, subtype: e.target.value } : x)) })} options={(cat?.accounts.types ?? []).map((t: any) => ({ value: t.subtype, label: t.label }))} /><SelectField label="Ccy" value={a.currency} onChange={(e) => setF({ ...f, accounts: f.accounts.map((x: any, j: number) => (j === i ? { ...x, currency: e.target.value } : x)) })} options={cat?.misc.currencies ?? ["USD"]} /><AmountField label="Opening" value={a.opening_balance} onChange={(v) => setF({ ...f, accounts: f.accounts.map((x: any, j: number) => (j === i ? { ...x, opening_balance: v } : x)) })} /><button className="btn btn-sm mt-6" onClick={() => setF({ ...f, accounts: f.accounts.filter((_: any, j: number) => j !== i) })}>×</button></div>)}<button className="btn btn-sm" onClick={() => setF({ ...f, accounts: [...f.accounts, { entity_index: 0, subtype: "commercial_checking", currency: "USD", nickname: "", opening_balance: "0" }] })}>Add an account</button></div>}
        {step === 2 && <div className="space-y-3">{f.admins.map((a: any, i: number) => <div key={i} className="grid gap-2 sm:grid-cols-3"><TextField label={`Administrator ${i + 1} user ID`} value={a.login_id} onChange={(e) => setF({ ...f, admins: f.admins.map((x: any, j: number) => (j === i ? { ...x, login_id: e.target.value } : x)) })} /><TextField label="Name" value={a.display_name} onChange={(e) => setF({ ...f, admins: f.admins.map((x: any, j: number) => (j === i ? { ...x, display_name: e.target.value } : x)) })} /><TextField label="Email" value={a.email} onChange={(e) => setF({ ...f, admins: f.admins.map((x: any, j: number) => (j === i ? { ...x, email: e.target.value } : x)) })} /></div>)}<button className="btn btn-sm" onClick={() => setF({ ...f, admins: [...f.admins, { login_id: "", display_name: "", email: "" }] })}>Add an administrator</button></div>}
        {step === 3 && <KV items={[["Client", `${f.name} (${f.short_code})`], ["Segment / tier", `${f.segment} / ${f.tier}`], ["Environment", f.environment], ["Entities", f.entities.map((e: any) => e.name).join(", ")], ["Services", f.services.length], ["Accounts", f.accounts.filter((a: any) => a.nickname).length], ["Administrators", f.admins.map((a: any) => a.login_id).join(", ")]] as any} />}
        <div className="mt-4 flex justify-between"><button className="btn" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</button>{step < 3 ? <button className="btn btn-primary" disabled={!ok[step]} onClick={() => setStep(step + 1)}>Next</button> : <button className="btn btn-primary" disabled={create.isPending} onClick={go}>Create client</button>}</div>
      </Card>
    </div>
  );
}

export function BoChanges() {
  useScreen("bo-clients", "Changes to approve");
  const can = useCan("bo.clients.approve");
  const [status, setStatus] = useState("pending");
  const q = useGet<any>("/bo/changes", { status });
  const decide = useMut((v: { id: string; approve: boolean }) => api.post(`/bo/changes/${v.id}/decide`, { approve: v.approve, reason: v.approve ? undefined : "Rejected by checker" }), { okMessage: "Done" });
  return (
    <div>
      <PageHeader screenId="bo-clients" title="Changes to approve" subtitle="Service, limit, tier and status changes need a second member of staff." back={{ to: "/backoffice/clients", label: "Clients" }} />
      <Tabs tabs={[{ key: "pending", label: "Waiting" }, { key: "applied", label: "Applied" }, { key: "rejected", label: "Rejected" }]} value={status} onChange={setStatus} />
      <DataTable columns={[{ key: "company", label: "Client" }, { key: "summary", label: "Change" }, { key: "created_at", label: "Proposed", render: (c: any) => fmtDateTime(c.created_at) }, { key: "status", label: "Status", render: (c: any) => <StatusBadge status={c.status === "pending" ? "PENDING_APPROVAL" : c.status === "rejected" ? "REJECTED_BY_APPROVER" : "COMPLETED"} /> }, { key: "a", label: "", render: (c: any) => can && c.can_decide && <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={() => decide.mutate({ id: c.id, approve: true })}>Approve</button><button className="btn btn-sm" onClick={() => decide.mutate({ id: c.id, approve: false })}>Reject</button></span> }]} rows={q.data?.items} rowKey={(c: any) => c.id} loading={q.isLoading} error={q.error} columnPicker={false} caption="Changes" emptyTitle="Nothing waiting" />
    </div>
  );
}

export const _c = { FileDrop, TextArea };
