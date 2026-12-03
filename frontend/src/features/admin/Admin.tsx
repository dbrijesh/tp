import { useMemo, useState } from "react";
import { api } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, MultiSelect, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Modal } from "@/components/ui/Overlay";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

const sent = (r: any) => (r?.status === "pending" || r?.pending ? "Sent for approval by a second administrator." : "Done.");

export function ApprovalRules() {
  useScreen("admin-approval-rules", "Approval rules");
  const can = useCan("admin.approval_rules.edit");
  const cat = useCatalogues().data;
  const [tab, setTab] = useState("rules");
  const rules = useGet<any>("/approval-rules", { include_history: tab === "history" });
  const roles = useGet<any>("/admin/roles");
  const users = useGet<any>("/admin/users", { limit: 200 });
  const fixed = useGet<any>(tab === "fixed" ? "/approvals-fixed" : null);
  const [edit, setEdit] = useState<any>(null);
  const [sim, setSim] = useState<any>({ rail: "wire_domestic", amount: "250000", currency: "USD", new_payee: false });
  const [simRes, setSimRes] = useState<any>(null);
  const [fx, setFx] = useState<Record<string, { approvals: string; sep: boolean }>>({});
  const save = useMut(() => (edit.id ? api.put(`/approval-rules/${edit.id}`, body(edit)) : api.post("/approval-rules", body(edit))), { onOk: (r) => { toast("ok", sent(r)); setEdit(null); } });
  const del = useMut((id: string) => api.del(`/approval-rules/${id}`), { onOk: (r) => toast("ok", sent(r)) });
  const run = useMut(() => api.post("/approval-rules/simulate", { object_type: "payment", rail: sim.rail, amount: sim.amount, currency: sim.currency, new_payee: sim.new_payee }), { onOk: setSimRes, invalidate: [] });
  const setFixed = useMut(() => api.put("/approvals-fixed", Object.entries(fx).filter(([, v]) => v.approvals !== "").map(([payment_type, v]) => ({ payment_type, approvals: Number(v.approvals), separate_release: v.sep }))), { onOk: (r) => toast("ok", "Fixed approvals sent. " + (r.results?.[0] ? sent(r.results[0]) : "")) });
  const body = (e: any) => ({ object_type: "payment", name: e.name, priority: Number(e.priority), conditions: Object.fromEntries(Object.entries({ rails: e.rails.length ? e.rails : undefined, amount_min: e.amount_min || undefined, amount_max: e.amount_max || undefined, currencies: e.currencies.length ? e.currencies : undefined }).filter(([, v]) => v !== undefined)), levels: e.levels.map((l: any, i: number) => ({ name: l.name || `Level ${i + 1}`, k: Number(l.k), roles: l.roles, users: l.users })), ordered: e.ordered, separate_release: e.separate_release, active: true });
  const open = (r?: any) => setEdit(r ? { id: r.id, name: r.name, priority: r.priority, rails: r.conditions_json?.rails ?? [], amount_min: r.conditions_json?.amount_min ?? "", amount_max: r.conditions_json?.amount_max ?? "", currencies: r.conditions_json?.currencies ?? [], levels: (r.levels_json ?? []).map((l: any) => ({ name: l.name, k: l.k, roles: l.roles ?? [], users: l.users ?? [] })), ordered: r.ordered, separate_release: r.separate_release } : { name: "", priority: 100, rails: [], amount_min: "", amount_max: "", currencies: [], levels: [{ name: "", k: 1, roles: ["Payment Approver"], users: [] }], ordered: true, separate_release: false });
  const roleNames = (roles.data?.items ?? []).map((r: any) => ({ value: r.name, label: r.name }));
  return (
    <div>
      <PageHeader screenId="admin-approval-rules" title="Approval rules" subtitle="How many people approve, and who. The lowest priority number that matches wins." actions={can && <button className="btn btn-primary" onClick={() => open()}>New rule</button>} />
      <Tabs tabs={[{ key: "rules", label: "Rules" }, { key: "history", label: "Including old versions" }, { key: "fixed", label: "Fixed approvals" }, { key: "sim", label: "Test a payment" }]} value={tab} onChange={setTab} />
      {(tab === "rules" || tab === "history") && <DataTable columns={[{ key: "priority", label: "Priority", align: "right" }, { key: "name", label: "Rule", render: (r: any) => <span className="font-medium">{r.name}{!r.active && <Badge>Old version {r.rule_version}</Badge>}</span> }, { key: "conditions_json", label: "When", render: (r: any) => (Object.entries(r.conditions_json ?? {}).map(([k, v]) => `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.join(", ") : v}`).join(" · ") || "Always") }, { key: "levels_json", label: "Approvals", render: (r: any) => (r.levels_json?.length ? r.levels_json.map((l: any) => `${l.k}× ${l.roles?.join("/") || "named users"}`).join(" then ") : "None needed") }, { key: "separate_release", label: "Release", render: (r: any) => (r.separate_release ? "Separate person" : "Automatic") },
        { key: "a", label: "", render: (r: any) => can && r.active && <span className="flex gap-1"><button className="btn btn-sm" onClick={() => open(r)}>Edit</button><button className="btn btn-sm" onClick={() => confirm(`Remove ${r.name}?`) && del.mutate(r.id)}>Remove</button></span> }]}
        rows={rules.data?.items} rowKey={(r: any) => r.id} loading={rules.isLoading} error={rules.error} columnPicker={false} caption="Approval rules" emptyTitle="No rules" />}
      {tab === "fixed" && <Card title="Simple setup: one number per payment type" actions={can && <button className="btn btn-primary btn-sm" onClick={() => setFixed.mutate(undefined)} disabled={setFixed.isPending}>Send for approval</button>}>
        {fixed.isLoading ? <Skeleton /> : <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">{fixed.data.items.map((i: any) => <div key={i.payment_type} className="flex items-end gap-2 rounded-lg border border-line p-2"><span className="flex-1 text-sm">{i.payment_type.replace(/_/g, " ")}<span className="block text-xs text-ink-muted">now {i.approvals ?? "by rules"}</span></span><TextField label="" aria-label={`Approvals for ${i.payment_type}`} type="number" min={0} max={5} className="w-16" value={fx[i.payment_type]?.approvals ?? ""} onChange={(e) => setFx({ ...fx, [i.payment_type]: { approvals: e.target.value, sep: fx[i.payment_type]?.sep ?? i.separate_release } })} /></div>)}</div>}</Card>}
      {tab === "sim" && <Card title="Which rule would apply?"><div className="grid gap-3 sm:grid-cols-5"><SelectField label="Rail" value={sim.rail} onChange={(e) => setSim({ ...sim, rail: e.target.value })} options={(cat?.payments.rails ?? []).map((r: any) => ({ value: r.key, label: r.label }))} /><AmountField label="Amount" value={sim.amount} onChange={(v) => setSim({ ...sim, amount: v })} /><SelectField label="Currency" value={sim.currency} onChange={(e) => setSim({ ...sim, currency: e.target.value })} options={cat?.misc.currencies ?? ["USD"]} /><div className="pt-6"><CheckField label="New payee" checked={sim.new_payee} onChange={(v) => setSim({ ...sim, new_payee: v })} /></div><button className="btn btn-primary mt-6" onClick={() => run.mutate(undefined)}>Test</button></div>
        {simRes && <div className="mt-3 text-sm">{simRes.matched ? <><p><strong>{simRes.matched.name}</strong> (priority {simRes.matched.priority}, version {simRes.matched.version}){simRes.matched.separate_release ? " · a separate person releases it" : ""}</p><ol className="mt-2 list-decimal space-y-1 pl-5">{simRes.levels.map((l: any) => <li key={l.order}>{l.name}: {l.approvals_needed} of {l.eligible.slice(0, 6).join(", ")}{l.eligible.length > 6 ? "…" : ""}</li>)}</ol></> : <p>{simRes.message}</p>}</div>}</Card>}
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit approval rule" : "New approval rule"} size="xl" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={!edit?.name || edit.name.length < 2 || save.isPending} onClick={() => save.mutate(undefined)}>Send for approval</button></>}>
        {edit && <div className="space-y-3"><div className="grid gap-3 sm:grid-cols-3"><TextField label="Rule name" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /><TextField label="Priority (low wins)" type="number" value={edit.priority} onChange={(e) => setEdit({ ...edit, priority: e.target.value })} /><div className="grid grid-cols-2 gap-3 pt-6"><CheckField label="In order" checked={edit.ordered} onChange={(v) => setEdit({ ...edit, ordered: v })} /><CheckField label="Separate release" checked={edit.separate_release} onChange={(v) => setEdit({ ...edit, separate_release: v })} /></div></div>
          <fieldset className="rounded-lg border border-line p-3"><legend className="px-1 text-xs font-semibold text-ink-muted">When</legend><div className="grid gap-3 sm:grid-cols-4"><MultiSelect label="Rails" value={edit.rails} onChange={(v) => setEdit({ ...edit, rails: v })} options={(cat?.payments.rails ?? []).map((r: any) => ({ value: r.key, label: r.label }))} /><AmountField label="Amount from (USD)" value={edit.amount_min} onChange={(v) => setEdit({ ...edit, amount_min: v })} /><AmountField label="Amount to (USD)" value={edit.amount_max} onChange={(v) => setEdit({ ...edit, amount_max: v })} /><MultiSelect label="Currencies" value={edit.currencies} onChange={(v) => setEdit({ ...edit, currencies: v })} options={(cat?.misc.currencies ?? []).map((c: string) => ({ value: c, label: c }))} /></div></fieldset>
          <fieldset className="rounded-lg border border-line p-3"><legend className="px-1 text-xs font-semibold text-ink-muted">Approval levels (up to 6)</legend>{edit.levels.map((l: any, i: number) => <div key={i} className="mb-2 grid items-end gap-2 sm:grid-cols-[1fr_5rem_1fr_1fr_auto]"><TextField label={`Level ${i + 1} name`} value={l.name ?? ""} onChange={(e) => setEdit({ ...edit, levels: edit.levels.map((x: any, j: number) => (j === i ? { ...x, name: e.target.value } : x)) })} /><TextField label="Needed" type="number" min={1} max={10} value={l.k} onChange={(e) => setEdit({ ...edit, levels: edit.levels.map((x: any, j: number) => (j === i ? { ...x, k: e.target.value } : x)) })} /><MultiSelect label="Roles" value={l.roles} onChange={(v) => setEdit({ ...edit, levels: edit.levels.map((x: any, j: number) => (j === i ? { ...x, roles: v } : x)) })} options={roleNames} /><MultiSelect label="Or named users" value={l.users} onChange={(v) => setEdit({ ...edit, levels: edit.levels.map((x: any, j: number) => (j === i ? { ...x, users: v } : x)) })} options={(users.data?.items ?? []).map((u: any) => ({ value: u.id, label: u.display_name }))} /><button className="btn btn-sm mb-1" aria-label={`Remove level ${i + 1}`} onClick={() => setEdit({ ...edit, levels: edit.levels.filter((_: any, j: number) => j !== i) })}>×</button></div>)}<button className="btn btn-sm" disabled={edit.levels.length >= 6} onClick={() => setEdit({ ...edit, levels: [...edit.levels, { name: "", k: 1, roles: [], users: [] }] })}>Add a level</button></fieldset></div>}
      </Modal>
    </div>
  );
}

export function Settings() {
  useScreen("admin-settings", "Company settings");
  const can = useCan("admin.settings.edit");
  const q = useGet<any>("/admin/company-settings");
  const profile = useGet<any>("/admin/company-profile");
  const [tab, setTab] = useState("settings");
  const [s, setS] = useState<Record<string, any>>({});
  const cur = (k: string, d: any = "") => (k in s ? s[k] : q.data?.settings?.[k] ?? d);
  const save = useMut(() => api.patch("/admin/company-settings", { settings: s }), { onOk: (r) => { toast("ok", sent(r)); setS({}); } });
  const num = (k: string, label: string, help?: string) => <TextField key={k} label={label} type="number" value={cur(k)} onChange={(e) => setS({ ...s, [k]: Number(e.target.value) })} help={help} disabled={!can} />;
  const chk = (k: string, label: string, help?: string) => <CheckField key={k} label={label} help={help} checked={!!cur(k, false)} onChange={(v) => setS({ ...s, [k]: v })} disabled={!can} />;
  return (
    <div>
      <PageHeader screenId="admin-settings" title="Company settings" subtitle="Changes need a second administrator." actions={can && <button className="btn btn-primary" disabled={!Object.keys(s).length || save.isPending} onClick={() => save.mutate(undefined)}>Send changes for approval</button>} />
      <Tabs tabs={[{ key: "settings", label: "Settings" }, { key: "profile", label: "Company profile" }]} value={tab} onChange={setTab} />
      {tab === "settings" && (q.isLoading ? <Skeleton /> : <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Payments and approvals"><div className="space-y-3">{chk("initiator_cannot_approve", "The person who creates a payment cannot approve it")}{chk("separate_release", "A separate person releases approved payments")}{num("step_up_threshold", "Ask for a fresh code above (USD)", "Approvals above this amount need a new verification code.")}{num("payee_cool_off_hours", "Cool-off after a payee's bank details change (hours)")}{num("intl_callback_threshold", "International wires above this are confirmed by call-back (USD)")}</div></Card>
        <Card title="Positive pay"><div className="space-y-3"><SelectField label="If nobody decides by the cut-off" value={cur("default_pospay_decision", "return")} onChange={(e) => setS({ ...s, default_pospay_decision: e.target.value })} options={[{ value: "return", label: "Return the item" }, { value: "pay", label: "Pay the item" }]} disabled={!can} /><TextField label="Decision cut-off (bank time)" type="time" value={cur("pospay_cutoff", "11:00")} onChange={(e) => setS({ ...s, pospay_cutoff: e.target.value })} disabled={!can} />{num("stale_check_days", "Checks are stale after (days)")}</div></Card>
        <Card title="Security"><div className="space-y-3">{chk("allow_multiple_sessions", "Allow signing in on more than one device at once")}{chk("allow_email_otp_fallback", "Allow an emailed code if the authenticator is not available")}<MultiSelect label="Allowed second factors" value={cur("allowed_mfa_methods", ["totp"])} onChange={(v) => setS({ ...s, allowed_mfa_methods: v })} options={["totp", "webauthn", "hw_token"].map((m) => ({ value: m, label: m }))} /></div></Card>
        <Card title="Reporting"><div className="space-y-3">{num("fiscal_year_start_month", "Fiscal year starts in month (1 to 12)")}{num("data_retention_display_years", "Years of history shown")}</div></Card></div>)}
      {tab === "profile" && (profile.isLoading ? <Skeleton /> : <div className="grid gap-3 lg:grid-cols-2"><Card title="Company"><KV items={[["Name", profile.data.company.name], ["Segment", profile.data.company.segment], ["Service tier", profile.data.company.tier], ["Environment", profile.data.company.environment], ["Base currency", profile.data.company.base_currency]] as any} cols={1} /></Card>
        <Card title="Legal entities"><ul className="divide-y divide-line text-sm">{profile.data.legal_entities.map((e: any) => <li key={e.id} className="py-2"><strong>{e.name}</strong> · {e.country}<span className="block text-xs text-ink-muted">Tax ID {e.tax_id}</span></li>)}</ul></Card>
        <Card title="Services"><ul className="flex flex-wrap gap-1">{profile.data.services.filter((x: any) => x.enabled).map((x: any) => <li key={x.code}><Badge>{x.code.replace(/_/g, " ")}</Badge></li>)}</ul></Card>
        <Card title="Agreements"><ul className="text-sm">{profile.data.agreements.map((a: any) => <li key={a.id}>{a.title} · {fmtDate(a.date)}</li>)}{profile.data.agreements.length === 0 && <li className="text-ink-muted">None on file.</li>}</ul></Card></div>)}
    </div>
  );
}

export function AdminApprovals() {
  useScreen("admin-approvals", "Admin approvals");
  const can = useCan("admin.users.approve");
  const [status, setStatus] = useState("pending");
  const q = useGet<any>("/admin/pending-changes", { status });
  const [open, setOpen] = useState<any>(null);
  const [reason, setReason] = useState("");
  const decide = useMut((v: { id: string; a: string }) => api.post(`/admin/pending-changes/${v.id}/${v.a}`, { reason: reason || undefined }), { okMessage: "Done", onOk: () => { setOpen(null); setReason(""); } });
  return (
    <div>
      <PageHeader screenId="admin-approvals" title="Admin approvals" subtitle="Changes made by one administrator wait here for another. You cannot approve your own." />
      <Tabs tabs={[{ key: "pending", label: "Waiting" }, { key: "applied", label: "Applied" }, { key: "rejected", label: "Rejected" }, { key: "all", label: "All" }]} value={status} onChange={setStatus} />
      <DataTable columns={[{ key: "summary", label: "Change", render: (c: any) => <span className="font-medium">{c.summary}</span> }, { key: "change_type", label: "Type", render: (c: any) => c.change_type.replace(/_/g, " ") }, { key: "requested_by_name", label: "Requested by" }, { key: "created_at", label: "When", render: (c: any) => fmtDateTime(c.created_at) }, { key: "status", label: "Status", render: (c: any) => <StatusBadge status={c.status === "pending" ? "PENDING_APPROVAL" : c.status === "rejected" ? "REJECTED_BY_APPROVER" : "COMPLETED"} /> }]}
        rows={q.data?.items} rowKey={(c: any) => c.id} loading={q.isLoading} error={q.error} onRowClick={(c: any) => setOpen(c)} columnPicker={false} caption="Pending administrator changes" emptyTitle="Nothing is waiting" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.summary ?? ""} size="lg" footer={open?.can_decide && can ? <><button className="btn btn-danger" onClick={() => decide.mutate({ id: open.id, a: "reject" })}>Reject</button><button className="btn btn-primary" onClick={() => decide.mutate({ id: open.id, a: "approve" })}>Approve</button></> : undefined}>
        {open && <div className="space-y-3"><p className="text-sm">Requested by {open.requested_by_name} · {fmtDateTime(open.created_at)}</p>{!open.can_decide && open.status === "pending" && <Alert tone="info">You made this request, so someone else has to decide it.</Alert>}<div className="grid gap-3 sm:grid-cols-2"><div><h3 className="mb-1 text-sm font-semibold">Before</h3><pre className="max-h-64 overflow-auto rounded-lg bg-surface-sunken p-2 text-xs">{JSON.stringify(open.diff_json?.before ?? null, null, 2)}</pre></div><div><h3 className="mb-1 text-sm font-semibold">After</h3><pre className="max-h-64 overflow-auto rounded-lg bg-surface-sunken p-2 text-xs">{JSON.stringify(open.diff_json?.after ?? null, null, 2)}</pre></div></div>{open.can_decide && <TextArea label="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />}</div>}
      </Modal>
    </div>
  );
}

export function AuditLog() {
  useScreen("admin-audit", "Audit log");
  const [f, setF] = useState({ q: "", action: "", from: "", to: "", outcome: "" });
  const [page, setPage] = useState(0);
  const q = useGet<any>("/admin/audit", { q: f.q || undefined, action: f.action || undefined, outcome: f.outcome || undefined, date_from: f.from || undefined, date_to: f.to || undefined, limit: 50, cursor: page ? String(page * 50) : undefined });
  const verify = useMut(() => api.get("/admin/audit/verify"), { onOk: (r) => toast(r.ok ? "ok" : "err", r.ok ? `Audit chain verified: ${r.checked ?? ""} events, no gaps or edits.` : `Audit chain broken at event ${r.broken_at ?? "?"}.`), invalidate: [] });
  const [open, setOpen] = useState<any>(null);
  return (
    <div>
      <PageHeader screenId="admin-audit" title="Audit log" subtitle="Every sign-in, change and decision, in order. Events are chained so tampering shows up." actions={<><button className="btn" onClick={() => verify.mutate(undefined)} disabled={verify.isPending}>Verify integrity</button><button className="btn" onClick={() => api.download("/admin/audit/export", "audit.csv", { q: f.q || undefined, action: f.action || undefined, date_from: f.from || undefined, date_to: f.to || undefined })}>Export CSV</button></>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-5"><TextField label="Search" value={f.q} onChange={(e) => { setF({ ...f, q: e.target.value }); setPage(0); }} /><TextField label="Action starts with" value={f.action} placeholder="payment." onChange={(e) => { setF({ ...f, action: e.target.value }); setPage(0); }} /><SelectField label="Outcome" value={f.outcome} placeholder="Any" onChange={(e) => setF({ ...f, outcome: e.target.value })} options={["success", "failure", "denied"]} /><DateField label="From" value={f.from} onChange={(v) => setF({ ...f, from: v })} /><DateField label="To" value={f.to} onChange={(v) => setF({ ...f, to: v })} /></div>
      <DataTable columns={[{ key: "seq", label: "#", align: "right" }, { key: "occurred_at", label: "When", render: (e: any) => fmtDateTime(e.occurred_at) }, { key: "actor_name", label: "Who", render: (e: any) => e.actor_name ?? e.actor_type }, { key: "action", label: "Action", render: (e: any) => <span className="font-mono text-xs">{e.action}</span> }, { key: "object_type", label: "On" }, { key: "outcome", label: "Outcome", render: (e: any) => <Badge tone={e.outcome === "success" ? "ok" : "bad"}>{e.outcome}</Badge> }, { key: "ip", label: "IP", defaultHidden: true }]}
        rows={q.data?.items} rowKey={(e: any) => String(e.seq)} loading={q.isLoading} error={q.error} onRowClick={(e: any) => setOpen(e)} total={q.data?.total} page={page} pageSize={50} onPage={setPage} storageKey="audit" caption="Audit log" emptyTitle="No events match" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={open?.action ?? ""} size="lg">{open && <div className="space-y-3"><KV items={[["When", fmtDateTime(open.occurred_at)], ["Who", open.actor_name ?? open.actor_type], ["IP", open.ip], ["Object", `${open.object_type ?? ""} ${open.object_id ?? ""}`], ["Reason", open.reason]] as any} /><div className="grid gap-3 sm:grid-cols-2"><div><h3 className="mb-1 text-sm font-semibold">Before</h3><pre className="max-h-56 overflow-auto rounded-lg bg-surface-sunken p-2 text-xs">{JSON.stringify(open.before_json ?? null, null, 2)}</pre></div><div><h3 className="mb-1 text-sm font-semibold">After</h3><pre className="max-h-56 overflow-auto rounded-lg bg-surface-sunken p-2 text-xs">{JSON.stringify(open.after_json ?? null, null, 2)}</pre></div></div></div>}</Modal>
    </div>
  );
}

export function Security() {
  useScreen("admin-security", "Security settings");
  const score = useGet<any>("/fraud/security-score");
  const settings = useGet<any>("/admin/company-settings");
  const s = score.data;
  const st = settings.data?.settings ?? {};
  return (
    <div>
      <PageHeader screenId="admin-security" title="Security settings" subtitle="Your protections at a glance. Change them under Company settings." />
      {score.isLoading ? <Skeleton /> : s && <>
        <Card className="mb-3"><p className="text-4xl font-semibold">{s.score}<span className="ml-2 text-lg text-ink-muted">grade {s.grade}</span></p></Card>
        <div className="grid gap-3 lg:grid-cols-2">{s.checks.map((c: any) => <Card key={c.key} title={c.name} actions={<span className="text-sm font-semibold">{c.percent}%</span>}><p className="text-sm">{c.detail}</p>{c.recommendation && <p className="mt-1 text-sm font-medium text-warn">{c.recommendation}</p>}</Card>)}</div></>}
      <Card title="Current policies" className="mt-3"><KV items={[["Second factors allowed", (st.allowed_mfa_methods ?? []).join(", ")], ["Several sessions at once", st.allow_multiple_sessions ? "Allowed" : "Not allowed"], ["Emailed code fallback", st.allow_email_otp_fallback ? "Allowed" : "Not allowed"], ["Fresh code above", st.step_up_threshold ? `${st.step_up_threshold} USD` : "Default"], ["Payee cool-off", `${st.payee_cool_off_hours ?? 24} hours`], ["Network restriction", (st.ip_allow_list ?? []).length ? st.ip_allow_list.join(", ") : "None"]] as any} /></Card>
    </div>
  );
}

export function Reviews() {
  useScreen("admin-reviews", "Entitlement reviews");
  const can = useCan("admin.review.run");
  const list = useGet<any>("/admin/reviews");
  const [open, setOpen] = useState<string | null>(null);
  const detail = useGet<any>(open ? `/admin/reviews/${open}` : null);
  const start = useMut(() => api.post("/admin/reviews"), { okMessage: "Review started", onOk: (r) => setOpen(r.id) });
  const decide = useMut((v: { user_id: string; decision: string }) => api.post(`/admin/reviews/${open}/decide`, v), { invalidate: [["/admin/reviews"], [`/admin/reviews/${open}`]], quiet: false });
  return (
    <div>
      <PageHeader screenId="admin-reviews" title="Entitlement reviews" subtitle="Periodically confirm that everyone still needs the access they have." actions={can && <button className="btn btn-primary" onClick={() => start.mutate(undefined)} disabled={start.isPending}>Start a review</button>} />
      <DataTable columns={[{ key: "title", label: "Review" }, { key: "due_date", label: "Due", render: (r: any) => fmtDate(r.due_date) }, { key: "progress", label: "Decided", render: (r: any) => `${r.decided} of ${r.total}` }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status === "completed" ? "done" : "running"} /> }]}
        rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => setOpen(r.id)} columnPicker={false} caption="Reviews" emptyTitle="No reviews yet" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={detail.data?.title ?? "Review"} size="xl">{detail.data && <DataTable columns={[{ key: "n", label: "User", render: (i: any) => <span>{i.snapshot_json.display_name}<span className="block text-xs text-ink-muted">{i.snapshot_json.login_id}</span></span> }, { key: "r", label: "Roles", render: (i: any) => (i.snapshot_json.roles ?? []).join(", ") }, { key: "p", label: "Permissions", align: "right", render: (i: any) => i.snapshot_json.permissions }, { key: "d", label: "Decision", render: (i: any) => (i.decision === "pending" ? <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={() => decide.mutate({ user_id: i.user_id, decision: "confirm" })}>Keep</button><button className="btn btn-sm" onClick={() => confirm("Remove this person's access?") && decide.mutate({ user_id: i.user_id, decision: "revoke" })}>Remove access</button></span> : <Badge tone={i.decision === "confirm" ? "ok" : "warn"}>{i.decision === "confirm" ? "Kept" : "Revoked"}</Badge>) }]} rows={detail.data.items} rowKey={(i: any) => i.user_id} columnPicker={false} caption="Review items" maxHeight="60vh" />}</Modal>
    </div>
  );
}

export const _a = { useMemo };
