import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, Kpi, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const TONE: Record<string, "ok" | "warn" | "bad" | "info" | "neutral"> = { allow: "ok", notify: "info", require_approval: "warn", step_up: "warn", hold: "bad", deny: "bad", active: "ok", draft: "neutral", superseded: "neutral" };
const word = (s: string) => s.replace(/_/g, " ");

/** SAM-155: one box finds a company, user, account, payment or case; picking a company opens its timeline. */
export function Customer360() {
  useScreen("sam-customer-360", "Customer 360");
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [cid, setCid] = useState("");
  const [family, setFamily] = useState("");
  const res = useGet<any>(q.length >= 2 ? "/sam/search" : null, { q });
  const tl = useGet<any>(cid ? `/sam/companies/${cid}/timeline` : null, { family: family || undefined, limit: 60 });
  const pick = (r: any) => { if (r.company_id) { setCid(r.company_id); setFamily(""); } };
  return (
    <div>
      <PageHeader screenId="sam-customer-360" title="Customer 360" subtitle="Find a company, user, account, payment or case in one box. Pick a result to see what happened for that company." />
      <form className="mb-3 flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setQ(text.trim()); }} role="search">
        <div className="max-w-xl flex-1"><TextField label="Search" value={text} onChange={(e) => setText(e.target.value)} help="A name, a payment reference, a UETR, a trace number, a user ID, an account's last four digits or an IP address. Typos are fine." /></div>
        <button className="btn btn-primary" type="submit" disabled={text.trim().length < 2}>Search</button>
      </form>
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="lg:col-span-2">
          {q.length < 2 ? <Alert tone="info">Type at least two characters and press Search.</Alert> : (
            <DataTable columns={[{ key: "entity_type", label: "Type", render: (r: any) => <Badge>{r.entity_type}</Badge> }, { key: "title", label: "Match", render: (r: any) => <span>{r.title}<span className="block text-xs text-ink-muted">{r.body}</span></span> }]}
              rows={res.data?.items} rowKey={(r: any) => `${r.entity_type}-${r.entity_id}`} loading={res.isLoading} error={res.error} onRowClick={pick} caption="Search results" emptyTitle="Nothing matches" columnPicker={false} />
          )}
          {res.data && <p className="mt-1 text-xs text-ink-muted">{res.data.items.length} results in {res.data.ms} ms</p>}
        </div>
        <div className="lg:col-span-3">
          {!cid ? <Alert tone="info">Pick a result on the left to open the company timeline.</Alert> : (
            <Card title="Company timeline" actions={<Link className="text-sm" to={`/backoffice/clients/${cid}`}>Open client</Link>}>
              <Tabs tabs={[{ key: "", label: "All" }, ...["payment", "entitlement", "auth", "config", "file", "case"].map((f) => ({ key: f, label: f }))]} value={family} onChange={setFamily} />
              {tl.isLoading ? <Skeleton /> : !tl.data?.items.length ? <EmptyState title="No events in this view" /> : (
                <ol className="mt-2 divide-y divide-line text-sm" aria-label="Events, newest first">
                  {tl.data.items.map((e: any) => (
                    <li key={e.id} className="flex items-start justify-between gap-3 py-2">
                      <span className="min-w-0"><span className="font-medium">{word(e.type)}</span>
                        <span className="block truncate text-xs text-ink-muted">{e.actor_type === "system" ? "System" : word(e.actor_type)}{e.payload?.reason ? ` · ${e.payload.reason}` : ""}{e.subject_type ? ` · ${e.subject_type}` : ""}</span></span>
                      <time className="shrink-0 text-xs text-ink-muted" dateTime={e.occurred_at}>{fmtDateTime(e.occurred_at)}</time>
                    </li>))}
                </ol>)}
            </Card>)}
        </div>
      </div>
    </div>
  );
}

/** SAM-133..136: policies, their versions and test cases, activation, and a replay of recent payments before a change goes live. */
export function Policies() {
  useScreen("sam-policies", "Policies");
  const canEdit = useCan("bo.policy.edit");
  const list = useGet<any>("/sam/policies");
  const [sel, setSel] = useState("");
  const one = useGet<any>(sel ? `/sam/policies/${sel}` : null);
  const [sim, setSim] = useState<any>(null);
  const [ver, setVer] = useState<number | null>(null);
  const run = useMut((n: number) => api.post<any>(`/sam/policies/${sel}/versions/${n}/tests/run`, {}), { okMessage: "Tests ran", invalidate: [[`/sam/policies/${sel}`]] });
  const activate = useMut((n: number) => api.post(`/sam/policies/${sel}/versions/${n}/activate`, {}), { okMessage: "Version is now active", onOk: () => { one.refetch(); list.refetch(); } });
  const simulate = useMut((n: number) => api.post<any>(`/sam/policies/${sel}/simulate`, { version: n, days: 90 }), { onOk: setSim });
  const p = one.data;
  const v = p?.versions.find((x: any) => x.n === ver) ?? p?.versions[0];
  return (
    <div>
      <PageHeader screenId="sam-policies" title="Policies" subtitle="Rules for approvals, risky sessions and admin changes. A version cannot go live until its tests pass." />
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="lg:col-span-2">
          <DataTable columns={[{ key: "name", label: "Policy", render: (r: any) => <span>{r.name}<span className="block text-xs text-ink-muted">{r.key}</span></span> }, { key: "kind", label: "Kind", render: (r: any) => <Badge>{word(r.kind)}</Badge> }, { key: "active_version", label: "Live", align: "right", render: (r: any) => (r.active_version ? `v${r.active_version}` : "None") }]}
            rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => { setSel(r.id); setVer(null); setSim(null); }} caption="Policies" emptyTitle="No policies yet" columnPicker={false} />
        </div>
        <div className="space-y-3 lg:col-span-3">
          {!p ? <Alert tone="info">Pick a policy on the left.</Alert> : (
            <>
              <Card title={p.name} actions={<Tabs tabs={p.versions.map((x: any) => ({ key: String(x.n), label: `v${x.n}${x.state === "active" ? " · live" : ""}` }))} value={String(v?.n)} onChange={(k) => { setVer(Number(k)); setSim(null); }} />}>
                <p className="mb-2 text-sm text-ink-soft">{p.description}</p>
                {v && (
                  <>
                    <div className="mb-2 flex flex-wrap items-center gap-2 text-sm"><Badge tone={TONE[v.state]}>{v.state}</Badge><Badge tone={v.tests_passed ? "ok" : "warn"}>{v.tests_passed ? "Tests pass" : "Tests not passing"}</Badge>{v.note && <span className="text-ink-muted">{v.note}</span>}</div>
                    <ul className="space-y-1 text-sm">{v.body.rules.map((r: any) => <li key={r.id} className="rounded border border-line px-2 py-1"><span className="font-medium">{r.id}</span> <Badge tone={TONE[r.then.decision]}>{word(r.then.decision)}</Badge> <span className="text-ink-muted">{r.then.reason}</span></li>)}</ul>
                    <p className="mt-2 text-xs text-ink-muted">{v.tests.length} test cases</p>
                    {canEdit && <div className="mt-3 flex flex-wrap gap-2"><button className="btn" onClick={() => run.mutate(v.n)} disabled={run.isPending}>Run tests</button>
                      {v.state !== "active" && <button className="btn btn-primary" onClick={() => activate.mutate(v.n)} disabled={activate.isPending}>Make this version live</button>}
                      {p.kind === "approval" && <button className="btn" onClick={() => simulate.mutate(v.n)} disabled={simulate.isPending}>Replay last 90 days</button>}</div>}
                    {run.data && <Alert tone={run.data.passed ? "ok" : "bad"}>{run.data.results.filter((x: any) => x.passed).length} of {run.data.results.length} tests pass.</Alert>}
                    {sim && <Alert tone="info" title={`Replay of ${sim.payments} payments`}>{Object.entries(sim.decisions).map(([k, n]) => `${word(k)}: ${n}`).join(" · ")}{sim.compared_with ? `. Compared with the live version (v${sim.compared_with}), ${sim.changed_sample.length} sampled payments would change.` : ""}</Alert>}
                  </>)}
              </Card>
              <Card title="Recent decisions">{p.recent_decisions.length ? <ul className="divide-y divide-line text-sm">{p.recent_decisions.map((d: any) => <li key={d.id} className="py-1.5">{d.explain} <span className="text-xs text-ink-muted">{d.subject} · {fmtDateTime(d.at)}</span></li>)}</ul> : <p className="text-sm text-ink-muted">No decisions have been made with this policy yet.</p>}</Card>
            </>)}
        </div>
      </div>
    </div>
  );
}

/** SAM-329..333: the audit chain cannot be edited, and anyone with access can check it. A seal fixes the chain up to now. */
export function AuditChain() {
  useScreen("sam-audit-chain", "Audit chain");
  const canSeal = useCan("bo.audit.seal");
  const seals = useGet<any>("/sam/audit/seals");
  const verify = useMut(() => api.post<any>("/sam/audit/verify", {}), { quiet: false });
  const seal = useMut(() => api.post<any>("/sam/audit/seal", {}), { okMessage: "Sealed", onOk: () => seals.refetch() });
  const r = verify.data;
  return (
    <div>
      <PageHeader screenId="sam-audit-chain" title="Audit chain" subtitle="Every change is chained to the one before it. Check the chain here, and seal it to fix what is there today."
        actions={<div className="flex gap-2"><button className="btn btn-primary" onClick={() => verify.mutate(undefined)} disabled={verify.isPending}>{verify.isPending ? "Checking" : "Check the chain"}</button>{canSeal && <button className="btn" onClick={() => seal.mutate(undefined)} disabled={seal.isPending}>Seal now</button>}</div>} />
      {r && (r.valid
        ? <Alert tone="ok" title="The chain is intact">{r.checked.toLocaleString()} entries checked in {r.ms} ms{r.seals_checked ? `, and ${r.seals_checked} seals match` : ""}.</Alert>
        : <Alert tone="bad" title={`The chain is broken at entry ${r.broken_at_seq}`}>{r.reason} Do not change anything else. Tell the security team and keep this screen open.</Alert>)}
      {seal.data && !seal.data.sealed && <Alert tone="info">{seal.data.message}</Alert>}
      <div className="mt-3 grid gap-3 sm:grid-cols-3"><Kpi label="Seals" value={seals.data?.items.length ?? "—"} /><Kpi label="Seals match" value={seals.data ? (seals.data.valid ? "Yes" : "No") : "—"} tone={seals.data && !seals.data.valid ? "bad" : "ok"} /></div>
      <div className="mt-3"><DataTable columns={[{ key: "sealed_at", label: "Sealed", render: (x: any) => fmtDateTime(x.sealed_at) }, { key: "from_seq", label: "From entry", align: "right" }, { key: "to_seq", label: "To entry", align: "right" }, { key: "entries", label: "Entries", align: "right" }, { key: "seal_hash", label: "Seal", render: (x: any) => <code className="text-xs">{x.seal_hash.slice(0, 16)}</code> }]}
        rows={seals.data?.items} rowKey={(x: any) => x.id} loading={seals.isLoading} error={seals.error} caption="Seals" emptyTitle="Nothing sealed yet" columnPicker={false} /></div>
    </div>
  );
}

/** SAM-132 and SAM-314: every scorer and agent with its owner, purpose, inputs and validation. */
export function ModelGovernance() {
  useScreen("sam-model-governance", "Model governance");
  const inv = useGet<any>("/sam/model-inventory");
  const sc = useGet<any>("/sam/risk/scorers");
  return (
    <div>
      <PageHeader screenId="sam-model-governance" title="Model governance" subtitle="Every score and decision helper, who owns it, what it reads and when it was last validated." />
      <DataTable columns={[{ key: "kind", label: "Kind", render: (m: any) => <Badge>{m.kind}</Badge> }, { key: "key", label: "Name" }, { key: "version", label: "Version", align: "right" }, { key: "owner", label: "Owner" }, { key: "purpose", label: "Purpose" }, { key: "validated_on", label: "Validated" }, { key: "status", label: "Status", render: (m: any) => <Badge tone={m.status === "approved" ? "ok" : "warn"}>{m.status}</Badge> }]}
        rows={inv.data?.items} rowKey={(m: any) => m.id} loading={inv.isLoading} error={inv.error} caption="Model inventory" emptyTitle="Nothing registered" columnPicker={false} />
      <h2 className="mb-2 mt-5 text-sm font-semibold">Scorer features</h2>
      <div className="grid gap-3 lg:grid-cols-2">{(sc.data?.items ?? []).map((s: any) => (
        <Card key={s.scorer} title={`${s.scorer} · v${s.version}`}><p className="mb-2 text-sm text-ink-soft">{s.purpose}</p>
          <ul className="divide-y divide-line text-sm">{s.features.map((f: any) => <li key={f.id} className="flex justify-between gap-3 py-1"><span>{f.label}</span><span className="tabular-nums text-ink-muted">+{f.weight}</span></li>)}</ul>
          <p className="mt-2 text-xs text-ink-muted">Medium from {s.bands.medium}, high from {s.bands.high}, critical from {s.bands.critical}.</p></Card>))}</div>
    </div>
  );
}
